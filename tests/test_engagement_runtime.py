"""Offline comment worker tests. Provider and DB calls are simulated explicitly.
The real-PostgreSQL migration/queue scenarios are in tests/integration.py.
"""
import importlib
import sys
import types
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

def runtime():
    # Make pure worker logic testable even in a scratch environment without the
    # production Flask/Google client dependencies. Never use these in app runtime.
    try:
        return importlib.import_module('engagement_runtime')
    except ModuleNotFoundError:
        mods={}
        for n in ('flask','google','google.oauth2','google.oauth2.credentials',
                  'google.auth','google.auth.transport','google.auth.transport.requests',
                  'googleapiclient','googleapiclient.discovery','googleapiclient.errors'):
            mods[n]=types.ModuleType(n)
        mods['flask'].request=Mock(); mods['flask'].abort=Mock(); mods['flask'].flash=Mock()
        mods['google.oauth2.credentials'].Credentials=Mock()
        mods['google.auth.transport.requests'].Request=Mock()
        mods['googleapiclient.discovery'].build=Mock()
        class FakeHttpError(Exception): pass
        mods['googleapiclient.errors'].HttpError=FakeHttpError
        with patch.dict(sys.modules,mods):
            return importlib.import_module('engagement_runtime')

R=runtime()

class Cursor:
    def __init__(self,rows=(),rowcount=0): self.rows=list(rows); self.rowcount=rowcount
    def fetchone(self): return self.rows[0] if self.rows else None
    def fetchall(self): return self.rows

class ScriptDB:
    def __init__(self,responses): self.responses=list(responses); self.calls=[]
    def execute(self,sql,args=()):
        self.calls.append((sql,args))
        if not self.responses: raise AssertionError('Unexpected SQL: '+sql)
        return self.responses.pop(0)

def worker(db):
    @contextmanager
    def db_context(): yield db
    return R.Engagement(Mock(),db_context,Mock(),Mock(),Mock(),Mock(),lambda e:(type(e).__name__,False),Mock())

def job(**extra):
    row=dict(id='job',profile_id='demo',profile_name='Ocean facts',title='Ocean discovery',
      platform='YouTube',status='Uploaded public',youtube_id='ABCdef12_-3',facebook_id=None,
      kids=False,preferred_category='ocean',preferred_market='US',last_category='ocean',
      comment_category='',comment_market='',comment_text=None,comment_state='Queued',
      comment_attempts=0,enabled=True)
    row.update(extra); return row

class RuntimeTests(unittest.TestCase):
    def test_migration_is_additive(self):
        c=Mock()
        R.migrate(c)
        sql=' '.join(call.args[0] for call in c.execute.call_args_list)
        self.assertIn('CREATE TABLE IF NOT EXISTS thunder_engagement_settings',sql)
        self.assertIn('ADD COLUMN IF NOT EXISTS comment_state',sql)
        self.assertNotIn('DROP TABLE',sql)
        self.assertNotIn('DELETE FROM',sql)
    def test_existing_jobs_only_comment_fields(self):
        c=ScriptDB([Cursor(rowcount=9)])
        self.assertEqual(R.queue_existing(c,'demo'),9)
        sql,args=c.calls[0]
        self.assertIn("SET comment_state='Queued'",sql)
        self.assertNotIn('scheduled=',sql)
        self.assertNotIn('title=',sql)
        self.assertIn("'Submitted to Facebook'",sql)
        self.assertNotIn("'Uploaded public'",sql)
        self.assertEqual(args,('demo',))
    def test_worker_no_due_never_sends(self):
        c=ScriptDB([Cursor()]); w=worker(c); w.prepare=Mock()
        self.assertEqual(w.process('demo','job'),'no_comment')
        w.prepare.assert_not_called()
        self.assertIn("j.status='Uploaded public'",c.calls[0][0])
        self.assertIn("j.status='Published'",c.calls[0][0])
    def sequence(self,current):
        return [Cursor([job()]),Cursor([{'ok':True}]),Cursor(),Cursor([{'key':'k'}]),
                Cursor([{'token':'fake','identity_id':'channel'}]),Cursor(),Cursor([current]),Cursor()]
    def test_one_confirmed_send(self):
        c=ScriptDB(self.sequence(job(comment_state='Sending'))); w=worker(c)
        send=Mock(return_value='comment123'); w.prepare=Mock(return_value=send)
        self.assertEqual(w.process('demo','job'),'comment_posted')
        send.assert_called_once()
        self.assertIn('https://whyfasty.com/ocean?market=US',w.prepare.call_args.args[4])
        self.assertEqual(c.calls[-1][1][0:2],('Posted','comment123'))
        self.assertFalse(c.responses)
        self.assertIn('cc.identity_id=%s',c.calls[-2][0])
        self.assertEqual(c.calls[-2][1],('job','channel'))
    def test_disabled_during_preflight_no_write(self):
        c=ScriptDB(self.sequence(job(comment_state='Sending',enabled=False)));w=worker(c)
        send=Mock(return_value='comment123');w.prepare=Mock(return_value=send)
        self.assertEqual(w.process('demo','job'),'comment_not_sent')
        send.assert_not_called()
    def test_timeout_is_review_not_retry(self):
        c=ScriptDB(self.sequence(job(comment_state='Sending')));w=worker(c)
        send=Mock(side_effect=TimeoutError());w.prepare=Mock(return_value=send)
        self.assertEqual(w.process('demo','job'),'comment_needs_review')
        send.assert_called_once()
        self.assertEqual(c.calls[-1][1][0],'Needs review')
    def test_processing_wait_is_safe_retry(self):
        responses=self.sequence(job(comment_state='Sending'))
        del responses[-2]  # no send-stage recheck after a read-only wait
        c=ScriptDB(responses);w=worker(c);w.prepare=Mock(side_effect=R.WaitForVideo('Processing'))
        self.assertEqual(w.process('demo','job'),'comment_retry')
        self.assertIn('5 minutes',c.calls[-1][0])

    def test_youtube_video_comment_api_payload(self):
        w=worker(ScriptDB([]))
        api=Mock(); w.youtube_api=Mock(return_value=api)
        api.videos.return_value.list.return_value.execute.return_value={'items':[{'snippet':{'channelId':'channel'},'status':{'privacyStatus':'public','uploadStatus':'processed'}}]}
        api.channels.return_value.list.return_value.execute.return_value={'items':[{'id':'channel'}]}
        call=api.commentThreads.return_value.insert.return_value
        call.execute.return_value={'snippet':{'topLevelComment':{'id':'comment-id'}}}
        send=w.prepare('demo','YouTube','ABCdef12_-3',{'token':'dummy'},'Relevant test',automatic=True)
        api.commentThreads.assert_not_called()
        self.assertEqual(send(),'comment-id')
        api.commentThreads.return_value.insert.assert_called_once_with(part='snippet',body={'snippet':{'videoId':'ABCdef12_-3','topLevelComment':{'snippet':{'textOriginal':'Relevant test'}}}})
        call.execute.assert_called_once_with(num_retries=0)
    def test_youtube_kids_and_wrong_channel_blocked(self):
        w=worker(ScriptDB([]));api=Mock();w.youtube_api=Mock(return_value=api)
        api.videos.return_value.list.return_value.execute.return_value={'items':[{'snippet':{'channelId':'other'},'status':{'privacyStatus':'public','madeForKids':True}}]}
        with self.assertRaises(R.NotSent): w.prepare('demo','YouTube','ABCdef12_-3',{},'test',True)
        api.videos.return_value.list.return_value.execute.return_value={'items':[{'snippet':{'channelId':'other'},'status':{'privacyStatus':'public','uploadStatus':'processed'}}]}
        api.channels.return_value.list.return_value.execute.return_value={'items':[{'id':'selected'}]}
        with self.assertRaises(R.NotSent): w.prepare('demo','YouTube','ABCdef12_-3',{},'test',True)
        api.commentThreads.assert_not_called()
    def test_facebook_owned_video_comment_payload(self):
        w=worker(ScriptDB([]));w.cipher.return_value.decrypt.return_value=b'page-token'
        w.graph.side_effect=[{'id':'page1'},{'id':'123456789','from':{'id':'page1'}},{'id':'posted-comment'}]
        send=w.prepare('demo','Facebook','123456789',{'token':'dummy','page_id':'page1'},'Relevant test',True)
        self.assertEqual(w.graph.call_count,2)
        self.assertEqual(send(),'posted-comment')
        w.graph.assert_called_with('123456789/comments','POST','page-token',data={'message':'Relevant test'})

if __name__=='__main__': unittest.main()
