"""Transactional outbox and at-most-once mock notification worker."""
import os
import threading
from app import database
from app.telephone import MockTelephoneProvider, assignment, message, routine_safe


def enqueue(conn, complaint):
    """Called in the same SQLite transaction as explicit confirmation."""
    role = assignment(complaint['category'])
    conn.execute('UPDATE complaints SET maintenance_role=? WHERE id=?', (role, complaint['complaint_id']))
    if not routine_safe(complaint.get('description'), complaint.get('source_text'), complaint.get('original_transcript')):
        return False
    language = os.getenv('SARE_MAINTENANCE_LANGUAGE', 'english').lower()
    if language not in ('english', 'tamil'):
        language = 'english'
    now = database.utc_now()
    conn.execute('''INSERT OR IGNORE INTO telephone_jobs
      (complaint_id, role, language, message, status, provider, created_at, updated_at)
      VALUES (?, ?, ?, ?, 'PENDING', 'mock', ?, ?)''',
      (complaint['complaint_id'], role, language, message(complaint, language), now, now))
    return True


def process_one(provider=None):
    """Claim before calling; never requeue a claimed call, including after a crash."""
    with database.immediate_transaction() as conn:
        row = conn.execute("SELECT * FROM telephone_jobs WHERE status='PENDING' ORDER BY id LIMIT 1").fetchone()
        if row is None:
            return False
        job = dict(row)
        changed = conn.execute("UPDATE telephone_jobs SET status='CALL_INITIATED', updated_at=? WHERE id=? AND status='PENDING'", (database.utc_now(), job['id'])).rowcount
        if not changed:
            return False
    try:
        # Routine processing is mock only. Live calls have a separate, guarded command.
        result = (provider or MockTelephoneProvider()).call(job['message'])
        if result.status not in ('COMPLETED', 'NO_ANSWER', 'FAILED', 'ANSWERED', 'UNKNOWN_OUTCOME'):
            raise ValueError('Invalid provider result')
        status, provider_name, detail, call_id = result.status, result.provider, result.detail, result.provider_call_id
    except Exception:
        # The provider may have accepted the call; never automatically repeat it.
        status, provider_name, detail, call_id = 'UNKNOWN_OUTCOME', 'mock' if provider is None else 'custom', 'Provider outcome could not be determined', None
    with database.immediate_transaction() as conn:
        conn.execute('UPDATE telephone_jobs SET status=?, provider=?, failure_detail=?, provider_call_id=?, updated_at=? WHERE id=? AND status=\'CALL_INITIATED\'',
                     (status, provider_name, detail, call_id, database.utc_now(), job['id']))
    return True


def run_worker(stop):
    while not stop.is_set():
        try:
            if process_one():
                continue
        except Exception:
            # SQLite contention or transient I/O failure: job remains pending or
            # claimed. Claimed jobs are never automatically redialed.
            pass
        stop.wait(1)


def start_worker():
    stop = threading.Event()
    thread = threading.Thread(target=run_worker, args=(stop,), name='sare-telephone-worker', daemon=True)
    thread.start()
    return stop, thread
