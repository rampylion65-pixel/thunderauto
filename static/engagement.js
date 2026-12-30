(()=>{const $=id=>document.getElementById(id);
const cat=$('commentCategory'), market=$('commentMarket'), preview=$('commentLinkPreview');
function showLink(){if(!cat||!market||!preview)return;preview.textContent=cat.value?'Preview: https://whyfasty.com/'+cat.value+(market.value?'?market='+market.value:''):'Automatic: use the clear matching WhyFasty category. Unclear jobs are held.'}
cat?.addEventListener('change',showLink);market?.addEventListener('change',showLink);showLink();
const search=$('commentSearch'),filter=$('commentStateFilter');
function update(){let term=(search?.value||'').toLowerCase();document.querySelectorAll('.comment-row').forEach(r=>{r.hidden=!(r.textContent.toLowerCase().includes(term)&&(!filter?.value||r.dataset.commentState===filter.value))})}
search?.addEventListener('input',update);filter?.addEventListener('change',update);
$('testPlatform')?.addEventListener('change',()=>{$('testVideoUrl').placeholder=$('testPlatform').value==='Facebook'?'https://www.facebook.com/reel/123456789':'https://www.youtube.com/watch?v=…'});
})();
