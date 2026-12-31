import os, uuid
import requests
from engine import PublishError, meta_result, reel_status, validate_upload_url, disk_guard, allocate_slots
from smart import TitleHistory
from smart_reschedule import plan_overdue, fingerprint
from dispatch import due_tasks, claim_profile
from engagement import CATEGORIES as ENGAGEMENT_CATEGORIES
from comment_auth import CommentAuthorization
from engagement_runtime import Engagement, migrate as migrate_engagement, queue_new, queue_existing, due_comment_tasks
from psycopg.types.json import Jsonb
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.errors import HttpError
from cryptography.fernet import InvalidToken
import shutil, re
from smart import schedule, metadata, IST, norm
from library import parse_content, choose
from urllib.parse import urlencode, urlparse
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
import psycopg
from psycopg.rows import dict_row
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from flask import Flask, request, redirect, render_template, abort, session, flash
from werkzeug.utils import secure_filename
from functools import wraps
import secrets
app=Flask(__name__)
import hashlib, base64, tempfile, json
from cryptography.fernet import Fernet
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
# Keep the exact legacy secret derivation for existing encrypted credentials.
app.secret_key=os.environ.get('APP_SECRET_KEY') or hashlib.sha256((os.environ.get('ADMIN_PASSWORD','')+os.environ.get('YOUTUBE_CLIENT_SECRET','')).encode()).hexdigest()
app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')

app.config['MAX_CONTENT_LENGTH']=100*1024*1024
ROOT=os.getenv('DATA_DIR','data'); os.makedirs(ROOT,exist_ok=True)
def sweep_stale_temp():
 # Only remove our own named work directories, after a full day.
 import time
 root=tempfile.gettempdir()
 try:
  for entry in os.scandir(root):
   if entry.name.startswith('thunder-') and entry.is_dir(follow_symlinks=False) and time.time()-entry.stat(follow_symlinks=False).st_mtime>86400:
    shutil.rmtree(entry.path,ignore_errors=True)
 except OSError: app.logger.warning('Unable to inspect temporary disk')
sweep_stale_temp()
def storage():
 return boto3.client('s3', endpoint_url=os.environ['R2_ENDPOINT_URL'], aws_access_key_id=os.environ['R2_ACCESS_KEY_ID'], aws_secret_access_key=os.environ['R2_SECRET_ACCESS_KEY'], region_name='auto', config=Config(signature_version='s3v4', connect_timeout=10, read_timeout=30))
def bucket(): return os.environ['R2_BUCKET_NAME']
@app.errorhandler(ClientError)
@app.errorhandler(BotoCoreError)
def storage_error(error):
 app.logger.warning('R2 operation failed: %s', type(error).__name__)
 return 'Cloud storage operation failed. Check Render configuration and R2 permissions.', 502
@contextmanager
def db():
 url=os.environ.get('DATABASE_URL')
 if not url: raise RuntimeError('DATABASE_URL is required')
 with psycopg.connect(url, row_factory=dict_row, connect_timeout=10) as c:
  yield c
with db() as c:
 c.execute('CREATE TABLE IF NOT EXISTS thunder_jobs(id TEXT PRIMARY KEY,title TEXT,platform TEXT,scheduled TEXT,file TEXT,status TEXT)')
with db() as c:
 c.execute('CREATE TABLE IF NOT EXISTS thunder_youtube(id INTEGER PRIMARY KEY, token TEXT NOT NULL)')
 c.execute('ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS youtube_id TEXT')
 c.execute('ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS error TEXT')
with db() as c:
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS auto_enabled BOOLEAN NOT NULL DEFAULT FALSE")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS kids BOOLEAN")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS description TEXT DEFAULT ''")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ")
with db() as c:
 c.execute("CREATE TABLE IF NOT EXISTS thunder_profiles(id TEXT PRIMARY KEY, name TEXT NOT NULL, owner_id TEXT NOT NULL DEFAULT 'admin')")
 c.execute("INSERT INTO thunder_profiles(id,name) VALUES('default','Main Channel') ON CONFLICT DO NOTHING")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_connections(profile_id TEXT PRIMARY KEY REFERENCES thunder_profiles(id), token TEXT NOT NULL)")
 c.execute("INSERT INTO thunder_connections SELECT 'default',token FROM thunder_youtube WHERE id=1 ON CONFLICT DO NOTHING")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS profile_id TEXT NOT NULL DEFAULT 'default' REFERENCES thunder_profiles(id)")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS file_cleaned BOOLEAN NOT NULL DEFAULT FALSE")
with db() as c:
 c.execute("CREATE TABLE IF NOT EXISTS thunder_facebook(profile_id TEXT PRIMARY KEY REFERENCES thunder_profiles(id), page_id TEXT NOT NULL, page_name TEXT NOT NULL, token TEXT NOT NULL)")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS facebook_id TEXT")

with db() as c:
 c.execute('CREATE TABLE IF NOT EXISTS thunder_title_memory(key TEXT PRIMARY KEY)')
 c.execute('CREATE TABLE IF NOT EXISTS thunder_knowledge(topic TEXT,phrase TEXT,PRIMARY KEY(topic,phrase))')
 c.execute('CREATE TABLE IF NOT EXISTS thunder_drafts(id TEXT PRIMARY KEY,profile_id TEXT NOT NULL,file TEXT NOT NULL,name TEXT NOT NULL,committed BOOLEAN DEFAULT FALSE,created TIMESTAMPTZ DEFAULT now())')

with db() as c:
 c.execute("CREATE TABLE IF NOT EXISTS thunder_topics(id TEXT PRIMARY KEY,name TEXT NOT NULL,hashtags TEXT NOT NULL DEFAULT '',keywords TEXT NOT NULL DEFAULT '')")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_topic_titles(topic_id TEXT REFERENCES thunder_topics(id),key TEXT,title TEXT NOT NULL,description TEXT NOT NULL,hashtags TEXT NOT NULL,keywords TEXT NOT NULL,PRIMARY KEY(topic_id,key))")
 for name,tags,keys in [('Lord Buddha','#LordBuddha #Buddhism #Mindfulness #Shorts','Buddha, mindfulness, wisdom, compassion'),('Lord Hanuman','#LordHanuman #HanumanJi #Bajrangbali #Shorts','Hanuman Ji, devotion, Ram Bhakti, courage')]:
  c.execute('INSERT INTO thunder_topics VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(norm(name),name,tags,keys))
 for slug,(name,subject,keywords) in ENGAGEMENT_CATEGORIES.items():
  c.execute('INSERT INTO thunder_topics VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(norm(name),name,'#'+slug+' #Shorts',', '.join(keywords)[:1000]))

# Additive migrations only. Do not reset the external database.
with db() as c:
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS checked_at TIMESTAMPTZ")
 c.execute("ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS publish_stage TEXT")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_health(platform TEXT PRIMARY KEY,last_run TIMESTAMPTZ,result TEXT)")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_profile_health(profile_id TEXT,platform TEXT,last_run TIMESTAMPTZ,result TEXT,PRIMARY KEY(profile_id,platform))")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_dispatch(id INTEGER PRIMARY KEY,lease TEXT,expires TIMESTAMPTZ,tasks JSONB NOT NULL DEFAULT '[]'::jsonb)")
 c.execute("INSERT INTO thunder_dispatch(id) VALUES(1) ON CONFLICT DO NOTHING")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_account_health(profile_id TEXT,platform TEXT,reason TEXT NOT NULL,PRIMARY KEY(profile_id,platform))")
 c.execute("CREATE TABLE IF NOT EXISTS thunder_notifications(id BIGSERIAL PRIMARY KEY,profile_id TEXT NOT NULL,kind TEXT NOT NULL,message TEXT NOT NULL,created TIMESTAMPTZ DEFAULT now(),seen BOOLEAN DEFAULT FALSE)")
 c.execute("CREATE INDEX IF NOT EXISTS thunder_due_v15 ON thunder_jobs(platform,status,scheduled)")
 c.execute("CREATE INDEX IF NOT EXISTS thunder_notice_v15 ON thunder_notifications(profile_id,id DESC)")
 c.execute('LOCK TABLE thunder_title_memory IN EXCLUSIVE MODE')
 for row in c.execute('SELECT DISTINCT title FROM thunder_jobs').fetchall():
  if row['title'] and norm(row['title']): c.execute('INSERT INTO thunder_title_memory VALUES(%s) ON CONFLICT DO NOTHING',(norm(row['title']),))

with db() as c:
 migrate_engagement(c)

def notice(c,profile,kind,message):
 c.execute('INSERT INTO thunder_notifications(profile_id,kind,message) VALUES(%s,%s,%s)',(profile,kind,message[:600]))

def telegram(message):
 # Optional, non-blocking in outcome. Never log credentials or raw HTTP exceptions.
 token=os.getenv('TELEGRAM_BOT_TOKEN'); chat=os.getenv('TELEGRAM_CHAT_ID')
 if not token or not chat: return
 try:
  response=requests.post('https://api.telegram.org/bot'+token+'/sendMessage',json={'chat_id':chat,'text':message[:1000]},timeout=5)
  if not response.ok: app.logger.warning('Telegram notification failed (HTTP %s)',response.status_code)
 except Exception: app.logger.warning('Telegram notification delivery failed')

def record_health(platform,result,profile=None):
 with db() as c:
  c.execute('INSERT INTO thunder_health VALUES(%s,now(),%s) ON CONFLICT(platform) DO UPDATE SET last_run=now(),result=EXCLUDED.result',(platform,result))
  if profile: c.execute('INSERT INTO thunder_profile_health VALUES(%s,%s,now(),%s) ON CONFLICT(profile_id,platform) DO UPDATE SET last_run=now(),result=EXCLUDED.result',(profile,platform,result))

def finish_job(r,status,message=None,remote_id=None,remote_column=None,block=False):
 with db() as c:
  if remote_column not in (None,'youtube_id','facebook_id'): raise ValueError('Invalid remote column')
  if remote_column:
   c.execute(f'UPDATE thunder_jobs SET status=%s,error=%s,{remote_column}=%s WHERE id=%s',(status,message,remote_id,r['id']))
  else: c.execute('UPDATE thunder_jobs SET status=%s,error=%s WHERE id=%s',(status,message,r['id']))
  kind='success' if status in ('Published','Uploaded public') else 'error' if status=='Needs review' else 'info'
  msg=f"{r['platform']}: {status} — {r['title']}"+(' — '+message if message else '')
  notice(c,r['profile_id'],kind,msg)
  if block: c.execute('INSERT INTO thunder_account_health VALUES(%s,%s,%s) ON CONFLICT(profile_id,platform) DO UPDATE SET reason=EXCLUDED.reason',(r['profile_id'],r['platform'],message or 'Reconnect required'))
 if status in ('Published','Uploaded public','Uploaded private','Needs review'): telegram(msg)

def safe_error(e):
 if isinstance(e,PublishError): return str(e),e.auth
 if isinstance(e,RefreshError): return ('YouTube token refresh temporarily failed; retry later',False) if getattr(e,'retryable',False) else ('YouTube authorization invalid; reconnect the channel',True)
 if isinstance(e,InvalidToken): return 'Stored credential cannot be decrypted; restore the original APP_SECRET_KEY',True
 if isinstance(e,HttpError): return 'YouTube API HTTP '+str(e.resp.status)+'; check channel permissions, quota and video',False
 if isinstance(e,ClientError): return 'R2 storage request failed; check object and storage permissions',False
 return type(e).__name__+'; check application settings and video',False

def temp_video(r, directory):
 client=storage(); size=client.head_object(Bucket=bucket(),Key=r['file'])['ContentLength']; disk_guard(directory,size)
 path=os.path.join(directory,'video.mp4'); client.download_file(bucket(),r['file'],path); return path

@app.get('/topics')
def topics_list():
 profile_id()
 with db() as c:
  rows=c.execute("SELECT t.*, (SELECT count(*) FROM thunder_topic_titles l WHERE l.topic_id=t.id) AS total,(SELECT count(*) FROM thunder_topic_titles l WHERE l.topic_id=t.id AND EXISTS(SELECT 1 FROM thunder_title_memory m WHERE m.key=l.key)) AS used FROM thunder_topics t ORDER BY name").fetchall()
 return {'topics':rows}
@app.post('/topics/save')
def topics_save():
 profile_id(); name=request.form.get('name','').strip(); tags=request.form.get('hashtags','').strip(); keys=request.form.get('keywords','').strip()
 if not norm(name) or len(name)>60 or len(tags)>400 or len(keys)>1000: return {'error':'Invalid topic or metadata length'},400
 with db() as c: c.execute('INSERT INTO thunder_topics VALUES(%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET hashtags=EXCLUDED.hashtags,keywords=EXCLUDED.keywords',(norm(name),name,tags,keys))
 return {'ok':True}
@app.post('/topics/import')
def topics_import():
 profile_id(); tid=request.form.get('topic_id','')
 try: rows=parse_content(request.form.get('content',''),request.form.get('format','txt'))
 except ValueError as e: return {'error':str(e)},400
 with db() as c:
  if not c.execute('SELECT id FROM thunder_topics WHERE id=%s',(tid,)).fetchone(): return {'error':'Unknown topic'},400
  with c.cursor() as cur: cur.executemany('INSERT INTO thunder_topic_titles VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',[(tid,k,*v) for k,v in rows.items()]); added=cur.rowcount
 return {'added':added}
@app.get('/topics/titles')
def topics_titles():
 profile_id(); tid=request.args.get('topic_id',''); offset=max(0,request.args.get('offset',0,type=int))
 with db() as c: rows=c.execute('SELECT l.*,EXISTS(SELECT 1 FROM thunder_title_memory m WHERE m.key=l.key) AS used FROM thunder_topic_titles l WHERE topic_id=%s ORDER BY key LIMIT 100 OFFSET %s',(tid,offset)).fetchall()
 return {'titles':rows}
@app.post('/topics/delete-title')
def topics_delete_title():
 profile_id()
 with db() as c: c.execute('DELETE FROM thunder_topic_titles WHERE topic_id=%s AND key=%s',(request.form.get('topic_id'),request.form.get('key')))
 return {'ok':True}

def graph(path, method='GET', token=None, **kwargs):
 version=os.getenv('META_GRAPH_VERSION','v24.0')
 headers={'Authorization':'Bearer '+token} if token else {}
 response=requests.request(method,'https://graph.facebook.com/'+version+'/'+path,headers=headers,timeout=30,**kwargs)
 return meta_result(response)

@app.get('/oauth/facebook')
def facebook_connect():
 ident=profile_id(); state=secrets.token_urlsafe(32)
 session['fb_state']=state; session['fb_profile']=ident
 args={'client_id':os.environ['META_APP_ID'],'redirect_uri':os.environ['META_REDIRECT_URI'],'state':state,'response_type':'code'}
 if os.getenv('META_CONFIG_ID'): args['config_id']=os.environ['META_CONFIG_ID']
 else: args['scope']='pages_show_list,pages_manage_posts,pages_read_engagement'
 return redirect('https://www.facebook.com/'+os.getenv('META_GRAPH_VERSION','v24.0')+'/dialog/oauth?'+urlencode(args))

@app.get('/oauth/facebook/callback')
def facebook_callback():
 if comment_authorization.matches('Facebook'): return comment_authorization.callback('Facebook')
 state=session.pop('fb_state',None); ident=session.pop('fb_profile',None)
 if not state or not ident or not secrets.compare_digest(state,request.args.get('state','')): abort(400,'Invalid OAuth state')
 if not request.args.get('code'): abort(400,'Facebook authorization declined')
 try:
  token=graph('oauth/access_token',params={'client_id':os.environ['META_APP_ID'],'client_secret':os.environ['META_APP_SECRET'],'redirect_uri':os.environ['META_REDIRECT_URI'],'code':request.args['code']})['access_token']
  token=graph('oauth/access_token',params={'grant_type':'fb_exchange_token','client_id':os.environ['META_APP_ID'],'client_secret':os.environ['META_APP_SECRET'],'fb_exchange_token':token})['access_token']
  pages=graph('me/accounts',token=token,params={'fields':'id,name,access_token,tasks','limit':100})['data']
 except Exception: abort(502,'Facebook authorization failed. Check app configuration and permissions.')
 # Keep tokens server-side in an encrypted database record, never in the session cookie.
 nonce=secrets.token_urlsafe(24)
 with db() as c:
  c.execute("CREATE TABLE IF NOT EXISTS thunder_fb_choices(nonce TEXT PRIMARY KEY, profile_id TEXT NOT NULL, payload TEXT NOT NULL, expires TIMESTAMPTZ NOT NULL)")
  c.execute("DELETE FROM thunder_fb_choices WHERE expires < now()")
  c.execute("INSERT INTO thunder_fb_choices VALUES(%s,%s,%s,now()+interval '10 minutes')",(nonce,ident,cipher().encrypt(json.dumps(pages).encode()).decode()))
 session['fb_choice']=nonce; session.setdefault('csrf',secrets.token_hex(32))
 return render_template('facebook_pages.html',pages=[{'id':x['id'],'name':x['name']} for x in pages],active=ident)

@app.post('/facebook/select')
def facebook_select():
 nonce=session.pop('fb_choice',None); ident=profile_id()
 with db() as c:
  row=c.execute('DELETE FROM thunder_fb_choices WHERE nonce=%s AND profile_id=%s AND expires>now() RETURNING payload',(nonce,ident)).fetchone()
  if not row: abort(400,'Reconnect Facebook')
  pages=json.loads(cipher().decrypt(row['payload'].encode()))
  page=next((x for x in pages if x['id']==request.form.get('page_id')),None)
  if not page or not page.get('access_token'): abort(400,'Invalid Page')
  c.execute('INSERT INTO thunder_facebook VALUES(%s,%s,%s,%s) ON CONFLICT(profile_id) DO UPDATE SET page_id=EXCLUDED.page_id,page_name=EXCLUDED.page_name,token=EXCLUDED.token',(ident,page['id'],page['name'],cipher().encrypt(page['access_token'].encode()).decode()))
  c.execute("DELETE FROM thunder_account_health WHERE profile_id=%s AND platform='Facebook'",(ident,))
 return back(ident,'accounts')

@app.post('/facebook/test')
def facebook_test():
 profile=profile_id()
 with db() as c: row=c.execute('SELECT * FROM thunder_facebook WHERE profile_id=%s',(profile,)).fetchone()
 if not row: abort(400,'Facebook not connected')
 try:
  page=graph('me',token=cipher().decrypt(row['token'].encode()).decode(),params={'fields':'id,name'})
  if str(page.get('id'))!=row['page_id']: raise PublishError('Page identity mismatch; reconnect',True)
  with db() as c: c.execute("DELETE FROM thunder_account_health WHERE profile_id=%s AND platform='Facebook'",(profile,))
  flash('Facebook Page token is valid. Posting permissions are tested during publishing.')
 except Exception as e:
  msg,block=safe_error(e); flash(msg)
  if block:
   with db() as c: c.execute("INSERT INTO thunder_account_health VALUES(%s,'Facebook',%s) ON CONFLICT(profile_id,platform) DO UPDATE SET reason=EXCLUDED.reason",(profile,msg))
 return back(profile,'accounts')

@app.post('/facebook/disconnect')
def facebook_disconnect():
 ident=profile_id()
 with db() as c: c.execute('DELETE FROM thunder_facebook WHERE profile_id=%s',(ident,))
 return back(ident,'accounts')

def process_facebook(ident=None,profile=None,due_id=None):
 with db() as c:
  sql="""SELECT * FROM thunder_jobs j WHERE platform='Facebook' AND status IN ('Pending','Due - API not connected') AND facebook_id IS NULL AND NOT file_cleaned AND EXISTS(SELECT 1 FROM thunder_facebook f WHERE f.profile_id=j.profile_id) AND NOT EXISTS(SELECT 1 FROM thunder_account_health h WHERE h.profile_id=j.profile_id AND h.platform='Facebook')"""
  args=[]
  if ident:
   sql+=' AND id=%s AND profile_id=%s'; args.extend([ident,profile])
  else:
   sql+=" AND status='Pending' AND auto_enabled AND scheduled<=%s"; args.append(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M'))
   if profile: sql+=' AND profile_id=%s'; args.append(profile)
   if due_id: sql+=' AND id=%s'; args.append(due_id)
  sql+=" AND NOT EXISTS(SELECT 1 FROM thunder_jobs u WHERE u.profile_id=j.profile_id AND u.platform=j.platform AND u.status='Uploading')"
  r=c.execute(sql+' ORDER BY scheduled,id LIMIT 1 FOR UPDATE SKIP LOCKED',args).fetchone()
  if not r: return 'no_job'
  if not claim_profile(c,r): return 'profile_busy'
  t=c.execute('SELECT * FROM thunder_facebook WHERE profile_id=%s',(r['profile_id'],)).fetchone()
  if not t: return 'not_connected'
  c.execute("UPDATE thunder_jobs SET status='Uploading',attempts=attempts+1,started_at=now(),publish_stage='preflight' WHERE id=%s",(r['id'],))
 try:
  token=cipher().decrypt(t['token'].encode()).decode()
  if not (r['file'] or '').startswith('videos/'): raise PublishError('Legacy local file unavailable; reupload video')
  client=storage()
  size=client.head_object(Bucket=bucket(),Key=r['file'])['ContentLength']
  if not size: raise PublishError('Video file is empty')
  # Page-token identity check prevents posting to a different connected Page.
  page=graph('me',token=token,params={'fields':'id'})
  if str(page.get('id'))!=str(t['page_id']): raise PublishError('Page token does not match the selected Page; reconnect',True)
  path='me/video_reels'
  with db() as c: c.execute("UPDATE thunder_jobs SET publish_stage='starting' WHERE id=%s",(r['id'],))
  start=graph(path,'POST',token,data={'upload_phase':'start'})
  vid=str(start['video_id'])
  # Persist remote ID BEFORE transfer/finish. An interrupted request cannot silently duplicate a Reel.
  with db() as c: c.execute("UPDATE thunder_jobs SET facebook_id=%s,publish_stage='transfer' WHERE id=%s",(vid,r['id']))
  url=validate_upload_url(start['upload_url'])
  if os.getenv('META_UPLOAD_MODE','hosted')=='hosted':
   signed=client.generate_presigned_url('get_object',Params={'Bucket':bucket(),'Key':r['file']},ExpiresIn=3600)
   response=requests.post(url,headers={'Authorization':'OAuth '+token,'file_url':signed},timeout=120,allow_redirects=False)
  else:
   with tempfile.TemporaryDirectory(prefix='thunder-') as tmp:
    local=temp_video(r,tmp)
    with open(local,'rb') as f:
     response=requests.post(url,headers={'Authorization':'OAuth '+token,'offset':'0','file_size':str(os.path.getsize(local)),'Content-Type':'application/octet-stream'},data=f,timeout=120,allow_redirects=False)
  if not meta_result(response).get('success'): raise PublishError('Reel transfer was not accepted')
  with db() as c: c.execute("UPDATE thunder_jobs SET publish_stage='finishing' WHERE id=%s",(r['id'],))
  result=graph(path,'POST',token,data={'upload_phase':'finish','video_id':vid,'video_state':'PUBLISHED','description':(r['title']+'\n'+(r['description'] or ''))[:5000]})
  if not result.get('success'): raise PublishError('Meta did not accept the Reel publish request')
  finish_job(r,'Submitted to Facebook',remote_id=vid,remote_column='facebook_id')
  return 'facebook_submitted'
 except Exception as e:
  message,block=safe_error(e)
  app.logger.warning('Facebook job %s: %s',r['id'],message)
  finish_job(r,'Needs review',message,block=block)
  return 'needs_review'

def verify_facebook(ident=None,profile=None):
 with db() as c:
  sql="""SELECT j.*, f.token FROM thunder_jobs j JOIN thunder_facebook f ON f.profile_id=j.profile_id WHERE j.facebook_id IS NOT NULL AND j.status IN ('Submitted to Facebook','Needs review')"""
  args=[]
  if ident: sql+=' AND j.id=%s'; args.append(ident)
  if profile: sql+=' AND j.profile_id=%s'; args.append(profile)
  if not ident: sql+=" AND (checked_at IS NULL OR checked_at < now()-interval '10 minutes') AND j.status='Submitted to Facebook'"
  rows=c.execute(sql+' ORDER BY checked_at NULLS FIRST,scheduled LIMIT 3',args).fetchall()
 for r in rows:
  try:
   status=graph(r['facebook_id'],token=cipher().decrypt(r['token'].encode()).decode(),params={'fields':'status'})['status']
   state=reel_status(status)
   with db() as c:
    current=c.execute('SELECT status,facebook_id FROM thunder_jobs WHERE id=%s FOR UPDATE',(r['id'],)).fetchone()
    if not current or current['facebook_id']!=r['facebook_id'] or current['status'] not in ('Submitted to Facebook','Needs review'): continue
    c.execute('UPDATE thunder_jobs SET checked_at=now() WHERE id=%s',(r['id'],))
    if state in ('published','failed'):
     new='Published' if state=='published' else 'Needs review'
     msg=None if state=='published' else 'Meta reports failed Reel; check Page before rescheduling'
     c.execute('UPDATE thunder_jobs SET status=%s,error=%s,publish_stage=%s WHERE id=%s',(new,msg,'verified_'+state,r['id']))
     if current['status']!=new or state=='published': notice(c,r['profile_id'],'success' if state=='published' else 'error',f"Facebook: {new} — {r['title']}")
   if state=='published': telegram('Facebook published: '+r['title'])
  except Exception as e:
   message,block=safe_error(e)
   with db() as c:
    c.execute('UPDATE thunder_jobs SET checked_at=now(),error=%s WHERE id=%s AND facebook_id=%s AND status IN (%s,%s)',(message,r['id'],r['facebook_id'],'Submitted to Facebook','Needs review'))
    if block: c.execute('INSERT INTO thunder_account_health VALUES(%s,%s,%s) ON CONFLICT(profile_id,platform) DO UPDATE SET reason=EXCLUDED.reason',(r['profile_id'],'Facebook',message))
   app.logger.warning('Facebook status %s: %s',r['id'],message)
 return len(rows)

@app.post('/facebook/status/<ident>')
def facebook_status(ident):
 profile=profile_id(); n=verify_facebook(ident,profile)
 flash('Facebook status checked.' if n else 'No Facebook submission to check.')
 return back(profile)

@app.post('/facebook/publish/<ident>')
def facebook_publish(ident):
 profile=profile_id(); result=process_facebook(ident,profile); flash('Facebook: '+result.replace('_',' ')); return back(profile)

@app.get('/privacy')
@app.get('/terms')
@app.get('/data-deletion')
def public_policy():
 return render_template('policy.html',kind=request.path[1:],contact=os.getenv('POLICY_CONTACT_EMAIL',''))

def profile_id():
 ident=request.values.get('profile','default')
 with db() as c:
  if not c.execute('SELECT id FROM thunder_profiles WHERE id=%s',(ident,)).fetchone(): abort(404)
 return ident
def back(ident,tab='queue'):
 return redirect('/?profile='+ident+'#'+tab)
@app.post('/profiles')
def create_profile():
 name=request.form.get('name','').strip()[:80]
 if not name: abort(400,'Enter profile name')
 ident=uuid.uuid4().hex
 with db() as c: c.execute('INSERT INTO thunder_profiles(id,name) VALUES(%s,%s)',(ident,name))
 return back(ident,'dashboard')
def cipher():
 return Fernet(base64.urlsafe_b64encode(hashlib.sha256(app.secret_key.encode()).digest()))
def flow(state=None):
 return Flow.from_client_config({'web':{'client_id':os.environ['YOUTUBE_CLIENT_ID'],'client_secret':os.environ['YOUTUBE_CLIENT_SECRET'],'auth_uri':'https://accounts.google.com/o/oauth2/auth','token_uri':'https://oauth2.googleapis.com/token'}}, scopes=['https://www.googleapis.com/auth/youtube.upload'],state=state,redirect_uri=os.environ['YOUTUBE_REDIRECT_URI'])
@app.get('/oauth/youtube')
def youtube_connect():
 session['oauth_profile']=profile_id(); f=flow(); url,state=f.authorization_url(access_type='offline',prompt='consent'); session['oauth_state']=state; session['oauth_verifier']=f.code_verifier; return redirect(url)
@app.get('/oauth/youtube/callback')
def youtube_callback():
 if comment_authorization.matches('YouTube'): return comment_authorization.callback('YouTube')
 state=session.pop('oauth_state',None)
 if not state or not secrets.compare_digest(state,request.args.get('state','')): abort(400,'Invalid OAuth state')
 if request.args.get('error'): return 'Google authorization declined',400
 f=flow(state); f.code_verifier=session.pop('oauth_verifier',None)
 f.fetch_token(code=request.args.get('code'))
 if not f.credentials.refresh_token: abort(400,'Reconnect and grant offline access')
 token=cipher().encrypt(f.credentials.to_json().encode()).decode()
 ident=session.pop('oauth_profile','default')
 with db() as c:
  c.execute('INSERT INTO thunder_connections VALUES(%s,%s) ON CONFLICT(profile_id) DO UPDATE SET token=EXCLUDED.token',(ident,token))
  c.execute("DELETE FROM thunder_account_health WHERE profile_id=%s AND platform='YouTube'",(ident,))
 return back(ident,'accounts')
def process_job(ident=None, manual=False, kids=None, description='',profile=None,due_id=None):
 with db() as c:
  if manual:
   r=c.execute("SELECT * FROM thunder_jobs WHERE id=%s AND platform='YouTube' AND status IN ('Pending','Due - API not connected') AND youtube_id IS NULL AND NOT file_cleaned AND profile_id=%s AND NOT EXISTS(SELECT 1 FROM thunder_account_health h WHERE h.profile_id=thunder_jobs.profile_id AND h.platform='YouTube') FOR UPDATE SKIP LOCKED",(ident,profile)).fetchone()
  else:
   r=c.execute("SELECT * FROM thunder_jobs WHERE platform='YouTube' AND EXISTS (SELECT 1 FROM thunder_connections t WHERE t.profile_id=thunder_jobs.profile_id) AND NOT EXISTS(SELECT 1 FROM thunder_account_health h WHERE h.profile_id=thunder_jobs.profile_id AND h.platform='YouTube') AND auto_enabled AND kids IS NOT NULL AND status='Pending' AND NOT file_cleaned AND youtube_id IS NULL AND scheduled<=%s AND (%s::text IS NULL OR profile_id=%s) AND (%s::text IS NULL OR id=%s) AND NOT EXISTS(SELECT 1 FROM thunder_jobs u WHERE u.profile_id=thunder_jobs.profile_id AND u.platform=thunder_jobs.platform AND u.status='Uploading') ORDER BY scheduled,id LIMIT 1 FOR UPDATE SKIP LOCKED",(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M'),profile,profile,due_id,due_id)).fetchone()
  if not r: return 'no_job'
  if not claim_profile(c,r): return 'profile_busy'
  t=c.execute('SELECT token FROM thunder_connections WHERE profile_id=%s',(r['profile_id'],)).fetchone()
  if not t: return 'not_connected'
  ident=r['id']
  if not (r['file'] or '').startswith('videos/'):
   c.execute("UPDATE thunder_jobs SET status='Needs review',error='Legacy local file unavailable; reupload video' WHERE id=%s",(r['id'],)); return 'needs_review'
  c.execute("UPDATE thunder_jobs SET status='Uploading',attempts=attempts+1,started_at=now(),publish_stage='preflight' WHERE id=%s",(ident,))
 submitted=False
 try:
  creds=Credentials.from_authorized_user_info(json.loads(cipher().decrypt(t['token'].encode())))
  if not creds.valid: creds.refresh(GoogleRequest())
  # Preserve refreshed token; avoid overwriting a concurrently reconnected account.
  with db() as c: c.execute('UPDATE thunder_connections SET token=%s WHERE profile_id=%s AND token=%s',(cipher().encrypt(creds.to_json().encode()).decode(),r['profile_id'],t['token']))
  with tempfile.TemporaryDirectory(prefix='thunder-') as tmp:
   path=temp_video(r,tmp)
   status={'privacyStatus':'public','selfDeclaredMadeForKids':kids if manual else r['kids']}
   api=build('youtube','v3',credentials=creds,cache_discovery=False)
   req=api.videos().insert(part='snippet,status',body={'snippet':{'title':r['title'][:100],'description':(description if manual else r['description'] or '')[:5000],'categoryId':'22'},'status':status},media_body=MediaFileUpload(path,mimetype='video/mp4',resumable=True))
   with db() as c: c.execute("UPDATE thunder_jobs SET publish_stage='submitting' WHERE id=%s",(ident,))
   submitted=True
   result=req.execute()
  public=result.get('status',{}).get('privacyStatus')=='public'
  finish_job(r,'Uploaded public' if public else 'Uploaded private',None if public else 'YouTube did not report public visibility; check YouTube Studio',remote_id=result['id'],remote_column='youtube_id')
  return 'uploaded_public' if public else 'uploaded_private'
 except Exception as e:
  message,block=safe_error(e)
  app.logger.warning('YouTube job %s: %s',ident,message)
  finish_job(r,'Needs review',message,block=block)
  return 'needs_review'
@app.post('/youtube/publish/<ident>')
def youtube_publish(ident):
 if request.form.get('kids') not in ('yes','no'): abort(400,'Choose audience')
 result=process_job(ident,True,request.form['kids']=='yes',request.form.get('description',''),profile_id())
 if result in ('not_connected','no_job','old_file'): abort(400,result)
 return back(request.form.get('profile','default'))
def run_platform(platform,profile=None,due_id=None):
 sweep_stale_temp()
 with db() as c:
  # Mark stale in-flight work for review (never automatically retry an ambiguous publication).
  stale=c.execute("UPDATE thunder_jobs SET status='Needs review',error='Interrupted upload: inspect destination before rescheduling' WHERE status='Uploading' AND started_at < now()-interval '30 minutes' RETURNING *").fetchall()
  for r in stale: notice(c,r['profile_id'],'error','Interrupted upload — '+r['title'])
 try:
  if platform=='YouTube': result=process_job(profile=profile,due_id=due_id)
  elif platform=='Facebook': result=process_facebook(profile=profile,due_id=due_id)
  elif platform=='Verify': result='checked_'+str(verify_facebook(profile=profile))
  elif platform=='Comment': result=engagement.process(profile,due_id)
  else: raise ValueError('Unknown platform')
 except Exception as e:
  app.logger.warning('Scheduler %s: %s',platform,type(e).__name__); result='scheduler_error'
 record_health(platform,result,profile)
 return result

DISPATCH_PATHS={'/scheduler/run','/scheduler/dispatch/start','/scheduler/dispatch/task','/scheduler/dispatch/finish'}

@app.post('/scheduler/dispatch/start')
def dispatch_start():
 with db() as c:
  row=c.execute("SELECT lease,expires FROM thunder_dispatch WHERE id=1 FOR UPDATE").fetchone()
  now=datetime.now(timezone.utc)
  if row['lease'] and row['expires'] and row['expires']>now:
   return {'result':'dispatch_busy','tasks':[]}
  # An interrupted process must be marked for inspection rather than retried.
  stale=c.execute("UPDATE thunder_jobs SET status='Needs review',error='Interrupted upload: inspect destination before rescheduling' WHERE status='Uploading' AND started_at < now()-interval '30 minutes' RETURNING *").fetchall()
  for r in stale: notice(c,r['profile_id'],'error','Interrupted upload — '+r['title'])
  tasks=due_tasks(c,now)
  comments=due_comment_tasks(c)
  # Preserve the original upload and verification ordering; comments follow.
  tasks=tasks+comments
  lease=secrets.token_urlsafe(24) if tasks else None
  c.execute("UPDATE thunder_dispatch SET lease=%s,expires=now()+interval '15 minutes',tasks=%s WHERE id=1",(lease,Jsonb(tasks)))
  c.execute("INSERT INTO thunder_health VALUES('Dispatch',now(),%s) ON CONFLICT(platform) DO UPDATE SET last_run=now(),result=EXCLUDED.result",('queued_'+str(len(tasks)),))
 return {'result':'ready' if tasks else 'no_due_jobs','lease':lease,'tasks':tasks}

@app.post('/scheduler/dispatch/task')
def dispatch_task():
 data=request.get_json(silent=True)
 if not isinstance(data,dict): abort(400,'Invalid task')
 lease=data.get('lease'); task=data.get('task')
 if not isinstance(lease,str) or not isinstance(task,dict) or set(task)!= {'platform','profile','job'}: abort(400,'Invalid task')
 with db() as c:
  row=c.execute("SELECT lease,expires,tasks FROM thunder_dispatch WHERE id=1 FOR UPDATE").fetchone()
  if not row['lease'] or row['lease']!=lease or row['expires']<=datetime.now(timezone.utc): abort(409,'Dispatch expired')
  if task not in row['tasks']: abort(409,'Already claimed or unknown task')
  remaining=[x for x in row['tasks'] if x!=task]
  c.execute('UPDATE thunder_dispatch SET tasks=%s WHERE id=1',(Jsonb(remaining),))
 # No task can select a different job: if the queued job was already handled
 # or moved to a future time, the due filter returns no_job, never publishes it.
 result=run_platform(task['platform'],task['profile'],task['job'])
 return {'platform':task['platform'],'profile':task['profile'],'result':result},502 if result=='scheduler_error' else 200

@app.post('/scheduler/dispatch/finish')
def dispatch_finish():
 data=request.get_json(silent=True)
 if not isinstance(data,dict): abort(400,'Invalid lease')
 lease=data.get('lease')
 if not isinstance(lease,str): abort(400,'Invalid lease')
 with db() as c:
  row=c.execute("SELECT lease,tasks FROM thunder_dispatch WHERE id=1 FOR UPDATE").fetchone()
  if row['lease']!=lease: return {'result':'already_finished'}
  remaining=len(row['tasks'])
  c.execute("UPDATE thunder_dispatch SET lease=NULL,expires=NULL,tasks='[]'::jsonb WHERE id=1")
  c.execute("INSERT INTO thunder_health VALUES('Dispatch',now(),%s) ON CONFLICT(platform) DO UPDATE SET last_run=now(),result=EXCLUDED.result",('finished' if not remaining else 'remaining_next_tick_'+str(remaining),))
 return {'result':'finished','remaining':remaining}

@app.post('/scheduler/run')
def scheduler_run():
 platform=request.args.get('platform')
 # Do not run a legacy global tick while a coordinated batch is active.
 with db() as c:
  if c.execute("SELECT 1 FROM thunder_dispatch WHERE id=1 AND lease IS NOT NULL AND expires>now()").fetchone(): return {'platform':platform,'result':'dispatch_busy'}
 if platform not in (None,'YouTube','Facebook','Verify','Comment'): abort(400)
 if not platform:
  # Legacy callers still work: choose the least recently triggered platform.
  with db() as c:
   health={r['platform']:r['last_run'] for r in c.execute('SELECT * FROM thunder_health').fetchall()}
  platform=min(('Facebook','YouTube','Verify','Comment'),key=lambda name:health.get(name) or datetime.min.replace(tzinfo=timezone.utc))
 result=run_platform(platform)
 return {'platform':platform,'result':result}, 502 if result=='scheduler_error' else 200

@app.before_request
def auth():
 if request.method=='GET' and request.path in ('/privacy','/terms','/data-deletion'): return
 if request.path in DISPATCH_PATHS:
  token=os.getenv('SCHEDULER_TOKEN','')
  if not token or not secrets.compare_digest(request.headers.get('Authorization',''),'Bearer '+token): abort(401)
  return
 password=os.getenv('ADMIN_PASSWORD')
 if not password: abort(503,'Set ADMIN_PASSWORD before use')
 a=request.authorization
 if not a or not secrets.compare_digest(a.username or '', 'admin') or not secrets.compare_digest(a.password or '',password): return ('Login required',401,{'WWW-Authenticate':'Basic realm="Thunder"'})
@app.before_request
def csrf():
 if request.method=='POST' and request.path not in DISPATCH_PATHS:
  if not session.get('csrf') or not secrets.compare_digest(session['csrf'],request.form.get('csrf','')): abort(403,'Refresh page and try again')
def overview_counts(rows):
 groups={'Pending':('Pending','Due - API not connected'),'Published':('Uploaded public','Published'),
         'Failed':('Needs review','Failed'),'Submitted':('Submitted to Facebook',),
         'Uploading':('Uploading',),'Private':('Uploaded private','Uploaded private Video')}
 counts={name:sum(r['status'] in states for r in rows) for name,states in groups.items()}
 counts['Other']=len(rows)-sum(counts.values())
 return counts

@app.get('/')
def home():
 session.setdefault('csrf',secrets.token_hex(32))
 with db() as c:
  profiles=c.execute("SELECT p.*, EXISTS(SELECT 1 FROM thunder_connections t WHERE t.profile_id=p.id) AS connected,(SELECT count(*) FROM thunder_jobs j WHERE j.profile_id=p.id AND j.status IN ('Pending','Uploading')) AS pending FROM thunder_profiles p ORDER BY name").fetchall()
  active=profile_id()
  rows=c.execute('SELECT * FROM thunder_jobs WHERE profile_id=%s ORDER BY scheduled',(active,)).fetchall()
  connected=bool(c.execute('SELECT profile_id FROM thunder_connections WHERE profile_id=%s',(active,)).fetchone())
 with db() as c:
  facebook=c.execute('SELECT page_id,page_name FROM thunder_facebook WHERE profile_id=%s',(active,)).fetchone()
  health=c.execute("SELECT platform,last_run,result FROM thunder_profile_health WHERE profile_id=%s UNION ALL SELECT platform,last_run,result FROM thunder_health WHERE platform='Dispatch' ORDER BY platform",(active,)).fetchall()
  account_health={r['platform']:r['reason'] for r in c.execute('SELECT * FROM thunder_account_health WHERE profile_id=%s',(active,)).fetchall()}
  unread=c.execute('SELECT count(*) AS n FROM thunder_notifications WHERE profile_id=%s AND NOT seen',(active,)).fetchone()['n']
  engagement_view=engagement.dashboard(c,active)
 return render_template('index.html',health=health,account_health=account_health,unread=unread,disk_free=shutil.disk_usage(tempfile.gettempdir()).free//1048576,facebook=facebook,rows=rows, connected=connected, profiles=profiles, active=active, counts=overview_counts(rows),engagement=engagement_view)
@app.post('/smart/preview')
def smart_preview():
 profile=profile_id()
 try:
  names=json.loads(request.form['names']); topic=request.form['topic']; daily=int(request.form['daily']); mode=request.form.get('mode','continue')
  if mode not in ('continue','new','instant','gaps') or not isinstance(names,list) or not names or any(not isinstance(n,str) for n in names): raise ValueError('Invalid batch')
  with db() as c:
   used={r['key'] for r in c.execute('SELECT key FROM thunder_title_memory').fetchall()}
   used.update(norm(r['title']) for r in c.execute('SELECT title FROM thunder_jobs').fetchall())
   exclude=json.loads(request.form.get('exclude_titles','[]'))
   if not isinstance(exclude,list) or len(exclude)>10000 or any(not isinstance(t,str) or len(t)>99 for t in exclude): raise ValueError('Invalid title history')
   used.update(norm(t) for t in exclude if norm(t))
   extra=[r['phrase'] for r in c.execute('SELECT phrase FROM thunder_knowledge WHERE topic=%s',(norm(topic),)).fetchall()]
   occupied=[datetime.fromisoformat(r['scheduled']).replace(tzinfo=timezone.utc).astimezone(IST) for r in c.execute("SELECT DISTINCT scheduled FROM thunder_jobs WHERE profile_id=%s AND status IN ('Pending','Uploading','Due - API not connected')",(profile,)).fetchall()]
  retained=request.form.get('retained_dates')
  if retained is None:
   dates=schedule(len(names),daily,request.form['start'],occupied=occupied,mode=mode)
  else:
   dates=json.loads(retained)
   if not isinstance(dates,list) or len(dates)!=len(names) or any(not isinstance(d,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}',d) for d in dates): raise ValueError('Invalid retained schedule')
   for d in dates: datetime.fromisoformat(d)
  content_mode=request.form.get('content_mode','hybrid')
  if content_mode not in ('hybrid','library','internal'): raise ValueError('Invalid content mode')
  with db() as c:
   selected=c.execute('SELECT * FROM thunder_topics WHERE id=%s',(norm(topic),)).fetchone()
   if not selected: raise ValueError('Choose a saved topic')
   library_rows=c.execute('SELECT * FROM thunder_topic_titles WHERE topic_id=%s ORDER BY key',(selected['id'],)).fetchall() if content_mode!='internal' else []
  platforms=json.loads(request.form.get('platforms','["YouTube"]'))
  if not platforms or len(set(platforms))!=len(platforms) or any(x not in ('YouTube','Facebook') for x in platforms): raise ValueError('Select a connected platform')
  language=request.form.get('language','English')
  items=[{'scheduled':date,'publications':{}} for date in dates]
  for platform in platforms:
   choices=choose(selected['name'],names,used,extra,library_rows,selected['hashtags'],selected['keywords'],content_mode,language)
   for item,choice in zip(items,choices):
    used.add(norm(choice['title'])); item['publications'][platform]=choice
  return {'items':items}
 except ValueError as e: return {'error':str(e)},400
@app.get('/smart/knowledge')
def knowledge_read():
 profile_id(); topic=norm(request.args.get('topic',''))
 with db() as c:
  rows=c.execute('SELECT phrase FROM thunder_knowledge WHERE topic=%s ORDER BY phrase',(topic,)).fetchall()
 return {'phrases':[r['phrase'] for r in rows]}
@app.post('/smart/knowledge')
def smart_knowledge():
 profile_id(); name=request.form.get('topic','').strip(); topic=norm(name)
 phrases=list(dict.fromkeys(x.strip() for x in request.form.get('phrases','').splitlines() if x.strip()))
 if not topic or len(name)>100 or not phrases: return {'error':'Enter a topic and at least one phrase'},400
 if any(len(x)>60 for x in phrases): return {'error':'Each phrase must be at most 60 characters'},400
 with db() as c:
  c.execute('INSERT INTO thunder_topics(id,name) VALUES(%s,%s) ON CONFLICT DO NOTHING',(topic,name))
  added=0
  for phrase in phrases:
   added+=c.execute('INSERT INTO thunder_knowledge VALUES(%s,%s) ON CONFLICT DO NOTHING',(topic,phrase)).rowcount
  rows=c.execute('SELECT phrase FROM thunder_knowledge WHERE topic=%s ORDER BY phrase',(topic,)).fetchall()
 return {'ok':True,'added':added,'phrases':[r['phrase'] for r in rows]}
@app.post('/smart/stage')
def smart_stage():
 profile=profile_id(); ident=request.form.get('id',''); f=request.files.get('video')
 if not f or not f.filename.lower().endswith('.mp4') or len(ident)!=32 or any(x not in '0123456789abcdef' for x in ident): abort(400)
 key='videos/'+ident+'.mp4'
 with db() as c:
  c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(ident,))
  r=c.execute('SELECT * FROM thunder_drafts WHERE id=%s',(ident,)).fetchone()
  if r:
   if r['profile_id']!=profile: abort(403)
   return {'ok':True}
  storage().upload_fileobj(f.stream,bucket(),key,ExtraArgs={'ContentType':'video/mp4'})
  c.execute('INSERT INTO thunder_drafts(id,profile_id,file,name) VALUES(%s,%s,%s,%s)',(ident,profile,key,f.filename[:255]))
 return {'ok':True}
@app.get('/smart/drafts')
def smart_drafts():
 profile=profile_id()
 with db() as c: return {'files':c.execute('SELECT id,name FROM thunder_drafts WHERE profile_id=%s AND NOT committed ORDER BY created',(profile,)).fetchall()}
@app.post('/smart/upload')
def smart_upload():
 profile=profile_id(); platforms=request.form.getlist('platform'); kids=request.form.get('kids'); mode=request.form.get('mode','continue')
 try: items=json.loads(request.form['items']); ids=json.loads(request.form['ids'])
 except Exception: abort(400,'Invalid metadata')
 if mode not in ('continue','new','instant','gaps') or not ids or len(set(ids))!=len(ids) or len(items)!=len(ids) or not platforms or len(set(platforms))!=len(platforms) or any(x not in ('YouTube','Facebook') for x in platforms) or kids not in ('yes','no'): abort(400,'Invalid batch')
 with db() as c:
  c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE'); c.execute('LOCK TABLE thunder_title_memory IN EXCLUSIVE MODE')
  drafts=[c.execute('SELECT * FROM thunder_drafts WHERE id=%s AND profile_id=%s FOR UPDATE',(i,profile)).fetchone() for i in ids]
  if any(not d for d in drafts): abort(400,'Missing uploaded video')
  if all(d['committed'] for d in drafts): return {'ok':True,'url':'/?profile='+profile+'#queue'}
  if any(d['committed'] for d in drafts): abort(409,'Some videos already scheduled')
  for platform in platforms:
   table='thunder_connections' if platform=='YouTube' else 'thunder_facebook'
   if not c.execute('SELECT profile_id FROM '+table+' WHERE profile_id=%s',(profile,)).fetchone(): abort(400,platform+' not connected')
  used=TitleHistory({r['key'] for r in c.execute('SELECT key FROM thunder_title_memory').fetchall()})
  occupied={r['scheduled'] for r in c.execute("SELECT scheduled FROM thunder_jobs WHERE profile_id=%s AND status IN ('Pending','Uploading','Due - API not connected')",(profile,)).fetchall()}
  topic=request.form.get('topic','').strip()[:60]
  for d,item in zip(drafts,items):
   publications=item.get('publications',{})
   if set(publications)!=set(platforms): abort(400,'Platform selection changed; regenerate preview')
   date=datetime.fromisoformat(item['scheduled']).replace(tzinfo=IST)
   if mode=='instant': date=datetime.now(IST)
   elif date<=datetime.now(IST): abort(409,'Schedule expired; regenerate')
   utc=date.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M')
   if mode!='instant' and utc in occupied: abort(409,'Schedule conflict; regenerate')
   occupied.add(utc)
   for platform in platforms:
    pub=publications[platform]; title=pub['title'].strip(); k=norm(title)
    if not k or len(title)>99 or len(pub['description'])>5000 or used.contains(title) or not c.execute('INSERT INTO thunder_title_memory VALUES(%s) ON CONFLICT DO NOTHING RETURNING key',(k,)).fetchone(): abort(409,'Duplicate, too similar or invalid title; regenerate')
    used.add(title)
    job_id=uuid.uuid4().hex
    c.execute('INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,description,profile_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(job_id,title,platform,utc,d['file'],'Pending',True,kids=='yes',pub['description'],profile))
    queue_new(c,job_id,profile,platform,kids=='yes',topic,title,pub['description'],d['name'])
   c.execute('UPDATE thunder_drafts SET committed=TRUE WHERE id=%s',(d['id'],))
 return {'ok':True,'url':'/?profile='+profile+'#queue'}

@app.post('/upload')
def upload():
 profile=profile_id()
 files=request.files.getlist('video'); title=request.form.get('title','').strip(); platform=request.form['platform']; scheduled=request.form['scheduled']
 interval=int(request.form.get('interval','0'))
 if not 0<=interval<=10080: abort(400,'Invalid interval')
 auto=request.form.get('auto')=='yes' and platform in ('YouTube','Facebook')
 kids=request.form.get('kids')
 if auto and platform=='YouTube' and kids not in ('yes','no'): abort(400,'Choose audience')
 scheduled=(datetime.strptime(scheduled,'%Y-%m-%dT%H:%M')-timedelta(hours=5,minutes=30)).strftime('%Y-%m-%dT%H:%M')
 if not files or platform not in ('YouTube','Facebook','Instagram') or any(not f.filename.lower().endswith('.mp4') for f in files): abort(400)
 client=storage(); uploaded=[]
 try:
  with db() as c:
   c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
   history=TitleHistory({r['key'] for r in c.execute('SELECT key FROM thunder_title_memory').fetchall()})
   for i,f in enumerate(files):
    proposed=(title or os.path.splitext(f.filename)[0])[:99].strip()
    if not norm(proposed) or history.contains(proposed):
     proposed=metadata((title or os.path.splitext(f.filename)[0])[:60] or 'Video',[f.filename],used=history.keys)[0]['title']
    history.add(proposed); c.execute('INSERT INTO thunder_title_memory VALUES(%s)',(norm(proposed),))
    ident=uuid.uuid4().hex; name='videos/'+ident+'.mp4'
    uploaded.append(name)
    client.upload_fileobj(f.stream,bucket(),name,ExtraArgs={'ContentType':'video/mp4'})
    c.execute('INSERT INTO thunder_jobs(id,title,platform,scheduled,file,status,auto_enabled,kids,description,profile_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(ident,proposed,platform,(datetime.strptime(scheduled,'%Y-%m-%dT%H:%M')+timedelta(minutes=i*interval)).strftime('%Y-%m-%dT%H:%M'),name,'Pending',auto,kids=='yes' if kids in ('yes','no') else None,request.form.get('description','')[:5000],profile))
    queue_new(c,ident,profile,platform,kids=='yes' if kids in ('yes','no') else None,'',proposed,request.form.get('description','')[:5000],f.filename)
 except Exception:
  for name in uploaded:
   try: client.delete_object(Bucket=bucket(),Key=name)
   except Exception: app.logger.warning('R2 cleanup failed for %s',name)
  raise
 return back(request.form.get('profile','default'))
@app.post('/delete/<ident>')
def delete(ident):
 profile=profile_id()
 with db() as c:
  c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
  r=c.execute("SELECT file FROM thunder_jobs WHERE id=%s AND profile_id=%s AND status NOT IN ('Uploading','Submitted to Facebook') AND comment_state<>'Sending' FOR UPDATE",(ident,profile)).fetchone()
  if r:
   c.execute('DELETE FROM thunder_jobs WHERE id=%s',(ident,))
   if r['file'].startswith('videos/') and not c.execute('SELECT 1 FROM thunder_jobs WHERE file=%s AND NOT file_cleaned',(r['file'],)).fetchone():
    storage().delete_object(Bucket=bucket(),Key=r['file'])
   elif not (r['file'] or '').startswith('videos/'):
    try: os.remove(os.path.join(ROOT,os.path.basename(r['file'])))
    except FileNotFoundError: pass
 return back(request.form.get('profile','default'))
@app.post('/edit/<ident>')
def edit(ident):
 profile=profile_id()
 scheduled=(datetime.strptime(request.form['scheduled'],'%Y-%m-%dT%H:%M')-timedelta(hours=5,minutes=30)).strftime('%Y-%m-%dT%H:%M')
 with db() as c:
  c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
  r=c.execute("SELECT title FROM thunder_jobs WHERE id=%s AND profile_id=%s AND status IN ('Pending','Due - API not connected') FOR UPDATE",(ident,profile)).fetchone()
  if not r: abort(409,'Only pending jobs can be edited')
  title=request.form['title'].strip()
  if not norm(title) or len(title)>99: abort(400,'Invalid title')
  if norm(title)!=norm(r['title']):
   history=TitleHistory({x['key'] for x in c.execute('SELECT key FROM thunder_title_memory').fetchall()})
   if history.contains(title): abort(409,'Title already used or too similar')
   c.execute('INSERT INTO thunder_title_memory VALUES(%s)',(norm(title),))
  c.execute("UPDATE thunder_jobs SET title=%s,scheduled=%s,status='Pending' WHERE id=%s",(title,scheduled,ident))
 return back(request.form.get('profile','default'))
@app.template_filter('clock')
def clock(value): return value.astimezone(IST).strftime('%d %b %Y, %H:%M IST')
@app.template_filter('ist')
def ist(value):
 try: return (datetime.strptime(value,'%Y-%m-%dT%H:%M')+timedelta(hours=5,minutes=30)).strftime('%Y-%m-%dT%H:%M')
 except (TypeError,ValueError): return ''
@app.post('/check')
def check():
 profile=profile_id(); platform=request.form.get('platform','Facebook')
 if platform not in ('YouTube','Facebook','Verify'): abort(400)
 with db() as c: c.execute("UPDATE thunder_jobs SET status='Due - API not connected' WHERE profile_id=%s AND status='Pending' AND NOT auto_enabled AND scheduled<=%s",(profile,datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M'),))
 result=run_platform(platform,profile); flash(platform+': '+result.replace('_',' ')); return back(profile)

@app.get('/notifications')
def notifications():
 profile=profile_id()
 with db() as c:
  rows=c.execute('SELECT id,kind,message,created,seen FROM thunder_notifications WHERE profile_id=%s ORDER BY id DESC LIMIT 50',(profile,)).fetchall()
  n=c.execute('SELECT count(*) AS n FROM thunder_notifications WHERE profile_id=%s AND NOT seen',(profile,)).fetchone()['n']
 return {'items':rows,'unread':n}

@app.post('/notifications/read')
def notifications_read():
 profile=profile_id()
 with db() as c: c.execute('UPDATE thunder_notifications SET seen=TRUE WHERE profile_id=%s',(profile,))
 return {'ok':True}

@app.post('/smart/reschedule/preview')
def smart_reschedule_preview():
 profile=profile_id()
 legacy=request.form.get('legacy_checked')=='yes'
 with db() as c:
  rows=c.execute('SELECT * FROM thunder_jobs WHERE profile_id=%s ORDER BY scheduled,id',(profile,)).fetchall()
 plan=plan_overdue(rows,datetime.now(timezone.utc),legacy)
 # Signed, user-session-bound preview; no upload or mutation in this endpoint.
 from itsdangerous import URLSafeTimedSerializer
 token=URLSafeTimedSerializer(app.secret_key,salt='smart-reschedule-v151').dumps({'profile':profile,'digest':fingerprint(plan),'csrf':session['csrf'],'legacy':legacy})
 return {'plan':plan,'token':token}

@app.post('/smart/reschedule/apply')
def smart_reschedule_apply():
 profile=profile_id()
 if request.form.get('confirm')!='yes': abort(400,'Confirm the preview before applying')
 from itsdangerous import URLSafeTimedSerializer, BadData
 try:
  approved=URLSafeTimedSerializer(app.secret_key,salt='smart-reschedule-v151').loads(request.form.get('token',''),max_age=900)
 except BadData: abort(409,'Preview expired or invalid. Generate a new preview.')
 if approved.get('profile')!=profile or approved.get('csrf')!=session['csrf']: abort(409,'Profile or session changed. Generate a new preview.')
 with db() as c:
  # EXCLUSIVE table lock serializes with claims, edits, cleanup, uploads and
  # other reschedules. Recompute only after obtaining it.
  c.execute("SET LOCAL lock_timeout = '8s'")
  try: c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
  except psycopg.errors.LockNotAvailable: abort(409,'Queue is busy. Generate a new preview in a moment.')
  rows=c.execute('SELECT * FROM thunder_jobs WHERE profile_id=%s ORDER BY scheduled,id',(profile,)).fetchall()
  plan=plan_overdue(rows,datetime.now(timezone.utc),approved.get('legacy',False))
  if not secrets.compare_digest(fingerprint(plan),approved.get('digest','')): abort(409,'Queue or available times changed. Generate a new preview before applying.')
  for e in plan['holds']:
   c.execute("UPDATE thunder_jobs SET status='Needs review',auto_enabled=FALSE,error=%s WHERE id=%s AND profile_id=%s",('Smart reschedule paused: '+e['reason'],e['id'],profile))
  for e in plan['moves']:
   if e['facebook_id']: notice(c,profile,'info','Verified failed Facebook Reel '+e['facebook_id']+' rescheduled')
   c.execute("""UPDATE thunder_jobs SET scheduled=%s,status='Pending',auto_enabled=TRUE,error=NULL,started_at=NULL,checked_at=NULL,facebook_id=NULL,publish_stage=NULL WHERE id=%s AND profile_id=%s""",(e['scheduled'],e['id'],profile))
  if plan['moves']: queue_existing(c,profile)
  if plan['moves'] or plan['holds']:
   notice(c,profile,'info',f"Smart reschedule: {len(plan['moves'])} jobs moved, {len(plan['holds'])} paused for review")
 flash(f"Smart reschedule: {len(plan['moves'])} videos moved; {len(plan['holds'])} paused for review.")
 return {'ok':True,'moved':len(plan['moves']),'held':len(plan['holds']),'skipped':len(plan['skipped']),'url':'/?profile='+profile+'#schedule'}

@app.post('/reschedule')
def reschedule():
 profile=profile_id(); ids=list(dict.fromkeys(request.form.getlist('job')))
 if not ids or len(ids)>100: abort(400,'Select 1–100 jobs at a time')
 if request.form.get('confirm')!='yes': abort(400,'Confirm destination inspection before retry')
 try:
  begin=datetime.fromisoformat(request.form['start']).replace(tzinfo=IST).astimezone(timezone.utc)
  spacing=int(request.form.get('spacing','60'))
  if begin<=datetime.now(timezone.utc) or not 1<=spacing<=10080: raise ValueError()
 except (KeyError,ValueError): abort(400,'Choose future IST time and valid spacing')
 with db() as c:
  c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
  rows=c.execute("SELECT * FROM thunder_jobs WHERE id=ANY(%s) AND profile_id=%s AND status IN ('Needs review','Failed') ORDER BY scheduled,id FOR UPDATE",(ids,profile)).fetchall()
  if len(rows)!=len(ids): abort(409,'Only failed jobs can be rescheduled')
  if any(r['file_cleaned'] or not (r['file'] or '').startswith('videos/') or r['youtube_id'] or (r['facebook_id'] and r['publish_stage']!='verified_failed') for r in rows): abort(409,'Check remote status first; only confirmed failed or unsent jobs with retained video can be retried')
  history=TitleHistory({r['key'] for r in c.execute('SELECT key FROM thunder_title_memory').fetchall()})
  occupied=[r['scheduled'] for r in c.execute("SELECT scheduled FROM thunder_jobs WHERE profile_id=%s AND status IN ('Pending','Uploading','Due - API not connected')",(profile,)).fetchall()]
  if request.form.get('placement','gaps')=='continue' and occupied:
   latest=datetime.fromisoformat(max(occupied)).replace(tzinfo=timezone.utc)+timedelta(minutes=spacing)
   begin=max(begin,latest)
  if any(r['platform']=='YouTube' and r['kids'] is None for r in rows) and request.form.get('kids') not in ('yes','no'): abort(400,'Choose audience for legacy YouTube videos')
  slots=allocate_slots(len(rows),begin,occupied,spacing)
  for r,slot in zip(rows,slots):
   storage().head_object(Bucket=bucket(),Key=r['file'])
   title=r['title']
   if request.form.get('new_title')=='yes':
    topic='Lord Buddha' if 'buddha' in title.lower() else 'Lord Hanuman' if 'hanuman' in title.lower() else title[:40]
    title=metadata(topic,[r['file']],used=history.keys)[0]['title']
    history.add(title); c.execute('INSERT INTO thunder_title_memory VALUES(%s)',(norm(title),))
   if r['facebook_id']: notice(c,profile,'info','Confirmed failed Facebook Reel '+r['facebook_id']+' rescheduled')
   c.execute("UPDATE thunder_jobs SET scheduled=%s,title=%s,status='Pending',auto_enabled=TRUE,kids=COALESCE(kids,%s),error=NULL,started_at=NULL,checked_at=NULL,facebook_id=NULL,publish_stage=NULL WHERE id=%s",(slot,title,request.form.get('kids')=='yes',r['id']))
  queue_existing(c,profile)
  notice(c,profile,'info',f'Rescheduled {len(rows)} failed jobs')
 flash(f'{len(rows)} videos rescheduled.'); return back(profile,'failed')
@app.post('/cleanup')
def cleanup():
 ident=profile_id(); mode=request.form.get('mode')
 if mode not in ('files','history'): abort(400)
 with db() as c:
  c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
  rows=c.execute("SELECT * FROM thunder_jobs WHERE profile_id=%s AND status IN ('Uploaded public','Published') AND (youtube_id IS NOT NULL OR facebook_id IS NOT NULL) AND comment_state NOT IN ('Sending','Queued','Retry') FOR UPDATE",(ident,)).fetchall()
  for r in rows:
   if not r['file_cleaned'] and r['file'].startswith('videos/') and not c.execute('SELECT 1 FROM thunder_jobs WHERE file=%s AND id<>%s AND NOT file_cleaned',(r['file'],r['id'])).fetchone():
    storage().delete_object(Bucket=bucket(),Key=r['file'])
   if mode=='history': c.execute('DELETE FROM thunder_jobs WHERE id=%s',(r['id'],))
   else: c.execute('UPDATE thunder_jobs SET file_cleaned=TRUE WHERE id=%s',(r['id'],))
 return back(ident,'settings')
@app.errorhandler(400)
@app.errorhandler(409)
def friendly_error(error):
 if request.path.startswith(('/smart/','/topics/','/scheduler/')): return {'error':error.description},error.code
 return render_template('error.html',message=error.description,profile=request.values.get('profile','default')),error.code

engagement=Engagement(app,db,profile_id,back,cipher,graph,safe_error,notice)
comment_authorization=CommentAuthorization(app,db,profile_id,back,cipher,lambda *a,**kw:graph(*a,**kw),safe_error)

if __name__=='__main__': app.run(port=int(os.getenv('PORT','5000')))