"""Durable, quota-limited maintenance TTS. Cloud is never contacted by registration."""
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
import os
import logging
from pathlib import Path
import threading
from zoneinfo import ZoneInfo

from app import database

PACIFIC = ZoneInfo('America/Los_Angeles')
TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class Settings:
    enabled: bool
    mode: str
    daily_limit: int
    monthly_limit: int
    tamil_voice: str
    speaking_rate: float

    @classmethod
    def from_env(cls):
        enabled = os.getenv('SARE_TTS_ENABLED', 'false').lower() == 'true'
        mode = os.getenv('SARE_TTS_MODE', 'mock').lower()
        try:
            daily = int(os.getenv('SARE_TTS_DAILY_CHAR_LIMIT', '5000'))
            monthly = int(os.getenv('SARE_TTS_MONTHLY_CHAR_LIMIT', '100000'))
            rate = float(os.getenv('SARE_TTS_SPEAKING_RATE', '0.95'))
        except ValueError as exc:
            raise ValueError('Invalid TTS configuration') from exc
        voice = os.getenv('SARE_TTS_TAMIL_VOICE', 'ta-IN-Standard-A')
        if mode not in ('mock', 'live') or daily < 1 or monthly < 1 or not isfinite(rate) or not 0.25 <= rate <= 4 or not voice.startswith('ta-IN-') or len(voice) > 100:
            raise ValueError('Invalid TTS configuration')
        return cls(enabled, mode, daily, monthly, voice, rate)


class GoogleTTSProvider:
    """One bounded request with ADC and retries disabled; receives template text only."""
    def synthesize(self, text, language, settings):
        from google.cloud import texttospeech
        client = texttospeech.TextToSpeechClient()
        tamil = language == 'tamil'
        request = texttospeech.SynthesizeSpeechRequest(
            input=texttospeech.SynthesisInput(text=text),
            voice=texttospeech.VoiceSelectionParams(language_code='ta-IN' if tamil else 'en-IN',
                name=settings.tamil_voice if tamil else 'en-IN-Standard-A'),
            audio_config=texttospeech.AudioConfig(audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=settings.speaking_rate))
        result = client.synthesize_speech(request=request, retry=None, timeout=TIMEOUT_SECONDS)
        if not result.audio_content:
            raise ValueError('Empty audio')
        return bytes(result.audio_content)


class MockTTSProvider:
    """A deterministic silent MP3; no network access."""
    def synthesize(self, text, language, settings):
        return (Path(__file__).parent / 'static' / 'assets' / 'tts_mock_silence.mp3').read_bytes()


def queue_new(conn, notification_id):
    """Called in the registration transaction, but never invokes a provider."""
    try:
        settings = Settings.from_env()
    except ValueError:
        return
    if not settings.enabled:
        return
    now = database.utc_now()
    conn.execute("""INSERT OR IGNORE INTO maintenance_audio
        (notification_id, state, provider, created_at, updated_at) VALUES (?, 'QUEUED', ?, ?, ?)""",
        (notification_id, settings.mode, now, now))


def schedule(notification_id, role):
    """Authorize and queue one existing notification. Never retry a provider attempt."""
    with database.immediate_transaction() as conn:
        notification = conn.execute('''SELECT n.id,c.description,c.source_text,c.original_transcript,c.routine_notification_blocked FROM maintenance_notifications n JOIN complaints c ON c.id=n.complaint_id WHERE n.id=? AND n.role=? AND c.maintenance_role=n.role''', (notification_id, role)).fetchone()
        from app.telephone import routine_safe
        if notification is None or notification['routine_notification_blocked'] == 1 or not routine_safe(notification['description'],notification['source_text'],notification['original_transcript']):
            return None
        try:
            settings = Settings.from_env()
        except ValueError:
            return {'state': 'CONFIG_ERROR'}
        row = conn.execute('SELECT state, provider FROM maintenance_audio WHERE notification_id=?', (notification_id,)).fetchone()
        if row and row['state'] == 'READY':
            return dict(row)
        if not settings.enabled:
            return {'state': 'DISABLED'}
        if row is None:
            queue_new(conn, notification_id)
        elif row['state'] == 'QUOTA_EXCEEDED':
            # No provider request was made; a user may explicitly recheck the quota.
            conn.execute("UPDATE maintenance_audio SET state='QUEUED', provider=?, error_code=NULL, updated_at=? WHERE notification_id=?", (settings.mode, database.utc_now(), notification_id))
        elif row['state'] == 'QUEUED' and row['provider'] != settings.mode:
            # An unsent job may follow a deliberate configuration change.
            conn.execute('UPDATE maintenance_audio SET provider=?, updated_at=? WHERE notification_id=?', (settings.mode, database.utc_now(), notification_id))
        return dict(conn.execute('SELECT state, provider FROM maintenance_audio WHERE notification_id=?', (notification_id,)).fetchone())


def status(notification_id, role, include_audio=False):
    with database._connect() as conn:
        row = conn.execute('''SELECT n.id, a.state, a.provider, a.error_code, c.description AS _description, c.source_text AS _source_text, c.original_transcript AS _original_transcript, c.routine_notification_blocked AS _blocked%s
            FROM maintenance_notifications n JOIN complaints c ON c.id=n.complaint_id LEFT JOIN maintenance_audio a ON a.notification_id=n.id
            WHERE n.id=? AND n.role=? AND c.maintenance_role=n.role''' % (', a.audio' if include_audio else ''), (notification_id, role)).fetchone()
    if row is None:
        return None
    result = dict(row)
    from app.telephone import routine_safe
    blocked=result.pop('_blocked')
    safe=routine_safe(result.pop('_description'),result.pop('_source_text'),result.pop('_original_transcript'))
    if blocked == 1 or not safe:
        return None
    if not result['state']:
        try:
            result['state'] = 'NOT_REQUESTED' if Settings.from_env().enabled else 'DISABLED'
        except ValueError:
            result['state'] = 'CONFIG_ERROR'
    elif result['state'] == 'QUEUED':
        try:
            if not Settings.from_env().enabled:
                result['state'] = 'DISABLED'
        except ValueError:
            result['state'] = 'CONFIG_ERROR'
    return result


def process_one(provider=None, now=None):
    try:
        settings = Settings.from_env()
    except ValueError:
        return False
    if not settings.enabled:
        return False
    usage_day = (now or datetime.now(timezone.utc)).astimezone(PACIFIC).date().isoformat()
    with database.immediate_transaction() as conn:
        row = conn.execute('''SELECT a.notification_id, a.provider, n.message, n.language
            FROM maintenance_audio a JOIN maintenance_notifications n ON n.id=a.notification_id
            WHERE a.state='QUEUED' AND a.provider=? ORDER BY a.notification_id LIMIT 1''', (settings.mode,)).fetchone()
        if row is None:
            return False
        job = dict(row)
        count = len(job['message'])
        daily = conn.execute('SELECT characters_reserved FROM tts_usage_daily WHERE usage_date=?', (usage_day,)).fetchone()
        monthly = conn.execute('SELECT COALESCE(SUM(characters_reserved),0) AS total FROM tts_usage_daily WHERE substr(usage_date,1,7)=?', (usage_day[:7],)).fetchone()['total']
        error = ('DAILY_LIMIT' if (daily['characters_reserved'] if daily else 0) + count > settings.daily_limit else
                 'MONTHLY_LIMIT' if monthly + count > settings.monthly_limit else None)
        if error:
            conn.execute("UPDATE maintenance_audio SET state='QUOTA_EXCEEDED', error_code=?, updated_at=? WHERE notification_id=?", (error, database.utc_now(), job['notification_id']))
            return True
        conn.execute('''INSERT INTO tts_usage_daily (usage_date, characters_reserved, request_count) VALUES (?, ?, 1)
            ON CONFLICT(usage_date) DO UPDATE SET characters_reserved=characters_reserved+excluded.characters_reserved,
            request_count=request_count+1''', (usage_day, count))
        conn.execute("UPDATE maintenance_audio SET state='PROCESSING', updated_at=? WHERE notification_id=?", (database.utc_now(), job['notification_id']))
    try:
        selected = provider or (GoogleTTSProvider() if settings.mode == 'live' else MockTTSProvider())
        audio = selected.synthesize(job['message'], job['language'], settings)
        if not isinstance(audio, bytes) or not audio:
            raise ValueError('Empty audio')
        state, error = 'READY', None
    except Exception as exc:
        # Google deadline errors and every other provider error are terminal; the
        # request may already have reached the provider and incurred charges.
        timed_out = isinstance(exc, TimeoutError) or type(exc).__name__ == 'DeadlineExceeded'
        state, error, audio = ('UNKNOWN_OUTCOME', 'TIMEOUT', None) if timed_out else ('FAILED', 'PROVIDER_ERROR', None)
    with database.immediate_transaction() as conn:
        conn.execute('''UPDATE maintenance_audio SET state=?, audio=?, error_code=?, updated_at=?
            WHERE notification_id=? AND state='PROCESSING' ''',
            (state, audio, error, database.utc_now(), job['notification_id']))
    return True


def recover_interrupted():
    # Single-process deployment: a claimed request could already have been billed.
    with database.immediate_transaction() as conn:
        conn.execute("UPDATE maintenance_audio SET state='UNKNOWN_OUTCOME', error_code='INTERRUPTED', updated_at=? WHERE state='PROCESSING'", (database.utc_now(),))


def start_worker():
    try:
        recover_interrupted()
    except Exception:
        logging.getLogger('sare.tts').warning('Could not recover interrupted audio jobs')
    stop = threading.Event()
    def run():
        while not stop.is_set():
            try:
                if process_one():
                    continue
            except Exception:
                # A claimed request remains PROCESSING, and is never automatically retried.
                pass
            stop.wait(1)
    thread = threading.Thread(target=run, name='sare-tts-worker', daemon=True)
    thread.start()
    return stop, thread
