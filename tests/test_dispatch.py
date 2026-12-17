"""Independent dispatcher tests; a PostgreSQL integration test lives in integration.py."""
import unittest
from datetime import datetime, timezone
from dispatch import due_tasks, claim_profile, MAX_UPLOAD_PER_PLATFORM, MAX_VERIFY

class Cursor:
    def __init__(self,rows): self.rows=rows
    def fetchall(self): return self.rows
    def fetchone(self): return self.rows[0] if self.rows else None

class DB:
    def __init__(self,responses): self.responses=list(responses);self.calls=[]
    def execute(self,sql,args=None):
        self.calls.append((sql,args))
        return Cursor(self.responses.pop(0))

class DispatchTests(unittest.TestCase):
    def test_multi_profile_and_platforms(self):
        db=DB([[{'profile_id':'one','id':'y1'},{'profile_id':'two','id':'y2'}],
               [{'profile_id':'one','id':'f1'},{'profile_id':'three','id':'f3'}],
               [{'profile_id':'one'}]])
        result=due_tasks(db,datetime(2026,12,17,12,0,tzinfo=timezone.utc))
        self.assertEqual(result,[
          {'platform':'YouTube','profile':'one','job':'y1'},
          {'platform':'Facebook','profile':'one','job':'f1'},
          {'platform':'YouTube','profile':'two','job':'y2'},
          {'platform':'Facebook','profile':'three','job':'f3'},
          {'platform':'Verify','profile':'one','job':None}])
        for sql,args in db.calls[:2]:
            self.assertIn('DISTINCT ON (j.profile_id)',sql)
            self.assertIn('j.scheduled<=%s',sql)
            self.assertIn("u.status='Uploading'",sql)
            self.assertIn('thunder_account_health',sql)
            self.assertEqual(args[1],'2026-12-17T12:00')
            self.assertEqual(args[-1],MAX_UPLOAD_PER_PLATFORM)
        self.assertEqual(db.calls[2][1],(MAX_VERIFY,))
    def test_no_jobs(self):
        self.assertEqual(due_tasks(DB([[],[],[]])),[])
    def test_claim_busy_and_lock(self):
        row={'platform':'YouTube','profile_id':'profile'}
        self.assertFalse(claim_profile(DB([[{'ok':False}]]),row))
        self.assertFalse(claim_profile(DB([[{'ok':True}],[{'occupied':1}]]),row))
        db=DB([[{'ok':True}],[]])
        self.assertTrue(claim_profile(db,row))
        self.assertIn('pg_try_advisory_xact_lock',db.calls[0][0])
        self.assertEqual(db.calls[0][1],('thunder-profile:profile','YouTube'))
