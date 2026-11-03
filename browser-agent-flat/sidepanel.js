'use strict';
const $=id=>document.getElementById(id);
const ids=['settings','monitor-dom','monitor-screenshot','monitor-status','connection-status','task-status','feedback','authorize','authorize-consent','selected-origin','selected-url','instruction','allowed-origins','start','pause','resume','cancel','approval-panel','action-tool','action-reason','action-target','action-arguments','approve-consent','approve','reject','logs','worker-error','task-id','remote-state','task-result','conversation','transcript','welcome','live-step','step-label','step-detail','timeline','timeline-count','inspect-process','composer-hint','stage-timer','task-timer','waiting-panel','waiting-message','capture-status','project-log-input','save-project-log-directory'];
const ui=Object.fromEntries(ids.map(id=>[id,$(id)]));
const observationModes=new Set(['auto','dom','gui']);
const observationMode=state=>state.server==='local://browser'?'auto':observationModes.has(state.observationMode)?state.observationMode:'auto';
const observationLabels={auto:'自动',dom:'DOM',gui:'DOM＋截图'};
const isDomFallback=state=>state.captureStatus?.status==='degraded'||state.actualObservationMode==='dom'&&observationMode(state)==='auto';
const labels={connected:'就绪',authorized:'就绪',starting:'准备中',executing:'执行中',waiting_user:'待处理',idle:'空闲',pending_confirmation:'待确认',running:'运行中',paused:'已暂停',completed:'已完成',failed:'未完成',cancelled:'已取消',connecting:'连接中',planning:'思考中',observing:'读取中',disconnected:'未连接'};
const terminal=new Set(['idle','connected','authorized','completed','failed','cancelled','disconnected']);
const finished=new Set(['completed','failed','cancelled']);
let current={connected:false,state:'idle',log:[]};
let busy=false,stopping=false,timer,requestSequence=0,renderedSequence=0,shownActionId=null,selectedTabId=null,selectedOrigin='',lastLogSignature='',turns=[],activeTurnKey=null,lastState='',localStartInstruction='';
const draftModeKey='browserAgentBlankDraftV1';
let draftMode=false;
function setDraftMode(value){draftMode=value;void chrome.storage.session.set({[draftModeKey]:value});}
const scopedCommands=new Set(['start','approve','resume','pause','cancel','newTask','authorize','allowSitePopups','revealDownload']);
const tabDrafts=new Map();let panelWindowId=null,requestedTabId=null,bootstrapQueue=Promise.resolve();
const panelTabId=()=>Object.hasOwn(current,'panelTabId')?current.panelTabId:current.tabId;
const panelTabUrl=()=>Object.hasOwn(current,'panelTabUrl')?current.panelTabUrl:current.tabUrl;
const switching=()=>Number.isInteger(requestedTabId)&&panelTabId()!==requestedTabId;
function saveDraft(){}


let settingsCloseTimer;
let displayTimer,stageClock={key:null,elapsed:0,anchor:null},finalClock=new Map();
function timestamp(value){if(typeof value==='number'&&Number.isFinite(value))return value;const result=Date.parse(value);return Number.isFinite(result)?result:null;}
function duration(ms){const sec=Math.max(0,Math.floor((Number(ms)||0)/1000));if(sec<60)return sec+'秒';const min=Math.floor(sec/60);return min<60?min+'分'+String(sec%60).padStart(2,'0')+'秒':Math.floor(min/60)+'时'+String(min%60).padStart(2,'0')+'分';}
function taskTimes(state,now=Date.now()){
  const timing=state.timing||{},key=state.task?.task_id||activeTurnKey,start=timestamp(timing.startedAt);
  if(!start)return null;
  let end=timestamp(timing.endedAt);
  if(finished.has(state.state)){if(!finalClock.has(key))finalClock.set(key,now);end=end||finalClock.get(key);}
  const activeSince=timestamp(timing.activeSince),activeMs=Math.max(0,Number(timing.activeMs)||0);
  const paused=['paused','waiting_user','pending_confirmation'].includes(state.state)||finished.has(state.state);
  return{wallMs:Math.max(0,(end||now)-start),activeMs:activeMs+(!paused&&activeSince?Math.max(0,now-activeSince):0)};
}
function syncStageClock(state){
  const key=(state.task?.task_id||activeTurnKey||'')+'|'+(state.progress?.stage||state.state)+'|'+(state.progress?.at||'');
  const paused=['paused','waiting_user','pending_confirmation'].includes(state.state)||terminal.has(state.state),now=Date.now();
  if(key!==stageClock.key){const start=timestamp(state.progress?.at);stageClock={key,elapsed:start?Math.max(0,Math.min(now-start,86400000)):0,anchor:paused?null:now};}
  else if(paused&&stageClock.anchor!==null){stageClock.elapsed+=Math.max(0,now-stageClock.anchor);stageClock.anchor=null;}
  else if(!paused&&stageClock.anchor===null)stageClock.anchor=now;
}
function updateTimers(){const now=Date.now(),elapsed=stageClock.elapsed+(stageClock.anchor===null?0:Math.max(0,now-stageClock.anchor));ui['stage-timer'].textContent='当前阶段 '+duration(elapsed);const task=taskTimes(current,now);ui['task-timer'].textContent=task?'任务 '+duration(task.wallMs)+' · 执行 '+duration(task.activeMs):'计时等待任务开始';}

let modelProfileData=null,modelProfilesLoading=false,modelFormDirty=false;
const modelRoles=['decision','grounding','verification'];
function renderModelProfiles(data){if(!data?.roles)return;modelProfileData=data;for(const role of modelRoles){const profile=data.roles[role];if(!profile)continue;const sel=$('model-'+role+'-protocol');if(sel)sel.value=['systemone','openai','responses','anthropic'].includes(profile.protocol)?profile.protocol:'openai';$('model-'+role+'-url').value=profile.endpoint||'';$('model-'+role+'-name').value=profile.model||'';$('model-'+role+'-key').value='';$('model-'+role+'-key').type='password';const toggle=document.querySelector('[data-key-toggle="'+role+'"]');if(toggle){toggle.textContent='显示';toggle.setAttribute('aria-pressed','false');}$('model-'+role+'-clear-key').checked=false;if(role==='verification')$('model-verification-selection').value=profile.selection_policy||'maximum_probability';$('model-'+role+'-key-status').textContent=profile.has_key?'已保存，留空不修改':'未设置';}modelFormDirty=false;}
async function loadModelProfiles(){if(modelProfilesLoading||modelFormDirty)return;modelProfilesLoading=true;const status=$('model-config-status');status.textContent='正在读取模型配置…';try{const response=await message('getModelProfiles');renderModelProfiles(response.state?.modelProfiles||response.modelProfiles);status.textContent='修改仅用于新任务。同一服务留空保留 Key；更换地址或协议会清除旧 Key。';}catch{status.textContent='模型配置暂不可用，请先连接代理服务或更新服务端。';}finally{modelProfilesLoading=false;}}
$('model-config-form').addEventListener('input',()=>{modelFormDirty=true;});
for(const button of document.querySelectorAll('[data-key-toggle]'))button.addEventListener('click',()=>{const input=$('model-'+button.dataset.keyToggle+'-key'),show=input.type==='password';input.type=show?'text':'password';button.textContent=show?'隐藏':'显示';button.setAttribute('aria-pressed',String(show));});
$('model-config-form').addEventListener('submit',event=>{event.preventDefault();const roles={};for(const role of modelRoles){const value={mode:'custom',endpoint:$('model-'+role+'-url').value.trim(),model:$('model-'+role+'-name').value.trim(),protocol:$('model-'+role+'-protocol').value||'openai'},key=$('model-'+role+'-key').value;if(key)value.api_key=key;if($('model-'+role+'-clear-key').checked)value.clear_key=true;if(role==='verification')value.selection_policy=$('model-verification-selection').value;roles[role]=value;}void perform(async()=>{try{const response=await message('saveModelProfiles',{roles});renderModelProfiles(response.state?.modelProfiles||response.modelProfiles);$('model-config-status').textContent='已保存，新任务将使用此配置。Key 不回显、不进入聊天记录。';}catch{$('model-config-status').textContent='保存未成功，请检查连接、接口地址和模型名称；原配置未在本页确认更改。';}});});
function restoreModelDefault(role){const d=modelProfileData?.defaults?.[role];if(!d)return;$('model-'+role+'-url').value=d.endpoint||'';$('model-'+role+'-name').value=d.model||'';const sel=$('model-'+role+'-protocol');if(sel&&d.protocol)sel.value=d.protocol;if(role==='verification')$('model-verification-selection').value='maximum_probability';$('model-'+role+'-key').value='';modelFormDirty=true;setModelTestStatus(role,'已填入部署默认值，可测试',null);}
function setModelTestStatus(role,text,ok){const status=$('model-'+role+'-test-status');if(!status)return;status.textContent=text||'';status.className='model-test-status'+(ok===true?' ok':ok===false?' fail':'');}
async function testModel(role){const button=$('model-'+role+'-test');if(!button||button.disabled)return;const endpoint=$('model-'+role+'-url').value.trim(),model=$('model-'+role+'-name').value.trim(),key=$('model-'+role+'-key').value;const protocol=$('model-'+role+'-protocol').value||'openai';if(!endpoint||!model){setModelTestStatus(role,'请先填写接口地址和模型名称',false);return;}button.disabled=true;setModelTestStatus(role,'正在测试…');try{const response=await message('testModelProfile',{role,endpoint,model,api_key:key,clear_key:$('model-'+role+'-clear-key').checked,protocol,...(role==='verification'?{selection_policy:$('model-verification-selection').value}:{})});const result=response?.state||response,latency=result?.latency_ms;setModelTestStatus(role,(result?.validation==='text'?'文本请求通过（未验证视觉能力）':'连接成功')+(latency!=null?' · '+latency+' ms':''),true);}catch(error){setModelTestStatus(role,error?.message||'连接失败',false);}finally{button.disabled=false;}}
for(const role of modelRoles){const btn=$('model-'+role+'-test');if(btn)btn.addEventListener('click',()=>testModel(role));const rb=$('model-'+role+'-restore');if(rb)rb.addEventListener('click',()=>restoreModelDefault(role));}
function openSettings(){clearTimeout(settingsCloseTimer);const page=$('settings-page');page.hidden=false;page.classList.remove('closing');ui.conversation.inert=true;document.querySelector('.composer-area').inert=true;ui.settings.open=true;ui.settings.querySelector('summary').setAttribute('aria-expanded','true');$('settings-back').focus();void loadModelProfiles();void refreshBridgeStatus();}
function closeSettings(){
 const page=$('settings-page');if(page.hidden)return;clearTimeout(settingsCloseTimer);
 const finish=()=>{page.hidden=true;page.classList.remove('closing');ui.conversation.inert=false;document.querySelector('.composer-area').inert=false;ui.settings.open=false;ui.settings.querySelector('summary').setAttribute('aria-expanded','false');ui.settings.querySelector('summary').focus();};
 if(matchMedia('(prefers-reduced-motion: reduce)').matches)finish();else{page.classList.add('closing');settingsCloseTimer=setTimeout(finish,220);}
}
function feedback(text,error=false){ui.feedback.textContent=text;ui.feedback.hidden=!text;ui.feedback.classList.toggle('error',error);}
function originOf(value){try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)?u.origin:'';}catch{return '';}}
function safeUrl(value){if(!value)return '—';try{const u=new URL(String(value));if(u.username)u.username='REDACTED';if(u.password)u.password='REDACTED';for(const key of [...u.searchParams.keys()])if(/token|pass|secret|credential|authorization|api.?key/i.test(key))u.searchParams.set(key,'[已遮盖]');return u.href;}catch{return '无法显示页面地址';}}
function maskArguments(value,key='',depth=0){if(/text|value|pass(word)?|token|secret|credential|authorization|cookie|api.?key|input|content|body/i.test(key))return '[已遮盖]';if(depth>12)return '[嵌套内容省略]';if(Array.isArray(value))return value.slice(0,100).map(item=>maskArguments(item,key,depth+1));if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).slice(0,100).map(([name,item])=>[name,maskArguments(item,name,depth+1)]));if(typeof value==='string'&&/url|href|origin/i.test(key))return safeUrl(value);return value;}
function actionArguments(action){let args=action.arguments??{};if(typeof args==='string'){try{args=JSON.parse(args);}catch{return '[无法安全预览的非结构化参数，请取消操作]';}}return JSON.stringify(maskArguments(args),null,2);}
function actionTarget(action){return safeUrl(action.arguments?.url??action.target_url??current.tabUrl);}
function controls(){const connected=Boolean(current.connected),active=connected&&!terminal.has(current.state),targetActive=(current.tasks||[]).some(t=>t.tabId===panelTabId()&&!finished.has(t.state))||active&&current.tabId===panelTabId();const newBackground=$('start-mode').value==='new_tab'&&current.server==='local://browser';ui.start.disabled=busy||!connected||current.projectLogs?.status!=='ready'||panelTabId()==null||!newBackground&&(!originOf(panelTabUrl())||targetActive);ui.start.hidden=targetActive&&!newBackground;ui.pause.hidden=!active||['paused','waiting_user'].includes(current.state);ui.pause.disabled=busy||!active;ui.resume.hidden=!['paused','waiting_user'].includes(current.state);ui.resume.disabled=busy||!connected||current.projectLogs?.status!=='ready';ui.resume.textContent=current.state==='waiting_user'?'已处理，继续':'继续';ui.resume.title=current.state==='waiting_user'?'请先解决上方说明的问题；继续将重新观察，下载以 Chrome 文件记录核查。':'重试保留的原请求，不重复执行网页动作';ui.cancel.hidden=!active;ui.cancel.disabled=busy||!active;ui.instruction.disabled=busy||targetActive&&!newBackground;ui['monitor-dom'].disabled=active;$('observation-mode').value=observationMode(current);$('observation-mode').disabled=busy||current.server==='local://browser';ui['monitor-screenshot'].checked=observationMode(current)!=='dom';ui['monitor-screenshot'].disabled=true;const actual=current.actualObservationMode;$('observation-mode-status').textContent=current.server==='local://browser'?'每步获取目标标签截图，再由核验模型选择 GUI 或 DOM；支持后台执行。':isDomFallback(current)?'截图暂不可用，已使用 DOM 继续任务。':actual?'当前输入：'+(actual==='dom'?'DOM（无截图）':'GUI（截图＋DOM定位）'):'已选择：'+observationLabels[observationMode(current)]+'模式';const pending=current.state==='pending_confirmation'&&current.pendingAction;ui.approve.disabled=busy||!connected||!pending||!shownActionId||!ui['approve-consent'].checked;ui.reject.disabled=busy||!pending;if(switching()){for(const id of ['start','pause','resume','cancel','approve','reject','instruction'])ui[id].disabled=true;}ui['composer-hint'].textContent=switching()?'正在更新当前标签信息 · 原任务保持运行':!connected?'首次使用，请在右上角设置中连接服务':panelTabId()==null||!originOf(panelTabUrl())?'请切换到普通网站':targetActive?'当前页任务进行中 · 可暂停或取消':active?'其他页面任务继续运行 · 新指令将操作当前标签':(current.permissionMode==='confirm'?(current.server==='local://browser'?'跨网站任务 · 逐步确认':'当前网站 · 逐步确认'):(current.server==='local://browser'?'跨网站任务 · 原生输入 · 可随时暂停':'当前网站 · 自动执行，可随时暂停'));renderDraftView();}
function renderLogs(log){const entries=Array.isArray(log)?log.slice(-80):[];ui.timeline.hidden=entries.length===0||current.state==='completed';const signature=JSON.stringify(entries);if(signature===lastLogSignature)return;lastLogSignature=signature;const fragment=document.createDocumentFragment();for(const entry of entries){const item=document.createElement('li'),meta=document.createElement('span'),text=document.createElement('span');meta.className='log-meta';let time='';try{time=new Date(entry.time).toLocaleTimeString('zh-CN',{hour12:false});}catch{}meta.textContent=time;text.textContent=String(entry.message??'').slice(0,2000);item.append(meta,text);fragment.append(item);}ui.logs.replaceChildren(fragment);ui['timeline-count'].textContent=entries.length+' 条';}
// Current conversation is transient UI state. The worker journals authoritative
// process/results to the project host; the panel never persists a second history.
function saveTranscript(){turns=turns.slice(-12);}
function renderProjectLogs(info){
 const state=info?.status||'checking',node=$('project-log-status');node.dataset.state=state;
 node.textContent=state==='ready'?'日志已连接项目文件夹':state==='migrating'?'正在迁移旧日志到项目文件夹':state==='unavailable'?'项目日志连接不可用，任务已停止自动推进':'正在连接项目日志…';
 $('project-log-directory').textContent=info?.directory||'尚未取得日志目录';
 const hostEl=$('project-log-host');if(hostEl){if(info?.hostDir)hostEl.textContent='原生组件 setup.bat 位置：'+info.hostDir+'\\setup.bat';else hostEl.textContent='原生组件 setup.bat 位置：在你加载的 browser-agent 文件夹旁边的 native-host 文件夹里。';}
 $('project-log-detail').textContent=info?.message||(state==='ready'?'过程、结果与截图写入项目；侧栏仅临时显示。':'连接恢复后才能开始或继续任务。');
 $('retry-project-logs').textContent=state==='ready'?'同步日志':'重试连接';
}
async function syncProjectLogs(){
 const response=await chrome.runtime.sendMessage({type:'flushProjectLogs'}),info=response?.state?.projectLogs;
 if(info){current={...current,projectLogs:info};renderProjectLogs(info);controls();}
 if(!response?.ok)throw Error(response?.error||'项目日志连接失败，尚未确认写入磁盘。');
 await message('getState');
}
async function newDraft(){
 saveTranscript();setDraftMode(true);closeTaskSwitch();activeTurnKey=null;localStartInstruction='';lastState='';ui.instruction.value='';
 feedback('');render(current);ui.conversation.scrollTop=0;ui.instruction.focus();
}
function setupLibrary(){
 $('new-task').addEventListener('click',()=>{void newDraft();});
 $('retry-project-logs').addEventListener('click',()=>void perform(syncProjectLogs));
 $('save-project-log-directory').addEventListener('click',()=>void perform(async()=>{
   const directory=ui['project-log-input'].value.trim();if(!directory){feedback('请填写项目保存目录',true);return;}
   const response=await chrome.runtime.sendMessage({type:'setProjectLogDirectory',directory});
   const info=response?.state?.projectLogs;
   if(info){current={...current,projectLogs:info};renderProjectLogs(info);controls();ui['project-log-input'].value=info.directory||'';}
   if(response?.state?.error)throw Error(response.state.error);
   if(!response?.ok)throw Error(response?.error||'项目保存目录设置失败');
   feedback('项目保存目录已更新');
 }));
}
const revealedCompletions=new Set(),streamingEligible=new Set(),streamJobs=new Map();
function animateDisclosure(details){
 if(details.dataset.animated)return;details.dataset.animated='true';const summary=details.querySelector(':scope > summary');let animation=null,desired=details.open;
 summary.setAttribute('aria-expanded',String(desired));
 summary.addEventListener('click',event=>{event.preventDefault();desired=animation?!desired:!details.open;summary.setAttribute('aria-expanded',String(desired));const start=details.getBoundingClientRect().height;animation?.cancel();details.style.height=start+'px';details.style.overflow='hidden';details.open=true;details.classList.toggle('is-expanded',desired);
 const borders=details.offsetHeight-details.clientHeight;
 const end=(desired?summary.getBoundingClientRect().height+details.querySelector('.disclosure-body').getBoundingClientRect().height:summary.getBoundingClientRect().height)+borders;
 if(matchMedia('(prefers-reduced-motion: reduce)').matches){details.open=desired;details.style.height='';details.style.overflow='';return;}
 animation=details.animate([{height:start+'px'},{height:end+'px'}],{duration:240,easing:'cubic-bezier(.22,.8,.25,1)',fill:'forwards'});
 animation.onfinish=()=>{details.open=desired;details.style.height='';details.style.overflow='';animation.cancel();animation=null;};
 });
}
function revealCompletion(body,key){
 if(revealedCompletions.has(key)||matchMedia('(prefers-reduced-motion: reduce)').matches)return;revealedCompletions.add(key);
 const walker=document.createTreeWalker(body,NodeFilter.SHOW_TEXT),nodes=[];let node;while(node=walker.nextNode())if(node.data)nodes.push([node,node.data,Array.from(node.data)]);
 const total=nodes.reduce((n,item)=>n+item[2].length,0);if(!total)return;
 const height=body.getBoundingClientRect().height;body.style.minHeight=height+'px';body.classList.add('is-streaming');body.setAttribute('aria-busy','true');for(const [n]of nodes)n.data='';
 const started=performance.now(),duration=Math.min(2400,Math.max(600,total*16));
 const finish=()=>{for(const [n,text]of nodes)n.data=text;body.style.minHeight='';body.classList.remove('is-streaming');body.removeAttribute('aria-busy');streamJobs.delete(key);};
 const frame=now=>{if(!body.isConnected){finish();return;}let remaining=Math.ceil(total*Math.min(1,(now-started)/duration));for(const [n,,chars]of nodes){const count=Math.min(remaining,chars.length);n.data=chars.slice(0,count).join('');remaining-=count;}if(now-started>=duration)finish();else streamJobs.set(key,requestAnimationFrame(frame));};
 streamJobs.set(key,requestAnimationFrame(frame));
}
function executionTimeLabel(timing){
 const active=Math.max(0,Number(timing.activeMs)||0),wall=Math.max(active,Number(timing.wallMs)||0),waiting=wall-active;
 return '执行 '+duration(active)+(waiting>=1000?' · 等待/暂停 '+duration(waiting):'');
}
function completionIcon(){
 const icon=document.createElement('span');icon.className='completion-icon';icon.setAttribute('aria-hidden','true');
 icon.innerHTML='<svg viewBox="0 0 24 24" fill="none"><path d="m7 12 3.2 3.2L17 8.5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';return icon;
}
let transcriptSignature='';
function renderTranscript(){
  const visibleTurns=draftMode?[]:turns;
  const signature=JSON.stringify(visibleTurns.map(t=>[t.key,t.instruction,t.answer,t.state,t.verification,t.timing]));if(signature===transcriptSignature)return;transcriptSignature=signature;
 const nearBottom=ui.conversation.scrollHeight-ui.conversation.scrollTop-ui.conversation.clientHeight<100,fragment=document.createDocumentFragment();
 for(const turn of visibleTurns){
  if(turn.instruction){const user=document.createElement('article');user.className='message user-message';user.textContent=turn.instruction;fragment.append(user);}
  if(!turn.answer)continue;
  const assistant=document.createElement('article');assistant.className='message assistant-message';
  const verified=turn.state==='completed'&&turn.verification==='passed';
  if(verified){
   assistant.classList.add('completion-card');assistant.setAttribute('aria-label','任务已完成');
   const header=document.createElement('div');header.className='completion-header';const heading=document.createElement('div');
   const title=document.createElement('h2');title.textContent='任务已完成';const sub=document.createElement('p');sub.textContent='操作结果已核查';heading.append(title,sub);header.append(completionIcon(),heading);
   const body=document.createElement('div');body.className='markdown completion-answer';body.append(BrowserAgentMarkdown.render(turn.answer));
   const foot=document.createElement('div');foot.className='completion-meta';const badge=document.createElement('span');badge.className='completion-badge';badge.textContent=turn.verificationMethod==='code+model'?'代码核查通过 · 独立复核 '+(turn.modelVerification==='passed'?'通过':'证据不足'):'已核查';foot.append(badge);
   if(turn.timing){const timing=document.createElement('span');timing.textContent=executionTimeLabel(turn.timing);foot.append(timing);}
   assistant.append(header,body,foot);
  }else{
   const label=document.createElement('div');label.className='assistant-label';const mark=document.createElement('span');mark.className='mini-mark';mark.textContent='✳';label.append(mark,document.createTextNode('浏览器助手'));
   const body=document.createElement('div');body.className='markdown';body.append(BrowserAgentMarkdown.render(turn.answer));
   const foot=document.createElement('div');foot.className='message-footer';const badge=document.createElement('span');badge.textContent=labels[turn.state]||'任务结果';foot.append(badge);
   if(turn.timing){const timing=document.createElement('span');timing.className='message-timing';timing.textContent=executionTimeLabel(turn.timing);foot.append(timing);}
   assistant.append(label,body,foot);
  }
  fragment.append(assistant);
  if(verified&&streamingEligible.has(turn.key)&&!revealedCompletions.has(turn.key)){const body=assistant.querySelector('.completion-answer');requestAnimationFrame(()=>{if(body.isConnected)revealCompletion(body,turn.key);});}
 }
 ui.transcript.replaceChildren(fragment);ui.welcome.hidden=visibleTurns.length>0;
 if(nearBottom)requestAnimationFrame(()=>{ui.conversation.scrollTop=ui.conversation.scrollHeight;});
}
function updateTurn(state){if(!state.task)return;const key=state.task?.task_id||activeTurnKey;const instruction=state.instruction||state.task?.instruction||localStartInstruction;let turn=turns.find(t=>t.key===key);if(!turn&&activeTurnKey?.startsWith('local-'))turn=turns.find(t=>t.key===activeTurnKey);if(!turn)turn=turns.findLast(t=>typeof t.key==='string'&&t.key.startsWith('local-')&&t.instruction===instruction&&t.state==='starting');let changed=false;if(!turn&&key&&instruction){turn={key,instruction,state:state.state,answer:''};turns.push(turn);turns=turns.slice(-12);changed=true;}if(turn&&state.task?.task_id&&turn.key!==state.task.task_id){turn.key=state.task.task_id;activeTurnKey=turn.key;changed=true;}if(turn){const answer=state.task?.outcome?.answer||'';if(turn.state!=='completed'&&state.state==='completed'&&turn.answer!==answer)streamingEligible.add(key);if(turn.state!==state.state||turn.answer!==answer){turn.state=state.state;turn.answer=answer;turn.verification=state.task?.outcome?.verification_status;turn.verificationMethod=state.task?.outcome?.verification_method;turn.modelVerification=state.task?.outcome?.model_verification_status;if(finished.has(state.state))turn.timing=taskTimes(state);changed=true;}}if(changed){renderTranscript();saveTranscript();}}
function renderCapture(state){
  const capture=state.captureStatus;
  ui['capture-status'].hidden=!capture||!['captured','failed','degraded','skipped','disabled','dom'].includes(capture.status);
  ui['capture-status'].classList.toggle('failed',capture?.status==='failed'&&!isDomFallback(state));ui['capture-status'].classList.toggle('degraded',isDomFallback(state));
  ui['capture-status'].textContent=isDomFallback(state)?'DOM继续（截图不可用）':capture?.status==='captured'?'画面已采集':capture?.status==='failed'?'GUI截图失败':state.actualObservationMode==='dom'?'DOM模式（无需截图）':'';
  ui['capture-status'].title=isDomFallback(state)?'自动模式下截图失败不会暂停；当前模型输入为DOM，不含截图。':capture?.status==='captured'?'已采集当前页面截图，用于本次模型观察。':capture?.status==='failed'?'当前截图不可用，请检查页面与浏览器调试权限后继续。':'';
}
function renderProgress(state){renderCapture(state);syncStageClock(state);updateTimers();const active=!terminal.has(state.state),p=state.progress;ui['live-step'].hidden=!active;ui['live-step'].classList.toggle('paused',['paused','waiting_user','pending_confirmation'].includes(state.state));let label,detail;if(p&&typeof p==='object'){label=String(p.label||p.stage||'正在处理任务');detail=String(p.detail||'').slice(0,500);}else{const map={starting:['正在准备任务','建立当前页面的任务上下文'],running:['正在处理任务','等待服务端决策与页面结果'],observing:['正在读取页面','收集当前页面的可见内容'],planning:['正在分析页面','模型正在生成下一步决策'],executing:['正在执行已确认的操作','随后重新读取页面验证结果'],pending_confirmation:['下一步操作需要确认','核对下方内容后，选择执行或取消'],paused:['任务已暂停','可继续核对原请求，或取消当前任务'],waiting_user:['等待你的处理','当前任务需要你检查页面或补充信息']};[label,detail]=map[state.state]||['正在处理任务','按真实任务状态更新'];}if(state.state==='paused'){label='任务已暂停';detail='继续会核对保留请求，不会重放已经执行的操作。';}if(state.state==='waiting_user'){label='需要你的处理';detail='任务正在等待，不是模型仍在思考。请查看下方说明。';}ui['step-label'].textContent=label;ui['step-detail'].textContent=detail;ui['task-status'].textContent=labels[state.state]||'处理中';}
function renderDownloads(state){
 let box=document.getElementById('download-receipts');
 if(!box){box=document.createElement('section');box.id='download-receipts';box.setAttribute('aria-label','下载与核查详情');ui['worker-error'].insertAdjacentElement('afterend',box);}
 const signature=JSON.stringify([state.task?.task_id,state.state,state.downloads,state.hasDownloadOutbox,state.downloadHold,state.downloadReconciliation,state.task?.download_reconciliation,state.downloadDiagnostics,switching()]);
 if(box.dataset.signature===signature)return;box.dataset.signature=signature;
 const wasOpen=box.querySelector('details')?.open===true;box.replaceChildren();box.className='download-status';
 const records=Array.isArray(state.downloads)?state.downloads:[],reconciliation=state.task?.download_reconciliation;
 const verified=state.state==='completed'&&state.task?.outcome?.verification_status==='passed';
 const diagnostics=state.downloadDiagnostics?.reason&&state.downloadDiagnostics.reason!=='NO_PERSISTED_DOWNLOAD_SCOPE'?state.downloadDiagnostics:null;
 const hasEvidence=records.length||state.hasDownloadOutbox||state.downloadHold||state.downloadReconciliation||reconciliation||diagnostics;
 box.hidden=!hasEvidence||switching();if(box.hidden)return;
 if(!verified){
  const status=document.createElement('div');status.className='download-status-heading';
  const dot=document.createElement('span');dot.className='download-status-dot';dot.setAttribute('aria-hidden','true');
  const text=document.createElement('strong');text.textContent=state.hasDownloadOutbox?'正在核查下载结果':state.downloadHold&&records.some(r=>r.state==='complete')?'下载已完成，任务待核查':records.some(r=>r.state==='interrupted')?'下载已中断':'正在核对下载状态';status.append(dot,text);box.append(status);
  const note=document.createElement('p');note.className='download-status-note';note.textContent=state.hasDownloadOutbox?'回执已保存，无需再次下载。':state.downloadHold?(state.downloadReconciliation?.reason||state.downloadReconciliation?.label||'已停止额外网页操作，等待可靠回执。'):'以浏览器回执及任务核查结果为准。';box.append(note);
 }
 const details=document.createElement('details');details.className='download-details polished-disclosure';details.open=wasOpen;details.classList.toggle('is-expanded',wasOpen);
 const summary=document.createElement('summary');summary.innerHTML='<span class="disclosure-symbol" aria-hidden="true">✓</span><span class="disclosure-title">核查详情</span><span class="disclosure-count">'+records.length+' 个文件</span><span class="disclosure-chevron" aria-hidden="true"></span>';details.append(summary);
 const content=document.createElement('div');content.className='disclosure-body';
 for(const r of records){
  const item=document.createElement('div');item.className='receipt-item';const name=document.createElement('div');name.className='receipt-name';name.textContent=String(r.filename||'文件');
  const meta=document.createElement('p');meta.className='receipt-meta';meta.textContent=(r.state==='complete'?'浏览器已确认下载完成':r.state==='interrupted'?'下载中断':'下载进行中')+' · '+(r.attribution==='tab_request'?'来源标签页请求关联':r.attribution==='exact_url'?'下载链接精确关联':r.attribution==='task_event'?'目标文件名与唯一下载动作关联（非标签页证明）':'候选事件，归属尚未确认')+(r.error?' · '+String(r.error):'');item.append(name,meta);content.append(item);
 }
 if(reconciliation?.verification_status==='passed'){const p=document.createElement('p');p.className='receipt-meta';p.textContent='浏览器下载与完整任务要求已核查通过。';content.append(p);}
 if(diagnostics){const p=document.createElement('p');p.className='receipt-diagnostic';p.textContent='诊断 '+String(diagnostics.reason).slice(0,64)+(diagnostics.state?' · '+String(diagnostics.state):'');content.append(p);}
 if(verified){const completed=records.filter(r=>r.state==='complete'&&Number.isInteger(r.download_id)&&['exact_url','tab_request','task_event'].includes(r.attribution));if(completed.length){const actions=document.createElement('div');actions.className='download-reveal-actions';for(const r of completed){const button=document.createElement('button');button.type='button';button.className='reveal-download';button.textContent='↗ 打开文件所在位置';button.title=String(r.filename||'下载文件');if(completed.length>1){const name=document.createElement('small');name.textContent=String(r.filename||'文件');button.append(name);}const taskId=state.task.task_id,tabId=state.tabId;button.addEventListener('click',()=>void perform(async()=>{if(current.task?.task_id!==taskId||current.tabId!==tabId||switching())throw Error('任务已切换，请在当前任务重新打开文件位置。');await message('revealDownload',{expectedTaskId:taskId,expectedTabId:tabId,downloadId:r.download_id});}));actions.append(button);}box.append(actions);}}
 details.append(content);if(state.state!=='completed'){box.append(details);animateDisclosure(details);}else if(!box.children.length)box.hidden=true;
}
let sharedTaskSignature='',taskSwitchTimer;
function closeTaskSwitch(restoreFocus=false){
 const menu=$('task-switch-menu'),trigger=$('task-switch-trigger');
 trigger.setAttribute('aria-expanded','false');menu.classList.remove('open');menu.inert=true;
 clearTimeout(taskSwitchTimer);taskSwitchTimer=setTimeout(()=>{menu.hidden=true;},160);
 if(restoreFocus)trigger.focus();
}
function openTaskSwitch(){
 const menu=$('task-switch-menu');clearTimeout(taskSwitchTimer);menu.hidden=false;menu.inert=false;
 $('task-switch-trigger').setAttribute('aria-expanded','true');
 requestAnimationFrame(()=>menu.classList.add('open'));
}
function renderSharedTaskContext(state){
 const pause=$('pause-summary');pause.hidden=draftMode||!['paused','waiting_user'].includes(state.state);
 pause.textContent=pause.hidden?'':String(state.error||state.waitingMessage||state.task?.waiting_reason||'任务已暂停，可点击继续。');
 const box=$('shared-task-context'),tasks=state.tasks||[];
 box.hidden=tasks.length<(draftMode?1:2);if(box.hidden)closeTaskSwitch();
 const selected=state.task?.task_id;
 $('task-switch-label').textContent=draftMode?'已有任务':String(state.instruction||state.task?.instruction||'切换任务');
 $('task-switch-count').textContent=String(tasks.length);
 const signature=JSON.stringify([draftMode,selected,tasks]);if(signature===sharedTaskSignature)return;sharedTaskSignature=signature;
 const menu=$('task-switch-menu');menu.replaceChildren();
 for(const task of tasks){
   const button=document.createElement('button');button.type='button';button.className='task-switch-option';
   const chosen=!draftMode&&task.taskId===selected;button.setAttribute('aria-pressed',String(chosen));
   const title=document.createElement('span');title.className='task-switch-title';title.textContent=String(task.instruction||'未命名任务');button.title=title.textContent;
   const status=document.createElement('small');status.className='task-switch-status';status.dataset.state=task.state;status.textContent=labels[task.state]||task.state;
   const check=document.createElement('span');check.className='task-switch-check';check.textContent=chosen?'✓':'';check.setAttribute('aria-hidden','true');
   button.append(title,status,check);
   button.addEventListener('click',()=>void perform(async()=>{
     saveTranscript();closeTaskSwitch(true);
     await message('selectTask',{taskId:task.taskId});
     turns=turns.filter(t=>t.key===task.taskId);setDraftMode(false);updateTurn(current);render(current);
   }));menu.append(button);
 }
}
$('task-switch-trigger').addEventListener('click',()=>{$('task-switch-trigger').getAttribute('aria-expanded')==='true'?closeTaskSwitch():openTaskSwitch();});
document.addEventListener('click',event=>{if(!$('shared-task-context').contains(event.target))closeTaskSwitch();});
$('shared-task-context').addEventListener('keydown',event=>{
 if(event.key==='Escape'){event.preventDefault();closeTaskSwitch(true);}
 if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
   event.preventDefault();openTaskSwitch();const buttons=[...$('task-switch-menu').querySelectorAll('button')];
   if(!buttons.length)return;const index=buttons.indexOf(document.activeElement);
   const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:event.key==='ArrowDown'?(index+1)%buttons.length:(index-1+buttons.length)%buttons.length;
   buttons[next].focus();
 }
});
function renderDraftView(){
 renderTranscript();
 if(!draftMode)return;
 for(const id of ['live-step','waiting-panel','approval-panel','worker-error','timeline','download-receipts','continued-task','parallel-task-status','pause-summary']){const node=$(id);if(node)node.hidden=true;}
 ui.pause.hidden=ui.resume.hidden=ui.cancel.hidden=true;
 ui.start.hidden=false;
 ui.instruction.disabled=busy||switching();
 const occupied=(current.tasks||[]).some(t=>t.tabId===panelTabId()&&!finished.has(t.state));
 if(occupied){ui['composer-hint'].textContent='此页已有任务 · 可切回已有任务，或在其他网页开始';ui['composer-hint'].dataset.occupied='1';}
 else delete ui['composer-hint'].dataset.occupied;
}

function render(state){const priorTaskKey=current.task?.task_id;const wasConnected=Boolean(current.connected);const changedTab=current.tabId!==state.tabId;
if(changedTab){activeTurnKey=state.task?.task_id||null;localStartInstruction='';lastLogSignature='';shownActionId=null;ui['approve-consent'].checked=false;feedback('');}current=state;renderProjectLogs(state.projectLogs);renderSharedTaskContext(state);renderParallelTasks(state);renderPopupPolicy(state);renderDownloads(state);if(changedTab||priorTaskKey!==state.task?.task_id)renderTranscript();if(state.connected&&!wasConnected)closeSettings();ui['monitor-status'].textContent=isDomFallback(state)?'截图不可用，正在使用DOM继续；并非任务失败。':state.monitorStatus?String(state.monitorStatus):'';if(!state.connected&&!ui.settings.dataset.initialized){openSettings();ui.settings.dataset.initialized='1';}ui['connection-status'].textContent=(state.connected?'已连接':'未连接')+(state.clientBuild?.version?' · '+state.clientBuild.version:'');ui['connection-status'].title=state.connected?(state.server==='local://browser'?'本机任务引擎已启用；模型可用性以调用结果为准':'代理服务已连接'):'点击右上角设置连接服务';ui['connection-status'].classList.toggle('connected',Boolean(state.connected));const origin=originOf(panelTabUrl());if(panelTabId()!==selectedTabId||origin!==selectedOrigin){selectedTabId=panelTabId()??null;selectedOrigin=origin;ui['allowed-origins'].value=origin;}ui['selected-origin'].textContent=origin?new URL(origin).hostname:'请打开一个普通网页';ui['selected-origin'].title=origin||'不支持新标签页或浏览器内部页';ui['selected-url'].textContent=safeUrl(panelTabUrl());ui['selected-origin'].parentElement.title='当前标签 #'+String(panelTabId()??'—')+' · '+safeUrl(panelTabUrl());const displayError=state.error&&!(isDomFallback(state)&&(state.errorCode==='capture_failed'||/^CAPTURE_/.test(state.errorCode||'')));ui['worker-error'].textContent=displayError?(state.errorCode==='capture_failed'||state.captureStatus?.status==='failed'?((state.captureStatus?.error||'截图采集失败')+(state.captureStatus?.code?' ['+state.captureStatus.code+' / '+state.captureStatus.phase+']':'')+' 当前截图不可用，任务已暂停；检查页面及权限后继续。'):String(state.error)):'';ui['worker-error'].hidden=!displayError;const action=state.state==='pending_confirmation'?state.pendingAction:null,id=action?.action_id??null;if(shownActionId!==id||!action)ui['approve-consent'].checked=false;shownActionId=id;ui['approval-panel'].hidden=!action;ui['action-tool'].textContent=action?({browser_click:'点击',browser_navigate:'打开页面',browser_type:'输入文本',browser_press_key:'按键',browser_scroll:'滚动页面',browser_visual_click:'视觉定位点击'}[action.tool]||action.tool):'—';ui['action-reason'].textContent=action?String(action.reason||'请核对操作内容。'):'—';ui['action-target'].textContent=action?actionTarget(action):'—';ui['action-arguments'].textContent=action?actionArguments(action):'';ui['task-id'].textContent=state.task?.task_id||'—';ui['remote-state'].textContent=state.task?.state||'—';ui['task-result'].textContent=state.task?.outcome?.answer||'';updateTurn(state);renderProgress(state);const waiting=state.state==='waiting_user';ui['waiting-panel'].hidden=!waiting;if(waiting){const question=String(state.waitingMessage||state.task?.waiting_reason||'当前页面证据或授权不足，模型请求你先处理。请检查任务范围与网页状态。');const signature=state.task?.task_id+'|'+question;if(ui['waiting-message'].dataset.signature!==signature){ui['waiting-message'].replaceChildren(BrowserAgentMarkdown.render(question));ui['waiting-message'].dataset.signature=signature;}}renderLogs(state.log);const final=finished.has(state.state);if(final&&lastState!==state.state){ui.timeline.open=false;ui.timeline.classList.remove('is-expanded');ui.timeline.querySelector('summary').setAttribute('aria-expanded','false');}ui.timeline.hidden=state.state==='completed'||!(state.log?.length&&state.task);ui['inspect-process'].hidden=true;lastState=state.state;controls();if(switching()){ui.start.disabled=true;ui.instruction.disabled=true;}}
async function message(type,payload={}){const sequence=++requestSequence,response=await chrome.runtime.sendMessage({type,...(scopedCommands.has(type)?{expectedTabId:current.tabId}:{}),...payload});if(!response||response.ok!==true)throw Error(response?.error||'后台暂时不可用，请重新打开侧栏。');if(type!=='testModelProfile'&&response.state&&sequence>=renderedSequence){renderedSequence=sequence;render(response.state);}return response;}
async function developerBootstrap(){
  const run=async()=>{if(panelWindowId==null){const own=await chrome.windows.getCurrent();panelWindowId=own.id;}const [tab]=await chrome.tabs.query({active:true,windowId:panelWindowId});if(chrome.runtime.getURL&&tab?.url?.startsWith(chrome.runtime.getURL('')))return;if(Number.isInteger(tab?.id)){requestedTabId=tab.id;}await message('devBootstrap',{tabId:tab?.id});};
  const operation=bootstrapQueue.catch(()=>{}).then(run);bootstrapQueue=operation.catch(()=>{});return operation;
}
const allSiteOrigins=['<all_urls>'];
async function ensureHostPermission(origins){
  if(typeof chrome.permissions.contains==='function'&&await chrome.permissions.contains({origins}))return true;
  return chrome.permissions.request({origins});
}
$('open-continued-task').addEventListener('click',()=>{const linked=current.continuedTask;if(linked)void perform(()=>message('returnToContinuedTask',{taskId:linked.taskId,expectedTabId:current.tabId}));});
function renderParallelTasks(state){const continuation=$('continued-task'),linked=state.continuedTask;if(continuation){continuation.hidden=!linked;$('continued-task-label').textContent=linked?(finished.has(linked.state)?'关联任务已结束：'+(linked.answer||labels[linked.state]||linked.state):'任务正在新页面继续 · 第 '+linked.step+' 步'+(linked.label?' · '+linked.label:'')):'';}const node=$('parallel-task-status');if(!node)return;const others=(state.backgroundTasks||[]).filter(t=>t.tabId!==state.tabId&&!t.paused);node.hidden=!others.length;node.textContent=others.length?'其他标签有 '+others.length+' 个任务'+(others.some(t=>t.waitingForForeground)?'（部分等待前台截图）':'正在后台继续')+' · 各任务状态独立':'';}
function renderPopupPolicy(state){
 // 一键授权已包含弹窗放行；保留空实现避免旧调用报错。
}
async function refreshHostPermissionStatus(){
 // 全站许可状态由一键授权按钮的状态行呈现。
}
async function perform(action,success=''){if(busy)return;busy=true;controls();feedback('');try{await action();if(success)feedback(success);}catch(error){feedback(error?.message||'操作失败，请检查连接。',true);}finally{busy=false;controls();}}
ui['approve-consent'].addEventListener('change',controls);
ui.start.addEventListener('click',()=>{if(busy)return;const instruction=ui.instruction.value.trim();if(!instruction){feedback('先描述你希望完成的任务。',true);ui.instruction.focus();return;}const startMode=$('start-mode').value,website=originOf(panelTabUrl());if(!website&&startMode!=='new_tab'){feedback('请先切换到普通网站。',true);return;}const targetTabId=panelTabId();const parsed=website?new URL(website):null;const permission=parsed?ensureHostPermission([parsed.protocol+'//'+parsed.hostname+'/*']):Promise.resolve(true);void perform(async()=>{if(!await permission)throw Error('需要允许访问当前网站，才能读取页面和执行任务。');await developerBootstrap();if(panelTabId()!==targetTabId||switching()||originOf(panelTabUrl())!==website)throw Error('页面已切换，任务未启动。请在当前页面确认任务说明后重新发送。');saveTranscript();if(draftMode)turns=[];setDraftMode(false);localStartInstruction=instruction;activeTurnKey='local-'+crypto.randomUUID();turns.push({key:activeTurnKey,instruction,state:'starting',answer:''});turns=turns.slice(-12);renderTranscript();saveTranscript();ui.feedback.hidden=true;try{await message('start',{instruction,start_mode:startMode,start_url:$('start-url').value.trim(),expectedTabId:targetTabId,allowedOrigins:[website],monitorDom:ui['monitor-dom'].checked,observationMode:observationMode(current),monitorScreenshot:observationMode(current)!=='dom',captureScreenshot:observationMode(current)!=='dom'});ui.instruction.value='';tabDrafts.delete(targetTabId);}catch(error){turns=turns.filter(t=>t.key!==activeTurnKey);activeTurnKey=null;localStartInstruction='';renderTranscript();saveTranscript();throw error;}});});
ui.instruction.addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing&&event.keyCode!==229){event.preventDefault();ui.start.click();}});
for(const type of ['pause','resume','cancel'])ui[type].addEventListener('click',()=>void perform(()=>message(type)));
ui.reject.addEventListener('click',()=>void perform(()=>message('cancel')));
ui.approve.addEventListener('click',()=>{const actionId=shownActionId;if(!ui['approve-consent'].checked||!actionId||current.state!=='pending_confirmation')return;ui['approve-consent'].checked=false;void perform(()=>message('approve',{actionId}));});
animateDisclosure(ui.timeline);
ui['inspect-process'].hidden=true;

for(const button of document.querySelectorAll('[data-prompt]'))button.addEventListener('click',()=>{ui.instruction.value=button.dataset.prompt;ui.instruction.focus();});
ui.settings.querySelector('summary').addEventListener('click',event=>{event.preventDefault();if(ui.settings.open&&!ui.settings.classList.contains('closing'))closeSettings();else openSettings();});
$('settings-back').addEventListener('click',closeSettings);
document.addEventListener('keydown',event=>{if(event.key==='Escape')closeSettings();});
async function poll(){if(stopping)return;try{if(!busy)await message('getState');}catch{if(!busy)feedback('后台暂时不可用，确认按钮已禁用。请重新打开侧栏。',true);current={...current,connected:false};controls();}finally{if(!stopping)timer=setTimeout(poll,1000);}}
async function refreshIdlePage(){if(stopping)return;try{await developerBootstrap();}catch{feedback('自动连接暂不可用，请检查右上角设置。',true);}}
chrome.tabs.onActivated.addListener(info=>{if(panelWindowId==null||info.windowId===panelWindowId)void refreshIdlePage();});chrome.tabs.onUpdated.addListener((id,change,tab)=>{if(tab?.windowId===panelWindowId&&tab.active&&(change.status==='complete'||change.url))void refreshIdlePage();});
ui.instruction.addEventListener('input',saveDraft);
(function(){const el=document.getElementById('extension-id-value');if(el)el.textContent=chrome.runtime?.id||'-';const btn=document.getElementById('copy-extension-id');if(btn)btn.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(chrome.runtime?.id||'');feedback('扩展 ID 已复制');}catch{feedback('复制失败，请手动选择复制',true);}});})();
 (function(){const btn=document.getElementById('reload-extension');if(btn)btn.addEventListener('click',()=>{try{
   // 重载后自动重开侧栏：先把窗口 ID 交给 storage，worker 重启时读回并打开。
   chrome.windows.getCurrent(window=>{try{chrome.storage.local.set({reopenSidePanelWindowId:window?.id??null});}catch{}setTimeout(()=>chrome.runtime.reload(),60);});
 }catch{feedback('重载失败，请在 chrome://extensions 手动重载',true);}});})();
window.addEventListener('pagehide',()=>{for(const handle of libraryDialogTimers.values())clearTimeout(handle);stopping=true;clearTimeout(timer);clearInterval(displayTimer);clearTimeout(settingsCloseTimer);});
$('observation-mode').addEventListener('change',()=>{const mode=$('observation-mode').value;void perform(()=>message('setObservationMode',{mode}));});
document.getElementById('permission-shortcut')?.addEventListener('click',()=>{openSettings();});
// ---------- 自定义下拉：带开合动画，替代系统原生弹层 ----------
function enhanceSelect(select){
  if(!select||select.dataset.enhanced==='1')return;
  const shell=select.closest('.select-shell')||select.parentElement;
  if(!shell||shell.classList.contains('ui-select'))return;
  select.dataset.enhanced='1';select.hidden=true;select.tabIndex=-1;
  const button=document.createElement('button');
  button.type='button';button.className='ui-select';button.setAttribute('aria-haspopup','listbox');
  button.setAttribute('aria-expanded','false');button.id=select.id+'-ui';
  const label=document.createElement('span');label.className='ui-select-label';
  const chevron=document.createElement('span');chevron.className='ui-select-chevron';chevron.setAttribute('aria-hidden','true');
  button.append(label,chevron);
  const menu=document.createElement('div');menu.className='ui-select-menu';menu.setAttribute('role','listbox');menu.hidden=true;
  const sync=()=>{const option=select.options[select.selectedIndex]||select.options[0];label.textContent=option?option.textContent:'';};
  const items=()=>[...select.options].map((option,index)=>{
    const item=document.createElement('button');
    item.type='button';item.className='ui-select-item';item.setAttribute('role','option');item.dataset.index=String(index);
    item.textContent=option.textContent;
    item.addEventListener('click',()=>{if(select.value!==option.value){select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));}close(true);button.focus();});
    return item;
  });
  let outsideClose=null,escapeClose=null;
  const open=()=>{
    menu.hidden=false;menu.innerHTML='';for(const item of items())menu.appendChild(item);
    const active=select.selectedIndex;[...menu.children].forEach((item,index)=>{item.classList.toggle('active',index===active);if(index===active)item.scrollIntoView({block:'nearest'});});
    button.setAttribute('aria-expanded','true');shell.classList.add('open');
    requestAnimationFrame(()=>{menu.classList.add('open');[...menu.children].forEach((item,index)=>{item.style.transitionDelay=(40+index*30)+'ms';item.classList.add('in');});});
    outsideClose=event=>{if(!shell.contains(event.target))close();};
    escapeClose=event=>{if(event.key==='Escape'){event.stopPropagation();close(true);button.focus();}};
    document.addEventListener('pointerdown',outsideClose,true);document.addEventListener('keydown',escapeClose,true);
  };
  const close=(refocusFocus=false)=>{
    if(menu.hidden)return;
    button.setAttribute('aria-expanded','false');shell.classList.remove('open');
    menu.classList.remove('open');[...menu.children].forEach(item=>{item.style.transitionDelay='0ms';item.classList.remove('in');});
    const finish=()=>{menu.hidden=true;menu.innerHTML='';};
    menu.addEventListener('transitionend',finish,{once:true});
    setTimeout(finish,260);
    document.removeEventListener('pointerdown',outsideClose,true);document.removeEventListener('keydown',escapeClose,true);
    if(refocusFocus)button.focus();
  };
  button.addEventListener('click',()=>{if(menu.hidden)open();else close(true);});
  button.addEventListener('keydown',event=>{
    if(event.key==='ArrowDown'||event.key==='ArrowUp'||event.key==='Enter'||event.key===' '){event.preventDefault();if(menu.hidden){open();return;}
      const list=[...menu.children];const index=list.findIndex(item=>item.classList.contains('active'));
      const next=event.key==='ArrowDown'?Math.min(list.length-1,(index<0?-1:index)+1):event.key==='ArrowUp'?Math.max(0,(index<0?list.length:index)-1):index;
      if(event.key!=='Enter'&&event.key!==' '){list.forEach((item,i)=>item.classList.toggle('active',i===next));list[next]?.scrollIntoView({block:'nearest'});return;}
      if(index>=0)list[index].click();
    }});
  select.addEventListener('change',sync);
  shell.classList.add('ui-select-shell');shell.append(button,menu);sync();
}
document.querySelectorAll('.start-options select').forEach(enhanceSelect);
async function refreshGrantAllStatus(){
  const status=$('grant-all-permissions-status'),btn=$('grant-all-permissions');if(!status)return;
  let hosts=false,cs=false;
  try{hosts=typeof chrome.permissions.contains==='function'&&await chrome.permissions.contains({origins:allSiteOrigins});}catch{}
  try{cs=typeof chrome.permissions.contains==='function'&&await chrome.permissions.contains({permissions:['contentSettings']});}catch{}
  if(btn)btn.disabled=Boolean(hosts&&cs);
  status.textContent=hosts&&cs?'✓ 全部权限已授予，无需再操作。':hosts?'还差「弹窗设置」权限。':'还差「网站访问」权限。';
}
$('grant-all-permissions').addEventListener('click',()=>{
  void perform(async()=>{
    const hosts=await ensureHostPermission(allSiteOrigins);
    if(!hosts)throw Error('网站访问许可未授予；请在 Chrome 弹出的授权框中允许。');
    let cs=true;
    try{if(typeof chrome.permissions.contains==='function'&&!(await chrome.permissions.contains({permissions:['contentSettings']})))cs=await chrome.permissions.request({permissions:['contentSettings']});}catch{cs=false;}
    if(!cs)throw Error('弹窗设置权限未授予；请在 Chrome 弹出的授权框中允许。');
    await message('allowAllSitePopups');
    await refreshHostPermissionStatus();await refreshGrantAllStatus();void refreshPopupGlobalStatus();
  },'已授予全部权限：网站访问 + 全站弹窗放行。任务全程无需再确认权限。');
});
async function refreshPopupGlobalStatus(){
}
 // 全站弹窗状态已在授权时即时反馈，无需持久 UI。
// ---- 外部命令桥开关 ----
async function refreshBridgeStatus(){
  const box=$('bridge-enabled'),status=$('bridge-status');if(!box)return;
  let st=null;
  try{st=await chrome.runtime.sendMessage({type:'bridgeGetStatus'});}catch{}
  box.checked=Boolean(st?.enabled);
  if(status)status.textContent=st?.enabled?(st.connected?'✓ 已开启，插件已连上命令桥（127.0.0.1）。':'已开启；未连上命令桥——请先运行 command-bridge/启动控制台.bat。'):'开启后，本机 127.0.0.1 上的 Browser Agent 控制台可通过命令桥启动、暂停、查询任务；仅本机可连，随时可关。';
}
$('bridge-enabled')?.addEventListener('change',()=>{
  const enabled=$('bridge-enabled').checked;
  void perform(async()=>{
    await chrome.runtime.sendMessage({type:'bridgeSetConfig',enabled,port:17902});
    await refreshBridgeStatus();
  },enabled?'已开启外部命令桥；本机控制台现在可以调用插件。':'已关闭外部命令桥。');
});
setupLibrary();
render(current);
displayTimer=setInterval(()=>{if(!stopping)updateTimers();},250);
void(async()=>{try{const session=await chrome.storage.session.get(draftModeKey);draftMode=session[draftModeKey]===true;renderTranscript();await developerBootstrap();}catch{feedback('首次使用，请在右上角设置中连接服务。');}finally{void poll();}})();

$('open-dashboard').addEventListener('click',()=>{void perform(()=>message('openDashboard'));});

$('start-mode').addEventListener('change',()=>{$('start-url').hidden=$('start-mode').value!=='new_tab';applyScopeCopy();controls();});
// 操作范围切换时，同步更新输入框占位语与提示行（render 内部的占用态提示会随后覆写，此处只负责基线文案）
const scopeCopy={
 current:{placeholder:'你希望在当前网页完成什么？',hint:'当前界面操作 · 动作直接展示在这个页面，可随时切走再切回'},
 new_tab:{placeholder:'描述要在后台完成的任务，将在新页面中静默执行',hint:'后台运行 · 新开页面执行，非必要不展示操作过程'},
};
function applyScopeCopy(){
 const select=$('start-mode'),area=$('instruction'),hint=$('composer-hint');if(!select||!area)return;
 const copy=scopeCopy[select.value]||scopeCopy.current;
 area.placeholder=copy.placeholder;
 if(hint&&!hint.dataset.occupied)hint.textContent=copy.hint;
}
(function(){const select=$('start-mode');if(!select)return;select.addEventListener('change',applyScopeCopy);applyScopeCopy();})();
