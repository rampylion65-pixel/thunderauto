"""Scheduler dispatch: one due job per profile and platform, with a bounded batch."""
from datetime import datetime, timezone

MAX_UPLOAD_PER_PLATFORM = 14
MAX_VERIFY = 12

def due_tasks(c, now=None):
    now = (now or datetime.now(timezone.utc)).strftime('%Y-%m-%dT%H:%M')
    groups = []
    for platform, table, remote, extra in (
        ('YouTube','thunder_connections','youtube_id','AND j.kids IS NOT NULL'),
        ('Facebook','thunder_facebook','facebook_id',''),
    ):
        # Pick oldest due job per profile; the least recently served profiles
        # get priority when the batch exceeds its safe request budget.
        rows = c.execute(f"""
          SELECT q.profile_id, q.id FROM (
            SELECT DISTINCT ON (j.profile_id) j.profile_id,j.id,j.scheduled
            FROM thunder_jobs j
            WHERE j.platform=%s AND j.status='Pending' AND j.auto_enabled
              AND NOT j.file_cleaned AND j.{remote} IS NULL AND j.scheduled<=%s {extra}
              AND EXISTS (SELECT 1 FROM {table} t WHERE t.profile_id=j.profile_id)
              AND NOT EXISTS (SELECT 1 FROM thunder_account_health h WHERE h.profile_id=j.profile_id AND h.platform=j.platform)
              AND NOT EXISTS (SELECT 1 FROM thunder_jobs u WHERE u.profile_id=j.profile_id AND u.platform=j.platform AND u.status='Uploading')
            ORDER BY j.profile_id,j.scheduled,j.id
          ) q LEFT JOIN thunder_profile_health h ON h.profile_id=q.profile_id AND h.platform=%s
          ORDER BY h.last_run NULLS FIRST,q.scheduled,q.profile_id LIMIT %s
        """,(platform,now,platform,MAX_UPLOAD_PER_PLATFORM)).fetchall()
        groups.append([{'platform':platform,'profile':r['profile_id'],'job':r['id']} for r in rows])
    out=[]
    for i in range(max(map(len,groups),default=0)):
        for group in groups:
            if i<len(group): out.append(group[i])
    rows=c.execute("""
      SELECT j.profile_id, min(j.checked_at) AS last_check
      FROM thunder_jobs j JOIN thunder_facebook f ON f.profile_id=j.profile_id
      WHERE j.status='Submitted to Facebook' AND j.facebook_id IS NOT NULL
        AND (j.checked_at IS NULL OR j.checked_at < now()-interval '10 minutes')
        AND NOT EXISTS (SELECT 1 FROM thunder_account_health h WHERE h.profile_id=j.profile_id AND h.platform='Facebook')
      GROUP BY j.profile_id ORDER BY last_check NULLS FIRST,j.profile_id LIMIT %s
    """,(MAX_VERIFY,)).fetchall()
    out.extend({'platform':'Verify','profile':r['profile_id'],'job':None} for r in rows)
    return out

def claim_profile(c, row):
    """Serialise claims per profile/platform, including manual/legacy callers."""
    got=c.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s),hashtext(%s)) AS ok",
                  ('thunder-profile:'+row['profile_id'],row['platform'])).fetchone()['ok']
    if not got: return False
    # Fresh statement after the lock: another claim may have committed.
    busy=c.execute("SELECT 1 FROM thunder_jobs WHERE profile_id=%s AND platform=%s AND status='Uploading' LIMIT 1",
                   (row['profile_id'],row['platform'])).fetchone()
    return not busy
