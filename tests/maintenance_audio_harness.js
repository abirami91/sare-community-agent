const fs=require('fs'),vm=require('vm');
class Element {
  constructor(id=''){this.id=id;this.children=[];this.value='';this.dataset={};this.hidden=false;this.textContent='';this.attributes={};}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  setAttribute(name,value){this.attributes[name]=value;}
  play(){plays++;if(rejectPlay)return Promise.reject(Error('gesture required'));if(this.onplay)this.onplay();return Promise.resolve();}
  pause(){if(this.onpause)this.onpause();}
}
const ids=['language','connection','role','dashboard','logout','login-panel','notifications','empty','empty-text','notice','login-form','username','password','remember','views','new-view','ack-view','pending-count','view-title','view-hint'];
const elements=Object.fromEntries(ids.map(id=>[id,new Element(id)]));
function find(node,id){if(node.id===id)return node;for(const child of node.children||[]){const result=find(child,id);if(result)return result;}return null;}
global.document={documentElement:{},getElementById:id=>elements[id]||find(elements.notifications,id),querySelectorAll:()=>[],createElement:()=>new Element()};
global.window={SareMaintenanceVoice:{speak:(_lang,_text,unavailable)=>unavailable()}};
global.localStorage={getItem:()=>null,setItem:()=>{}};global.location={protocol:'https:',host:'sare.test'};
let activeSocket;
global.WebSocket=class {constructor(){activeSocket=this;}close(){}};
let resolveStart,plays=0,rejectPlay=false;
const item={id:1,complaint_id:24,category:'WATER',location:'B Block',duration:'3 days',language:'tamil',message:'தமிழ்'};
let acknowledged=[];
global.fetch=(url)=>{
  if(url.endsWith('/session'))return Promise.resolve({ok:true,json:async()=>({role:'Water maintenance'})});
  if(url.endsWith('?view=acknowledged'))return Promise.resolve({ok:true,json:async()=>acknowledged});
  if(url.endsWith('/notifications'))return Promise.resolve({ok:true,json:async()=>[item]});
  if(url.endsWith('/audio/start'))return new Promise(resolve=>{resolveStart=()=>resolve({ok:true,json:async()=>({state:'READY',provider:'live'})});});
  if(url.endsWith('/acknowledge')){acknowledged=[item];return Promise.resolve({ok:true,json:async()=>({})});}
  throw Error('unexpected request '+url);
};
vm.runInThisContext(fs.readFileSync(process.argv[2],'utf8'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  await tick();await tick();await tick();
  if(!document.getElementById('card-1')||elements['pending-count'].textContent!=='1')throw Error('missing notification or count');
  if(elements['view-title'].textContent!=='புதிய புகார்கள்')throw Error('Tamil is not default');
  document.getElementById('play-1').onclick();await tick();
  if(!document.getElementById('audio-status-1').textContent.includes('தயாராகிறது'))throw Error('missing preparing state');
  resolveStart();await tick();await tick();
  const audio=document.getElementById('audio-1');
  if(!audio||audio.src!=='/maintenance/api/notifications/1/audio'||!audio.controls)throw Error('audio control missing');
  if(plays!==1||!document.getElementById('play-1').textContent.includes('நிறுத்து'))throw Error('missing playing state');
  document.getElementById('play-1').onclick();
  if(!document.getElementById('play-1').textContent.includes('தொடரவும்'))throw Error('missing pause state');
  document.getElementById('play-1').onclick();
  if(plays!==2)throw Error('resume did not use cached audio');
  audio.onended();
  if(!document.getElementById('play-1').textContent.includes('மீண்டும்'))throw Error('missing replay state');
  rejectPlay=true;document.getElementById('play-1').onclick();await tick();
  if(audio.hidden||document.getElementById('fallback-1').hidden)throw Error('native playback recovery not shown');
  rejectPlay=false;audio.onerror();
  if(document.getElementById('fallback-1').hidden)throw Error('fallback is unavailable');
  document.getElementById('fallback-1').onclick();
  if(!document.getElementById('audio-status-1').textContent.includes('குரல் இல்லை'))throw Error('fallback failure not shown');
  elements.language.value='english';elements.language.onchange();
  if(elements['view-title'].textContent!=='New complaints')throw Error('English localization missing');
  const card=document.getElementById('card-1');card.children.find(e=>e.className==='card-actions').children[0].onclick();
  await tick();await tick();
  if(elements['pending-count'].textContent!=='0')throw Error('acknowledgement did not update count');
  elements['ack-view'].onclick();await tick();
  if(elements['view-title'].textContent!=='Acknowledged complaints'||!document.getElementById('card-1'))throw Error('acknowledged view missing');
  if(!activeSocket)throw Error('connection was not started');
  const firstSocket=activeSocket;
  global.setTimeout=(callback)=>setImmediate(callback);
  firstSocket.onclose();await tick();await tick();await tick();
  if(activeSocket===firstSocket)throw Error('connection did not reconnect');
  activeSocket.onmessage({data:JSON.stringify({type:'snapshot',notifications:[]})});
  if(elements['pending-count'].textContent!=='0')throw Error('reconnection snapshot not applied');
})().catch(err=>{process.stderr.write(err.stack);process.exitCode=1;});
