// Deploy as a Cloudflare Worker (module syntax). Cron: * * * * *
// Set SCHEDULER_TOKEN as a Worker Secret (same as Render). Never put it here.
const BASE = 'https://happyworkers.autos';
const CONCURRENCY = 2;
async function post(env,path,data,timeout=420000){
  if(!env.SCHEDULER_TOKEN) throw Error('Missing SCHEDULER_TOKEN Worker secret');
  const response=await fetch(BASE+path,{
    method:'POST',redirect:'manual',
    headers:{Authorization:'Bearer '+env.SCHEDULER_TOKEN,'Content-Type':'application/json'},
    body:JSON.stringify(data||{}),signal:AbortSignal.timeout(timeout)
  });
  if(!response.ok) throw Error('Scheduler HTTP '+response.status+' at '+path);
  return response.json();
}
async function tick(env){
  const begun=Date.now(), batch=await post(env,'/scheduler/dispatch/start',{},40000);
  if(!batch.lease){console.log('Thunder:',batch.result);return}
  const queue=batch.tasks.slice();let failures=0;
  async function lane(){
    // Stop taking tasks before the cron wall-clock limit. Next tick picks up
    // unclaimed tasks; active or ambiguous uploads are never blindly retried.
    while(queue.length&&Date.now()-begun<7*60000){
      const task=queue.shift();
      try{
        const result=await post(env,'/scheduler/dispatch/task',{lease:batch.lease,task});
        console.log(task.platform,task.profile,result.result);
      }catch(e){failures++;console.error(task.platform,task.profile,String(e.message).slice(0,100))}
    }
  }
  try{await Promise.all(Array.from({length:CONCURRENCY},()=>lane()))}
  finally{try{await post(env,'/scheduler/dispatch/finish',{lease:batch.lease},30000)}catch(e){console.error('Dispatch release failed; lease will expire')}}
  if(failures)throw Error('Thunder dispatcher: '+failures+' task request(s) failed; check Render logs');
}
export default {
  async scheduled(controller,env,ctx){ctx.waitUntil(tick(env))},
  async fetch(){return new Response('ThunderAuto scheduler worker. Use Cron Triggers.',{status:200})}
};
