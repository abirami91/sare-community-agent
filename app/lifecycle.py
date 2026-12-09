"""Atomic complaint lifecycle and role-scoped reassignment."""
from fastapi import HTTPException
from app import database
from app.telephone import DEFAULT_ROLES, assignment, routine_safe


def effective(conn, row):
    status = row['status']
    if status != 'OPEN':
        return status
    acknowledged = conn.execute('SELECT acknowledged_at FROM maintenance_notifications WHERE complaint_id=?', (row['id'],)).fetchone()
    if acknowledged and acknowledged['acknowledged_at']:
        return 'ACKNOWLEDGED'
    return 'ASSIGNED' if row['maintenance_role'] and acknowledged and row['routine_notification_blocked'] != 1 else 'REGISTERED'


def event(conn, complaint_id, name, actor, role, before, after, comment=None):
    conn.execute('''INSERT INTO complaint_status_history
        (complaint_id,event,actor,actor_role,created_at,from_value,to_value,comment) VALUES (?,?,?,?,?,?,?,?)''',
        (complaint_id,name,actor,role,database.utc_now(),before,after,comment))


def transition(conn, complaint_id, action, actor, role=None, admin=False, comment=None):
    row = conn.execute('SELECT * FROM complaints WHERE id=?', (complaint_id,)).fetchone()
    if row is None or (not admin and row['maintenance_role'] != role):
        raise HTTPException(404, 'Complaint not found')
    notification = conn.execute('SELECT * FROM maintenance_notifications WHERE complaint_id=?', (complaint_id,)).fetchone()
    if not admin and (not notification or notification['role'] != role or row['routine_notification_blocked'] == 1 or not routine_safe(row['description'],row['source_text'],row['original_transcript'])):
        raise HTTPException(404, 'Complaint not found')
    current = effective(conn,row)
    now = database.utc_now()
    if action == 'ACKNOWLEDGED' and not admin:
        if notification['acknowledged_at']:
            return current
        if current not in ('ASSIGNED','ACKNOWLEDGED','IN_PROGRESS','RESOLVED','CLOSED'):
            raise HTTPException(409, 'Invalid transition')
        if current == 'ASSIGNED':
            conn.execute("UPDATE complaints SET status='ACKNOWLEDGED', acknowledged_at=COALESCE(acknowledged_at,?), updated_at=? WHERE id=?", (now,now,complaint_id))
        conn.execute("UPDATE maintenance_notifications SET acknowledged_at=?, acknowledged_by=?, delivery_state='ACKNOWLEDGED' WHERE complaint_id=?",(now,actor,complaint_id))
    elif action == 'IN_PROGRESS' and not admin:
        if current == 'IN_PROGRESS':
            return current
        if current != 'ACKNOWLEDGED':
            raise HTTPException(409, 'Invalid transition')
        conn.execute("UPDATE complaints SET status='IN_PROGRESS', work_started_at=COALESCE(work_started_at,?), updated_at=? WHERE id=?",(now,now,complaint_id))
    elif action == 'WORK_COMPLETED' and not admin:
        if current != 'IN_PROGRESS':
            raise HTTPException(409, 'Invalid transition')
        if row['work_completed_at']:
            return current
        conn.execute('UPDATE complaints SET work_completed_at=?, updated_at=? WHERE id=?',(now,now,complaint_id))
    elif action == 'RESOLVED' and not admin:
        if current == 'RESOLVED':
            return current
        if current != 'IN_PROGRESS' or not comment or not comment.strip():
            raise HTTPException(409, 'In-progress work and a resolution comment are required')
        conn.execute("UPDATE complaints SET status='RESOLVED', work_completed_at=COALESCE(work_completed_at,?), resolved_at=COALESCE(resolved_at,?), updated_at=? WHERE id=?", (now, now, now, complaint_id))
    elif action == 'RESOLVED' and admin:
        if current == 'RESOLVED':
            return current
        if current != 'IN_PROGRESS' or not row['work_completed_at']:
            raise HTTPException(409, 'Work completion must be reported first')
        conn.execute("UPDATE complaints SET status='RESOLVED', resolved_at=COALESCE(resolved_at,?), updated_at=? WHERE id=?",(now,now,complaint_id))
    elif action == 'CLOSED' and admin:
        if current == 'CLOSED':
            return current
        if current != 'RESOLVED':
            raise HTTPException(409, 'Invalid transition')
        conn.execute("UPDATE complaints SET status='CLOSED', updated_at=? WHERE id=?",(now,complaint_id))
    else:
        raise HTTPException(409, 'Invalid transition')
    after = current if action == 'WORK_COMPLETED' or (action == 'ACKNOWLEDGED' and current not in ('ASSIGNED', 'REGISTERED')) else action
    event(conn,complaint_id,action,actor,role,current,after,comment)
    return after


def roles():
    return sorted(set(DEFAULT_ROLES.values()) | {assignment(category) for category in DEFAULT_ROLES})


def reassign(complaint_id, role, actor):
    if role not in roles():
        raise HTTPException(422, 'Unsupported maintenance team')
    with database.immediate_transaction() as conn:
        row=conn.execute('SELECT * FROM complaints WHERE id=?',(complaint_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Complaint not found')
        notification=conn.execute('SELECT * FROM maintenance_notifications WHERE complaint_id=?',(complaint_id,)).fetchone()
        if row['routine_notification_blocked'] == 1 or not routine_safe(row['description'],row['source_text'],row['original_transcript']) or (row['routine_notification_blocked'] is None and not notification):
            raise HTTPException(409, 'Complaint cannot enter routine maintenance')
        if effective(conn,row) in ('RESOLVED','CLOSED'):
            raise HTTPException(409, 'Complaint is already resolved or closed')
        if row['maintenance_role']==role and notification and notification['role']==role:
            return {'role': role}
        if not notification:
            raise HTTPException(409, 'No routine notification exists for this complaint')
        if notification['acknowledged_at'] and not conn.execute(
                "SELECT 1 FROM complaint_status_history WHERE complaint_id=? AND event IN ('ACKNOWLEDGED','NOTIFICATION_ACKNOWLEDGED') AND created_at=?",
                (complaint_id, notification['acknowledged_at'])).fetchone():
            # Preserve the actual legacy notification timestamp before resetting it for the new team.
            conn.execute("INSERT INTO complaint_status_history (complaint_id,event,actor,actor_role,created_at) VALUES (?, 'NOTIFICATION_ACKNOWLEDGED', ?, ?, ?)",
                         (complaint_id, notification['acknowledged_by'] or 'unknown', notification['role'], notification['acknowledged_at']))
        conn.execute("UPDATE complaints SET maintenance_role=?,status='OPEN',work_completed_at=NULL,updated_at=? WHERE id=?",(role,database.utc_now(),complaint_id))
        conn.execute("UPDATE maintenance_notifications SET role=?,acknowledged_at=NULL,acknowledged_by=NULL,delivery_state='QUEUED' WHERE complaint_id=?",(role,complaint_id))
        conn.execute("UPDATE telephone_jobs SET role=? WHERE complaint_id=? AND status='PENDING'",(role,complaint_id))
        event(conn,complaint_id,'REASSIGNED',actor,None,row['maintenance_role'],role)
        return {'role':role}
