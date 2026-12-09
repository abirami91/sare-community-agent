// Offline browser simulation for recording failures and safe server error codes.
const fs=require('fs'),vm=require('vm');
class Element{constructor(){this.children=[];this.value='';this.dataset={};this.classList={add(){},remove(){}};}append(...xs){this.children.push(...xs);}replaceChildren(...xs){this.children=xs;}querySelectorAll(){return [];}setAttribute(){}addEventListener(){}remove(){}focus(){}click(){return this.onclick?.();}}
const ids=['messages','actions','language','send','subtitle','hint','sos','language-label','new','input','mic','form','recording','record-time','wave'];
const el=Object.fromEntries(ids.map(id=>[id,new Element()]));
global.document={getElementById:id=>el[id],createElement:()=>new Element(),createTextNode:text=>({textContent:text}),documentElement:{}};
global.window={confirm:()=>true,addEventListener(){}};
global.navigator={mediaDevices:{getUserMedia:async()=>({getTracks:()=>[{stop(){}}]})}};
global.localStorage={getItem:()=>process.argv[4]||'english',setItem(){}};
global.sessionStorage={setItem(){},getItem(){return null;},removeItem(){}};
global.cancelAnimationFrame=()=>{};global.setInterval=()=>1;global.clearInterval=()=>{};
global.SareEmergency={detect:()=> 'none'};
const scenario=process.argv[3];let uploadCount=0,uploadedType='';
global.fetch=async (url,options)=>{
 if(url==='/voice-intake/config')return {ok:true,json:async()=>({available:true,cloud_stt_enabled:true})};
 if(url.startsWith('/resident-intake/voice')){uploadCount++;uploadedType=options.headers['Content-Type'];return {ok:false,headers:{get:()=>scenario==='no_speech_bad_body'?'no_speech':scenario},json:async()=>{if(scenario==='no_speech_bad_body')throw Error('invalid JSON');return {detail:'private provider details must not be shown'};}};}
 throw Error('unexpected request');
};
class Recorder{constructor(stream,options){if(scenario==='fallback' && options.mimeType.startsWith('audio/mp4'))throw Error('unsupported');this.state='inactive';this.mimeType='';}static isTypeSupported(v){return v==='audio/mp4;codecs=mp4a.40.2'||scenario==='fallback'&&v==='audio/webm;codecs=opus';}start(){this.state='recording';}stop(){this.state='inactive';if(scenario!=='empty')this.ondataavailable({data:new Blob(['fake'],{type:scenario==='fallback'?'audio/webm':'audio/mp4'})});this.onstop();}}
global.MediaRecorder=Recorder;window.MediaRecorder=Recorder;
vm.runInThisContext(fs.readFileSync(process.argv[2],'utf8'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{await tick();el.actions.children[0].click();await el.mic.onclick();await el.mic.onclick();await tick();await tick();
const messages=el.messages.children.map(x=>x.textContent||'').join(' ');
if(scenario==='empty' && uploadCount!==0)throw Error('empty recording uploaded');
if(scenario!=='empty' && (uploadCount!==1||uploadedType!==(scenario==='fallback'?'audio/webm':'audio/mp4')))throw Error('MIME fallback failed');
if(messages.includes('private provider details'))throw Error('private error shown');
process.stdout.write(messages);
})().catch(e=>{process.stderr.write(e.message);process.exitCode=1;});
