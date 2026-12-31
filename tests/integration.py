"""Integration smoke test against an isolated schema in a disposable PostgreSQL database.
Run with THUNDER_TEST_DATABASE_URL set. External APIs are mocked; no live posting.
"""
import os, uuid, base64, hashlib, json
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import psycopg
from cryptography.fernet import Fernet
from psycopg.conninfo import make_conninfo
from werkzeug.datastructures import MultiDict
from smart import IST,norm
url=os.environ['THUNDER_TEST_DATABASE_URL']
schema='test_thunder_'+uuid.uuid4().hex
with psycopg.connect(url,autocommit=True) as c: c.execute('CREATE SCHEMA '+schema)
os.environ.update(DATABASE_URL=make_conninfo(url,options='-c search_path='+schema),APP_SECRET_KEY='test-only-original-key',ADMIN_PASSWORD='test-only',SCHEDULER_TOKEN='scheduler-test',R2_BUCKET_NAME='mock')
legacy=Fernet(base64.urlsafe_b64encode(hashlib.sha256(os.environ['APP_SECRET_KEY'].encode()).digest()))
try:
 with psycopg.connect(os.environ['DATABASE_URL']) as c:
  c.execute('CREATE TABLE thunder_jobs(id TEXT PRIMARY KEY,title TEXT,platform TEXT,scheduled TEXT,file TEXT,status TEXT)')
  c.execute("INSERT INTO thunder_jobs VALUES('old','Old original title','YouTube','2020-01-01T00:00','videos/old.mp4','Needs review')")
  c.execute('CREATE TABLE thunder_youtube(id INTEGER PRIMARY KEY,token TEXT NOT NULL)')
  c.execute('INSERT INTO thunder_youtube VALUES(1,%s)',(legacy.encrypt(b'old-youtube-token').decode(),))
 import app as a
 from engine import PublishError
 with a.db() as c:
  assert a.cipher().decrypt(c.execute("SELECT token FROM thunder_connections WHERE profile_id='default'").fetchone()['token'].encode())==b'old-youtube-token'
  assert c.execute('SELECT key FROM thunder_title_memory WHERE key=%s',(norm('Old original title'),)).fetchone()
  c.execute("INSERT INTO thunder_facebook VALUES('default','123','Test Page',%s)",(a.cipher().encrypt(b'fake-page-token').decode(),))
  c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id) VALUES('fb','New test Reel','Facebook','2020-01-02T00:00','videos/mock.mp4','Pending',true,false,'default')")
  c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id) VALUES('yt','YouTube backlog','YouTube','2020-01-02T00:00','videos/mock.mp4','Pending',true,false,'default')")
  c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id) VALUES('failed','Failed test video','Facebook','2020-01-02T00:00','videos/mock.mp4','Needs review',true,false,'default')")
 auth={'Authorization':'Basic '+base64.b64encode(b'admin:test-only').decode()}
 scheduler={'Authorization':'Bearer scheduler-test'}
 client=a.app.test_client()
 assert client.get('/').status_code==401
 r=client.get('/',headers=auth); assert r.status_code==200,r.data[:500]
 # Capture rendered dashboard for static visual QA (test data only).
 if os.getenv('THUNDER_RENDER_HTML'): open(os.environ['THUNDER_RENDER_HTML'],'wb').write(r.data)
 with client.session_transaction() as sess: csrf=sess['csrf']
 assert client.post('/scheduler/run?platform=Facebook').status_code==401
 assert client.post('/check',headers=auth,data={'platform':'Facebook'}).status_code==403
 class Cloud:
  def head_object(self,**kw): return {'ContentLength':1000}
  def generate_presigned_url(self,*args,**kw): return 'https://test.invalid/secret-signed-url'
 class R:
  ok=True; status_code=200
  def json(self): return {'success':True}
 def graph(path,method='GET',token=None,**kwargs):
  if path=='me': return {'id':'123'}
  if path=='reel-1': return {'status':{'video_status':'ready','publishing_phase':{'status':'complete'}}}
  if kwargs['data']['upload_phase']=='start': return {'video_id':'reel-1','upload_url':'https://rupload.facebook.com/video-upload/v24.0/reel-1'}
  assert kwargs['data']['video_state']=='PUBLISHED'; return {'success':True}
 with patch.object(a,'storage',return_value=Cloud()),patch.object(a,'graph',side_effect=graph),patch.object(a.requests,'post',return_value=R()) as transfer:
  r=client.post('/scheduler/run?platform=Facebook',headers=scheduler); assert r.json['result']=='facebook_submitted',r.json
  assert transfer.call_args.kwargs['headers']['file_url']=='https://test.invalid/secret-signed-url'
  with a.db() as c:
   assert c.execute("SELECT status,facebook_id FROM thunder_jobs WHERE id='fb'").fetchone()=={'status':'Submitted to Facebook','facebook_id':'reel-1'}
   assert c.execute("SELECT status FROM thunder_jobs WHERE id='yt'").fetchone()['status']=='Pending'
  r=client.post('/scheduler/run?platform=Verify',headers=scheduler); assert r.json['result']=='checked_1'
  with a.db() as c: assert c.execute("SELECT status FROM thunder_jobs WHERE id='fb'").fetchone()['status']=='Published'
  future=(datetime.now(IST)+timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
  data={'csrf':csrf,'profile':'default','job':'failed','confirm':'yes','start':future,'spacing':'60'}
  assert client.post('/reschedule',headers=auth,data=data).status_code==302
  with a.db() as c:
   assert c.execute("SELECT status FROM thunder_jobs WHERE id='failed'").fetchone()['status']=='Pending'
   c.execute("INSERT INTO thunder_drafts(id,profile_id,file,name) VALUES('draft1','default','videos/mock.mp4','demo.mp4')")
   c.execute("INSERT INTO thunder_drafts(id,profile_id,file,name) VALUES('draft2','default','videos/mock.mp4','demo2.mp4')")
  preview={'csrf':csrf,'profile':'default','names':'["demo.mp4"]','topic':'Lord Buddha','daily':'2','start':future[:10],'mode':'instant','platforms':'["YouTube","Facebook"]','language':'English'}
  r=client.post('/smart/preview',headers=auth,data=preview); assert r.status_code==200,r.json
  items=r.json['items']; assert items[0]['publications']['YouTube']['title']!=items[0]['publications']['Facebook']['title']
  upload=MultiDict([('csrf',csrf),('profile','default'),('platform','YouTube'),('platform','Facebook'),('kids','no'),('mode','instant'),('ids','["draft1"]'),('items',json.dumps(items))])
  r=client.post('/smart/upload',headers=auth,data=upload); assert r.status_code==200,r.json
  upload.setlist('ids',['["draft2"]'])
  r=client.post('/smart/upload',headers=auth,data=upload); assert r.status_code==409,r.json
  # YouTube refresh and successful upload are mocked, but DB transitions are real.
  class FakeCreds:
   valid=False
   def refresh(self,req): self.valid=True
   def to_json(self): return '{"test":"refreshed"}'
  class FakeInsert:
   def execute(self): return {'id':'yt-123','status':{'privacyStatus':'public'}}
  class FakeAPI:
   def videos(self): return self
   def insert(self,**kwargs): return FakeInsert()
  with a.db() as c:
   c.execute("UPDATE thunder_connections SET token=%s WHERE profile_id='default'",(a.cipher().encrypt(b'{"test":"credential"}').decode(),))
  with patch.object(a.Credentials,'from_authorized_user_info',return_value=FakeCreds()),patch.object(a,'build',return_value=FakeAPI()),patch.object(a,'MediaFileUpload'),patch.object(a,'temp_video',return_value='/tmp/test.mp4'):
   r=client.post('/scheduler/run?platform=YouTube',headers=scheduler); assert r.json['result']=='uploaded_public',r.json
  with a.db() as c:
   assert c.execute("SELECT status,youtube_id FROM thunder_jobs WHERE id='yt'").fetchone()=={'status':'Uploaded public','youtube_id':'yt-123'}
   assert a.cipher().decrypt(c.execute("SELECT token FROM thunder_connections WHERE profile_id='default'").fetchone()['token'].encode())==b'{"test":"refreshed"}'
  # Auth error blocks selected profile rather than burning all its pending jobs.
  with patch.object(a,'graph',side_effect=PublishError('Meta HTTP 400 / code 190: Page token expired',True)):
   r=client.post('/scheduler/run?platform=Facebook',headers=scheduler); assert r.json['result']=='needs_review',r.json
   r=client.post('/scheduler/run?platform=Facebook',headers=scheduler); assert r.json['result']=='no_job',r.json
  r=client.get('/notifications?profile=default',headers=auth); assert r.status_code==200 and r.json['unread']>=3
  assert client.post('/notifications/read',headers=auth,data={'csrf':csrf,'profile':'default'}).status_code==200
  assert client.get('/notifications?profile=default',headers=auth).json['unread']==0
  assert client.get('/',headers=auth).status_code==200
 # Smart reschedule uses the active profile only; no remote API calls.
 from smart_reschedule import stamp
 future_ist=(datetime.now(IST)+timedelta(days=1)).replace(hour=6,minute=30,second=0,microsecond=0)
 future=stamp(future_ist)
 with a.db() as c:
  c.execute("INSERT INTO thunder_profiles(id,name) VALUES('smart-test','Smart Test'),('other-test','Other Test')")
  def seed(id,platform='YouTube',scheduled='2020-01-01T00:00',status='Pending',source=None,stage=None,yt=None,fb=None,profile='smart-test'):
   c.execute("""INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id,publish_stage,youtube_id,facebook_id)
    VALUES(%s,%s,%s,%s,%s,%s,true,false,%s,%s,%s,%s)""",(id,id,platform,scheduled,source or 'videos/'+id+'.mp4',status,profile,stage,yt,fb))
  seed('new-late-a')
  seed('new-late-b',source='videos/new-late-a.mp4')
  seed('new-fb','Facebook',source='videos/new-late-a.mp4')
  seed('new-future',scheduled=future)
  seed('new-failed-safe',status='Needs review',stage='preflight')
  seed('new-failed-unclear',status='Needs review',stage='submitting')
  seed('new-published',status='Uploaded public',yt='published-yt')
  seed('new-submitted','Facebook',status='Submitted to Facebook',fb='submitted-fb')
  seed('new-other',profile='other-test')
  seed('new-racing')
 data={'csrf':csrf,'profile':'smart-test'}
 assert client.post('/smart/reschedule/preview',headers=auth,data={'profile':'smart-test'}).status_code==403
 assert client.post('/smart/reschedule/apply',headers=auth,data={**data,'confirm':'yes','token':'forged'}).status_code==409
 with patch.object(a,'process_job',side_effect=AssertionError('Cannot publish while rescheduling')),patch.object(a,'process_facebook',side_effect=AssertionError('Cannot publish while rescheduling')),patch.object(a,'storage',side_effect=AssertionError('Smart reschedule must not call R2')):
  first=client.post('/smart/reschedule/preview',headers=auth,data=data); assert first.status_code==200,first.get_data(as_text=True)
  plan=first.json['plan']
  assert {x['id'] for x in plan['moves']}=={'new-late-a','new-fb','new-failed-safe','new-racing'},plan
  assert {x['id'] for x in plan['holds']}=={'new-late-b'},plan
  assert {x['id'] for x in plan['skipped']}=={'new-failed-unclear'},plan
  assert plan['future_preserved']==1
  with a.db() as c:
   assert c.execute("SELECT scheduled FROM thunder_jobs WHERE id='new-late-a'").fetchone()['scheduled']=='2020-01-01T00:00'
   c.execute("UPDATE thunder_jobs SET status='Uploading' WHERE id='new-racing'")
  stale=client.post('/smart/reschedule/apply',headers=auth,data={**data,'confirm':'yes','token':first.json['token']})
  assert stale.status_code==409,stale.get_data(as_text=True)
  second=client.post('/smart/reschedule/preview',headers=auth,data=data)
  assert second.status_code==200
  # Wrong profile and missing consent cannot apply.
  assert client.post('/smart/reschedule/apply',headers=auth,data={**data,'profile':'other-test','confirm':'yes','token':second.json['token']}).status_code==409
  assert client.post('/smart/reschedule/apply',headers=auth,data={**data,'token':second.json['token']}).status_code==400
  applied=client.post('/smart/reschedule/apply',headers=auth,data={**data,'confirm':'yes','token':second.json['token']})
  assert applied.status_code==200,applied.get_data(as_text=True)
  assert applied.json['moved']==3 and applied.json['held']==1
  assert client.post('/smart/reschedule/apply',headers=auth,data={**data,'confirm':'yes','token':second.json['token']}).status_code==409
  with a.db() as c:
   byid={r['id']:r for r in c.execute("SELECT * FROM thunder_jobs WHERE id LIKE 'new-%'").fetchall()}
   for e in second.json['plan']['moves']: assert byid[e['id']]['scheduled']==e['scheduled'] and byid[e['id']]['status']=='Pending'
   assert byid['new-future']['scheduled']==future
   assert byid['new-other']['scheduled']=='2020-01-01T00:00'
   assert byid['new-racing']['status']=='Uploading'
   assert byid['new-published']['youtube_id']=='published-yt' and byid['new-published']['status']=='Uploaded public'
   assert byid['new-submitted']['facebook_id']=='submitted-fb' and byid['new-submitted']['status']=='Submitted to Facebook'
   assert byid['new-late-b']['status']=='Needs review' and not byid['new-late-b']['auto_enabled']
   assert byid['new-late-a']['file']=='videos/new-late-a.mp4' and byid['new-late-a']['title']=='new-late-a'
  assert client.get('/?profile=smart-test',headers=auth).status_code==200
 # All-profile dispatch across both platforms, preserving future work.
 with a.db() as c:
  for profile in ('dispatch-a','dispatch-b','dispatch-block','dispatch-busy'):
   c.execute('INSERT INTO thunder_profiles VALUES(%s,%s)',(profile,profile))
   token=a.cipher().encrypt(b'mock-credential').decode()
   c.execute('INSERT INTO thunder_connections VALUES(%s,%s)',(profile,token))
   c.execute('INSERT INTO thunder_facebook VALUES(%s,%s,%s,%s)',(profile,'123',profile,token))
   for plat in ('YouTube','Facebook'):
    for suffix in ('first','second','future'):
     when='2020-01-01T00:00' if suffix=='first' else '2020-01-01T00:01' if suffix=='second' else future
     seed(profile+'-'+plat+'-'+suffix,plat,scheduled=when,profile=profile)
  c.execute("INSERT INTO thunder_account_health VALUES('dispatch-block','YouTube','mock blocked')")
  seed('dispatch-busy-upload','Facebook',status='Uploading',profile='dispatch-busy')
  c.execute("UPDATE thunder_jobs SET started_at=now() WHERE id='dispatch-busy-upload'")
  seed('dispatch-a-submitted','Facebook',status='Submitted to Facebook',fb='reel-test',profile='dispatch-a')
 assert client.post('/scheduler/dispatch/start').status_code==401
 start=client.post('/scheduler/dispatch/start',headers=scheduler)
 assert start.status_code==200,start.get_data(as_text=True)
 batch=start.json; lease=batch['lease']
 assert client.post('/scheduler/dispatch/start',headers=scheduler).json['result']=='dispatch_busy'
 assert client.post('/scheduler/run?platform=Facebook',headers=scheduler).json['result']=='dispatch_busy'
 dispatch_tasks=[t for t in batch['tasks'] if t['profile'].startswith('dispatch-')]
 expected={(p,pt,p+'-'+pt+'-first') for p in ('dispatch-a','dispatch-b','dispatch-block','dispatch-busy') for pt in ('YouTube','Facebook') if (p,pt) not in (('dispatch-block','YouTube'),('dispatch-busy','Facebook'))}
 expected.add(('dispatch-a','Verify',None))
 assert {(t['profile'],t['platform'],t['job']) for t in dispatch_tasks}==expected,dispatch_tasks
 # No future job, wrong lease or duplicate task is ever processed by a batch.
 task=next(t for t in dispatch_tasks if t['profile']=='dispatch-a' and t['platform']=='YouTube')
 def send(t,secret=lease):
  return client.post('/scheduler/dispatch/task',headers=scheduler,json={'lease':secret,'task':t})
 assert send(task,'wrong').status_code==409
 assert send({**task,'job':'dispatch-a-YouTube-future'}).status_code==409
 assert a.process_job(profile='dispatch-a',due_id='dispatch-a-YouTube-future')=='no_job'
 assert a.process_facebook(profile='dispatch-a',due_id='dispatch-a-Facebook-future')=='no_job'
 with patch.object(a,'process_job',return_value='uploaded_public') as yt,patch.object(a,'process_facebook',return_value='facebook_submitted') as fb,patch.object(a,'verify_facebook',return_value=1) as verify:
  for t in dispatch_tasks:
   answer=send(t); assert answer.status_code==200,answer.get_data(as_text=True)
   assert send(t).status_code==409
   if t['platform']=='YouTube': yt.assert_called_with(profile=t['profile'],due_id=t['job'])
   elif t['platform']=='Facebook': fb.assert_called_with(profile=t['profile'],due_id=t['job'])
   else: verify.assert_called_with(profile=t['profile'])
 assert client.post('/scheduler/dispatch/finish',headers=scheduler,json={'lease':lease}).json['result']=='finished'
 assert client.post('/scheduler/dispatch/finish',headers=scheduler,json={'lease':lease}).json['result']=='already_finished'
 with a.db() as c:
  from dispatch import claim_profile
  assert not claim_profile(c,{'profile_id':'dispatch-busy','platform':'Facebook'})
  assert claim_profile(c,{'profile_id':'dispatch-busy','platform':'YouTube'})
  assert c.execute("SELECT COUNT(*) AS n FROM thunder_profile_health WHERE profile_id LIKE 'dispatch-%'").fetchone()['n']==len(dispatch_tasks)
  assert c.execute("SELECT COUNT(*) AS n FROM thunder_jobs WHERE id LIKE 'dispatch-%-future' AND status='Pending' AND scheduled=%s",(future,)).fetchone()['n']==8
 counts=a.overview_counts([{'status':status} for status in ('Pending','Published','Submitted to Facebook','Uploading','Needs review','Uploaded private','New status')])
 assert sum(counts.values())==7 and all(v==1 for v in counts.values()),counts
 assert client.get('/?profile=dispatch-a',headers=auth).status_code==200
 # V16.1 separate Meta authorization: existing publish token must not change.
 from urllib.parse import urlparse, parse_qs
 from comment_auth_policy import FB_COMMENT_SCOPES
 with patch.dict(os.environ,{'META_APP_ID':'app-id','META_APP_SECRET':'test-secret',
                              'META_REDIRECT_URI':'https://example.test/oauth/facebook/callback',
                              'META_CONFIG_ID':'','META_COMMENT_CONFIG_ID':''}):
  original=client.get('/oauth/facebook?profile=default',headers=auth)
  assert original.status_code==302
  args=parse_qs(urlparse(original.location).query)
  assert args['scope']==['pages_show_list,pages_manage_posts,pages_read_engagement']
  with a.db() as c:
   old_posting=c.execute("SELECT token FROM thunder_facebook WHERE profile_id='default'").fetchone()['token']
  start=client.post('/engagement/authorize',headers=auth,data={'csrf':csrf,'profile':'default','platform':'Facebook'})
  assert start.status_code==302
  comment_args=parse_qs(urlparse(start.location).query)
  assert tuple(comment_args['scope'][0].split(','))==FB_COMMENT_SCOPES
  assert args['state']!=comment_args['state']
  with patch.object(a.comment_authorization,'facebook_grant',return_value=('123','Test Page','separate-mock-token')):
   callback=client.get('/oauth/facebook/callback',headers=auth,query_string={'state':comment_args['state'][0],'code':'mock-code'})
  assert callback.status_code==302
  with a.db() as c:
   assert c.execute("SELECT token FROM thunder_facebook WHERE profile_id='default'").fetchone()['token']==old_posting
   grant=c.execute("SELECT token,identity_id FROM thunder_comment_connections WHERE profile_id='default' AND platform='Facebook'").fetchone()
   assert grant['identity_id']=='123'
   assert a.cipher().decrypt(grant['token'].encode())==b'separate-mock-token'
  assert client.get('/oauth/facebook/callback',headers=auth,query_string={'state':comment_args['state'][0],'code':'mock-code'}).status_code==400
  assert client.post('/engagement/disconnect',headers=auth,data={'csrf':csrf,'profile':'default','platform':'Facebook'}).status_code==302
  with a.db() as c:
   assert c.execute("SELECT token FROM thunder_facebook WHERE profile_id='default'").fetchone()['token']==old_posting
   assert not c.execute("SELECT 1 FROM thunder_comment_connections WHERE profile_id='default'").fetchone()
 # V16 comment opt-in: actual PostgreSQL mutations, mocked provider writes.
 from engagement_runtime import queue_new, due_comment_tasks, NotSent
 from engagement import comment_key
 with a.db() as c:
  c.execute("INSERT INTO thunder_profiles(id,name) VALUES('comment-demo','Ocean Demo'),('comment-other','Gadget Demo')")
  c.execute("INSERT INTO thunder_connections(profile_id,token) VALUES('comment-demo','mock-token'),('comment-other','mock-token')")
  for jid,status,platform,remote,kids in [('comment-pending','Pending','YouTube',None,False),('comment-old-public','Uploaded public','YouTube','old-video',False),('comment-kids','Pending','YouTube',None,True),('comment-fb-submitted','Submitted to Facebook','Facebook','123456789',False)]:
   c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id,youtube_id,facebook_id) VALUES(%s,%s,%s,%s,%s,%s,true,%s,'comment-demo',%s,%s)",(jid,'Ocean '+jid,platform,future,'videos/mock.mp4',status,kids,remote if platform=='YouTube' else None,remote if platform=='Facebook' else None))
  c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id) VALUES('comment-other-pending','Gadgets demo','YouTube',%s,'videos/mock.mp4','Pending',true,false,'comment-other')",(future,))
  before=c.execute("SELECT id,title,scheduled,file,status FROM thunder_jobs WHERE profile_id LIKE 'comment-%' ORDER BY id").fetchall()
 settings={'csrf':csrf,'profile':'comment-demo','category':'ocean','market':'US','action':'enable'}
 assert client.post('/engagement/save',headers=auth,data=settings).status_code==302
 with a.db() as c:
  after=c.execute("SELECT id,title,scheduled,file,status FROM thunder_jobs WHERE profile_id LIKE 'comment-%' ORDER BY id").fetchall()
  assert before==after, (before,after)
  state={r['id']:r['comment_state'] for r in c.execute("SELECT id,comment_state FROM thunder_jobs WHERE profile_id LIKE 'comment-%'").fetchall()}
  assert state=={'comment-pending':'Queued','comment-old-public':'Off','comment-kids':'Off','comment-fb-submitted':'Queued','comment-other-pending':'Off'},state
  assert not any(t['profile']=='comment-demo' for t in due_comment_tasks(c))
  c.execute("UPDATE thunder_jobs SET status='Uploaded public',youtube_id='ABCdef12_-3' WHERE id='comment-pending'")
  assert not any(t['job']=='comment-pending' for t in due_comment_tasks(c)), 'No comment auth: must wait'
  c.execute("INSERT INTO thunder_comment_connections(profile_id,platform,identity_id,identity_name,token) VALUES('comment-demo','YouTube','channel-demo','Ocean Demo','mock-comment-token'),('comment-other','YouTube','channel-other','Gadget Demo','mock-comment-token')")
  assert any(t['job']=='comment-pending' for t in due_comment_tasks(c))
 with patch.object(a.engagement,'prepare',return_value=lambda:'mock-comment-1') as prepare:
  assert a.engagement.process('comment-demo','comment-pending')=='comment_posted'
  assert a.engagement.process('comment-demo','comment-pending')=='no_comment'
  assert prepare.call_count==1
  assert 'https://whyfasty.com/ocean?market=US' in prepare.call_args.args[4]
 with a.db() as c:
  row=c.execute("SELECT comment_state,comment_id,comment_text,scheduled FROM thunder_jobs WHERE id='comment-pending'").fetchone()
  assert row['comment_state']=='Posted' and row['comment_id']=='mock-comment-1' and row['scheduled']==future
  assert c.execute('SELECT key FROM thunder_comment_memory WHERE key=%s',(comment_key(row['comment_text']),)).fetchone()
  c.execute("INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,profile_id) VALUES('comment-new','New ocean facts','YouTube',%s,'videos/mock.mp4','Pending',true,false,'comment-demo')",(future,))
  queue_new(c,'comment-new','comment-demo','YouTube',False,'Ocean')
  assert c.execute("SELECT comment_state FROM thunder_jobs WHERE id='comment-new'").fetchone()['comment_state']=='Queued'
  c.execute("UPDATE thunder_jobs SET status='Uploaded public',youtube_id='XYZdef12_-3' WHERE id='comment-new'")
 with patch.object(a.engagement,'prepare',return_value=lambda: (_ for _ in ()).throw(TimeoutError('uncertain'))):
  assert a.engagement.process('comment-demo','comment-new')=='comment_needs_review'
  assert a.engagement.process('comment-demo','comment-new')=='no_comment'
 assert client.post('/engagement/retry/comment-new',headers=auth,data={'csrf':csrf,'profile':'comment-demo'}).status_code==409
 # Test send explicitly authenticated + confirmed, selected profile, one target.
 test={'csrf':csrf,'profile':'comment-other','platform':'YouTube','video_url':'https://youtu.be/ABCdef12_-3','message':'A relevant test comment','confirm':'yes'}
 assert client.post('/engagement/test',headers=auth,data={**test,'confirm':''}).status_code==400
 with patch.object(a.engagement,'prepare',return_value=lambda:'test-comment-id') as prepare:
  assert client.post('/engagement/test',headers=auth,data=test).status_code==302
  assert client.post('/engagement/test',headers=auth,data=test).status_code==409
  assert prepare.call_count==1 and prepare.call_args.args[:3]==('comment-other','YouTube','ABCdef12_-3')
 with a.db() as c:
  assert c.execute("SELECT status FROM thunder_comment_tests WHERE profile_id='comment-other'").fetchone()['status']=='Posted'
 assert client.post('/engagement/enable-all',headers=auth,data={'csrf':csrf,'profile':'comment-demo','confirm':'yes'}).status_code==302
 with a.db() as c:
  assert c.execute("SELECT comment_state FROM thunder_jobs WHERE id='comment-other-pending'").fetchone()['comment_state']=='Queued'
  assert c.execute("SELECT comment_state FROM thunder_jobs WHERE id='comment-old-public'").fetchone()['comment_state']=='Off'
 # Same-page preview regeneration excludes prior titles and preserves slots.
 data={'csrf':csrf,'profile':'comment-demo','names':'["ocean.mp4"]','topic':'Lord Buddha','daily':'2','start':future[:10],'mode':'continue','platforms':'["YouTube","Facebook"]','language':'English'}
 first=client.post('/smart/preview',headers=auth,data=data); assert first.status_code==200,first.json
 first=first.json['items']; old_titles=[p['title'] for item in first for p in item['publications'].values()]
 second=client.post('/smart/preview',headers=auth,data={**data,'retained_dates':json.dumps([x['scheduled'] for x in first]),'exclude_titles':json.dumps(old_titles)})
 assert second.status_code==200,second.json
 assert [x['scheduled'] for x in second.json['items']]==[x['scheduled'] for x in first]
 assert not set(old_titles)&{p['title'] for item in second.json['items'] for p in item['publications'].values()}
 print('PASS: V16 opt-in backfill, no schedule changes, public-only delivery, one comment per job, uncertainty hold, manual test, global enable, same-date title regeneration.')
 print('PASS: all-profile dispatch, platform independence, blocked/busy exclusion, exact task and future-job safety, lease/replay guards, profile health, complete overview counts.')
 print('PASS: Smart reschedule authorization, profile isolation, read-only preview, signed stale/replay checks, no publishing, future preservation, duplicates paused, safe atomic application.')
 print('PASS: legacy migration/token decryption, real PostgreSQL, authorization/CSRF, Facebook submit + verify, independent scheduler, reschedule, unique dual-platform titles + duplicate rejection, auth blocking, notifications and dashboard.')
finally:
 with psycopg.connect(url,autocommit=True) as c: c.execute('DROP SCHEMA '+schema+' CASCADE')
