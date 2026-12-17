"""Authenticated backup dispatch from GitHub Actions; uses Python stdlib only."""
import concurrent.futures, json, os, time, urllib.request, urllib.error
BASE='https://happyworkers.autos'
TOKEN=os.environ.get('SCHEDULER_TOKEN')
if not TOKEN: raise SystemExit('Missing SCHEDULER_TOKEN')
begun=time.monotonic()

def post(path,data,timeout=420):
    req=urllib.request.Request(BASE+path,data=json.dumps(data).encode(),method='POST',
        headers={'Authorization':'Bearer '+TOKEN,'Content-Type':'application/json'})
    # No redirects: never forward a bearer token to another origin.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k): return None
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as response:
        return json.load(response)

batch=post('/scheduler/dispatch/start',{},40)
if not batch.get('lease'):
    print(batch.get('result')); raise SystemExit(0)
lease=batch['lease']; tasks=batch['tasks']; errors=[]
def run(task):
    if time.monotonic()-begun>420: return
    try:
        result=post('/scheduler/dispatch/task',{'lease':lease,'task':task})
        print(task['platform'],task['profile'],result['result'],flush=True)
    except Exception as error:
        errors.append(type(error).__name__)
        print(task['platform'],task['profile'],'request failed:',type(error).__name__,flush=True)
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run,tasks))
finally:
    try: print(post('/scheduler/dispatch/finish',{'lease':lease},30))
    except Exception: print('Dispatch release failed; lease will expire')
if errors: raise SystemExit('One or more task requests failed; see Render logs')
