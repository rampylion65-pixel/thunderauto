"""Opt-in first-party comment queue and manually confirmed single-comment test."""
import json
import re
import uuid
from datetime import datetime, timezone
from flask import request, abort, flash
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from engagement import (CATEGORIES, MARKETS, PLATFORMS, detect_category, select_category,
                        category_url, reserve_comment, parse_video_url, eligible_job)

from comment_auth_policy import YT_COMMENT_SCOPE as YOUTUBE_COMMENT_SCOPE
PUBLIC_SQL="""((j.platform='YouTube' AND j.status='Uploaded public' AND j.youtube_id IS NOT NULL AND j.kids IS NOT TRUE)
 OR (j.platform='Facebook' AND j.status='Published' AND j.facebook_id IS NOT NULL))"""
CONNECTED_SQL="""((j.platform='YouTube' AND EXISTS(SELECT 1 FROM thunder_connections t JOIN thunder_comment_connections cc
   ON cc.profile_id=t.profile_id AND cc.platform='YouTube' WHERE t.profile_id=j.profile_id))
 OR (j.platform='Facebook' AND EXISTS(SELECT 1 FROM thunder_facebook t JOIN thunder_comment_connections cc
   ON cc.profile_id=t.profile_id AND cc.platform='Facebook' AND cc.identity_id=t.page_id WHERE t.profile_id=j.profile_id)))"""
READY_SQL="""j.comment_state IN ('Queued','Retry') AND s.enabled AND
 (j.comment_next_at IS NULL OR j.comment_next_at<=now()) AND """+PUBLIC_SQL+' AND '+CONNECTED_SQL

def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS thunder_comment_connections(
      profile_id TEXT NOT NULL REFERENCES thunder_profiles(id) ON DELETE CASCADE,
      platform TEXT NOT NULL CHECK(platform IN ('Facebook','YouTube')),
      identity_id TEXT NOT NULL, identity_name TEXT NOT NULL, token TEXT NOT NULL,
      authorized_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY(profile_id,platform))""")
    c.execute("""CREATE TABLE IF NOT EXISTS thunder_engagement_settings(
      profile_id TEXT PRIMARY KEY REFERENCES thunder_profiles(id) ON DELETE CASCADE,
      enabled BOOLEAN NOT NULL DEFAULT FALSE, category TEXT NOT NULL DEFAULT '',
      market TEXT NOT NULL DEFAULT '', last_category TEXT NOT NULL DEFAULT '')""")
    c.execute("CREATE TABLE IF NOT EXISTS thunder_comment_memory(key TEXT PRIMARY KEY)")
    c.execute("""CREATE TABLE IF NOT EXISTS thunder_comment_tests(
      id TEXT PRIMARY KEY, profile_id TEXT NOT NULL REFERENCES thunder_profiles(id) ON DELETE CASCADE,
      platform TEXT NOT NULL, target_id TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL,
      comment_id TEXT, error TEXT, created TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE(profile_id,platform,target_id))""")
    for name,kind in (
      ('comment_state',"TEXT NOT NULL DEFAULT 'Off'"),('comment_category',"TEXT NOT NULL DEFAULT ''"),
      ('comment_market',"TEXT NOT NULL DEFAULT ''"),('comment_text','TEXT'),('comment_id','TEXT'),
      ('comment_error','TEXT'),('comment_attempts','INTEGER NOT NULL DEFAULT 0'),
      ('comment_started_at','TIMESTAMPTZ'),('comment_next_at','TIMESTAMPTZ')):
        c.execute('ALTER TABLE thunder_jobs ADD COLUMN IF NOT EXISTS '+name+' '+kind)
    c.execute("CREATE INDEX IF NOT EXISTS thunder_comment_due_v16 ON thunder_jobs(comment_state,profile_id,comment_next_at)")
    c.execute("CREATE INDEX IF NOT EXISTS thunder_comment_tests_v16 ON thunder_comment_tests(profile_id,created DESC)")

def queue_existing(c, profile=None):
    """Only scheduled/in-flight posts, never old public history. No schedule edits."""
    sql="""UPDATE thunder_jobs j SET comment_state='Queued', comment_error=NULL
      FROM thunder_engagement_settings s WHERE j.profile_id=s.profile_id AND s.enabled
      AND j.comment_state='Off' AND j.platform IN ('YouTube','Facebook')
      AND (j.platform!='YouTube' OR j.kids IS NOT TRUE)
      AND j.status IN ('Pending','Due - API not connected','Uploading','Submitted to Facebook')"""
    args=()
    if profile is not None: sql+=' AND j.profile_id=%s'; args=(profile,)
    return c.execute(sql,args).rowcount

def queue_new(c, job_id, profile, platform, kids, topic='', title='', description='', filename=''):
    """Record topic even when comments are disabled, so later opt-in can backfill."""
    cat=detect_category(topic) or detect_category(title,description,filename)
    if topic and cat:
        c.execute("""INSERT INTO thunder_engagement_settings(profile_id,last_category) VALUES(%s,%s)
          ON CONFLICT(profile_id) DO UPDATE SET last_category=EXCLUDED.last_category""",(profile,cat))
    c.execute("""UPDATE thunder_jobs j SET comment_category=%s,
       comment_state=CASE WHEN %s AND EXISTS(SELECT 1 FROM thunder_engagement_settings s
         WHERE s.profile_id=j.profile_id AND s.enabled) THEN 'Queued' ELSE 'Off' END
       WHERE id=%s AND profile_id=%s""",
       (cat,platform in PLATFORMS and not (platform=='YouTube' and kids is True),job_id,profile))

def recover_stale(c):
    # A crash after submission is ambiguous. Never auto-send the same comment.
    c.execute("""UPDATE thunder_jobs SET comment_state='Needs review',
      comment_error='Interrupted comment submission; inspect the video before taking action.'
      WHERE comment_state='Sending' AND comment_started_at<now()-interval '15 minutes'""")
    c.execute("""UPDATE thunder_comment_tests SET status='Needs review',
      error='Interrupted test; inspect the video before taking action.'
      WHERE status='Sending' AND created<now()-interval '15 minutes'""")

def due_comment_tasks(c):
    recover_stale(c)
    rows=c.execute("""SELECT q.profile_id,q.id FROM (
       SELECT DISTINCT ON(j.profile_id) j.id,j.profile_id,j.scheduled,j.comment_next_at
       FROM thunder_jobs j JOIN thunder_engagement_settings s ON s.profile_id=j.profile_id
       WHERE """+READY_SQL+"""
       ORDER BY j.profile_id,j.comment_next_at NULLS FIRST,j.scheduled,j.id) q
       ORDER BY q.comment_next_at NULLS FIRST,q.scheduled,q.id LIMIT 8""").fetchall()
    return [{'platform':'Comment','profile':r['profile_id'],'job':r['id']} for r in rows]

class NotSent(Exception): pass
class WaitForVideo(NotSent): pass

class Engagement:
    def __init__(self, app, db, profile_id, back, cipher, graph, safe_error, notice):
        self.app,self.db,self.profile_id,self.back=app,db,profile_id,back
        self.cipher,self.graph,self.safe_error,self.notice=cipher,graph,safe_error,notice
        app.add_url_rule('/engagement/save','engagement_save',self.save,methods=['POST'])
        app.add_url_rule('/engagement/enable-all','engagement_enable_all',self.enable_all,methods=['POST'])
        app.add_url_rule('/engagement/test','engagement_test',self.test,methods=['POST'])
        app.add_url_rule('/engagement/retry/<ident>','engagement_retry',self.retry,methods=['POST'])
        app.add_url_rule('/engagement/skip/<ident>','engagement_skip',self.skip,methods=['POST'])
        app.add_url_rule('/engagement/run','engagement_run',self.run,methods=['POST'])

    def dashboard(self,c,profile):
        settings=c.execute("SELECT * FROM thunder_engagement_settings WHERE profile_id=%s",(profile,)).fetchone() or {'enabled':False,'category':'','market':'','last_category':''}
        count=c.execute("""SELECT comment_state,count(*) AS n FROM thunder_jobs WHERE profile_id=%s AND comment_state<>'Off' GROUP BY comment_state""",(profile,)).fetchall()
        rows=c.execute("""SELECT id,title,platform,status,comment_state,comment_category,comment_market,
          comment_text,comment_error,comment_id,scheduled FROM thunder_jobs
          WHERE profile_id=%s AND comment_state<>'Off' ORDER BY
          CASE WHEN comment_state IN ('Needs review','Not sent') THEN 0 WHEN comment_state IN ('Queued','Retry','Sending') THEN 1 ELSE 2 END, scheduled DESC LIMIT 100""",(profile,)).fetchall()
        tests=c.execute("""SELECT platform,target_id,message,status,comment_id,error,created
          FROM thunder_comment_tests WHERE profile_id=%s ORDER BY created DESC LIMIT 20""",(profile,)).fetchall()
        queued=c.execute("""SELECT count(*) AS n FROM thunder_jobs WHERE profile_id=%s AND platform IN ('YouTube','Facebook')
          AND (platform!='YouTube' OR kids IS NOT TRUE) AND status IN ('Pending','Due - API not connected','Uploading','Submitted to Facebook')""",(profile,)).fetchone()['n']
        access=c.execute("""SELECT cc.platform,cc.identity_id,cc.identity_name,cc.authorized_at
          FROM thunder_comment_connections cc WHERE cc.profile_id=%s AND
          ((cc.platform='YouTube' AND EXISTS(SELECT 1 FROM thunder_connections t WHERE t.profile_id=cc.profile_id))
           OR (cc.platform='Facebook' AND EXISTS(SELECT 1 FROM thunder_facebook f
             WHERE f.profile_id=cc.profile_id AND f.page_id=cc.identity_id)))""",(profile,)).fetchall()
        return dict(access={r['platform']:r for r in access},settings=settings,counts={r['comment_state']:r['n'] for r in count},rows=rows,tests=tests,
                    categories=CATEGORIES,markets=MARKETS,eligible=queued)

    def save(self):
        profile=self.profile_id()
        category=request.form.get('category',''); market=request.form.get('market','')
        action=request.form.get('action','save')
        if category not in ('',*CATEGORIES) or market not in MARKETS or action not in ('save','enable','disable'):
            abort(400,'Invalid comment settings')
        with self.db() as c:
            c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
            c.execute("""INSERT INTO thunder_engagement_settings(profile_id,category,market) VALUES(%s,%s,%s)
              ON CONFLICT(profile_id) DO UPDATE SET category=EXCLUDED.category,market=EXCLUDED.market""",(profile,category,market))
            if action=='enable':
                c.execute('UPDATE thunder_engagement_settings SET enabled=TRUE WHERE profile_id=%s',(profile,))
                n=queue_existing(c,profile)
                flash(f'Auto comments enabled for this profile. Added {n} existing scheduled jobs; times and videos unchanged.')
            elif action=='disable':
                c.execute('UPDATE thunder_engagement_settings SET enabled=FALSE WHERE profile_id=%s',(profile,))
                flash('Auto comments paused. Already submitted comments cannot be recalled.')
            else: flash('Category and marketplace saved.')
        return self.back(profile,'comments')

    def enable_all(self):
        profile=self.profile_id()
        if request.form.get('confirm')!='yes': abort(400,'Confirm enabling all existing profiles.')
        with self.db() as c:
            c.execute('LOCK TABLE thunder_jobs IN EXCLUSIVE MODE')
            c.execute("""INSERT INTO thunder_engagement_settings(profile_id,enabled) SELECT id,TRUE FROM thunder_profiles WHERE TRUE
              ON CONFLICT(profile_id) DO UPDATE SET enabled=TRUE""")
            n=queue_existing(c)
        flash(f'Auto comments enabled across all existing profiles; {n} scheduled jobs added. No rescheduling.')
        return self.back(profile,'comments')

    def retry(self,ident):
        profile=self.profile_id()
        with self.db() as c:
            # Only records known never to have been sent. Do not retry ambiguous submissions.
            r=c.execute("""UPDATE thunder_jobs SET comment_state='Queued',comment_error=NULL,
              comment_next_at=NULL,comment_attempts=0,comment_text=NULL,comment_started_at=NULL
              WHERE id=%s AND profile_id=%s AND comment_state='Not sent' AND comment_id IS NULL RETURNING id""",
              (ident,profile)).fetchone()
            if not r: abort(409,'Only a confirmed unsent comment can be retried.')
        flash('Comment queued again. Video and schedule unchanged.')
        return self.back(profile,'comments')

    def skip(self,ident):
        profile=self.profile_id()
        with self.db() as c:
            r=c.execute("""UPDATE thunder_jobs SET comment_state='Skipped',comment_error='Skipped by owner'
              WHERE id=%s AND profile_id=%s AND comment_state IN ('Queued','Retry','Not sent') RETURNING id""",(ident,profile)).fetchone()
            if not r: abort(409,'Only an unsent comment can be skipped.')
        flash('Comment skipped. Video and schedule unchanged.')
        return self.back(profile,'comments')

    def run(self):
        profile=self.profile_id()
        result=self.process(profile)
        flash(result.replace("_"," ").capitalize())
        return self.back(profile,"comments")

    def token(self,c,profile,platform):
        if platform=='YouTube':
            return c.execute("""SELECT cc.token,cc.identity_id,cc.identity_name FROM thunder_comment_connections cc
              JOIN thunder_connections t ON t.profile_id=cc.profile_id
              WHERE cc.profile_id=%s AND cc.platform='YouTube'""",(profile,)).fetchone()
        return c.execute("""SELECT cc.token,cc.identity_id AS page_id,cc.identity_name FROM thunder_comment_connections cc
          JOIN thunder_facebook f ON f.profile_id=cc.profile_id AND f.page_id=cc.identity_id
          WHERE cc.profile_id=%s AND cc.platform='Facebook'""",(profile,)).fetchone()

    def youtube_api(self,token,profile):
        if not token: raise NotSent('Authorize YouTube comments from the Auto Comments tab.')
        creds=Credentials.from_authorized_user_info(json.loads(self.cipher().decrypt(token['token'].encode())))
        if not creds.has_scopes([YOUTUBE_COMMENT_SCOPE]):
            raise NotSent('Missing YouTube commenting permission. Authorize comments again.')
        if not creds.valid: creds.refresh(GoogleRequest())
        if not creds.has_scopes([YOUTUBE_COMMENT_SCOPE]):
            raise NotSent('Missing YouTube commenting permission. Authorize comments again.')
        with self.db() as c:
            c.execute("UPDATE thunder_comment_connections SET token=%s WHERE profile_id=%s AND platform='YouTube' AND token=%s",
              (self.cipher().encrypt(creds.to_json().encode()).decode(),profile,token['token']))
        return build('youtube','v3',credentials=creds,cache_discovery=False)

    def prepare(self,profile,platform,target,token,text,automatic=False):
        """Read-only checks first. Return exactly one write call; no implicit retries."""
        if platform=='YouTube':
            api=self.youtube_api(token,profile)
            videos=api.videos().list(part='snippet,status',id=target).execute().get('items',[])
            if not videos:
                if automatic: raise WaitForVideo('YouTube video not available yet.')
                raise NotSent('YouTube video not found or not accessible.')
            video=videos[0]; status=video.get('status',{})
            if status.get('privacyStatus')!='public':
                raise NotSent('The video is not public. No comment was sent.')
            if status.get('madeForKids') or status.get('selfDeclaredMadeForKids'):
                raise NotSent('Comments are unavailable for made-for-kids videos.')
            if automatic:
                upload=status.get('uploadStatus','processed')
                if upload in ('uploaded',): raise WaitForVideo('YouTube is still processing the video.')
                if upload not in ('processed',): raise NotSent('Video upload was not processed successfully.')
                channels=api.channels().list(part='id',mine=True).execute().get('items',[])
                if video.get('snippet',{}).get('channelId') not in {r.get('id') for r in channels if r.get('id')}:
                    raise NotSent('The video does not belong to the currently connected YouTube channel.')
            def send():
                response=api.commentThreads().insert(part='snippet',body={'snippet':{'videoId':target,'topLevelComment':{'snippet':{'textOriginal':text}}}}).execute(num_retries=0)
                return (response.get('snippet',{}).get('topLevelComment',{}).get('id') or response.get('id'))
            return send
        if platform!='Facebook' or not token: raise NotSent('Authorize Facebook comments for the connected Page.')
        access=self.cipher().decrypt(token['token'].encode()).decode()
        page=self.graph('me',token=access,params={'fields':'id'})
        if str(page.get('id'))!=str(token['page_id']):
            raise NotSent('Facebook Page identity mismatch. Reconnect the correct Page.')
        if automatic:
            video=self.graph(target,token=access,params={'fields':'id,from'})
            if str((video.get('from') or {}).get('id'))!=str(token['page_id']):
                raise NotSent('Could not confirm the Reel belongs to the connected Page.')
        else:
            self.graph(target,token=access,params={'fields':'id'})
        return lambda: self.graph(target+'/comments','POST',access,data={'message':text}).get('id')

    def reason(self,error):
        if isinstance(error,NotSent): return str(error)
        msg=self.safe_error(error)[0]
        if re.match(r'^Meta HTTP (400|403) / code 200(?:\s|:)',msg):
            return msg.split(':',1)[0]+': Comment permission is missing or the Page/video does not allow comments. Check separate Comment Access and Page moderation.'
        return msg

    def submission_outcome(self,e):
        # A definitive API rejection is safe to mark unsent. Transport failures,
        # server errors and malformed acknowledgements require manual inspection.
        if isinstance(e,HttpError) and int(e.resp.status) in (400,401,403,404,429):
            return 'Not sent',self.reason(e)
        msg=self.reason(e)
        if re.match(r'^Meta HTTP (400|401|403|404|429)(?:\s|:)',msg):
            return 'Not sent',msg
        return 'Needs review','Comment delivery uncertain; inspect the video before any retry. '+msg

    def process(self,profile=None,due_id=None):
        with self.db() as c:
            sql="""SELECT j.*,s.category AS preferred_category,s.market AS preferred_market,
               s.last_category,p.name AS profile_name FROM thunder_jobs j JOIN thunder_engagement_settings s
               ON s.profile_id=j.profile_id JOIN thunder_profiles p ON p.id=j.profile_id WHERE """+READY_SQL
            args=[]
            if profile: sql+=' AND j.profile_id=%s'; args.append(profile)
            if due_id: sql+=' AND j.id=%s'; args.append(due_id)
            row=c.execute(sql+' ORDER BY j.comment_next_at NULLS FIRST,j.scheduled,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED',args).fetchone()
            if not row: return 'no_comment'
            if not eligible_job(row): return 'no_comment'
            # Prevent simultaneous first-party comment sends for this profile.
            locked=c.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s),hashtext(%s)) AS ok',
              ('thunder-comment',row['profile_id'])).fetchone()['ok']
            if not locked or c.execute("SELECT 1 FROM thunder_jobs WHERE profile_id=%s AND comment_state='Sending' LIMIT 1",(row['profile_id'],)).fetchone():
                return 'comment_busy'
            settings={'category':row['preferred_category'],'market':row['preferred_market'],'last_category':row['last_category']}
            cat=select_category(settings,row,row['profile_name'])
            market=settings['market']
            if not cat or market not in MARKETS:
                c.execute("UPDATE thunder_jobs SET comment_state='Not sent',comment_error='Category unclear. Save the correct category and retry.' WHERE id=%s",(row['id'],))
                return 'category_review'
            try: text=row['comment_text'] or reserve_comment(c,cat,market)
            except ValueError as e:
                c.execute("UPDATE thunder_jobs SET comment_state='Not sent',comment_error=%s WHERE id=%s",(str(e),row['id']))
                return 'comment_pool_review'
            if row['comment_text']:
                # Retries after read-only processing delays must retain the reserved text.
                cat=row['comment_category']; market=row['comment_market']
            token=self.token(c,row['profile_id'],row['platform'])
            c.execute("""UPDATE thunder_jobs SET comment_state='Sending',comment_category=%s,comment_market=%s,
              comment_text=%s,comment_attempts=comment_attempts+1,comment_started_at=now(),comment_error=NULL
              WHERE id=%s""",(cat,market,text,row['id']))
        target=row['youtube_id'] if row['platform']=='YouTube' else row['facebook_id']
        remote=None; status='Not sent'; reason=''
        try:
            send=self.prepare(row['profile_id'],row['platform'],target,token,text,automatic=True)
        except WaitForVideo as e:
            status='Retry' if row['comment_attempts']<4 else 'Not sent'; reason=self.reason(e)
        except Exception as e:
            reason=self.reason(e)
        else:
            # Recheck enablement, job identity and token mapping after preflight.
            with self.db() as c:
                current=c.execute("""SELECT j.*,s.enabled FROM thunder_jobs j JOIN thunder_engagement_settings s
                  ON s.profile_id=j.profile_id WHERE j.id=%s AND """+CONNECTED_SQL+"""
                  AND EXISTS(SELECT 1 FROM thunder_comment_connections cc WHERE cc.profile_id=j.profile_id
                    AND cc.platform=j.platform AND cc.identity_id=%s)""",
                  (row['id'],(token or {}).get('identity_id') or (token or {}).get('page_id'))).fetchone()
                if not current or not current['enabled'] or current['comment_state']!='Sending' or not eligible_job(current) or (current['youtube_id'] if row['platform']=='YouTube' else current['facebook_id'])!=target:
                    send=None
            if send is None: status='Not sent'; reason='Comment was paused or video changed before sending.'
            else:
                try:
                    remote=send()
                    if not remote: raise RuntimeError('Missing comment acknowledgement')
                    status='Posted'; reason=None
                except Exception as e: status,reason=self.submission_outcome(e)
        with self.db() as c:
            c.execute("""UPDATE thunder_jobs SET comment_state=%s,comment_id=%s,comment_error=%s,
              comment_next_at=CASE WHEN %s='Retry' THEN now()+interval '5 minutes' ELSE NULL END
              WHERE id=%s AND comment_state='Sending'""",(status,str(remote) if remote else None,reason,status,row['id']))
            if status in ('Posted','Needs review','Not sent'):
                self.notice(c,row['profile_id'],'success' if status=='Posted' else 'error',
                            f"{row['platform']} comment: {status} — {row['title']}"+(' — '+reason if reason else ''))
        return 'comment_'+status.lower().replace(' ','_')

    def test(self):
        profile=self.profile_id(); platform=request.form.get('platform','')
        message=request.form.get('message','').strip()
        if request.form.get('confirm')!='yes' or platform not in PLATFORMS or not 1<=len(message)<=1000:
            abort(400,'Choose one platform, a relevant comment and confirm the real test.')
        try: target=parse_video_url(request.form.get('video_url',''),platform)
        except ValueError as e: abort(400,str(e))
        ident=uuid.uuid4().hex
        with self.db() as c:
            locked=c.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s),hashtext(%s)) AS ok',('thunder-comment-test',profile)).fetchone()['ok']
            if not locked: abort(409,'Another test is in progress.')
            if c.execute("SELECT 1 FROM thunder_comment_tests WHERE profile_id=%s AND (status='Sending' OR created>now()-interval '60 seconds') LIMIT 1",(profile,)).fetchone():
                abort(409,'Wait at least one minute between manual tests.')
            remote_col='youtube_id' if platform=='YouTube' else 'facebook_id'
            if c.execute("SELECT 1 FROM thunder_jobs WHERE profile_id=%s AND platform=%s AND "+remote_col+"=%s AND comment_state IN ('Queued','Retry','Sending','Posted','Needs review') LIMIT 1",(profile,platform,target)).fetchone():
                abort(409,'This video already has an automatic comment queued, posted or under review.')
            token=self.token(c,profile,platform)
            if not token: abort(400,'Authorize comment access for the selected account first. Publishing connection stays unchanged.')
            # One confirmed test per video/platform/profile; known-unsent failures may be retried.
            record=c.execute("""INSERT INTO thunder_comment_tests(id,profile_id,platform,target_id,message,status)
              VALUES(%s,%s,%s,%s,%s,'Sending') ON CONFLICT(profile_id,platform,target_id) DO UPDATE
              SET id=EXCLUDED.id,message=EXCLUDED.message,status='Sending',error=NULL,comment_id=NULL,created=now()
              WHERE thunder_comment_tests.status='Not sent' RETURNING id""",(ident,profile,platform,target,message)).fetchone()
            if not record: abort(409,'A test was already submitted or needs review on this video. Check the existing comment.')
        remote=None
        try: send=self.prepare(profile,platform,target,token,message)
        except Exception as e: status,reason='Not sent',self.reason(e)
        else:
            try:
                remote=send()
                if not remote: raise RuntimeError('Missing comment acknowledgement')
                status,reason='Posted',None
            except Exception as e: status,reason=self.submission_outcome(e)
        with self.db() as c:
            c.execute("UPDATE thunder_comment_tests SET status=%s,comment_id=%s,error=%s WHERE id=%s",
              (status,str(remote) if remote else None,reason,ident))
        flash('Test comment '+status+'.'+(' Comment ID: '+str(remote) if remote else ' '+str(reason or '')))
        return self.back(profile,'comments')
