// Minimal browser harness: verifies the automatic transcript review gate offline.
const fs = require('fs');
const vm = require('vm');
class Element {
  constructor(id='') { this.id=id; this.children=[]; this.value=''; this.dataset={}; this.classList={add(){},remove(){}}; this.style={}; }
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=[...items];}
  querySelectorAll(){return [];}
  setAttribute(){}
  addEventListener(){}
  remove(){}
  focus(){}
  click(){if(this.onclick) return this.onclick();}
}
const ids=['messages','actions','language','send','subtitle','hint','sos','language-label','new','input','mic','form','recording','record-time','wave'];
const elements=Object.fromEntries(ids.map(id=>[id,new Element(id)]));
elements.language.value='auto';
global.document={getElementById:id=>elements[id],createElement:()=>new Element(),createTextNode:text=>({textContent:text}),documentElement:{}};
global.window={confirm:()=>true,addEventListener(){}};
global.navigator={mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop(){}}]})}};
global.localStorage={getItem:()=> 'english',setItem(){}};
global.sessionStorage={setItem(){},getItem(){return null;},removeItem(){}};
global.cancelAnimationFrame=()=>{};
global.setInterval=()=>1;
global.clearInterval=()=>{};
global.SareEmergency={detect:()=> 'none'};
let requests=[];
global.fetch=async (url,options)=>{
  requests.push(url);
  let body;
  if(url==='/voice-intake/config') body={available:true,cloud_stt_enabled:true};
  else if(url.startsWith('/resident-intake/voice')) body={transcript:' B block mein pani 3 din se nahin a raha. ',detected_language:'hi-IN',language_supported:true};
  else if(url==='/chat/sessions') { if(JSON.parse(options.body).description!==' B block mein pani 3 din se nahin a raha. ') throw Error('transcript changed'); body={session:'test',follow_up:'location',location:null}; }
  else throw Error('unexpected request');
  return {ok:true,json:async()=>body};
};
class Recorder {
  constructor(){this.state='inactive';this.mimeType='audio/mp4';}
  static isTypeSupported(){return true;}
  start(){this.state='recording';}
  stop(){this.state='inactive';this.ondataavailable({data:new Blob(['mock-audio'],{type:this.mimeType})});this.onstop();}
}
global.MediaRecorder=Recorder;
global.window.MediaRecorder=Recorder;
vm.runInThisContext(fs.readFileSync(process.argv[2],'utf8'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  await tick();
  elements.actions.children[0].click(); // Type enters complaint state.
  elements.language.value='auto';
  await elements.mic.onclick();
  await elements.mic.onclick();
  await tick(); await tick();
  if(requests.includes('/chat/sessions')) throw Error('submitted before transcript approval');
  const use=elements.actions.children.find(b=>b.textContent==='Use this transcript');
  if(!use) throw Error('missing transcript approval');
  use.click();
  await tick(); await tick();
  if(!requests.includes('/chat/sessions')) throw Error('approval did not start intake');
  process.stdout.write('ok');
})().catch(err=>{process.stderr.write(err.message);process.exitCode=1;});
