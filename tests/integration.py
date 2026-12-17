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
 print('PASS: legacy migration/token decryption, real PostgreSQL, authorization/CSRF, Facebook submit + verify, independent scheduler, reschedule, unique dual-platform titles + duplicate rejection, auth blocking, notifications and dashboard.')
finally:
 with psycopg.connect(url,autocommit=True) as c: c.execute('DROP SCHEMA '+schema+' CASCADE')
