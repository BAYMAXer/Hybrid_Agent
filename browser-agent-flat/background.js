/* MV3 classic service worker. The side panel must request optional host permission
 * during its connect user gesture. This worker never requests permission or runs
 * page/server-supplied JavaScript. Chrome can suspend a >30s fetch: restart always
 * disarms execution and retains the exact unacknowledged submission for resume. */
'use strict';
importScripts('action-errors.js','task-tab-scope.js','trace-store.js','task-records.js','project-records.js','agent-evidence.js','agent-contracts.js','page-observer.js','coordinate-guard.js','native-browser.js','executor.js','browser-service.js','browser-downloads.js','browser-proofs.js','browser-finish.js',
  'model-service.js','model-client.js','agent-policy.js','agent-prompts.js','image-annotator.js','agent-memory.js',
  'knowledge-provider.js','site-playbooks.js','agent-planner.js','agent-context.js','agent-loop.js','local-runtime.js','page-shim.js','skill-registry.js','skills/ilearning/complete_course.js','command-bridge.js');
const {schemas, capabilities, origin, origins, allows} = BrowserAgentExecutor;
// 启动自检：轨迹缩略图能力缺失会让 trace 报文膨胀到 MB 级、堵死消息通道
try{log('boot','trace-thumb='+(typeof globalThis.BrowserAgentImageAnnotator?.thumbnail)+' annotate='+(typeof globalThis.BrowserAgentImageAnnotator?.annotate));}catch(_){}
const authHeaders=credential=>credential?{Authorization:'Bearer '+credential}:{};
const DEFAULT_SERVER = BrowserAgentLocal.LOCAL;
const localRuntime=new BrowserAgentLocal.Runtime({storage:BrowserAgentProjectLogs.runtimeStorage(chrome.storage.session),knowledgeProvider:new BrowserAgentKnowledge.NavKnowledgeProvider({url:chrome.runtime.getURL('knowledge/w3_navigation_flat.json')}),emit:(stage,label)=>{progress(stage,label);log('model',label);},keepAlive:()=>chrome.runtime.getPlatformInfo()});
const taskRecords=new BrowserAgentProjectLogs.Records();
const persistedTerminals=new Map();
const projectContextSignature=context=>JSON.stringify(Object.fromEntries(['task','state','tabId','originTabId','tabUrl','log','ledger','downloads','timing','error'].map(key=>[key,context[key]])));
async function persistProjectContext(context){
 if(!context?.task?.task_id||context.task.archived)return;
 persistedTerminals.delete(context.task.task_id);
 await taskRecords.save(context);
 if(['completed','failed','cancelled'].includes(context.task.state))persistedTerminals.set(context.task.task_id,projectContextSignature(context));
}
async function flushProjectContexts(){
 const contexts=new Map(Object.values(tabContexts).filter(c=>c?.task?.task_id).map(c=>[c.task.task_id,c]));
 if(s?.task?.task_id)contexts.set(s.task.task_id,s);
 for(const context of contexts.values())await persistProjectContext(clone(context));
}
const STORE = 'browserAgentSessionV1';
// storage.session 在扩展被重载/浏览器重启后会被清空，而 storage.local 会落盘；
// 两者对不上时就能断定「后台重启 + 状态丢失」，否则永远只能猜（55e4cf86 就是这样）。
const ACTIVE_MARKER = 'browserAgentActiveTaskV1';
let saveMarker = null;
const POPUP_ORIGINS_KEY = 'browserAgentPopupOrigins';
const MODEL_PROFILES_KEY='browserAgentModelProfilesV1';
const modelProfileCache=new Map();
function modelFailure(){return Object.assign(Error('Model configuration request rejected'),{uiCode:'MODEL_SETTINGS_FAILED'});}
function modelEndpoint(value){
 if(typeof value!=='string'||value.length>2048)throw modelFailure();let u;try{u=new URL(value);}catch{throw modelFailure();}
 if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.search||u.hash)throw modelFailure();return u.href.replace(/\/$/,'');
}
function validateModelRoles(roles){
 if(!roles||typeof roles!=='object'||Array.isArray(roles)||Object.keys(roles).some(k=>!['decision','verification','grounding'].includes(k)))throw modelFailure();
 const clean={};for(const [role,r]of Object.entries(roles)){
  if(!r||typeof r!=='object'||Array.isArray(r)||Object.keys(r).some(k=>!['mode','endpoint','model','api_key','clear_key','protocol','selection_policy','headers','path_mode'].includes(k)))throw modelFailure();
  const fallback=role==='grounding'?'dom':'default';if(!['custom',fallback].includes(r.mode))throw modelFailure();
  if(r.mode!== 'custom'){clean[role]={mode:fallback};continue;}
  if(typeof r.model!=='string'||!r.model.trim()||r.model.length>256||/[\r\n]/.test(r.model))throw modelFailure();
  if(r.protocol!==undefined&&!['openai','systemone','responses','anthropic'].includes(r.protocol))throw modelFailure();
  if(r.protocol==='systemone'&&role!=='verification')throw modelFailure();
  if(r.path_mode!==undefined&&!['exact','base'].includes(r.path_mode))throw modelFailure();
  let headers;if(r.headers!==undefined){
   if(!r.headers||typeof r.headers!=='object'||Array.isArray(r.headers)||Object.keys(r.headers).length>20)throw modelFailure();
   headers={};
   for(const [name,value]of Object.entries(r.headers)){
    if(!/^[A-Za-z0-9-]{1,64}$/.test(name)||/^(content-length|host|connection|transfer-encoding)$/i.test(name))throw modelFailure();
    if(typeof value!=='string'||!value||value.length>2048||/[\r\n]/.test(value))throw modelFailure();
    headers[name]=value;
   }
  }
  const item={mode:'custom',endpoint:modelEndpoint(r.endpoint),model:r.model.trim(),...(r.protocol?{protocol:r.protocol}:{}),...(r.path_mode?{path_mode:r.path_mode}:{}),...(headers?{headers}:{})};
  if(role==='verification'){if(r.selection_policy!==undefined&&!['maximum_probability','threshold'].includes(r.selection_policy))throw modelFailure();item.selection_policy=r.selection_policy||'maximum_probability';}
  if(r.api_key!==undefined){if(typeof r.api_key!=='string'||r.api_key.length>8192||/[\r\n]/.test(r.api_key))throw modelFailure();if(r.api_key)item.api_key=r.api_key;}
  if(r.clear_key!==undefined&&typeof r.clear_key!=='boolean')throw modelFailure();if(r.clear_key)item.clear_key=true;clean[role]=item;
 }return clean;
}
function sanitizeModelProfiles(body){
 if(!body||typeof body!=='object'||!body.roles)throw modelFailure();const roles={};
 for(const role of ['decision','verification','grounding']){const r=body.roles[role];if(!r||!['custom',role==='grounding'?'dom':'default'].includes(r.mode))throw modelFailure();roles[role]={mode:r.mode,protocol:r.protocol||'openai',endpoint:r.endpoint?modelEndpoint(r.endpoint):'',model:typeof r.model==='string'?r.model.slice(0,256):'',has_key:r.has_key===true,is_default:r.is_default!==false,...(role==='verification'?{selection_policy:r.selection_policy||'maximum_probability'}:{})};}
 const result={revision:Number.isSafeInteger(body.revision)?body.revision:0,roles,storage:body.storage||'server-memory',applies_to:'new-tasks',defaults:body.defaults&&typeof body.defaults==='object'?body.defaults:null};
 for(const k of ['grounding_semantics','verification_semantics'])if(typeof body[k]==='string')result[k]=body[k].slice(0,600);return result;
}
async function modelRequest(path,body,timeout=30000){
 const server=s.server,credential=token;
 if(server===BrowserAgentLocal.LOCAL){if(path==='/extension/models')return localRuntime.publicProfiles(await localRuntime.profiles(body?.roles));if(path==='/extension/grounding')return localRuntime.grounding(body);throw modelFailure();}
 try{
  if(body?.roles){body=clone(body);for(const r of Object.values(body.roles)){if(r.protocol==='systemone')throw modelFailure();delete r.protocol;}}
  const response=await fetch(server+path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json',...authHeaders(credential)},...(body===undefined?{}:{body:JSON.stringify(body)}),credentials:'omit',redirect:'error',cache:'no-store',signal:AbortSignal.timeout(timeout)});
  if(!response.ok)throw modelFailure();return await response.json();
 }catch{throw modelFailure();}
}
async function storedModelProfiles(){const value=(await chrome.storage.local.get(MODEL_PROFILES_KEY))[MODEL_PROFILES_KEY];return value&&typeof value==='object'&&!Array.isArray(value)?value:{};}
async function ensureModelProfiles(){
 if(s.server===BrowserAgentLocal.LOCAL){const result=sanitizeModelProfiles(await modelRequest('/extension/models'));modelProfileCache.set(s.server,result);return result;}
 const all=await storedModelProfiles(),saved=all[s.server];if(saved?.roles){const raw=validateModelRoles(saved.roles),answer=sanitizeModelProfiles(await modelRequest('/extension/models',{roles:raw}));modelProfileCache.set(s.server,answer);return answer;}return modelProfileCache.get(s.server)||null;
}
async function readModelProfiles(){const restored=await ensureModelProfiles();if(restored)return restored;const answer=sanitizeModelProfiles(await modelRequest('/extension/models'));modelProfileCache.set(s.server,answer);return answer;}
async function writeModelProfiles(incoming,reset=false){
 if(reset&&s.server===BrowserAgentLocal.LOCAL)await chrome.storage.local.remove('browserAgentLocalModelsV1');
 const roles=validateModelRoles(incoming),all=await storedModelProfiles(),previous=all[s.server]?.roles||{},merged={...previous};
 for(const [role,r]of Object.entries(roles)){merged[role]=r.mode==='custom'?BrowserAgentLocal.mergeProfileKey(previous[role],r):{...r};}
 const answer=sanitizeModelProfiles(await modelRequest('/extension/models',{roles:validateModelRoles(merged)}));
 if(reset)delete all[s.server];else{const persisted=clone(merged);for(const r of Object.values(persisted))delete r.clear_key;all[s.server]={roles:persisted};}
 await chrome.storage.local.set({[MODEL_PROFILES_KEY]:all});modelProfileCache.set(s.server,answer);return answer;
}
async function verifyModelGrounding(action){
 if(!action.tool.startsWith('browser_visual_')&&(!s.modelGroundingCheckEnabled||!['browser_click','browser_type'].includes(action.tool)))return;
 const shortId=value=>String(value||'无').slice(0,8);
 // 正常流程用提交时记下的观察帧；续接/取消重放才退回 lastSubmission。两者都对不上
 // 说明这个动作不是从当前这帧观察得出的——那是「重新观察」的信号，不是让人工介入的信号。
 const full=s.lastSubmission?.arguments?.observation||null;
 const stub=s.lastSubmittedObservation||null;
 const frame=[full,stub].find(item=>item&&item.snapshot_id===action.observation_id)||null;
 const reject=detail=>Object.assign(Error('Grounding was not verified：'+detail),{code:'GROUNDING_NOT_VERIFIED',dispatched:false});
 if(!frame)throw reject('动作来自 '+shortId(action.observation_id)+'，可用观察帧是 '+shortId(full?.snapshot_id||stub?.snapshot_id));
 if(action.tool.startsWith('browser_visual_')&&frame!==full)throw reject('视觉动作缺少提交时的完整观察帧');
 const observation=frame===full?full:{snapshot_id:action.observation_id,url:frame.url||s.tabUrl};
 try{const answer=await modelRequest('/extension/grounding',{task_id:s.task.task_id,action_id:action.action_id,observation},115000);if(answer?.mode==='model'&&answer.status==='rejected'&&answer.matched===false){log('grounding','定位模型拒绝目标：'+String(answer.reason||'语义目标不匹配').slice(0,500));throw Object.assign(Error('Grounding rejected target'),{code:'GROUNDING_REJECTED',dispatched:false,reason:String(answer.reason||'').slice(0,500)});}if(answer?.mode!=='model'||answer.status!=='matched'||answer.matched!==true){log('grounding','定位模型未确认目标；未点击。');throw reject('定位服务返回 mode='+String(answer?.mode)+' status='+String(answer?.status)+' matched='+String(answer?.matched));}if(action.tool.startsWith('browser_visual_')){const p=answer.point,v=observation.viewport;if(!p||!v||!observation.screenshot||answer.coordinate_space!=='normalized_1000'||![p.x,p.y,v.width,v.height].every(Number.isFinite)||p.x<0||p.x>1000||p.y<0||p.y>1000||v.width<=0||v.height<=0)throw reject('视觉坐标不完整');executor.visualPoint={action_id:action.action_id,snapshot_id:action.observation_id,x:Math.min(v.width-1,p.x*v.width/1000),y:Math.min(v.height-1,p.y*v.height/1000)};s.grounding={...executor.visualPoint,method:'qwen_visual',coordinate_space:'viewport_css_pixels'};}}catch(cause){if(['GROUNDING_NOT_VERIFIED','GROUNDING_REJECTED'].includes(cause?.code))throw cause;log('grounding','定位模型调用失败：'+String(cause?.safeCode||cause?.modelCode||cause?.code||cause?.message||'未知原因').slice(0,300));throw Object.assign(Error('Grounding request unavailable'),{code:'GROUNDING_SERVICE_UNAVAILABLE',dispatched:false});}
}
const terminal = new Set(['completed', 'failed', 'cancelled']);
const mutating = new Set(['browser_navigate','browser_click','browser_type','browser_insert_text','browser_press_key','browser_scroll','browser_visual_click',
 'browser_select','browser_hover','browser_double_click','browser_visual_type','browser_visual_hover','browser_visual_double_click',
 'browser_back','browser_forward','browser_reload','browser_new_tab','browser_switch_tab','browser_close_tab']);
let executor = new BrowserAgentBrowser.BrowserService();
const tabExecutors=new Map();let viewTabId=null,lastScheduledTab=null;
let panelTabId=null,panelTabUrl='',panelTabTitle='',panelWindowId=null;
const panelTargetCommands=new Set(['start','newTask','authorize']);
async function updatePanelIdentity(tabId){
 if(!Number.isInteger(tabId))return;let tab;try{tab=await chrome.tabs.get(tabId);}catch{return;}
 panelTabId=tab.id;panelTabUrl=tab.url||'';panelTabTitle=tab.title||'';panelWindowId=tab.windowId??null;
 const context=tab.id===s.tabId?s:tabContexts[String(tab.id)];if(context?.backgroundWaiting){context.backgroundWaiting=false;context.progress={stage:'observing',label:'目标标签回到前台，继续任务',detail:'任务会话保持不变。',at:new Date().toISOString()};}
 if(viewTabId===null&&!selectedContext()?.task)await switchTabContext(tab.id);
 await save();publish();schedule();
}
async function validatePanelTarget(message){
 const target=message.expectedTabId??panelTabId;
 if(!Number.isInteger(target)||target!==panelTabId)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
 const tab=await chrome.tabs.get(target);
 if(tab.active===false||tab.windowId!==panelWindowId||tab.url!==panelTabUrl)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
 return target;
}
const idleWaiters=[];
let s, token = '', commandQueue = Promise.resolve(), storageQueue = Promise.resolve();
let busy = false, timer = null, generation = 0;
let tabContexts = {}, pendingTabId = null, switchingTab = false, cancellationBusy = false;
const contextKeys=['initialNavigationRetries','modelGroundingCheckEnabled','continuationTabId','continuedTaskId','floatingPosition','originTabId','backgroundWaiting','tabId','tabUrl','task','pendingAction','state','log','error','errorCode','errorPhase','paused','allowedOrigins','ledger','request','submission','lastSubmission','lastSubmittedObservation','result','cancelRequested','cancelTaskId','resumeRequest','autoCount','recovered','progress','instruction','monitorDom','monitorScreenshot','monitorStatus','timing','recoveryCount','waitingMessage','captureStatus','approvedAction','downloads','grounding','downloadOutbox','downloadAcks','downloadReconciliation','downloadHold','downloadDiagnostics','downloadRecoveryAttempted','downloadBaselineIds'];
let causalTabWindow=null;
contextKeys.push('taskTabIds','taskWindowId','startMode','allowBlankStart');
const captureUnavailable=new Map();
let progressPollBusy=false, lastProgressPoll=0, progressCursor=0, progressTask=null;
const clone = value => JSON.parse(JSON.stringify(value));
const uid = () => crypto.randomUUID();
function initial() {
  return {modelGroundingCheckEnabled:false,connected:false,server:DEFAULT_SERVER,continuationTabId:null,continuedTaskId:null,floatingPosition:null,originTabId:null,backgroundWaiting:false,tabId:null,tabUrl:'',task:null,state:'disconnected',pendingAction:null,
    log:[],error:null,errorCode:null,errorPhase:null,paused:true,allowedOrigins:[],sessionId:uid(),tabSessions:{},ledger:{},
    request:null,submission:null,lastSubmission:null,lastSubmittedObservation:null,result:null,cancelRequested:false,cancelTaskId:null,
    resumeRequest:null,autoCount:0,recovered:false,progress:null,instruction:'',monitorDom:true,monitorScreenshot:true,monitorStatus:null,timing:null,waitingMessage:'',captureStatus:null,grounding:null,downloads:[],downloadOutbox:null,downloadAcks:[],downloadReconciliation:null,downloadHold:false,downloadDiagnostics:null,downloadRecoveryAttempted:false,downloadBaselineIds:null,popupPolicy:{status:'not_granted'},permissionMode:'auto',observationMode:'auto'};
}
// 静默暂停是排查黑洞：任务被暂停、技能下一跳 check() 抛 SKILL_DISARMED，
// 记录里只剩「技能执行中任务被暂停」，看不出谁暂停的（4cb43f35）。所有暂停都要走这里。
function notePause(code, message, context) {
  const c=context||s;c.paused=true;c.approvedAction=null;
  if(!c.cancelRequested)c.state='paused';
  c.errorCode=code;c.error=message;c.pauseReason=message;
  if(c===s){log('pause',message);return;}
  if(Array.isArray(c.log)){c.log.push({time:new Date().toISOString(),kind:'pause',message});c.log=c.log.slice(-100);}
}
function log(kind, message) { s.log.push({time:new Date().toISOString(),kind,message}); s.log=s.log.slice(-100); try{BrowserAgentBridge?.notify('log',{kind,message:String(message).slice(0,600)});}catch(_){} }
function interruptLocal(cancel=false){
 if(s.server!==BrowserAgentLocal.LOCAL)return;
 const taskId=s.task?.task_id,actionId=s.pendingAction?.action_id||s.task?.pending_action?.action_id;
 const journal=actionId?s.ledger[actionId]:null;
 const receipt=s.result||(journal?{action_id:actionId,status:journal.status==='executing'?'uncertain':journal.status}:undefined);
 localRuntime.interrupt(taskId,{cancel,receipt});
 if(s.request?.tool==='browser_task_create')localRuntime.interruptCreation(s.request.arguments.idempotency_key,{cancel});
 if(taskId&&localRuntime.tasks[taskId])s.task=localRuntime.public(localRuntime.tasks[taskId]);
}
function selectedContext(){if(viewTabId===null||viewTabId===s.tabId)return s;const base=initial(),saved=tabContexts[String(viewTabId)]||{};return {...s,...Object.fromEntries(contextKeys.map(key=>[key,Object.hasOwn(saved,key)?saved[key]:base[key]])),tabId:viewTabId};}
function rememberContext(){if(Number.isInteger(s.tabId)){tabContexts[String(s.tabId)]=Object.fromEntries(contextKeys.map(key=>[key,s[key]===undefined?null:clone(s[key])]));tabContexts[String(s.tabId)].lastSubmission=null;}}
function useExecutor(tabId){if(!tabExecutors.has(tabId)){const e=new BrowserAgentBrowser.BrowserService();e.allowBackground=true;e.check=()=>{if(!s||s.tabId!==tabId||s.paused||s.cancelRequested||!s.connected||(!e.skillExecution&&(localRuntime.tasks[s.task?.task_id]?.deadline||Infinity)<=Date.now())||e.executionGeneration!=null&&e.executionGeneration!==generation)throw Error('Local execution is disarmed.');};tabExecutors.set(tabId,e);}executor=tabExecutors.get(tabId);}
function activateContext(tabId){if(tabId===s.tabId){useExecutor(tabId);return;}rememberContext();const base=initial(),saved=tabContexts[String(tabId)];for(const key of contextKeys)s[key]=saved&&Object.hasOwn(saved,key)?clone(saved[key]):base[key];s.tabId=tabId;useExecutor(tabId);}
function runnable(c){return c&&!c.paused&&!c.cancelRequested&&!c.downloadHold&&!c.backgroundWaiting&&c.state!=='pending_confirmation'&&!terminal.has(c.state)&&(c.task||c.request||c.submission||c.resumeRequest);}
function nextRunnable(){rememberContext();const ids=Object.keys(tabContexts).map(Number).filter(id=>runnable(id===s.tabId?s:tabContexts[String(id)]));if(!ids.length)return null;const at=ids.indexOf(lastScheduledTab);return ids[(at+1)%ids.length];}
async function waitForIdle(){if(!busy&&!cancellationBusy)return;await new Promise(resolve=>idleWaiters.push(resolve));}
function publicState() {
  const context=selectedContext(),value = clone({...s,...context});
  // Journal payloads, observations and credentials are never sent to UI broadcasts.
  for (const key of ['tabSessions','sessionId','request','submission','lastSubmission','result','resumeRequest','downloadOutbox','downloadAcks','downloadBaselineIds']) delete value[key];
  value.ledger = Object.fromEntries(Object.entries(context.ledger||{}).map(([id,e])=>[id,{status:e.status,tool:e.action?.tool,time:e.time,target:e.action?.arguments?.target||null,reason:String(e.action?.reason||'').slice(0,160)}]));
  value.page_url = context.tabUrl||s.tabUrl||(context.task?.before?.url)||null;
  value.observationMode=context.observationMode||s.observationMode;
  value.actualObservationMode=context.captureStatus?.observationMode||null;
  value.projectLogs=taskRecords.status;
  value.clientBuild={version:chrome.runtime.getManifest?.().version||'unknown',adapter:'dom-layout-grounding-v2'};
  value.switchingTabId = null;
  value.switchingTab = false;
  value.hasUnacknowledgedSubmission = !!context.submission;
  value.hasUnacknowledgedRequest = !!context.request;
  value.hasDownloadOutbox = !!context.downloadOutbox;
  value.requiresManualResume = context.paused;
  value.downloads = currentDownloadReceipts(context);
  const summaries=new Map();for(const c of [...Object.values(tabContexts),s])if(c?.task&&!terminal.has(c.task.state)&&Number.isInteger(c.tabId))summaries.set(c.tabId,{tabId:c.tabId,taskId:c.task.task_id,state:c.state,paused:!!c.paused,waitingForForeground:!!c.backgroundWaiting,step:c.task.step||0,label:c.progress?.label||''});
  value.continuedTask=null;
  if(context.continuedTaskId){const linked=[s,...Object.values(tabContexts)].find(c=>c.task?.task_id===context.continuedTaskId&&c.tabId!==context.tabId);if(linked)value.continuedTask={taskId:linked.task.task_id,tabId:linked.tabId,state:linked.state,step:linked.task.step||0,label:linked.progress?.label||'',answer:terminal.has(linked.state)?linked.task.outcome?.answer||'':''};}
  value.backgroundTasks=[...summaries.values()];value.activeTaskCount=value.backgroundTasks.filter(c=>!c.paused).length;
  value.panelTabId=panelTabId;value.panelTabUrl=panelTabUrl;value.panelTabTitle=panelTabTitle;value.panelWindowId=panelWindowId;
  const taskViews=new Map();for(const c of [...Object.values(tabContexts),s])if(c?.task&&Number.isInteger(c.tabId))taskViews.set(c.task.task_id,{taskId:c.task.task_id,tabId:c.tabId,instruction:c.instruction||c.task.instruction||'',state:c.state,step:c.task.step||0,paused:!!c.paused,label:c.progress?.label||''});value.tasks=[...taskViews.values()];
  value.downloadAssurance = 'client-reported chrome.downloads receipts; temporal attribution is not definitive, no independent filesystem attestation';
  value.workerLifetimeWarning = 'Chrome may suspend a long decision request. Resume manually; retained submissions are retried without replaying actions.';
  return value;
}
function popupFailure(code){return Object.assign(Error('Popup permission operation rejected'),{uiCode:code});}
async function hasPopupPermission(){
  if(!chrome.contentSettings?.popups||!chrome.permissions?.contains)return false;
  try{return await chrome.permissions.contains({permissions:['contentSettings']});}catch{return false;}
}
async function popupTaskOrigin(){
  if(!Number.isInteger(s.tabId))throw popupFailure('TAB_MISSING');
  let selected;try{selected=origin(s.tabUrl);}catch{throw popupFailure('TAB_UNSUPPORTED');}
  if(!/^https?:\/\//.test(selected))throw popupFailure('TAB_UNSUPPORTED');
  const tab=await chrome.tabs.get(s.tabId);
  let live;try{live=origin(tab.url);}catch{throw popupFailure('TAB_UNSUPPORTED');}
  if(live!==selected)throw popupFailure('TAB_CONTEXT_CHANGED');
  if(s.task&&!terminal.has(s.task.state)&&!allows(s.allowedOrigins,selected))throw popupFailure('POPUP_ORIGIN_NOT_AUTHORIZED');
  return selected;
}
async function refreshPopupPolicy(){
  if(!await hasPopupPermission()){s.popupPolicy={status:'not_granted'};return;}
  let selected;try{selected=await popupTaskOrigin();}catch{s.popupPolicy={status:'error'};return;}
  try{
    const effective=await chrome.contentSettings.popups.get({primaryUrl:selected+'/'});
    s.popupPolicy={status:effective.setting==='allow'?'allowed':'blocked',origin:selected};
  }catch{s.popupPolicy={status:'error',origin:selected};}
}
async function allowCurrentSitePopups(){
  if(!await hasPopupPermission()){s.popupPolicy={status:'not_granted'};throw popupFailure('POPUP_PERMISSION_REQUIRED');}
  const selected=await popupTaskOrigin();
  try{await chrome.contentSettings.popups.set({primaryPattern:selected+'/*',setting:'allow',scope:'regular'});}
  catch{s.popupPolicy={status:'error',origin:selected};throw popupFailure('POPUP_POLICY_BLOCKED');}
  // Chrome rules are persistent in regular scope, not an expiring task grant.
  const stored=(await chrome.storage.local.get(POPUP_ORIGINS_KEY))[POPUP_ORIGINS_KEY];
  const registry=Array.isArray(stored)?stored.filter(value=>{try{return origin(value)===value;}catch{return false;}}):[];
  await chrome.storage.local.set({[POPUP_ORIGINS_KEY]:[...new Set([...registry,selected])]});
  await refreshPopupPolicy();await commit();
  if(s.popupPolicy.status!=='allowed')throw popupFailure('POPUP_POLICY_BLOCKED');
  log('permission','当前站点弹窗已允许；不会重新点击或重放动作。');
}
async function resetSitePopupPermissions(){
  if(!await hasPopupPermission()){s.popupPolicy={status:'not_granted'};throw popupFailure('POPUP_PERMISSION_REQUIRED');}
  // ContentSetting.clear removes rules created by THIS extension only.
  try{await chrome.contentSettings.popups.clear({scope:'regular'});}
  catch{s.popupPolicy={status:'error'};throw popupFailure('POPUP_POLICY_BLOCKED');}
  await chrome.storage.local.remove(POPUP_ORIGINS_KEY);
  await refreshPopupPolicy();log('permission','已撤销本插件设置的站点弹窗规则；不会修改用户或其他扩展的规则。');
}
async function popupsGlobalAllowed(){
  if(!await hasPopupPermission())return false;
  try{
    for(const probe of ['http://example.com/','https://example.com/']){
      const effective=await chrome.contentSettings.popups.get({primaryUrl:probe});
      if(effective.setting!=='allow')return false;
    }
    return true;
  }catch{return false;}
}
async function allowAllSitePopups(){
  if(!await hasPopupPermission()){s.popupPolicy={status:'not_granted'};throw popupFailure('POPUP_PERMISSION_REQUIRED');}
  try{
    await chrome.contentSettings.popups.set({primaryPattern:'http://*/*',setting:'allow',scope:'regular'});
    await chrome.contentSettings.popups.set({primaryPattern:'https://*/*',setting:'allow',scope:'regular'});
  }catch{s.popupPolicy={status:'error'};throw popupFailure('POPUP_POLICY_BLOCKED');}
  await refreshPopupPolicy();log('permission','已允许所有 http/https 网站的弹窗（本插件规则）；任务授权范围不变，可用撤销按钮移除。');
}
function save() {
  if(Number.isInteger(s.tabId)){tabContexts[String(s.tabId)]=Object.fromEntries(contextKeys.map(key=>[key,s[key]===undefined?null:clone(s[key])]));tabContexts[String(s.tabId)].lastSubmission=null;}
  const value = clone(s), credential = token, contexts=clone(tabContexts);
  // An unacknowledged terminal snapshot remains a session outbox until disk save succeeds.
  const compact=c=>terminal.has(c?.task?.state)&&!c.task.archived&&persistedTerminals.get(c.task.task_id)!==projectContextSignature(c)?clone(c):BrowserAgentProjectLogs.sessionContext(c);
  const sessionState=()=>({state:compact(s),token:credential,tabContexts:Object.fromEntries(Object.entries(tabContexts).map(([id,c])=>[id,compact(c)])),viewTabId,panelIdentity:{panelTabId,panelTabUrl,panelTabTitle,panelWindowId},downloadWindows:clone(downloadWindows)});
  const op = storageQueue.then(async()=>{await chrome.storage.session.set({[STORE]:{state:value,token:credential,tabContexts:contexts,viewTabId,panelIdentity:{panelTabId,panelTabUrl,panelTabTitle,panelWindowId},downloadWindows:clone(downloadWindows)}});
   try{await persistProjectContext(value);await chrome.storage.session.set({[STORE]:sessionState()});
    const liveTask=value.task&&!terminal.has(value.task.state)?value.task.task_id:null;
    if(liveTask&&(!saveMarker||saveMarker.id!==liveTask||Date.now()-saveMarker.at>60000)){
      saveMarker={id:liveTask,at:Date.now()};
      void chrome.storage.local.set({[ACTIVE_MARKER]:{task_id:liveTask,url:String(value.tabUrl||'').slice(0,200),at:new Date().toISOString()}}).catch(()=>{});
    }else if(!liveTask&&saveMarker){saveMarker=null;void chrome.storage.local.remove(ACTIVE_MARKER).catch(()=>{});}
   }
   catch(error){taskRecords.client.state={...taskRecords.client.state,status:'unavailable',message:'写入项目日志失败；已暂停任务，防止执行过程丢失。'};
    const current=s.task?.task_id===value.task?.task_id?s:Object.values(tabContexts).find(c=>c.task?.task_id===value.task?.task_id);
    if(current&&!terminal.has(current.task?.state)){if(current===s){generation++;interruptLocal();}else localRuntime.interrupt(current.task.task_id,{receipt:current.result});notePause('PROJECT_LOG_WRITE_FAILED',taskRecords.status.message,current);}
    await localRuntime.save();await chrome.storage.session.set({[STORE]:sessionState()});publish();
    // 写失败时暂停原因只在内存里：若 native host 几分钟后才被 Chrome 重新拉起，
    // 这条原因就永远进不了记录，外部看起来就是「记录停在某一秒、没人知道为什么」
    // （e5c435f3 停在 20:40:36，host 直到 20:46:57 才回来）。这里补几次延迟重写。
    let flushTries=0;
    const retryFlush=()=>{if(flushTries>=6)return;flushTries++;void flushProjectContexts().catch(()=>{setTimeout(retryFlush,10000);});};
    setTimeout(retryFlush,10000);}});
  storageQueue = op.catch(()=>{});
  return op;
}
const floatingSignatures=new Map(),floatingEpochs=new Map();
async function removeFloatingCard(tabId,taskId){floatingEpochs.set(tabId,(floatingEpochs.get(tabId)||0)+1);floatingSignatures.delete(tabId);try{await chrome.tabs.sendMessage(tabId,{type:'browserAgentFloatingRemove',taskId});}catch{}}
async function syncFloatingCard(context){
 if(context?.task?.task_id&&Number.isInteger(context.tabId))await removeFloatingCard(context.tabId,context.task.task_id);
}
let __bridgeLastStateSig='';
function publish() { syncTiming();void syncFloatingCard(clone(s));try { Promise.resolve(chrome.runtime.sendMessage({type:'state',...publicState()})).catch(()=>{}); } catch (_) {} try{const __sig=[s.state,s.task?.step,s.task?.task_id,s.progress?.stage,s.progress?.label,s.error?'E':''].join('|');if(__sig!==__bridgeLastStateSig){__bridgeLastStateSig=__sig;BrowserAgentBridge?.notify('state',{state:s.state,task_id:s.task?.task_id,step:s.task?.step,instruction:s.instruction,progress:s.progress,error:s.error,downloads:(s.downloads||[]).length});}}catch(_){} }
function syncTiming(){
  const timing=s.timing;if(!timing)return;
  const active=!s.paused&&!s.cancelRequested&&!terminal.has(s.state)&&s.state!=='pending_confirmation';
  if(active&&timing.activeSince==null)timing.activeSince=Date.now();
  if(!active&&timing.activeSince!=null){timing.activeMs+=Math.max(0,Date.now()-timing.activeSince);timing.activeSince=null;}
  if(terminal.has(s.state)&&!timing.endedAt)timing.endedAt=Date.now();
}
async function commit() { syncTiming();if(s.paused||terminal.has(s.state)){await executor.detachNativeSession();if(s.server===BrowserAgentLocal.LOCAL)await localRuntime.save();}await save(); publish(); }
function progress(stage,label,detail='') {
  if(s.progress?.stage===stage&&s.progress?.label===label&&s.progress?.detail===detail)return;
  s.progress={stage,label,detail,at:new Date().toISOString()};publish();
}
async function refreshRemoteProgress() {
  if(s?.server===BrowserAgentLocal.LOCAL)return;
  if(progressPollBusy||!s?.connected||!s.task?.task_id||s.paused||terminal.has(s.task.state)||Date.now()-lastProgressPoll<1500)return;
  progressPollBusy=true;lastProgressPoll=Date.now();
  const taskId=s.task.task_id;
  if(progressTask!==taskId){progressTask=taskId;progressCursor=0;}
  try{
    const response=await fetch(s.server+'/monitor/api/events?task_id='+encodeURIComponent(taskId)+'&limit=200&after_id='+progressCursor,{headers:authHeaders(token),credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(4000)});
    if(!response.ok)return;
    const data=await response.json();if(s.task?.task_id!==taskId||s.paused||terminal.has(s.state))return;
    progressCursor=data.next_after_id||progressCursor;
    const events=(data.items||[]).filter(e=>['model_decide','model_verify','model_format_retry','model_http'].includes(e.kind)).sort((a,b)=>a.id-b.id);
    const event=events[events.length-1];if(!event||s.state==='pending_confirmation'||s.state==='executing')return;
    const verify=events.filter(e=>e.kind==='model_verify').at(-1);
    if(verify?.stage==='start'&&event.stage!=='error')progress('verifying','正在独立核查结果','核对当前观察与任务要求');
    else if(event.kind==='model_format_retry')progress('planning','正在校正模型输出格式','仅一次格式重试，不重复网页动作');
    else if(event.stage==='start')progress('planning','模型正在分析页面','等待结构化决策');
  }catch(_){}finally{progressPollBusy=false;}
}
/* Chrome download receipts are delivered independently of DOM/screenshot recovery.
 * Private request URLs live only in trusted session storage, never public diagnostics. */
let downloadWindows = [], downloadRefreshBusy = false, downloadOutboxBusy = false;
const safeBaseName = value => String(value || '').split(/[\\/]/).pop().slice(0, 240);
function downloadContext(taskId) {if(s?.task?.task_id===taskId)return s;return Object.values(tabContexts).find(c=>c.task?.task_id===taskId);}
function downloadContexts(){const found=new Map();for(const context of [s,...Object.values(tabContexts)])if(context?.task?.task_id&&!found.has(context.task.task_id))found.set(context.task.task_id,context);return [...found.values()];}
function matchesExpectedDownloadName(actual,expected){
  return BrowserAgentDownloads.matchesName(actual,expected);
}
function normalizedDownloadReferrer(value){try{const url=new URL(value);if(!['http:','https:'].includes(url.protocol)||url.username||url.password)return null;url.hash='';return url.href;}catch{return null;}}
function matchesDownloadReferrer(item,scope){const actual=normalizedDownloadReferrer(item.referrer),expected=normalizedDownloadReferrer(scope.pageUrl);return !!actual&&actual===expected;}
function scopedEventSource(item,scope){
  const url=String(item.url||item.finalUrl||'');
  if(url.startsWith('blob:')){try{if(!allows(scope.allowed,url.slice(5)))return false;}catch{return false;}}
  if(item.referrer&&!matchesDownloadReferrer(item,scope))return false;
  if(matchesDownloadReferrer(item,scope)){try{return allows(scope.allowed,item.referrer);}catch{return false;}}
  try{return allows(scope.allowed,url.startsWith('blob:')?url.slice(5):url);}catch{return false;}
}
function diagnostic(context,reason,item,note){
  const windows=downloadWindows.filter(w=>w.taskId===context.task?.task_id&&w.explicit);
  context.downloadDiagnostics={reason,filename:safeBaseName(item?.filename),state:item?.state||'unknown',at:new Date().toISOString(),expected_filenames:[...new Set(windows.flatMap(w=>w.filenames||[]).map(safeBaseName))].slice(0,4),scoped_window_count:windows.length,has_source_referrer:Boolean(item?.referrer),completed_candidate:item?.state==='complete'};
  // 归因结论必须进任务日志：否则「文件已落盘、回执被丢弃」在记录里完全看不到，只能靠翻
  // Chrome 下载库反推。reference 里的 code 就是 log 里的原因码。
  const labels={MATCHED:'下载回执已归因',MULTIPLE_SCOPES:'同一时刻有多个窗口可归属（跨任务，已放弃）',NO_TAB_PROVENANCE:'下载没有可归因的窗口或来源页',NO_WINDOW:'下载已落盘，但当时没有任何动作窗口可归因',DOWNLOAD_CANDIDATE_WAITING:'检测到候选下载，等待完成后核对',AMBIGUOUS_DOWNLOAD_INTENT:'候选下载的窗口跨任务',REDOWNLOAD_DIRECT:'按 URL 直连重下',REDOWNLOAD_FAILED:'直连重下失败',NO_REDOWNLOAD_URL:'无可重下的 URL',STUCK_SAVEDIALOG_RESTARTED:'另存为卡死，已取消并直连重下',STUCK_RESTART_FAILED:'另存为卡死重下失败',SAVE_DIALOG_BLOCKED:'下载疑似被另存为对话框阻塞'};
  try{
    const entry={time:new Date().toISOString(),kind:'download',message:(labels[reason]||reason)+'：'+String(item?.filename||item?.url||'(无文件名)').slice(0,160)+(note?' ['+String(note).slice(0,160)+']':'')};
    // 扫描每 30 秒会把同一条下载重新送进来：同一原因的重复结论不再刷屏，
    // 否则几十行「跨任务已放弃」会把真正的时间线埋掉。
    const log=context.log||[],last=log.filter(line=>line?.kind==='download').at(-1);
    if(!last||last.message!==entry.message||Date.parse(entry.time)-Date.parse(last.time)>=30000)context.log=[...log,entry].slice(-200);
  }catch(_){}
}
function downloadReceipt(item, scope, attribution) {
  return BrowserAgentDownloads.receipt(item,scope,attribution);
}
function currentDownloadReceipts(context=s) {return (context?.downloads||[]).slice(-20).map(r=>({...r}));}
function receiptKey(receipt){return JSON.stringify([receipt.download_id,receipt.source_action_id,receipt.attribution,receipt.state]);}
function queueDownloadOutbox(context){
  if(!context?.task?.task_id||context.downloadOutbox)return;
  context.downloadAcks||=[];
  const downloads=currentDownloadReceipts(context).filter(r=>r.state==='complete'&&['exact_url','tab_request','task_event'].includes(r.attribution)&&!context.downloadAcks.includes(receiptKey(r)));
  if(!downloads.length)return;
  context.downloadOutbox={tool:'browser_task_downloads',arguments:{task_id:context.task.task_id,submission_id:uid(),downloads:clone(downloads)}};
  context.downloadReconciliation={status:'pending',label:'浏览器已下载完成，正在独立核对'};
  // Holding decisions is not a pause and never revokes/replays the original action result.
  context.downloadHold=true;
}
async function flushDownloadOutbox(){
  await ready;
  if(downloadOutboxBusy||!s.connected||(!token&&!s.autoAuth))return false;
  for(const context of downloadContexts())queueDownloadOutbox(context);
  const context=downloadContexts().find(c=>c.downloadOutbox);if(!context)return false;
  const retained=clone(context.downloadOutbox);downloadOutboxBusy=true;
  try{
    await save(); // journal immutable event payload BEFORE the network request
    const response=await api(retained.tool,retained.arguments);
    const current=downloadContext(retained.arguments.task_id);
    if(!current||JSON.stringify(current.downloadOutbox)!==JSON.stringify(retained))return true;
    current.downloadAcks=[...(current.downloadAcks||[]),...retained.arguments.downloads.map(receiptKey)].slice(-100);
    current.downloadOutbox=null;
    const reconciliation=response.download_reconciliation||{};
    current.downloadReconciliation={status:reconciliation.verification_status||'unknown',label:response.state==='completed'?'浏览器下载已独立核对完成':'浏览器已下载完成，待核对完整任务',review_reason:String(reconciliation.reason||reconciliation.review_reason||'').slice(0,600),accepted:reconciliation.accepted,new_artifacts:reconciliation.new_artifacts};
    current.downloadHold=s.server!==BrowserAgentLocal.LOCAL&&response.state!=='completed'&&!['cancelled','failed'].includes(current.task?.state);
    // The event endpoint cannot authorize a page action. Never copy pending_action.
    if(terminal.has(response.state)&&!(terminal.has(current.task?.state)&&current.task.state!==response.state)){
      const safe=clone(response);delete safe.pending_action;current.task=safe;current.pendingAction=null;current.approvedAction=null;current.paused=true;current.state=response.state;
      if(current===s){generation++;executor.invalidate();progress('finished',response.state==='completed'?'下载完成并已核对':'任务已结束');}
    }
    queueDownloadOutbox(current);await save();publish();return true;
  }catch(_){
    const current=downloadContext(retained.arguments.task_id);
    if(current)current.downloadReconciliation={status:'retry_pending',label:'浏览器已下载完成，回执上报待重试'};
    await save();publish();return true;
  }finally{downloadOutboxBusy=false;schedule();}
}
function filenameHints(text){return [...String(text||'').matchAll(/[^\n"'<>\[\]]{1,180}\.(?:docx?|pptx?|xlsx?|pdf|zip|7z|rar|csv|txt)\b/gi)].map(m=>m[0].replace(/^.*?(?:filename|附件|文件名)\s*[:：]\s*/i,'').replace(/^(?:下载|download|保存|save)\s+/i,'').trim()).slice(-20);}
function scopeIntent(action){
  const frame=s.lastSubmission?.arguments?.observation;
  const lines=String(frame?.snapshot||'').split('\n'),index=lines.findIndex(v=>v.includes('[ref='+action.arguments?.target+']')),line=lines[index]||'';
  const explicit=(action.tool==='browser_click'&&/下载|download|保存|save/i.test(line))||(action.tool==='browser_visual_click'&&/下载|download|保存|save/i.test(action.arguments.description));
  let filenames=filenameHints(line+'\n'+String(action.reason||''));
  if(!filenames.length&&index>=0){const nearby=filenameHints(lines.slice(Math.max(0,index-6),index+7).join('\n'));const unique=[...new Set(nearby)];if(unique.length===1)filenames=unique;}
  return {explicit,filenames};
}
function scopedFilenameCandidate(item,scope){
  if(!scope.explicit||!scopedEventSource(item,scope))return false;
  const url=String(item.url||item.finalUrl||'');
  if(!url.startsWith('blob:')){try{if(!['http:','https:'].includes(new URL(url).protocol))return false;}catch{return false;}}
  return (scope.filenames||[]).some(name=>matchesExpectedDownloadName(item.filename,name));
}
function scopedFilenameBound(item,scope){
  if(!scopedFilenameCandidate(item,scope))return false;
  const stamp=Date.parse(item.startTime),eligible=downloadWindows.filter(w=>stamp>=w.startedAt-(w.recovered?5000:250)&&stamp<=w.expiresAt&&scopedFilenameCandidate(item,w));
  return eligible.length===1&&eligible[0]===scope;
}
function blobBound(item,scope){return String(item.url||item.finalUrl||'').startsWith('blob:')&&scopedFilenameBound(item,scope);}
function recordDownload(item, scope, provenance) {
  const context=downloadContext(scope.taskId);if(!context||!Number.isInteger(item?.id))return false;
  const started=Date.parse(item.startTime);if(!Number.isFinite(started)||started<scope.startedAt-(scope.recovered?5000:250)||started>scope.expiresAt)return false;
  const exact=!!scope.expectedUrl&&[item.url,item.finalUrl].includes(scope.expectedUrl);
  const tabRequest=(scope.networkUrls||[]).some(url=>[item.url,item.finalUrl].includes(url));
  const scoped=scopedFilenameBound(item,scope);
  const isBlob=String(item.url||item.finalUrl||'').startsWith('blob:');
  if(!isBlob){
    let allowed=false;try{allowed=allows(scope.allowed,item.finalUrl||item.url);}catch{}
    if(!allowed&&!tabRequest&&!scoped)return false;
    if(!tabRequest&&!scoped&&!matchesDownloadReferrer(item,scope)&&!(exact&&!item.referrer))return false;
  }
  const receipt=downloadReceipt(item,scope,exact?'exact_url':tabRequest?'tab_request':scoped?'task_event':isBlob?'task_event':'temporal');
  // 归因出处：blob_origin = 页面自己生成的 blob（服务端异步导出），只靠站点归属 + 时间窗认领
  if(provenance)receipt.provenance=provenance;
  // 卡死自救时由框架主动 cancel 的条目：标掉 canceled_by_framework，等待判定/失败计数都跳过它
  if((scope.canceledByUs||[]).includes(item.id))receipt.canceled_by_framework=true;
  context.downloads ||= [];const index=context.downloads.findIndex(r=>r.download_id===item.id);
  let upgraded=false;
  if(index<0)context.downloads.push(receipt);else{
    const old=context.downloads[index],rank={temporal:0,task_event:1,tab_request:2,exact_url:3};
    upgraded=rank[receipt.attribution]>rank[old.attribution];
    context.downloads[index]={...old,...receipt,attribution:upgraded?receipt.attribution:old.attribution,state:old.state==='complete'?'complete':receipt.state};
  }
  context.downloads=context.downloads.slice(-20);
  // 扫描会把同一条下载反复送进来：只有新回执或归因升级才记一行，否则日志会被
  // 每 30 秒一条「回执已归因」刷满，反而看不出真正的时间线。
  if(index<0||upgraded)diagnostic(context,receipt.attribution==='temporal'?'NO_TAB_PROVENANCE':'MATCHED',item);
  queueDownloadOutbox(context);
  // 迟到的回执：终验可能已经把任务停在「补充观察没有新证据」上，此时唯一能改变判决的
  // 就是这份新证据。把它拉回 observing 再验一次，否则慢导出的文件永远等不到第二次判决
  // （用户只能看到「没有新证据」，而证据恰好刚到）。同一条回执只触发一次，不然每次
  // 扫描都会把任务重新拉起来，变成 finish→等待→再拉起的死循环。
  if(index<0&&receipt.state==='complete'){
    context.downloadResumedIds=[...(context.downloadResumedIds||[]),item.id].slice(-20);
    if(resumeForLateReceipt(context))progress('observing','收到迟到的下载回执','已按新回执重新验收，不需要重做动作。');
  }
  return true;
}
function resumeForLateReceipt(context){
  const task=context?.task;
  if(!task||task.state!=='waiting_user')return false;
  if(!/(终验|验收)/.test(String(task.waiting_reason||'')))return false;
  if((context.downloadResumes=(context.downloadResumes||0)+1)>3)return false;
  task.state='observing';task.waiting_reason='';task.outcome=null;task.pendingFinish=null;task.finishGate=null;task.nextObservationAt=0;
  return true;
}
function taskWantsDownload(task){return !!((task?.plan?.completion?.criteria||[]).some(criterion=>criterion.kind==='download')||task?.required_download||task?.requires_download);}
function beginDownloadWindow(action) {
  if(!s.task?.task_id)return null;
  const now=Date.now();downloadWindows=downloadWindows.filter(w=>w.expiresAt>now).slice(-19);
  // A later dispatch owns new requests from this task/tab. Previously linked
  // requests keep their original scope so a late attachment response cannot
  // be reassigned to the subsequent action.
  for(const previous of downloadWindows)if(previous.taskId===s.task.task_id&&previous.tabId===s.tabId)previous.requestUntil=Math.min(previous.requestUntil??previous.expiresAt,now);
  if(!['browser_click','browser_press_key','browser_visual_click'].includes(action.tool))return null;
  const intent=scopeIntent(action);
  // 窗口宽度看任务意图，不看按钮文案：「确定」「导出」这类按钮不带下载关键字，但服务端
  // 异步导出（会议 AI 听）的文件可能几秒到几十秒后才由页面自己生成 blob 落盘。
  const wantsDownload=taskWantsDownload(s.task);
  const scope={taskId:s.task.task_id,actionId:action.action_id,tabId:s.tabId,pageUrl:s.tabUrl,allowed:[...s.allowedOrigins],startedAt:now,expiresAt:now+(intent.explicit||wantsDownload?120000:12000),expectedUrl:null,networkUrls:[],requestIds:[],candidates:[],explicit:intent.explicit,filenames:intent.filenames};downloadWindows.push(scope);return scope;
}
function resolveDownloadIntent(scope,result) {
  if(!scope)return;const intent=result?.downloadIntent;if(intent&&typeof intent.url==='string'){
    try{if(allows(scope.allowed,intent.url))scope.expectedUrl=intent.url;}catch{}
    if(intent.filename)scope.filenames=[...scope.filenames,safeBaseName(intent.filename)];
    scope.explicit=true;
  }
  for(const item of scope.candidates)correlateDownloadItem(item);
}
function holdDownloadCandidate(item){
  const stamp=Date.parse(item.startTime),scopes=downloadWindows.filter(w=>w.explicit&&scopedEventSource(item,w)&&stamp>=w.startedAt-(w.recovered?5000:250)&&stamp<=w.expiresAt);
  if(!scopes.length||new Set(scopes.map(w=>w.taskId)).size!==1)return;
  const scope=scopes[0],context=downloadContext(scope.taskId);if(!context||terminal.has(context.task?.state))return;
  const acknowledged=context.downloads?.find(r=>r.download_id===item.id&&r.state==='complete'&&context.downloadAcks?.includes(receiptKey(r)));
  if(s.server===BrowserAgentLocal.LOCAL&&acknowledged)return;
  context.downloadHold=true;
  context.downloadReconciliation={status:'candidate_pending',label:item.state==='complete'?'已检测浏览器下载完成，来源或文件名待核对':'已检测浏览器下载，正在等待完成；不会重复点击'};
  diagnostic(context,scopes.length>1?'AMBIGUOUS_DOWNLOAD_INTENT':'DOWNLOAD_CANDIDATE_WAITING',item);
}
// 同一任务的两次连续点击会留下两个重叠窗口（选「语音转文字」+ 点「确定」），而下载只可能
// 属于离它最近的那一次动作——原来「不是唯一就丢弃」的规则会把这类回执整条扔掉，表现为
// 「文件下到了，但记录里 downloads 永远是空」。跨任务重叠才真的无法判定，此时仍然放弃：
// 错归属比丢回执更糟。
function pickDownloadScope(list){
  if(!list.length)return null;
  if(list.length===1)return list[0];
  if(new Set(list.map(scope=>scope.taskId)).size>1)return 'ambiguous';
  return list.reduce((best,scope)=>scope.startedAt>best.startedAt?scope:best);
}
// 动作窗口只是「精确归因」用的：服务端异步导出可能几分钟后才由页面生成 blob 落盘，
// 一旦超出窗口就再也认领不回来。任务级的兜底：只要任务本身声明了下载交付物、下载的来源
// 站点在该任务授权范围内、并且下载发生在该任务的某次点击之后（用真实台账里的点击时间做
// 锚点，不依赖内存状态，SW 重启也不丢），就认领给这个任务；跨任务同时成立时仍然拒绝。
function correlateByTaskScope(item){
  const stamp=Date.parse(item.startTime);if(!Number.isFinite(stamp))return false;
  const blob=String(item.url||item.finalUrl||'').startsWith('blob:'),source=blob?String(item.url||item.finalUrl||'').slice(5):String(item.finalUrl||item.url||'');
  const matched=[];
  for(const context of downloadContexts()){
    const task=context?.task;if(!task?.task_id||terminal.has(task.state))continue;
    const wants=taskWantsDownload(task)||((context.downloads||[]).some(receipt=>receipt.state==='complete'));
    if(!wants)continue;
    if((context.downloads||[]).some(receipt=>receipt.download_id===item.id))continue;
    const clicks=Object.values(context.ledger||{}).map(entry=>/^browser_(?:visual_)?click$|^browser_press_key$/.test(String(entry?.action?.tool||''))?Date.parse(entry.time):NaN).filter(time=>Number.isFinite(time)&&time<=stamp+250).sort((a,b)=>b-a);
    if(!clicks.length)continue;
    if(stamp-clicks[0]>1800000)continue; // 半小时之外的下载不再往任务上算
    try{if(!allows(context.allowedOrigins||task.allowed_origins||[],source))continue;}catch(_){continue;}
    matched.push({context,startedAt:clicks[0],actionId:Object.entries(context.ledger||{}).find(([,entry])=>Number.isFinite(Date.parse(entry.time))&&Date.parse(entry.time)===clicks[0])?.[0]||null});
  }
  if(matched.length!==1)return false;
  const {context,startedAt,actionId}=matched[0];
  // pageUrl 取条目自己的 referrer：来源站点已在上面按 allowed_origins 校验过，
  // 这里只是让 recordDownload 的 referrer 一致性检查不会因为页面早已跳走而误杀。
  const scope={taskId:context.task.task_id,actionId,tabId:context.tabId,pageUrl:String(item.referrer||context.tabUrl||''),allowed:[...(context.allowedOrigins||context.task.allowed_origins||[])],startedAt,expiresAt:Math.max(startedAt+1800000,stamp+1000),expectedUrl:null,networkUrls:[],requestIds:[],candidates:[],explicit:false,filenames:[]};
  return recordDownload(item,scope,blob?'blob_origin+task_scope':'task_scope');
}
function originOf(value){
  try{const raw=String(value||'');return new URL(raw.startsWith('blob:')?raw.slice(5):raw).origin;}catch(_){return null;}
}
// 只有「真的在等下载回执」的任务才有资格认领一条来源不明的下载：同时还有别的任务
// 在同一个窗口里点过别的页面，不该把回执判成跨任务歧义（89415ea0 就是这样丢掉回执的）。
function expectsDownload(scope){
  try{
    const context=downloadContext(scope.taskId);
    return !!context&&!terminal.has(context.task?.state)&&taskWantsDownload(context.task);
  }catch(_){return false;}
}
function correlateDownloadItem(item){
  holdDownloadCandidate(item);
  const blob=String(item.url||item.finalUrl||'').startsWith('blob:');
  const timedAll=downloadWindows.filter(w=>Date.parse(item.startTime)>=w.startedAt-(w.recovered?5000:250)&&Date.parse(item.startTime)<=w.expiresAt);
  // blob 由页面自己生成，规范上只能来自同源页面：先按来源站点收窄，避免另一个任务在
  // 相同时间窗里点过别的站点、把这条回执变成「跨任务歧义」而直接丢弃。
  const itemOrigin=originOf(item.url||item.finalUrl);
  const sameOrigin=blob&&itemOrigin?timedAll.filter(w=>originOf(w.pageUrl)===itemOrigin):[];
  const timed=sameOrigin.length?sameOrigin:timedAll;
  if(!timed.length){
    // 没有存活的动作窗口（导出流程很慢、或 SW 刚重启）时退到任务级归因；
    // 仍然认领不了才留痕，否则记录里只剩 downloads 为空，无法判断是「没下」还是「下了没归因」。
    if(correlateByTaskScope(item))return;
    const source=blob?String(item.url||item.finalUrl||'').slice(5):String(item.finalUrl||item.url||'');
    const context=downloadContexts().find(candidate=>{try{return candidate?.task?.task_id&&!terminal.has(candidate.task.state)&&allows(candidate.allowedOrigins||candidate.task.allowed_origins||[],source);}catch(_){return false;}});
    if(context)diagnostic(context,'NO_WINDOW',item);
    return;
  }
  const stages=[w=>Boolean(w.expectedUrl)&&[item.url,item.finalUrl].includes(w.expectedUrl),
    w=>(w.networkUrls||[]).some(url=>[item.url,item.finalUrl].includes(url)),
    w=>scopedFilenameBound(item,w)];
  for(const test of stages){
    const chosen=pickDownloadScope(timed.filter(test));
    // 精确命中也有歧义时，先让任务级归因（自带「只有一个任务在等下载」的唯一性判断）试一试
    if(chosen==='ambiguous'){correlateByTaskScope(item);return;}
    if(chosen&&recordDownload(item,chosen))return;
  }
  let temporal=timed.filter(w=>matchesDownloadReferrer(item,w)||!item.referrer);
  const expecting=temporal.filter(expectsDownload);
  if(expecting.length)temporal=expecting;
  const chosen=pickDownloadScope(temporal);
  if(chosen&&chosen!=='ambiguous'&&recordDownload(item,chosen,blob?'blob_origin':'temporal_window'))return;
  if(chosen==='ambiguous'){
    // 跨任务的窗口重叠：先退到任务级归因，仍然唯一不了才放弃并留痕
    if(correlateByTaskScope(item))return;
    const seen=new Set(),ids=[];
    for(const scope of timed){if(seen.has(scope.taskId))continue;seen.add(scope.taskId);ids.push(scope.taskId);}
    for(const scope of timed){const context=downloadContext(scope.taskId);if(context)diagnostic(context,'MULTIPLE_SCOPES',item,ids.join(' / '));}
    return;
  }
  const seen=new Set();
  for(const scope of timed){if(seen.has(scope.taskId))continue;seen.add(scope.taskId);const context=downloadContext(scope.taskId);if(context)diagnostic(context,'NO_TAB_PROVENANCE',item);}
}
function recordTabRequest(details, attachmentOnly=false){
  if(!Number.isInteger(details?.tabId)||details.tabId<0||!Number.isFinite(details.timeStamp)||typeof details.url!=='string'||typeof details.requestId!=='string'||!details.requestId)return false;
  if(attachmentOnly&&!(details.responseHeaders||[]).some(h=>String(h.name).toLowerCase()==='content-disposition'&&/^\s*attachment(?:\s*;|\s*$)/i.test(String(h.value||''))))return false;
  let requestOrigin;try{requestOrigin=origin(details.url);}catch{return false;}
  const active=downloadWindows.filter(w=>{const c=downloadContext(w.taskId);return allows(w.allowed,requestOrigin)&&w.tabId===details.tabId&&details.timeStamp>=w.startedAt&&details.timeStamp<=w.expiresAt&&c&&!c.cancelRequested&&!terminal.has(c.task?.state);});
  const linked=active.filter(w=>(w.requestIds||[]).includes(details.requestId));
  // Headers without a captured request start have no trustworthy action
  // boundary. Do not attach them to whichever action happens to be current.
  const matches=linked.length?linked:attachmentOnly?[]:active.filter(w=>details.timeStamp<(w.requestUntil??Infinity));
  if(matches.length!==1)return false;
  const scope=matches[0];scope.requestIds||=[];if(!scope.requestIds.includes(details.requestId))scope.requestIds.push(details.requestId);scope.requestIds=scope.requestIds.slice(-100);
  if(!attachmentOnly&&!scope.explicit)return true;
  scope.networkUrls||=[];if(!scope.networkUrls.includes(details.url))scope.networkUrls.push(details.url);scope.networkUrls=scope.networkUrls.slice(-50);
  for(const item of scope.candidates)correlateDownloadItem(item);return true;
}
function recordAttachmentResponse(details){return recordTabRequest(details,true);}
function downloadEvent(work){void ready.then(work).catch(()=>{ /* journal failures never authorize actions */ });}
chrome.webRequest?.onBeforeRequest?.addListener(details=>{if(s){if(recordTabRequest(details))downloadEvent(persistDownloadChanges);}else downloadEvent(async()=>{if(recordTabRequest(details))await persistDownloadChanges();});},{urls:['http://*/*','https://*/*']});
chrome.webRequest?.onHeadersReceived?.addListener(details=>{if(s){if(recordAttachmentResponse(details))downloadEvent(persistDownloadChanges);}else downloadEvent(async()=>{if(recordAttachmentResponse(details))await persistDownloadChanges();});},{urls:['http://*/*','https://*/*']},['responseHeaders']);
const downloadDiagnosticReports=new Map();
let downloadDiagnosticBusy=false;
async function shareDownloadDiagnostics(){
  if(downloadDiagnosticBusy||!s?.connected||(!token&&!s.autoAuth))return;
  downloadDiagnosticBusy=true;
  try{for(const context of downloadContexts()){
    const diagnostic=context.downloadDiagnostics;
    if(!diagnostic||diagnostic.reason==='MATCHED'||context.downloadOutbox||!context.downloadHold)continue;
    const {reason,filename,state,expected_filenames,scoped_window_count,has_source_referrer,completed_candidate}=diagnostic;
    const status={reason,filename,state,expected_filenames,scoped_window_count:Math.min(20,scoped_window_count),has_source_referrer,completed_candidate,stage:context.downloadReconciliation?.status==='retry_pending'?'retry_pending':'candidate'};
    const signature=JSON.stringify(status),taskId=context.task.task_id;
    if(downloadDiagnosticReports.get(taskId)===signature)continue;
    downloadDiagnosticReports.set(taskId,signature);
    try{await api('browser_task_download_status',{task_id:taskId,status});}
    catch{if(downloadDiagnosticReports.get(taskId)===signature)downloadDiagnosticReports.delete(taskId);}
    while(downloadDiagnosticReports.size>100)downloadDiagnosticReports.delete(downloadDiagnosticReports.keys().next().value);
  }}finally{downloadDiagnosticBusy=false;}
}
function downloadWaitProgress(records,now=Date.now(),failures=0){
  const pending=(records||[]).filter(r=>r.state==='in_progress');
  if(pending.length){
    const destination=pending.some(r=>!r.filename&&r.total_bytes>0&&r.bytes_received>=r.total_bytes);
    const expired=pending.some(r=>Number.isFinite(Date.parse(r.started_at))&&now-Date.parse(r.started_at)>90000);
    return {stage:'downloading',label:expired?'下载等待已达上限':destination?'等待浏览器确定保存位置':'正在等待文件下载完成',detail:destination?'数据已接收但保存位置未确定；将自动改用直接下载重新落盘，无需人工干预。':'依据 Chrome 下载事件等待，不消耗决策步数。',expired};
  }
  if((records||[]).some(r=>r.state==='interrupted'&&!r.canceled_by_framework)){
    // 第一次失败不直接停任务：把失败回执留给决策模型，让它换一个下载入口重试；
    // 连续两次仍失败才暂停，避免在确定失败的服务端问题上烧步数。
    // canceled_by_framework：卡死自救时我们自己 cancel 的条目——直连重下已在途，
    // 不算失败也不计入失败次数。
    const detail='下载被中断：'+(records.filter(r=>r.state==='interrupted'&&!r.canceled_by_framework).map(r=>r.error||'未知原因').slice(-1)[0]||'未知原因')+'。可以换一个下载入口（行内「下载」按钮、菜单项或直接地址）重试一次。';
    return {stage:'waiting',label:'浏览器下载已中断',detail,expired:failures>=2};
  }
  return null;
}
function enforceDownloadLimit(context){
 if(!context.task||terminal.has(context.task.state))return false;
 // 上限与 browser-downloads 共用一份（原来是写死的 50 MiB，方案中心的完整包常态超限）。
 const limit=BrowserAgentDownloads.acceptLimitBytes||1024*1024*1024,mib=value=>(Math.max(0,Number(value)||0)/1048576).toFixed(1);
 const huge=context.downloads?.find(r=>r.source_task_id===context.task.task_id&&['exact_url','tab_request','task_event'].includes(r.attribution)&&Math.max(r.bytes_received||0,r.total_bytes||0)>limit);
 if(!huge)return false;
 if(context.errorCode!=='DOWNLOAD_SIZE_REVIEW'){
  if(context===s){generation++;interruptLocal();}else localRuntime.interrupt(context.task.task_id,{receipt:context.result});
  const size=Math.max(huge.bytes_received||0,huge.total_bytes||0);
  context.paused=true;context.state='waiting_user';context.approvedAction=null;context.errorCode='DOWNLOAD_SIZE_REVIEW';context.error='下载文件 '+mib(size)+' MiB'+(huge.filename?'（'+huge.filename+'）':'')+' 超过自动验收上限 '+mib(limit)+' MiB，请人工确认后处理；不会重复下载。';
 }
 return true;
}
async function persistDownloadChanges(){
  let stoppedForSize=false;
  for(const context of downloadContexts()){
    if(enforceDownloadLimit(context)){stoppedForSize=true;continue;}
    queueDownloadOutbox(context);
    if(context.downloadHold&&!context.downloadOutbox&&!terminal.has(context.task?.state)&&!context.cancelRequested){
      // 统计「新出现的中断回执」：第一次失败放行给模型换入口，第二次才暂停。
      // 框架自救取消的条目（canceled_by_framework）不算失败：直连重下已在途。
      const seen=new Set(context.downloadFailureIds||[]);
      const fresh=(context.downloads||[]).filter(r=>r.state==='interrupted'&&!r.canceled_by_framework&&!seen.has(r.download_id));
      if(fresh.length){
        context.downloadFailureIds=[...(context.downloadFailureIds||[]),...fresh.map(r=>r.download_id)].slice(-20);
        context.downloadFailures=(context.downloadFailures||0)+fresh.length;
      }
      const wait=downloadWaitProgress(context.downloads,Date.now(),context.downloadFailures||0);
      if(wait){context.progress={stage:wait.stage,label:wait.label,detail:wait.detail,at:context.progress?.stage===wait.stage?context.progress.at:new Date().toISOString()};
        context.downloadReconciliation={...context.downloadReconciliation,label:wait.label,reason:wait.detail};
        if(wait.expired&&!context.paused){notePause('DOWNLOAD_WAIT_INTERRUPTED',wait.label+'。'+wait.detail,context);}
        else if(!wait.expired&&fresh.length){context.downloadHold=false;context.state=context.task?.state==='observing'?'observing':'running';}
      }else{
        // 下载候选触发 hold 后一直没有任何在途/中断/待确认回执（候选关联失败如
        // NO_TAB_PROVENANCE）：hold 已失去意义，必须释放并恢复调度，否则泵因
        // downloadHold 永不运行，任务卡死在 running（T1 step9 冻结的根因）。
        context.downloadHold=false;
        context.downloadReconciliation=null;
        if(!context.paused&&!context.cancelRequested&&!terminal.has(context.task?.state)){
          context.state=context.task?.state==='observing'?'observing':'running';
          schedule(150);
        }
      }
    }
  }
  if(stoppedForSize)await localRuntime.save();
  await save();publish();void flushDownloadOutbox();void shareDownloadDiagnostics();
}
async function captureDownloadBaseline(context){
  if(context.downloadBaselineIds!==null&&context.downloadBaselineIds!==undefined)return;
  if(!chrome.downloads?.search)return;
  try{const items=await chrome.downloads.search({limit:1000,orderBy:['-startTime']});context.downloadBaselineIds=(items||[]).map(item=>item.id).filter(Number.isInteger).slice(0,1000);}catch{context.downloadBaselineIds=null;}
}
async function scanScopedDownloads(){
  if(!chrome.downloads?.search)return;
  const now=Date.now(),windows=downloadWindows.filter(scope=>{const context=downloadContext(scope.taskId);return (scope.explicit||taskWantsDownload(context?.task))&&scope.expiresAt>=now&&context&&!terminal.has(context.task?.state);});
  if(!windows.length)return;
  for(const scope of windows){const context=downloadContext(scope.taskId);
    const elapsed=now-scope.startedAt;
    // 只在「确实中断且不是用户取消」时才按 URL 重下一次；绝不取消仍在进行、已拿到体积的下载。
    // 之前的实现会在 3 秒后取消正常下载并重下，导致 PDF 等大文件被自己打断（USER_CANCELED）。
    if(elapsed>=8000&&!scope.redownloaded){
      const blocked=scope.candidates.find(item=>item.state==='interrupted'&&!/USER_CANCELED/i.test(String(item.error||'')));
      // PDF 查看器内「保存」路径的卡死形态：数据已全部接收（bytes>=total）但浏览器迟迟不给
      // filename（在等用户确定保存位置）。挂 20 秒后取消该条目，改用 chrome.downloads API
      // 按最终 URL 直下——API 下载不需要任何对话框，直接落盘到默认下载目录。
      const stuck=scope.candidates.find(item=>item.state==='in_progress'&&!String(item.filename||'').trim()&&(item.totalBytes||0)>0&&(item.bytesReceived||0)>=(item.totalBytes||0)&&now-Date.parse(item.startTime)>=20000);
      if(blocked){scope.redownloaded=true;const url=(blocked.finalUrl||blocked.url||scope.networkUrls?.[0]||'').trim();
        if(/^https?:/i.test(url)){try{await chrome.downloads.download({url,saveAs:false});diagnostic(context,'REDOWNLOAD_DIRECT');}catch(error){diagnostic(context,'REDOWNLOAD_FAILED');}}
        else diagnostic(context,'NO_REDOWNLOAD_URL');}
      else if(stuck){scope.redownloaded=true;scope.canceledByUs=[...(scope.canceledByUs||[]),stuck.id];const url=(stuck.finalUrl||stuck.url||'').trim();
        if(/^https?:/i.test(url)){try{await chrome.downloads.cancel(stuck.id).catch(()=>{});await chrome.downloads.download({url,saveAs:false});diagnostic(context,'STUCK_SAVEDIALOG_RESTARTED');}catch(error){diagnostic(context,'STUCK_RESTART_FAILED');}}
        else diagnostic(context,'NO_REDOWNLOAD_URL');}
    }
    if(elapsed>=15000&&!scope.candidates.length&&!(context?.downloads||[]).some(receipt=>receipt.source_action_id===scope.actionId)&&!['SAVE_DIALOG_BLOCKED','REDOWNLOAD_DIRECT'].includes(context?.downloadDiagnostics?.reason)){diagnostic(context,'SAVE_DIALOG_BLOCKED');if(s.task?.task_id===scope.taskId&&!s.paused&&!terminal.has(s.task?.state))progress('downloading','下载可能被“另存为”对话框阻塞','请在 Chrome 设置 → 下载 中关闭“下载前询问每个文件的保存位置”，然后取消并重试任务。');}}
  const from=Math.max(now-1800000,Math.min(...windows.map(scope=>scope.startedAt))-5000);
  let items;try{items=await chrome.downloads.search({startedAfter:new Date(from).toISOString(),limit:100,orderBy:['-startTime']});}catch{return;}
  for(const item of items||[]){
    const stamp=Date.parse(item.startTime),blob=String(item.url||item.finalUrl||'').startsWith('blob:');
    const scopes=windows.filter(scope=>{
      if(stamp<scope.startedAt-(scope.recovered?5000:250)||stamp>scope.expiresAt)return false;
      if(downloadContext(scope.taskId).downloadBaselineIds?.includes(item.id))return false;
      if(!scopedEventSource(item,scope))return false;
      if((scope.filenames||[]).some(name=>matchesExpectedDownloadName(item.filename,name)))return true;
      // 服务端异步导出的文件由页面自己生成 blob，既没有文件名线索也没有 referrer：
      // 只要 blob 的来源站点在任务授权范围内且落在动作时间窗内，就交给窗口唯一性裁决。
      return blob;
    });
    if(!scopes.length)continue;
    for(const scope of scopes){const index=scope.candidates.findIndex(candidate=>candidate.id===item.id);if(index<0)scope.candidates.push(clone(item));else scope.candidates[index]=clone(item);scope.candidates=scope.candidates.slice(-20);}
    correlateDownloadItem(item);
  }
}
async function waitForDownloadCreation(scope){
  if(!scope?.explicit)return;
  const deadline=Date.now()+5000;
  do{
    await refreshDownloads();
    const context=downloadContext(scope.taskId);
    if(!context||terminal.has(context.task?.state)||context.downloadHold||context.cancelRequested||context.paused||context.downloads?.some(receipt=>receipt.source_action_id===scope.actionId))return;
    if(Date.now()>=deadline)return;
    await new Promise(resolve=>setTimeout(resolve,400));
  }while(Date.now()<deadline);
  // 卡死条目（数据收满但 filename 迟迟不出现）不会再触发 onChanged；补一轮延迟扫描兜底。
  setTimeout(()=>{downloadEvent(async()=>{await scanScopedDownloads();await persistDownloadChanges();});},20000);
}
async function refreshDownloads() {
  if(downloadRefreshBusy||!chrome.downloads?.search)return;downloadRefreshBusy=true;
  try{
    await scanScopedDownloads();
    for(const context of downloadContexts())for(const receipt of currentDownloadReceipts(context)){
      let items;try{items=await chrome.downloads.search({id:receipt.download_id});}catch{continue;}
      const item=items?.[0],record=context.downloads?.find(r=>r.download_id===receipt.download_id);if(!record)continue;
      if(!item){record.exists=false;continue;}
      const flagged=record.canceled_by_framework===true;
      const previous=record.state;Object.assign(record,downloadReceipt(item,{actionId:record.source_action_id,taskId:record.source_task_id||context.task?.task_id},record.attribution));if(previous==='complete')record.state='complete';
      if(flagged)record.canceled_by_framework=true;
    }
    await persistDownloadChanges();
  }finally{downloadRefreshBusy=false;}
}
async function recoverDownloadEvents(){
  if(!chrome.downloads?.search||!s.connected)return;
  const now=Date.now();
  for(const context of downloadContexts()){
    if(terminal.has(context.task?.state)||context.downloadRecoveryAttempted)continue;
    const executedIntents=Object.values(context.ledger||{}).filter(e=>e.status==='executed'&&e.action?.tool==='browser_click'&&filenameHints(e.action.reason).length&&(e.download_intent===true||(e.download_intent===undefined&&/下载图标|下载按钮|点击.{0,12}下载|download button/i.test(e.action.reason||'')&&!/进入.*详情|寻找.*下载/.test(e.action.reason||''))));
    const hasExplicitWindow=downloadWindows.some(w=>w.taskId===context.task.task_id&&w.explicit);
    if(!hasExplicitWindow&&!executedIntents.length)continue;
    context.downloadRecoveryAttempted=true;
    if(!downloadWindows.some(w=>w.taskId===context.task.task_id)){
      const candidates=executedIntents;
      if(candidates.length===1){const entry=candidates[0],stamp=Date.parse(entry.time);if(Number.isFinite(stamp)&&now-stamp<1800000)downloadWindows.push({taskId:context.task.task_id,actionId:entry.action.action_id,tabId:context.tabId,pageUrl:context.tabUrl,allowed:context.allowedOrigins||[],startedAt:stamp,expiresAt:Math.min(now,stamp+120000),explicit:true,filenames:filenameHints(entry.action.reason),expectedUrl:null,networkUrls:[],candidates:[],recovered:true});}
    }
    const windows=downloadWindows.filter(w=>w.taskId===context.task.task_id);if(!windows.length){diagnostic(context,'NO_PERSISTED_DOWNLOAD_SCOPE');continue;}
    const from=Math.max(now-1800000,Math.min(...windows.map(w=>w.startedAt))-5000);let items;
    try{items=await chrome.downloads.search({startedAfter:new Date(from).toISOString(),limit:100,orderBy:['-startTime']});}catch{continue;}
    for(const item of items||[]){if(context.downloadBaselineIds?.includes(item.id))continue;for(const scope of windows)if(Date.parse(item.startTime)>=scope.startedAt-(scope.recovered?5000:250)&&Date.parse(item.startTime)<=scope.expiresAt)scope.candidates.push(item);correlateDownloadItem(item);}
  }
  await persistDownloadChanges();
}
async function waitForActiveDownloads() {
  const deadline=Date.now()+8000;
  while(currentDownloadReceipts().some(r=>r.state==='in_progress')&&Date.now()<deadline&&!s.paused&&!s.cancelRequested){
    progress('downloading','正在等待浏览器下载回执','只核对已捕获下载，不重复点击');await new Promise(resolve=>setTimeout(resolve,400));await refreshDownloads();
  }
}
chrome.downloads?.onCreated?.addListener(item=>{downloadEvent(async()=>{
  const now=Date.now();downloadWindows=downloadWindows.filter(w=>w.expiresAt>now);
  const windows=downloadWindows.filter(w=>Date.parse(item.startTime)>=w.startedAt-250&&Date.parse(item.startTime)<=w.expiresAt);
  for(const scope of windows){scope.candidates.push({...item});scope.candidates=scope.candidates.slice(-20);}
  correlateDownloadItem(item);await persistDownloadChanges();
});});
chrome.downloads?.onChanged?.addListener(delta=>{downloadEvent(async()=>{
  if(!Number.isInteger(delta?.id)||!chrome.downloads?.search)return;
  const tracked=downloadContexts().some(c=>c.downloads?.some(r=>r.download_id===delta.id))||downloadWindows.some(w=>w.candidates.some(i=>i.id===delta.id));if(!tracked)return;
  let items;try{items=await chrome.downloads.search({id:delta.id});}catch{return;}
  const item=items?.[0];if(item){for(const scope of downloadWindows){const i=scope.candidates.findIndex(v=>v.id===item.id);if(i>=0)scope.candidates[i]=clone(item);}correlateDownloadItem(item);}
  for(const context of downloadContexts()){const record=context.downloads?.find(r=>r.download_id===delta.id);if(!record)continue;if(!item){record.exists=false;continue;}const flagged=record.canceled_by_framework===true;const previous=record.state;Object.assign(record,downloadReceipt(item,{actionId:record.source_action_id,taskId:record.source_task_id||context.task?.task_id},record.attribution));if(previous==='complete')record.state='complete';if(flagged)record.canceled_by_framework=true;}
  await persistDownloadChanges();
});});

async function captureImageObservation(observation){
  progress('capturing','正在采集当前页面画面','截图将与DOM一起交给模型决策和核查');
  const captureRun=generation;
  // 页面刚跳转/刚建标签时截图会短暂失败，属于瞬时状态；先重试再判定，避免整任务无谓暂停。
  const transientCodes=new Set(['CAPTURE_CHECK_FAILED','DOCUMENT_CHECK_FAILED','PAGE_CHANGED','TARGET_NOT_ACTIVE','CHROME_CAPTURE_FAILED','STALE_VIEWPORT','INVALID_CAPTURE']);
  for(let attempt=0;attempt<3;attempt++){
  const captureStarted=Date.now();
  try{
    observation.screenshot=await executor.captureScreenshot(observation,{
      deadlineAt:localRuntime.tasks[s.task?.task_id]?.deadline,
      waitForPdf:s.server===BrowserAgentLocal.LOCAL,
      shouldContinue:()=>captureRun===generation&&!s.paused&&!s.cancelRequested,
      onProgress:event=>{
        if(event.status==='timeout')log('observation','PDF 画面等待达到上限；交给模型判断当前加载状态，未自动点击。');
        else{progress('page_loading','等待 PDF 画面渲染','框架等待，不调用决策模型、不增加动作步数');publish();}
      }
    });
    s.captureStatus={status:'captured',observationMode:'gui',snapshotId:observation.snapshot_id,at:Date.now()};publish();
    return;
   }catch(error){
    const code=error?.captureCode||'CAPTURE_CHECK_FAILED',phase=error?.phase||'target_check';
    log('observation','采集失败 attempt='+(attempt+1)+' code='+code+' phase='+phase+' cost='+(Date.now()-captureStarted)+'ms tab='+s.tabId);
    if(attempt<2&&transientCodes.has(code)&&captureRun===generation&&!s.paused&&!s.cancelRequested){
      log('observation','截图瞬时失败（'+code+'/'+phase+'），'+((attempt+1)*1.2)+' 秒后重试');
      await new Promise(resolve=>setTimeout(resolve,1200*(attempt+1)));
      try{await executor.activate?.();}catch(_){}
      continue;
    }
    const reasons={TARGET_NOT_ACTIVE:'目标标签页不是当前活动页。请切回目标网页后继续。',PAGE_CHANGED:'页面地址在采集过程中改变。请等待页面稳定后继续。',CAPTURE_PERMISSION:'Chrome拒绝截图权限：普通网站许可不等于截图许可。请打开插件设置，点击“一次授权网站与截图”，允许all_urls后继续；不必反复关闭重开侧边栏。',CAPTURE_RATE_LIMIT:'Chrome截图调用频率受限，请稍后继续。',CAPTURE_BLOCKED:'Chrome或企业策略禁止截取此页面，插件无法绕过；请检查浏览器管理策略。',CHROME_CAPTURE_FAILED:'Chrome截图API调用失败，可能是页面受限、窗口不可捕获或企业策略影响。',DOCUMENT_CHECK_FAILED:'截图前后页面文档校验失败，可能发生刷新或跳转；请等待页面稳定后继续。',IMAGE_TOO_LARGE:'截图超过大小限制。请缩小浏览器窗口后继续。',INVALID_CAPTURE:'Chrome未返回有效JPEG截图。',CAPTURE_CHECK_FAILED:'目标窗口或页面状态检查失败，请确认目标标签仍存在。'};
    const detail=reasons[code]||reasons.CAPTURE_CHECK_FAILED;
    s.captureStatus={status:'failed',snapshotId:observation.snapshot_id,at:Date.now(),code,phase,error:detail};
    // 任务已经跑起来之后，截图专项故障不该让整个任务停摆：降级为 DOM 观察继续，
    // 只在「页面确实要视觉操作」时才会再次撞上，届时由模型请求前台。
    if(['CAPTURE_CHECK_FAILED','CHROME_CAPTURE_FAILED','DOCUMENT_CHECK_FAILED','INVALID_CAPTURE','STALE_VIEWPORT','PAGE_CHANGED'].includes(code)){
      delete observation.screenshot;observation.observation_mode='dom';
      s.captureStatus={status:'degraded',observationMode:'dom',snapshotId:observation.snapshot_id,at:Date.now(),code,phase,error:detail};
      log('observation','截图连续失败（'+code+'/'+phase+'），已降级为 DOM 观察继续任务');
      publish();return;
    }
    publish();throw Object.assign(Error(detail),{safeCode:'capture_failed',captureCode:code,navigationCode:error?.navigationCode});
  }
  }
}
function captureCacheKey(observation){return String(s.tabId)+'|'+origin(observation.url);}
async function verifyDomObservation(observation){
  return executor.verifyObservation(observation);
}
async function captureObservation(observation){
  if(s.server===BrowserAgentLocal.LOCAL){
    // Both routing modes use a current screenshot. CDP binds it to the task tab,
    // independent of user focus; capture failures never silently drop images.
    await captureImageObservation(observation);observation.observation_mode='auto';return;
  }
  // A retained submission is never rebuilt; this runs only for a fresh observation.
  delete observation.screenshot;
  const mode=s.observationMode||'auto',key=captureCacheKey(observation);
  const domOnly=async(code=null)=>{
    await verifyDomObservation(observation);delete observation.screenshot;observation.observation_mode='dom';
    s.captureStatus={status:code?'degraded':'dom',observationMode:'dom',snapshotId:observation.snapshot_id,at:Date.now(),...(code?{code,warning:'截图暂不可用，已使用经文档校验的DOM继续；未截取或发送旧画面。'}:{})};publish();
  };
  if(mode==='dom')return domOnly();
  if(!await executor.isForeground()){if(mode==='auto')return domOnly('BACKGROUND_DOM');s.backgroundWaiting=true;progress('foreground_required','等待此标签回到前台','GUI模式要求目标页面截图；其他任务继续运行，不会抢占焦点。');throw Object.assign(Error('GUI awaits foreground'),{code:'BACKGROUND_GUI_WAIT'});}
  const cachedFailure=captureUnavailable.get(key);
  if(mode==='auto'&&cachedFailure&&Date.now()<cachedFailure.retryAt)return domOnly(cachedFailure.code);
  captureUnavailable.delete(key);
  try{await captureImageObservation(observation);observation.observation_mode='gui';}
  catch(error){
    if(error?.captureCode==='TARGET_NOT_ACTIVE'){if(mode==='auto')return domOnly('BACKGROUND_DOM');s.backgroundWaiting=true;progress('foreground_required','等待此标签回到前台','GUI截图不能采集其他页面；返回后自动继续。');throw Object.assign(Error('GUI awaits foreground'),{code:'BACKGROUND_GUI_WAIT'});}
    if(mode!=='auto'||!['CAPTURE_PERMISSION','CAPTURE_RATE_LIMIT','CHROME_CAPTURE_FAILED'].includes(error?.captureCode))throw error;
    // Never downgrade document, inactive-tab, origin or untrusted/invalid-image errors.
    await domOnly(error.captureCode);
    // Temporary rate/transport failures must not disable images for the whole task.
    const retryMs=error.captureCode==='CAPTURE_RATE_LIMIT'?1000:error.captureCode==='CAPTURE_PERMISSION'?30000:5000;
    captureUnavailable.set(key,{code:error.captureCode,retryAt:Date.now()+retryMs});
    while(captureUnavailable.size>20)captureUnavailable.delete(captureUnavailable.keys().next().value);
  }
}
// Optional monitor data is a bounded, best-effort FIFO, not an action authority.
// Capture the owner/context/credentials at enqueue time; never retarget a queued frame.
const telemetryQueue=[];let telemetryQueueBytes=0,telemetrySending=false,telemetryDropped=0;
const TELEMETRY_MAX_BYTES=8*1024*1024,TELEMETRY_MAX_ITEMS=8;
function monitorContext(taskId){return s?.task?.task_id===taskId?s:Object.values(tabContexts).find(c=>c.task?.task_id===taskId);}
function monitorStatus(taskId,message){const context=monitorContext(taskId);if(context){context.monitorStatus=message;if(context===s)publish();}}
async function drainTelemetryQueue(){
 if(telemetrySending)return;telemetrySending=true;
 try{while(telemetryQueue.length){
  const item=telemetryQueue.shift();telemetryQueueBytes-=item.bytes;
  try{
   const response=await fetch(item.server+'/extension/telemetry',{method:'POST',headers:{'Content-Type':'application/json',...authHeaders(item.credential)},body:item.body,credentials:'omit',redirect:'error',cache:'no-store',signal:AbortSignal.timeout(6000)});
   if(!response.ok)throw Error('Monitor upload rejected');
   monitorStatus(item.taskId,'页面观察已在后台同步'+(telemetryDropped?'（有 '+telemetryDropped+' 帧因队列满被跳过）':'')+'；不阻塞网页执行。');
  }catch{monitorStatus(item.taskId,'后台监控同步失败；模型请求与网页执行不受影响，不重放动作。');}
 }}finally{telemetrySending=false;}
}
async function shareObservation(observation,extra={}) {
 if(s.server===BrowserAgentLocal.LOCAL)return;
 if(!s.task?.task_id)return;
 const payload={step:s.task?.step||0,phase:'observation',...extra,client_build:{version:chrome.runtime.getManifest?.().version||'unknown',adapter:'dom-layout-grounding-v2'},task_id:s.task.task_id,consent:{dom:s.monitorDom,screenshot:Boolean(observation.screenshot)},observation:{snapshot_id:observation.snapshot_id,url:observation.url,title:observation.title,observation_mode:observation.observation_mode,...(observation.viewport?{viewport:observation.viewport}:{})},...(observation.screenshot?{screenshot:observation.screenshot}:{}),client_time:new Date().toISOString()};
 if(s.monitorDom)payload.observation.snapshot=observation.snapshot;
 const body=JSON.stringify(payload),bytes=body.length*2,taskId=s.task.task_id;
 if(bytes>TELEMETRY_MAX_BYTES){telemetryDropped++;monitorStatus(taskId,'监控帧超过队列容量，已跳过；不影响模型观察或动作台账。');return;}
 while(telemetryQueue.length&&(telemetryQueue.length>=TELEMETRY_MAX_ITEMS||telemetryQueueBytes+bytes>TELEMETRY_MAX_BYTES)){
  const dropped=telemetryQueue.shift();telemetryQueueBytes-=dropped.bytes;telemetryDropped++;
  monitorStatus(dropped.taskId,'监控队列已满，较旧帧已跳过；不影响任务执行。');
 }
 telemetryQueue.push({body,bytes,taskId,server:s.server,credential:token});telemetryQueueBytes+=bytes;
 monitorStatus(taskId,'观察已加入后台监控队列；网页执行无需等待上传。');
 void drainTelemetryQueue();
}

function serverURL(value) {
  if(value===BrowserAgentLocal.LOCAL)return value;
  const u = new URL(value || DEFAULT_SERVER);
  if (u.username || u.password || u.pathname !== '/' || u.search || u.hash) throw Error('Server must be a bare allowed origin.');
  const local = ['localhost','127.0.0.1','[::1]'].includes(u.hostname);
  if (!['http:','https:'].includes(u.protocol)) throw Error('Only HTTP(S) task servers are allowed.');
  return u.origin;
}
async function api(tool, args, credentials = {server:s.server,token}) {
  if(credentials.server===BrowserAgentLocal.LOCAL)return localRuntime.api(tool,args,(await localRuntime.profiles()).roles);
  if (!credentials.token&&!s.autoAuth&&!credentials.autoAuth) throw Error('Not connected.');
  const abort = new AbortController(), timeout = setTimeout(()=>abort.abort(),110000);
  try {
    const response = await fetch(credentials.server+'/extension/api', {method:'POST',headers:{'Content-Type':'application/json',...authHeaders(credentials.token)},body:JSON.stringify({tool,arguments:args}),signal:abort.signal,credentials:'omit',redirect:'error',cache:'no-store',referrerPolicy:'no-referrer'});
    const body = await response.json();
    if(!response.ok){const codes=new Set(['invalid_decision','invalid_review','invalid_json','timeout','http_status','transport_error','response_truncated']);throw Object.assign(Error('Remote request failed.'),{safeCode:codes.has(body.error_code)?body.error_code:'remote_error'});}
    if (!body || body.error || !body.result || typeof body.result !== 'object' || Array.isArray(body.result)) throw Error('Remote request failed.');
    return body.result;
  } catch (error) { throw Object.assign(Error('Remote request failed; retained submission is safe to retry.'),{safeCode:error?.safeCode||'network_or_observation'}); }
  finally { clearTimeout(timeout); }
}
function schedule(delay = 0) {
  if (timer !== null) clearTimeout(timer);
  timer = setTimeout(()=>{timer=null;void pump();},delay);
}
executor.check = () => { if (!s || s.paused || s.cancelRequested || !s.connected) throw Error('Local execution is disarmed.'); };
const readyInit = (async()=>{
  await localRuntime.load();
  await chrome.storage.session.setAccessLevel({accessLevel:'TRUSTED_CONTEXTS'});
  await chrome.storage.local.setAccessLevel({accessLevel:'TRUSTED_CONTEXTS'});
  const stored = (await chrome.storage.session.get(STORE))[STORE];
  s = stored?.state ? {...initial(),...stored.state} : initial();
  tabContexts=stored?.tabContexts&&typeof stored.tabContexts==='object'?stored.tabContexts:{};
  viewTabId=Number.isInteger(stored?.viewTabId)?stored.viewTabId:(Number.isInteger(s.tabId)?s.tabId:null);
  if(stored?.panelIdentity){({panelTabId=null,panelTabUrl='',panelTabTitle='',panelWindowId=null}=stored.panelIdentity);}
  downloadWindows=Array.isArray(stored?.downloadWindows)?stored.downloadWindows.filter(w=>w&&typeof w.taskId==='string'&&Number.isFinite(w.startedAt)&&Array.isArray(w.allowed)&&Array.isArray(w.candidates)).slice(-20):[];
  for(const context of Object.values(tabContexts)){
    if(context.task&&!terminal.has(context.task.state)||context.request||context.submission||context.result){context.paused=true;context.recovered=true;context.state='paused';if(context.timing?.activeSince!=null)context.timing.activeSince=null;}
    for(const entry of Object.values(context.ledger||{}))if(entry.status==='executing'){entry.status='uncertain';entry.time=new Date().toISOString();context.result={action_id:entry.action.action_id,status:'uncertain',error:'Worker stopped during execution; action will never be replayed.'};}
  }
  const observationMode=(await chrome.storage.local.get('browserAgentObservationMode')).browserAgentObservationMode;s.observationMode=s.server===BrowserAgentLocal.LOCAL?'auto':(['auto','dom','gui'].includes(observationMode)?observationMode:'auto');
  const mode=(await chrome.storage.local.get('browserAgentPermissionMode')).browserAgentPermissionMode;s.permissionMode=mode==='confirm'?'confirm':'auto';
  const remembered=(await chrome.storage.local.get('browserAgentRemembered')).browserAgentRemembered;
  token = stored?.token || remembered?.token || '';
  // 本机直连模式：始终本地调用模型，不恢复远程任务服务地址。
  if(s.server!==BrowserAgentLocal.LOCAL)s.server=BrowserAgentLocal.LOCAL;
  const platform=await chrome.runtime.getPlatformInfo();
  const explicitlyChosen=(await chrome.storage.local.get('browserAgentRuntimeChosen')).browserAgentRuntimeChosen;
  if(platform.os==='mac'&&!explicitlyChosen&&!s.request&&!s.submission&&(!s.task||terminal.has(s.task.state))){s.server=BrowserAgentLocal.LOCAL;token='';s.connected=false;s.autoAuth=false;}

  s.connected = (!!token||s.autoAuth===true) && s.connected;
  let autoSkillResume=false;
  if (s.task || s.request || s.submission || s.cancelRequested) {
    if(s.timing?.activeSince!=null){s.timing.activeSince=null;}
    s.recovered=true;
    // 技能是把整门课一次跑完的长任务，后台被 Chrome 回收后就停在半空。技能本身是幂等的
    // （已完成的章节按页面进度跳过、动作不会重放），所以这里直接自动接上，不必每次人工点「继续」
    // （34e447f4：20:53-21:01 走到 3.5.x，被杀后记录就断在那里）。
    const pendingTool=String(s.pendingAction?.tool||'');
    autoSkillResume=!s.cancelRequested&&!s.submission&&!s.result&&pendingTool.startsWith('skill:')
      &&!!s.task&&!terminal.has(s.task.state)&&(s.autoSkillResumes||0)<12;
    if(autoSkillResume){
      s.autoSkillResumes=(s.autoSkillResumes||0)+1;
      s.paused=false;s.state='running';
      log('warning','插件后台被浏览器回收后重启：上一轮技能被打断，已自动从课程进度继续（第 '+s.autoSkillResumes+' 次）；已完成章节按页面进度跳过，不会重放动作。');
    }else{
      s.paused=true;
      if (!terminal.has(s.state)) s.state='paused';
      // 只有真正派发过网页动作的上下文才需要把 executing 降级为 uncertain，避免重放；
      // 技能走自己的页面适配层、不进 ledger，所以自动续跑不受影响。
      for (const entry of Object.values(s.ledger)) {
        if (entry.status === 'executing') { entry.status='uncertain';entry.time=new Date().toISOString();s.result={action_id:entry.action.action_id,status:'uncertain',error:'Worker stopped during execution; action will never be replayed.'}; }
      }
      log('warning','插件后台被浏览器回收后重启：进行中的执行已失效，任务暂停。点「继续」会先核对已提交的结果再接着做，不会重放动作。');
    }
  }
  // 内存状态没了但标记还在：说明扩展被重载或浏览器重启，任务无法自动续跑。
  try{
    const marker=(await chrome.storage.local.get(ACTIVE_MARKER))[ACTIVE_MARKER];
    if(marker?.task_id&&(!s.task||s.task.task_id!==marker.task_id)){
      const shortId=String(marker.task_id).slice(0,8);
      log('boot','后台重启后内存中的任务状态已丢失（扩展被重载或浏览器重启），任务 '+shortId+' 停在 '+(marker.at||'未知')+'；无法自动续跑，请重新发起任务。');
      if(!s.task){s.paused=true;if(!terminal.has(s.state))s.state='paused';}
    }
  }catch(_){}
  try{await taskRecords.initialize();for(const context of [s,...Object.values(tabContexts)])if(context.task?.archived){const record=await taskRecords.get(context.task.task_id);if(record){context.task=record.task;context.instruction=record.task.instruction||'';context.log=record.log||[];context.ledger=record.ledger||{};}}await flushProjectContexts();}catch{}
  // 浏览器/后台刚被回收重启时，native host 还在拉起，第一次 flush 很可能失败；
  // 那样「为什么停了」就只留在面板、不落到记录里（记录 4ea95245 就是这么断的）。
  // 补一次延迟重写，代价只有一次 save。
  if(s.recovered){
    // native host 是 Chrome 现拉起来的进程，冷启动要几秒；以前只补写一次，
    // 撞上冷启动就永远写不进去，记录停在 crash 前那一刻（fbf4ac0b 就卡在 17:35:39）。
    let recoveryFlushTries=0;
    const retryRecoveryFlush=()=>{
      if(!s.recovered||recoveryFlushTries>=12)return;
      recoveryFlushTries++;
      void flushProjectContexts().catch(()=>{setTimeout(retryRecoveryFlush,5000);});
    };
    setTimeout(retryRecoveryFlush,4000);
  }
  await save();
  // 自动续跑：重启后没有挂起的定时器，pump 不会被任何事件唤醒，必须自己踢一脚。
  if(autoSkillResume){try{executor.invalidate();}catch(_){}schedule(1200);}
})();
// 初始化任何一步抛错（storage 配额、native host 冷启动等）都会让 ready 直接 reject，
// 后续所有 handler 都在半初始化状态里跑，而且什么都不会写进记录。这里兜住并重试补写。
const ready = readyInit.catch(async(error)=>{
  const reason=(error?.message||String(error)).slice(0,200);
  try{ s.paused=true; if(!terminal.has(s.state))s.state='paused'; s.errorCode='BOOT_FAILED'; s.error='后台启动失败：'+reason+'；已暂停，请点「继续」重试。'; log('error',s.error); }catch(_){}
  for(let i=0;i<8;i++){ try{ await new Promise(r=>setTimeout(r,3000)); await taskRecords.initialize(); await flushProjectContexts(); break; }catch(_){} }
});
// Only one newly created foreground child of this exact click may inherit the task.
async function beginCausalTabWindow(action,run){
  if(!['browser_click','browser_visual_click','browser_double_click','browser_visual_double_click','browser_press_key'].includes(action.tool)||!chrome.tabs.onCreated)return null;
  if(action.tool==='browser_press_key'&&!/Enter/i.test(action.arguments.key||''))return null;
  const tab=await chrome.tabs.get(s.tabId);
  const observed=s.lastSubmission?.arguments?.observation;
  const expectedUrl=observed?.nodes?.find(n=>n.ref===action.arguments?.target)?.href||null;
  return causalTabWindow={sourceTabId:s.tabId,sourceUrl:tab.url,windowId:tab.windowId,taskId:s.task?.task_id,
    actionId:action.action_id,run,expectedUrl,expires:Date.now()+8000,candidates:new Map(),created:new Map(),navigation:new Map(),navigationAvailable:!!chrome.webNavigation?.onCreatedNavigationTarget,blocked:false};
}
function recordCausalChild(tab){
  BrowserAgentTaskTabs.created(causalTabWindow,tab);
}
async function isPotentialCausalChild(tabId){
  const w=causalTabWindow;if(!w||Date.now()>w.expires||!w.candidates.has(tabId))return false;
  let tab;try{tab=await chrome.tabs.get(tabId);}catch{return false;}
  recordCausalChild(tab);return w.candidates.has(tabId);
}
async function settleCausalTabWindow(w,status){
  if(!w||causalTabWindow!==w)return;
  executor.allowNewContext=false;
  try{
    const deadline=Math.min(w.expires,Date.now()+3000);let source,child;
    await new Promise(resolve=>setTimeout(resolve,180));
    while(!w.blocked&&Date.now()<deadline){
      if(s.paused||s.cancelRequested||generation!==w.run||s.task?.task_id!==w.taskId||s.tabId!==w.sourceTabId)break;
      try{source=await chrome.tabs.get(w.sourceTabId);}catch{w.blocked=true;break;}
      if(source.url!==w.sourceUrl){w.blocked=true;break;}
      if(w.candidates.size===1){try{child=await chrome.tabs.get([...w.candidates.keys()][0]);}catch{w.blocked=true;break;}
        const evidence=BrowserAgentTaskTabs.assess(w,source,child);if(evidence.status==='accepted'||evidence.status==='rejected')break;
      }else if(!w.candidates.size&&Date.now()>deadline-2400)break;
      await new Promise(resolve=>setTimeout(resolve,60));
    }
    if(!w.candidates.size){
      // 没有 opener / webNavigation 证据时的兜底：本次动作窗口内、同窗口、唯一新建的 http(s) 标签
      // 视为同一任务的后续页面。必须读实时状态——onCreated 时 tab.url 往往还是空的。
      const fresh=[];
      for(const id of w.created.keys()){
        if(id===w.sourceTabId)continue;
        let tab;try{tab=await chrome.tabs.get(id);}catch{continue;}
        if(tab.windowId!==w.windowId)continue;
        if(!/^https?:/.test(tab.url||'')||tab.url==='about:blank')continue;
        fresh.push(tab);
      }
      if(fresh.length===1){w.candidates.set(fresh[0].id,fresh[0]);w.fallbackIds=new Set([fresh[0].id]);
        log('tab_follow','无 opener 证据，按唯一新建标签兜底接管：'+String(fresh[0].url).slice(0,80));}
    }
    if(!w.candidates.size)return;
    const assessment=w.candidates.size===1?BrowserAgentTaskTabs.assess(w,source,child):{status:'none',reason:'no_candidate'};
    const eligible=status==='executed'&&!w.blocked&&!s.paused&&!s.cancelRequested&&generation===w.run&&
      w.candidates.size===1&&assessment.status==='accepted'&&
      allows(s.allowedOrigins,child.url)&&
      !['task','request','submission','result','resumeRequest'].some(key=>tabContexts[String(child.id)]?.[key]);
    if(!eligible){s.paused=true;s.approvedAction=null;s.state='paused';
      s.error='新页面未满足唯一任务来源和站点授权条件；原动作结果已保留，不会重放。';
      log('tab_follow','Child rejected; no focus stolen and no action replay. assess='+assessment.status+'/'+assessment.reason+' allowed='+allows(s.allowedOrigins,child.url)+' url='+String(child?.url||'').slice(0,80));await commit();return;}
    const base=initial(),parent=Object.fromEntries(contextKeys.map(key=>[key,clone(base[key]===undefined?null:base[key])]));
    parent.tabId=w.sourceTabId;parent.tabUrl=w.sourceUrl;parent.state=s.connected?'authorized':'disconnected';parent.continuedTaskId=s.task.task_id;parent.continuationTabId=child.id;
    parent.log=[{time:new Date().toISOString(),kind:'tab_follow',message:'同一任务已在新页面继续，原页面保留。'}];
    await removeFloatingCard(w.sourceTabId,s.task.task_id);
    for(const context of Object.values(tabContexts))if(context.continuedTaskId===s.task.task_id)context.continuationTabId=child.id;
    tabContexts[String(w.sourceTabId)]=parent;
    if(!tabContexts[String(child.id)]&&Object.keys(tabContexts).length>=5){
      const removable=Object.entries(tabContexts).find(([id,c])=>Number(id)!==w.sourceTabId&&!c.request&&!c.submission&&!c.result&&!c.resumeRequest&&(!c.task||terminal.has(c.task.state)));
      if(removable)await persistProjectContext(clone(removable[1]));
      delete tabContexts[removable?removable[0]:String(w.sourceTabId)];
    }
    s.tabSessions[String(child.id)]=s.tabSessions[String(w.sourceTabId)]||s.sessionId+':'+w.sourceTabId;
    s.taskTabIds=[...new Set([...(s.taskTabIds||[w.sourceTabId]),child.id])];
    await executor.detach();s.originTabId ||= w.sourceTabId;s.tabId=child.id;s.tabUrl=child.url;s.approvedAction=null;s.pendingAction=null;useExecutor(child.id);
    if(viewTabId===w.sourceTabId)viewTabId=child.id;
    if(pendingTabId===child.id)pendingTabId=null;
    log('tab_follow','同一任务已接续到唯一来源新页面；不会重放动作。');await commit();
  }finally{if(causalTabWindow===w)causalTabWindow=null;executor.allowNewContext=false;}
}
async function switchTabContext(tabId) {
  if(await isPotentialCausalChild(tabId))return;
  if(!Number.isInteger(tabId))return;
  let tab;try{tab=await chrome.tabs.get(tabId);}catch{return;}
  if(!tabContexts[String(tabId)]&&tabId!==s.tabId){
    if(Object.keys(tabContexts).length>=5){const removable=Object.entries(tabContexts).find(([id,c])=>Number(id)!==s.tabId&&!c.request&&!c.submission&&!c.result&&!c.resumeRequest&&(!c.task||terminal.has(c.task.state)));if(!removable)throw Object.assign(Error(),{uiCode:'TASK_CONTEXT_LIMIT'});await persistProjectContext(clone(removable[1]));delete tabContexts[removable[0]];tabExecutors.delete(Number(removable[0]));}
    const base=initial();base.tabId=tabId;base.tabUrl=tab.url||'';base.state=s.connected?'authorized':'disconnected';tabContexts[String(tabId)]=Object.fromEntries(contextKeys.map(key=>[key,base[key]===undefined?null:clone(base[key])]));
  }
  viewTabId=tabId;pendingTabId=null;
  const context=tabId===s.tabId?s:tabContexts[String(tabId)];if(context){context.tabUrl=tab.url||context.tabUrl;if(context.backgroundWaiting){context.backgroundWaiting=false;context.progress={stage:'observing',label:'目标标签回到前台，继续任务',detail:'保留原动作台账，无需手动恢复。',at:new Date().toISOString()};}}
  if(!busy&&!cancellationBusy&&!contextCommandBusy)activateContext(tabId);
  await save();publish();schedule();
}
async function bindForRun() {
  // bind deliberately drops old refs. Recovered pending actions are reported rejected, never guessed.
  executor.nativeInput=s.server===BrowserAgentLocal.LOCAL;
  executor.allowBlankStart=s.allowBlankStart===true;executor.executionGeneration=generation;executor.taskTabIds=new Set(s.taskTabIds||[s.originTabId,s.tabId].filter(Number.isInteger));
  if (executor.tabId !== s.tabId || executor.allowed.join('|') !== s.allowedOrigins.join('|')) await executor.bind(s.tabId,s.allowedOrigins);
}
async function followExplicitTaskTab(receipt,action){
 const target=receipt.follow_tab_id,source=s.tabId;
 const owned=new Set(s.taskTabIds||[source]);
 if(action.tool==='browser_new_tab'&&receipt.created_tab_id===target)owned.add(target);
 if(!owned.has(target)||receipt.source_tab_id!==source)throw Error('TASK_TAB_SCOPE_MISMATCH');
 if(receipt.closed_tab_id!==undefined)owned.delete(receipt.closed_tab_id);
 const tab=await chrome.tabs.get(target);
 if(tab.windowId!==s.taskWindowId||!allows(s.allowedOrigins,tab.url))throw Error('TASK_TAB_SCOPE_MISMATCH');
 s.taskTabIds=[...owned];if(target===source)return;
 const prior=tabContexts[String(target)];if(prior?.task&&prior.task.task_id!==s.task.task_id&&!terminal.has(prior.task.state))throw Error('TASK_TAB_IN_USE');
 const parent=initial();parent.tabId=source;parent.tabUrl=s.tabUrl;parent.state='authorized';parent.continuedTaskId=s.task.task_id;parent.continuationTabId=target;
 tabContexts[String(source)]=Object.fromEntries(contextKeys.map(key=>[key,parent[key]??null]));
 await executor.detach().catch(()=>{});s.tabId=target;s.tabUrl=tab.url;s.pendingAction=null;s.approvedAction=null;
 if(viewTabId===source)viewTabId=target;useExecutor(target);await commit();
}
function observationNavigationCode(error){
  const transient=new Set(['DOCUMENT_CHANGED','INVALID_DOCUMENT','INVALID_SCRIPT_RESULT','PAGE_CHANGED']);
  for(const code of [error?.navigationCode,error?.safeCode,error?.code,error?.captureCode])if(transient.has(code))return code;
  return null;
}
function canRetryInitialNavigation(error,context){
  return error?.code==='BROWSER_ERROR_PAGE'&&(context.initialNavigationRetries||0)<2&&context.task?.step===0&&
    !context.result&&!context.pendingAction&&!Object.keys(context.ledger||{}).length&&/^https?:\/\//.test(context.tabUrl||'');
}
async function freshObservationCycle(){
  const readyRun=generation;
  const active=()=>readyRun===generation&&!s.paused&&!s.cancelRequested&&!s.downloadHold&&!terminal.has(s.task?.state);
  const check=()=>{if(!active())throw Object.assign(Error('Observation disarmed'),{code:'OBSERVATION_DISARMED'});};
  let firstFailureAt=null;
  for(let attempt=0;attempt<4;attempt++){
    check();
    try{
      if(typeof executor.waitForReadiness==='function'){
        s.pageReadiness=await executor.waitForReadiness({shouldContinue:active,onProgress:()=>{
          progress('page_loading','页面正在加载，等待业务内容就绪','只读检查加载状态，不重复搜索或点击');publish();
        }});
        if(s.pageReadiness.status==='disarmed')check();
        progress('observing',s.pageReadiness.status==='loading_timeout'?'页面加载等待已达上限，读取真实当前状态':'页面已就绪，正在读取观察','未重复任何网页动作');
      }
      check();let observation=await executor.observe();check();
      if(s.result){
        const deadline=Date.now()+1750;
        while(Date.now()<deadline){
          await new Promise(resolve=>setTimeout(resolve,350));check();
          const next=await executor.observe();check();
          const stable=next.url===observation.url&&next.snapshot===observation.snapshot;
          observation=next;if(stable)break;
        }
      }
      check();await captureObservation(observation);check();
      if(s.task?.task_id)await taskRecords.frame(s.task.task_id,observation,s.task.step);
      s.tabUrl=observation.url;return observation;
    }catch(error){
      check();
      if(canRetryInitialNavigation(error,s)&&attempt<3){
        const tab=await chrome.tabs.get(s.tabId);check();
        if(!allows(s.allowedOrigins,tab.url))throw error;
        s.initialNavigationRetries=(s.initialNavigationRetries||0)+1;
        progress('page_loading','网站暂时未能打开，重试初始导航',s.initialNavigationRetries+'/2 · 尚未执行任何网页操作');publish();await save();
        executor.invalidate();await chrome.tabs.update(s.tabId,{url:tab.url});
        const deadline=Date.now()+12000;
        do{await new Promise(resolve=>setTimeout(resolve,400));check();if((await chrome.tabs.get(s.tabId)).status==='complete')break;}while(Date.now()<deadline);
        continue;
      }
      if(!observationNavigationCode(error)||attempt===3)throw error;
      firstFailureAt ??= Date.now();if(Date.now()-firstFailureAt>=15000)throw error;
      // Rebuild only an unsubmitted observation. Result/ledger/action are never replayed.
      progress('page_loading','页面正在跳转，自动重新读取','保留动作结果，只重建同一授权标签页的观察');publish();
      await new Promise(resolve=>setTimeout(resolve,600));
    }
  }
}
async function retainSubmission() {
  if (s.submission) return;
  const notBefore=Number(s.task?.next_observation_at)||0,waitRun=generation;
  if(notBefore>Date.now())await new Promise(resolve=>setTimeout(resolve,Math.min(notBefore-Date.now(),1000)));
  if(waitRun!==generation||s.paused||s.cancelRequested)return;
  progress('observing','正在读取当前页面','生成新的DOM观察，旧引用不会复用');
  await refreshDownloads();await waitForActiveDownloads();
  const observation=await freshObservationCycle();
  s.observeRetries=0;
  observation.downloads=currentDownloadReceipts();
  const args={task_id:s.task.task_id,submission_id:uid(),observation};
  if (s.result) args.action_result=clone(s.result);
  s.submission={tool:'browser_task_advance',arguments:args};
  // 记住「这个决定是从哪一帧观察出来的」：verifyModelGrounding 必须按同一帧核对目标，
  // 而 s.lastSubmission 只在取消/续接时才会被赋值，正常流程里始终是 null，
  // 于是开启定位模型后每次点击都会被判 GROUNDING_NOT_VERIFIED（8654fd4e 就卡在这里）。
  s.lastSubmittedObservation={snapshot_id:observation.snapshot_id,url:observation.url,at:Date.now()};
  // Persist immutable bytes before sending. Never replace this on network failure/resume.
  await commit();
  await shareObservation(observation);
}
function acceptTask(response) {
  if (!response || typeof response.task_id !== 'string' || typeof response.state !== 'string') throw Error('Invalid remote task response.');
  if(s.task?.task_id===response.task_id&&terminal.has(s.task.state)&&!terminal.has(response.state))return;
  s.waitingMessage=response.state==='waiting_user'?String(response.waiting_reason||'请核对当前页面后再继续。'):'';
  s.task=clone(response);s.pendingAction=response.review_pending?null:response.pending_action?clone(response.pending_action):null;
  if(response.action_rejection?.code&&response.action_rejection?.message)log('action_rejected',String(response.action_rejection.code).slice(0,80)+'：'+String(response.action_rejection.message).slice(0,600));
  if (terminal.has(response.state)) {s.state=response.state;s.paused=true;log('task','任务状态：'+response.state+'。');}
  else if (s.paused) s.state='paused';
  else if (response.state==='action_required') s.state=mutating.has(response.pending_action?.tool)&&s.permissionMode!=='auto'?'pending_confirmation':'running';
  else if (response.state==='waiting_user') {s.paused=true;s.state='waiting_user';log('task','任务需要补充证据或人工处理。');}
  else s.state='running';
  if(terminal.has(response.state))progress('finished',response.state==='completed'?'任务完成':'任务已结束');
  else if(s.state==='pending_confirmation')progress('approval','等待确认本次操作',s.pendingAction?.tool||'');
  else if(s.state==='waiting_user')progress('waiting','需要你确认下一步',s.waitingMessage);
}

async function finishCancellation() {
  if (cancellationBusy || !s.cancelRequested || !s.task?.task_id || (!token&&!s.autoAuth&&s.server!==BrowserAgentLocal.LOCAL)) return;
  cancellationBusy=true;
  const taskId=s.task.task_id, credentials={server:s.server,token};
  try {
    const response=await api('browser_task_cancel',{task_id:taskId},credentials);
    if (s.submission && s.submission.arguments.task_id===taskId) {
      const retained=clone(s.submission);
      await api(retained.tool,retained.arguments,credentials);
      if(s.submission?.arguments.submission_id===retained.arguments.submission_id){s.lastSubmission=retained;s.submission=null;s.result=null;}
    }
    if (s.cancelRequested && s.task?.task_id===taskId) {s.task=clone(response);s.cancelTaskId=taskId;if(s.server===BrowserAgentLocal.LOCAL){s.result=null;s.request=null;s.resumeRequest=null;}s.error=null;s.errorCode=null;s.errorPhase=null;log('task','Remote cancellation acknowledged; retained submission reconciled.');await commit();}
  } catch (_) {s.error='Local execution cancelled. Remote cancellation unacknowledged; cancel again to retry.';await commit();}
  finally{cancellationBusy=false;for(const resolve of idleWaiters.splice(0))resolve();if(pendingTabId!==null&&!busy)await switchTabContext(pendingTabId);schedule();}
}
// 泵转看门狗的两档时限：普通一轮（模型+执行+截图）10 分钟够；但 skill:ilearning 这类
// 「一次调用跑完整门课」的动作本身就几十分钟到数小时，10 分钟会把技能掐断（SKILL_DISARMED，
// 记录 4ea95245 就是这么断的），所以技能执行时换成 4 小时（与 performSkill 里的 deadline 一致）。
const TURN_WATCHDOG_MS=600000;
const SKILL_WATCHDOG_MS=4*60*60*1000;
let armTurnWatchdog=null;
function keepAliveForSkill(){try{if(typeof armTurnWatchdog==='function')armTurnWatchdog(SKILL_WATCHDOG_MS);}catch(_){}}
async function pump() {
  await ready;
  if(busy||cancellationBusy||contextCommandBusy)return;
  if(s.connected&&downloadContexts().some(c=>c.downloadOutbox)){busy=true;try{await recoverDownloadEvents();await flushDownloadOutbox();}finally{busy=false;for(const resolve of idleWaiters.splice(0))resolve();}}
  const next=nextRunnable();if(next===null)return;activateContext(next);lastScheduledTab=next;
  if (s.paused || s.downloadHold || downloadOutboxBusy || s.cancelRequested || !s.connected) return;
  busy=true; const run=generation;let phase='dispatch';let observeRetryHold=false;
   // 泵转看门狗：正常一轮（模型+执行+截图）最多约 8 分钟；超过 10 分钟仍未返回说明
   // 某个 await 挂死（CDP/位图/存储通道）。强制复位 busy 并暂停任务，让用户可手动
   // 恢复核对，而不是永远停在 running（T1 卡死 18 分钟的教训）。
   let watchdog=null,watchdogMs=TURN_WATCHDOG_MS;
   const watchdogBody=()=>{
     if(!busy||run!==generation)return;
     const minutes=Math.round(watchdogMs/60000);
     log('error','泵转看门狗触发：单轮执行超过 '+minutes+' 分钟未返回，强制复位并暂停。');
     busy=false;generation++;interruptLocal();
     s.paused=true;s.approvedAction=null;s.state='paused';
     s.errorCode='PUMP_WATCHDOG';s.errorPhase='watchdog';
     s.error='单轮执行超过 '+minutes+' 分钟未返回（底层通道可能挂死），已强制暂停；点击继续会先核对已完成动作，不会重放。';
     void commit();schedule();
   };
   armTurnWatchdog=ms=>{watchdogMs=ms;if(watchdog)clearTimeout(watchdog);watchdog=setTimeout(watchdogBody,ms);};
   armTurnWatchdog(TURN_WATCHDOG_MS);
  try {
    if(s.connected){await recoverDownloadEvents();await flushDownloadOutbox();}
    if(s.paused||s.downloadHold||s.cancelRequested||run!==generation)return;
    // Exactly one remote call or one local action per scheduled turn; no infinite awaited loop.
    if (s.request) {
      phase='task_request';const retained=clone(s.request), response=await api(retained.tool,retained.arguments);
      if (s.request && JSON.stringify(s.request)===JSON.stringify(retained)) {
      if (retained.tool==='browser_task_create') acceptTask(response);
        s.request=null;
        if (s.cancelRequested || run!==generation) {s.paused=true;s.state=s.cancelRequested?'cancelled':'paused';s.pendingAction=null;await commit();if(s.cancelRequested)void finishCancellation();return;}
        await commit();
      }
    } else if (s.resumeRequest) {
      phase='resume_request';const retained=clone(s.resumeRequest), response=await api('browser_task_resume',retained);
      if(run!==generation||s.cancelRequested)return;
      acceptTask(response);s.resumeRequest=null;await commit();
    } else if (s.submission) {
      phase='observation_submit';const retained=clone(s.submission);progress('planning','正在请求模型决策','已提交当前页面观察');const response=await api(retained.tool,retained.arguments);
      // Even if pause arrived, acknowledge only this exact submission and retain returned action.
      if (s.submission && s.submission.arguments.submission_id===retained.arguments.submission_id) {
        s.lastSubmission=retained;s.submission=null;s.result=null;acceptTask(response);
        if ((s.cancelRequested || run!==generation)&&!terminal.has(s.task?.state)) {s.paused=true;s.state=s.cancelRequested?'cancelled':'paused';s.pendingAction=null;}
        await commit();
        if(s.cancelRequested){void finishCancellation();return;}
      }
    } else {
      phase='target_bind';await bindForRun();
      if (s.result) {phase='observe_after_action';await retainSubmission();}
      else if (s.pendingAction) {
        const action=clone(s.pendingAction), prior=s.ledger[action.action_id];
        if (prior) {
          // An acknowledged action must never execute twice, even if the server repeats it.
          s.result={action_id:action.action_id,status:['executed','failed','uncertain','rejected'].includes(prior.status)?prior.status:'uncertain',...(prior.error?{error:prior.error}:{})};
          await retainSubmission();
        } else if (mutating.has(action.tool)) {
          if (s.permissionMode!=='auto'&&(!s.approvedAction || s.approvedAction!==action.action_id)) {s.state='pending_confirmation';await commit();return;}
          if(s.permissionMode==='auto'){s.approvedAction=action.action_id;log('permission','Authorized automatic execution: '+action.tool);}
          phase='action_execute';await perform(action,run);
        } else {
          if (++s.autoCount>8) {s.paused=true;s.state='paused';log('warning','Automatic observation/wait budget reached. Resume manually.');await commit();return;}
          phase='action_execute';await perform(action,run);
        }
      } else if (s.task && !terminal.has(s.task.state)) {phase='observe';await retainSubmission();}
    }
  } catch (error) {
    if(error?.code==='BACKGROUND_GUI_WAIT'){await commit();return;}
    if(error?.code==='OBSERVATION_DISARMED'&&(s.paused||s.cancelRequested||s.downloadHold)){await commit();return;}
    if(terminal.has(s.task?.state)){s.state=s.task.state;s.paused=true;s.error=null;s.errorCode=null;s.errorPhase=null;await commit();return;}
    // 页面正在跳转/重排时的读取失败是瞬时的：先按退避重试，别把整个任务停成 waiting_user。
    const transientObserve=new Set(['NATIVE_INPUT_FAILED','INVALID_SCRIPT_RESULT','INVALID_DOCUMENT','DOCUMENT_CHANGED','STALE_SNAPSHOT','SCRIPT_INJECTION_DENIED','TARGET_NOT_ACTIVE']);
    // 抛错方只写了 message（没有 code）时，从 message 里认一次，否则瞬时错误永远走不到重试。
    const msgCode=String(error?.message||'').match(/^([A-Z][A-Z0-9_]{2,79})(?::|$)/)?.[1];
    const observeCode=error?.safeCode||error?.code||msgCode;
    if(transientObserve.has(observeCode)&&(s.observeRetries||0)<2&&!s.cancelRequested&&!s.paused){
      s.observeRetries=(s.observeRetries||0)+1;
      log('observation','观察瞬时失败（'+observeCode+'），重试 '+s.observeRetries+'/2');
      observeRetryHold=true;schedule(1500);return;
    }
    // Never echo exceptions: CDP/provider errors can contain URLs, page data or credentials.
    s.paused=true;
    if (!s.cancelRequested) s.state='paused';
    const errors={PROJECT_LOG_UNAVAILABLE:'项目日志组件不可用，请检查本机组件后重试。',PROJECT_LOG_TIMEOUT:'写入项目日志超时。',PROJECT_LOG_WRITE_FAILED:'写入项目日志失败。',model_key_missing:'请在设置中保存决策模型 API Key 后再启动本机任务。',capture_failed:'截图采集失败：请保持目标网页活动，并从该页工具栏打开插件授予activeTab截图权限；不会降级为仅DOM。',unobserved_navigation:'模型尝试导航到未经观察的深层网址，已拦截。',invalid_decision:'模型返回的决策格式不符合协议。',required_navigation_missing:'模型尚未访问用户指定的网址，完成请求已被拦截。',invalid_review:'独立核查模型返回格式错误。',invalid_json:'模型未返回合法JSON。',timeout:'模型请求超时。',http_status:'模型服务返回失败状态。',transport_error:'服务器与模型连接失败。',response_truncated:'模型输出超出长度限制。'};
    const pageErrors={BROWSER_ERROR_PAGE:'网站未能加载，Chrome显示网络错误页；不是插件权限问题。请检查网络或代理后继续。',TARGET_NOT_ACTIVE:'任务目标标签页已不在前台，请切回目标页。',ORIGIN_NOT_ALLOWED:'当前页面已离开任务授权的网站范围。',TAB_UNAVAILABLE:'任务标签页已关闭或不可访问。',NO_AUTHORIZED_TAB:'任务尚未绑定可操作标签页。',DOCUMENT_CHANGED:'页面在读取过程中发生刷新或跳转，请等待页面稳定后继续。',STALE_SNAPSHOT:'页面引用已过期，需要重新观察。',SCRIPT_INJECTION_DENIED:'Chrome拒绝读取页面；请确认网站访问权限仍有效并等待页面加载完成。',INVALID_SCRIPT_RESULT:'页面脚本未返回有效观察，可能仍在加载或已切换文档。',INVALID_DOCUMENT:'页面文档尚未就绪。',NATIVE_INPUT_FAILED:'无法读取页面，请确认网站已加载完成、可访问且未被浏览器缩放。',PINCH_ZOOM_UNSUPPORTED:'页面处于缩放状态，请将浏览器缩放恢复为 100% 后重试。'};
    const code=error?.safeCode|| (Object.hasOwn(pageErrors,error?.code)?error.code:error instanceof ReferenceError?'CLIENT_INTERNAL_STATE_ERROR':'CLIENT_OBSERVATION_FAILED');
    s.errorCode=code;s.errorPhase=phase;
    s.error=((code==='capture_failed'?s.captureStatus?.error:errors[code]||pageErrors[code]||'客户端观察或请求未完成，请依据错误阶段定位。')+(error?.modelError?.message?(' 原文: '+String(error.modelError.message).slice(0,1500)):'')+(error?.message&&!error?.modelError?(' 详情: '+String(error.message).slice(0,300)):''))+' ['+code+' / '+phase+'] 已暂停；保留原请求和动作结果，不重复派发网页动作。';
    log('error',s.error);await commit();
  } finally {
    armTurnWatchdog=null;clearTimeout(watchdog);
    rememberContext();busy=false;
    for(const resolve of idleWaiters.splice(0))resolve();
    if(pendingTabId!==null)await switchTabContext(pendingTabId);
    // 退避重试的 1.5s 定时器不能被这里 150ms 的快速调度覆盖（schedule 会清掉前一个 timer）
    if(observeRetryHold)return;
    if(nextRunnable()!==null)schedule(150);
  }
}
// 技能里写死的答题请求 → 转发到决策模型。两个坑都要防住：
// ① 鉴权头：决策端点靠 X-HW-APPKEY / X-HW-ID（profile.headers），只拼 Authorization 会被网关
//    拒绝，技能拿到的响应没有 choices，只记一句「Qwen answer service unavailable」就跳过小测；
// ② 传输选项：这里只用 method/headers/body 三个字段（技能原来那条链路就是这么发的、可达），
//    不要再叠加 credentials/redirect/cache/referrerPolicy/signal —— 这套组合在扩展 SW 里会让
//    fetch 直接 reject，表现成 answer_service_transport_error。
function skillAnswerFetch(profile,{fetcher}={}){
  const passthrough=fetcher||globalThis.fetch.bind(globalThis);
  const endpoint=BrowserAgentModelClient.modelEndpoint(profile);
  const headers={'Content-Type':'application/json',...(profile.headers||{}),...(profile.api_key?{Authorization:'Bearer '+profile.api_key}:{})};
  return async(url,opts)=>{
    // 旧技能把地址写死成 10.90.50.146 的内网 Qwen 服务；新技能用注入的网关端点或模型网关域名。
    // 三种都认，其它 URL 一律放行（技能里正常访问页面的 fetch 不能被改写）。
    const target=String(url);
    if(!(target.includes('10.90.50.146')||target===String(endpoint)||target.includes('apigw-dgg-b0.huawei.com')))return passthrough(url,opts);
    let payload={};
    try{payload=JSON.parse(opts?.body||'{}');}catch(_){}
    if(!Array.isArray(payload.messages))return passthrough(url,opts);
    const model=profile.model||payload.model;
    const body={model,messages:payload.messages,max_tokens:payload.max_tokens||2048,stream:false,temperature:0,
      ...(/glm|deepseek|kimi|qwen/i.test(String(model))?{chat_template_kwargs:{enable_thinking:false}}:{})};
    let response;
    try{response=await passthrough(endpoint,{method:'POST',headers,body:JSON.stringify(body)});}
    catch(cause){
      const detail=String(cause?.message||cause);
      throw Object.assign(new Error('answer_service_transport_error: '+detail),{safeCode:'skill_model_transport_error'});
    }
    if(!response.ok){
      let detail='';try{detail=String(await response.clone().text()).slice(0,200);}catch(_){}
      throw Object.assign(new Error('answer_service_http_'+response.status+(detail?' '+detail:'')),{safeCode:'skill_model_http_status'});
    }
    let data=null;
    try{data=await response.json();}catch(_){}
    // 技能只读 choices[0].message.content，这里统一换成 OpenAI 形状，顺带把网关错误消息透出来。
    if(!data||!Array.isArray(data.choices)){
      const reason=String(data?.error?.message||data?.error||data?.message||'').slice(0,200);
      throw Object.assign(new Error('answer_service_invalid_response'+(reason?' '+reason:'')),{safeCode:'skill_model_invalid_response'});
    }
    const content=String(data.choices?.[0]?.message?.content||'');
    return new Response(JSON.stringify({choices:[{message:{content}}]}),{status:200,headers:{'Content-Type':'application/json'}});
  };
}
async function performSkill(action,run){
  const skillId=action.tool.slice('skill:'.length);
  const skill=BrowserAgentSkillRegistry.get(skillId);
  let status='rejected',error=null,executionReceipt=null,failureInfo=null,executionPhase='skill_validate';
  let skillPulse=null,skillPulseSave=null;
  if(!skill||typeof skill.script!=='function'){
    error='未找到技能：'+skillId;failureInfo=BrowserAgentActionErrors.classify(Object.assign(Error('SKILL_NOT_FOUND'),{dispatched:false}),'skill_validate');
  }else{
    s.ledger[action.action_id]={status:'executing',action:clone(action),time:new Date().toISOString()};
    s.approvedAction=null;s.state='executing';progress('skill','正在执行技能：'+(skill.meta?.name||skillId),action.tool);await commit();
    if(s.paused||s.cancelRequested||run!==generation){status='rejected';error='技能派发前任务已暂停或取消，未执行。';}
    else{
      try{
        executionPhase='skill_execute';
        const t=localRuntime.tasks[s.task?.task_id];
        if(t){t.deadline=Math.max(t.deadline||0,Date.now()+4*60*60*1000);await localRuntime.save();}
        const hooks={
          report(label){const text=String(label||'').slice(0,500);progress('skill',text);log('skill',text);publish();},
          check(){if(s.paused||s.cancelRequested||run!==generation)throw Object.assign(Error('SKILL_DISARMED'),{code:'SKILL_DISARMED',dispatched:false});},
        };
        const waitTabLoaded=()=>new Promise(res=>{const dl=Date.now()+30000,listener=(id,info)=>{if(id===s.tabId&&info.status==='complete'){chrome.tabs.onUpdated.removeListener(listener);res();}};chrome.tabs.onUpdated.addListener(listener);(async()=>{while(Date.now()<dl){try{if((await chrome.tabs.get(s.tabId)).status==='complete'){chrome.tabs.onUpdated.removeListener(listener);res();return;}}catch(_){}await new Promise(r=>setTimeout(r,300));}chrome.tabs.onUpdated.removeListener(listener);res();})();});
        // 页面调用必须带超时：CDP 偶尔不再返回（标签被替换、渲染进程挂住），
        // 没有超时的 await 会让整个技能静默挂死，随后后台被 MV3 回收，记录停在半空。
        const withTimeout=(promise,ms,code)=>new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Object.assign(Error(code),{code,dispatched:true})),ms);Promise.resolve(promise).then(value=>{clearTimeout(timer);resolve(value);},error=>{clearTimeout(timer);reject(error);});});
        const page=BrowserAgentPageShim.createPageShim({
          evaluate:(expr)=>withTimeout(executor.evaluate(expr),25000,'PAGE_EVALUATE_TIMEOUT'),
          navigate:async(url)=>{await withTimeout((async()=>{await chrome.tabs.update(s.tabId,{url});await waitTabLoaded();})(),60000,'PAGE_NAVIGATE_TIMEOUT');},
          getUrl:()=>s.tabUrl,
          close:async()=>{},
          tabId:s.tabId,hooks,
        });
        // 写死的答题请求 → 转发到决策模型（复用 model-client 的鉴权头与协议处理）
        const originalFetch=globalThis.fetch;
        const decisionProfile=t?.profiles?.decision;
        const decisionEndpoint=decisionProfile?BrowserAgentLocal.modelEndpoint(decisionProfile):null;
        if(decisionEndpoint){
          globalThis.fetch=skillAnswerFetch(decisionProfile,{fetcher:originalFetch});
          // 技能不再自带内网地址与 sk- 密钥：端点、模型名、鉴权都从这里取，框架按当前 profile 转发。
          globalThis.BrowserAgentSkillModel={endpoint:decisionEndpoint,model:decisionProfile?.model||null,
            ask:async({messages,max_tokens}={})=>{
              const response=await globalThis.fetch(decisionEndpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:decisionProfile?.model,messages,max_tokens:max_tokens||2048,temperature:0})});
              const data=await response.json();
              return {content:String(data?.choices?.[0]?.message?.content||''),usage:data?.usage||{}};
            }};
        }
        const originalConsoleLog=console.log;
        console.log=(...args)=>{try{const text=args.map(a=>typeof a==='string'?a:(a&&typeof a==='object'?JSON.stringify(a):String(a))).join(' ');if(text)hooks.report(text);}catch(_){}};
        try{
          executor.skillExecution=true;
          // 整门课会在这一次调用里跑完（几十分钟到数小时），先把看门狗从 10 分钟延到 4 小时。
          keepAliveForSkill();
          // MV3 后台在没有扩展 API 调用时 30 秒就会被回收，而技能大部分时间只是 await
          // 页面状态。4cb43f35 / fbf4ac0b 都是这样断的，记录里毫无征兆。这里 20 秒摸一次
          // 轻量 API 续命，60 秒回写一次记录，让「还活着」在记录里可观察。
          skillPulse=setInterval(()=>{try{void chrome.runtime.getPlatformInfo()?.catch?.(()=>{});}catch(_){}} ,20000);
          let pulseTicks=0;
          skillPulseSave=setInterval(()=>{try{
            pulseTicks++;
            // 每 5 分钟在记录里留一行「还活着」：后台被 Chrome 回收时不会有任何回调，
            // 只有这个时间戳能把「被回收」和「卡死」区分开（e5c435f3 就死在视频切换的那一秒）。
            if(pulseTicks%5===0)log('pulse','技能仍在运行（'+pulseTicks+' 分钟），记录每 60 秒回写一次');
            void save().catch(()=>{});
          }catch(_){}} ,60000);
          const skillResult=await skill.script(page);
          executionReceipt={ok:!!skillResult?.ok,method:'skill',skill_id:skillId,result:skillResult};
          status='executed';
        }finally{executor.skillExecution=false;if(skillPulse){clearInterval(skillPulse);skillPulse=null;}if(skillPulseSave){clearInterval(skillPulseSave);skillPulseSave=null;}globalThis.fetch=originalFetch;try{delete globalThis.BrowserAgentSkillModel;}catch(_){}console.log=originalConsoleLog;}
      }catch(cause){
        if(typeof cause?.dispatched!=='boolean'){try{cause.dispatched=false;}catch(_){}}
        // 技能自己抛的普通 Error 没有 code，以前会被归成「动作执行被中断」，把
        // 「目录未加载」这类可读原因盖掉；这里统一标成 SKILL_FAILED，detail 仍是原话。
        if(!cause?.code){try{cause.code='SKILL_FAILED';}catch(_){}}
        failureInfo=BrowserAgentActionErrors.classify(cause,executionPhase);
        const code=failureInfo.code;status=failureInfo.status;s.errorCode=code;s.errorPhase=failureInfo.diagnostic.phase;
        error=failureInfo.message+'（'+code+'）';
        // 技能是被暂停/换代打断的：真正的原因在 s.pauseReason，别让它被 SKILL_DISARMED 盖掉。
        const pauseCause=String(s.pauseReason||'').trim();
        if(pauseCause&&!error.includes(pauseCause))error+='；暂停原因：'+pauseCause;
        log('execution_diagnostic',code+' / '+status+' / '+failureInfo.diagnostic.phase+' / '+failureInfo.diagnostic.dispatch_state+' / '+failureInfo.diagnostic.detail);
      }
    }
  }
  s.ledger[action.action_id]={status,action:clone(action),time:new Date().toISOString(),...(executionReceipt?{skill_result:clone(executionReceipt.result)}:{}),...(failureInfo?{diagnostic:clone(failureInfo.diagnostic),dispatched:false}:{}),...(error?{error}:{})};
  s.result={...(executionReceipt?clone(executionReceipt):{}),action_id:action.action_id,status,...(error?{error}:{})};
  s.pendingAction=null;s.approvedAction=null;
  log('action',action.tool+': '+status+' (skill result recorded).');
  if(terminal.has(s.task?.state)){s.paused=true;s.state=s.task.state;}
  else if(s.cancelRequested||run!==generation){s.paused=true;s.state=s.cancelRequested?'cancelled':'paused';}
  else if(status==='uncertain'||status==='rejected'){s.paused=true;s.state='paused';s.error=error;}
  else if(s.paused)s.state='paused';else s.state='running';
  await commit();
}
async function perform(action,run) {
  if (s.paused || s.downloadHold || s.cancelRequested || run!==generation) return;
  try{BrowserAgentBridge?.notify('action',{tool:action.tool,target:action.arguments?.target||action.arguments?.url||null,text:String(action.arguments?.text||'').slice(0,80),reason:String(action.reason||'').slice(0,160),step:s.task?.step||0});}catch(_){}
  if (action.tool && action.tool.startsWith('skill:')) { await performSkill(action, run); return; }
  executor.executionGeneration=run;
  // 等待动作参数容错：time 超范围/缺失时钳到合法区间（0.5..5s），而不是拒绝后暂停任务。
  if(action.tool==='browser_wait_for'){const raw=Number(action.arguments?.time);action.arguments={time:Number.isFinite(raw)?Math.min(5,Math.max(0.5,raw)):2};}
  let status='rejected', error=null,causalWindow=null,downloadScope=null,layoutRejected=false,reusedDownload=null,executionReceipt=null,failureInfo=null,executionPhase='validation';
  try {executor.validate(action);} catch (cause) {failureInfo=BrowserAgentActionErrors.classify(cause,'validation');layoutRejected=BrowserAgentExecutor.canReobserve(failureInfo.code,failureInfo.dispatched,s.permissionMode,s.recoveryCount||0);error=layoutRejected?'STALE_SNAPSHOT：页面在推理期间已改变；未执行旧引用，重新观察后决策。':'Action rejected: unsupported arguments or stale snapshot target.';}
  if (!error) {
    // Durable at-most-once boundary BEFORE issuing any CDP input. A crash => uncertain.
    s.ledger[action.action_id]={status:'executing',action:clone(action),time:new Date().toISOString()};
    s.approvedAction=null;s.state='executing';progress('executing','正在执行已批准操作',action.tool);await commit();
    if(s.paused||s.cancelRequested||run!==generation){failureInfo=BrowserAgentActionErrors.classify(Error('EXECUTION_DISARMED'),'durable_boundary');status='rejected';error='动作派发前任务已暂停或取消，未派发点击或输入。';}
    else {
      
      try {
         
         if(s.server===BrowserAgentLocal.LOCAL&&action.tool==='browser_visual_click'&&scopeIntent(action).explicit){const scopes=downloadWindows.filter(w=>w.taskId===s.task?.task_id&&w.expectedUrl===s.tabUrl);reusedDownload=s.downloads?.find(r=>r.state==='complete'&&r.exists===true&&r.bytes_received>0&&['safe','accepted','allowlisted','deepScannedSafe'].includes(r.danger)&&scopes.some(w=>w.actionId===r.source_action_id))||null;}
         if(executor.groundAction&&['browser_click','browser_type'].includes(action.tool)){
           executionPhase='dom_grounding';const grounding=await executor.groundAction(action);
           if(grounding){
             s.grounding={...grounding,action_id:action.action_id};
             if(s.server===BrowserAgentLocal.LOCAL&&grounding.download_intent?.url){
               const matching=downloadWindows.filter(w=>w.taskId===s.task?.task_id&&w.expectedUrl===grounding.download_intent.url);
               reusedDownload=s.downloads?.find(r=>r.state==='complete'&&r.exists===true&&r.bytes_received>0&&['safe','accepted','allowlisted','deepScannedSafe'].includes(r.danger)&&matching.some(w=>w.actionId===r.source_action_id))||null;
             }
             const frame=s.lastSubmission?.arguments?.observation;
             if(frame?.snapshot_id===action.observation_id){
               await shareObservation(frame,{phase:'grounding',action_id:action.action_id,grounding:s.grounding});
             }
             publish();
           }
         }
         if(reusedDownload){status='executed';log('download','已确认同一链接下载完成，本次未重复点击。');}
         else {executionPhase='model_grounding';await verifyModelGrounding(action);executionPhase='prepare_dispatch';
         causalWindow=await beginCausalTabWindow(action,run);executor.allowNewContext=!!causalWindow;
          downloadScope=beginDownloadWindow(action);if(downloadScope?.explicit&&action.tool==='browser_visual_click'&&/\.pdf(?:[?#]|$)|\/pdf\//i.test(s.tabUrl))downloadScope.expectedUrl=s.tabUrl;await save();
          if(taskRecords.status.status!=='ready')throw Object.assign(Error('PROJECT_LOG_WRITE_FAILED'),{code:'PROJECT_LOG_WRITE_FAILED',dispatched:false});
          if(s.paused||s.cancelRequested||run!==generation)throw Object.assign(Error('EXECUTION_DISARMED'),{code:'EXECUTION_DISARMED',dispatched:false});
          if(action.tool==='browser_close_tab')s.expectedTabClosure=action.arguments.tab_id??s.tabId;
          // PDF 查看器页面的保存按钮走浏览器原生「另存为」流程：UI 点击会弹出原生对话框，
          // 且没有任何扩展 API 能关掉它，任务完成后弹框残留在屏幕上。当前标签地址本身
          // 就是 .pdf 文件且点击意图是下载时，改走 chrome.downloads.download({saveAs:false})
          // —— 该路径从不弹保存对话框，直接落盘；回执仍落在 downloadScope（expectedUrl
          // 已绑定页面地址），关联与验收逻辑完全不变。
          if(downloadScope?.explicit&&downloadScope.expectedUrl&&/^https?:/i.test(downloadScope.expectedUrl)&&s.server===BrowserAgentLocal.LOCAL){
            log('download','PDF 查看器下载改走直连 API（saveAs:false），不触发原生另存为对话框。');
            executionPhase='dispatch';
            try{
              await chrome.downloads.download({url:downloadScope.expectedUrl,saveAs:false});
              executionReceipt={ok:true,executed:true,synthetic:false,method:'downloads_api',dispatch_only:true,effect_verified:false,download_via_api:true};
              status='executed';
            }catch(apiError){
              log('download','直连下载失败，回退 UI 点击路径：'+String(apiError?.message||apiError).slice(0,200));
              const execution=await executor.executeAction(action);executionReceipt=execution;resolveDownloadIntent(downloadScope,execution);status='executed';
            }
          }else{
            executionPhase='dispatch';const execution=await executor.executeAction(action);executionReceipt=execution;resolveDownloadIntent(downloadScope,execution);status='executed';
          }
          }
      }catch (cause) {
        failureInfo=BrowserAgentActionErrors.classify(cause,executionPhase);
        const code=failureInfo.code;status=failureInfo.status;s.errorCode=code;s.errorPhase=failureInfo.diagnostic.phase;
        if(status==='rejected'&&downloadScope)downloadWindows=downloadWindows.filter(w=>w!==downloadScope);
         layoutRejected=BrowserAgentExecutor.canReobserve(code,failureInfo.dispatched,s.permissionMode,s.recoveryCount||0);
         if(code==='LAYOUT_CHANGED'){
            const frame=s.lastSubmission?.arguments?.observation;
            if(s.grounding?.action_id===action.action_id&&frame?.snapshot_id===action.observation_id){
              s.grounding={...s.grounding,layout_changed:true};
              await shareObservation(frame,{phase:'grounding',action_id:action.action_id,grounding:s.grounding});
            }else s.grounding=null;
          }
        error=failureInfo.message+'（'+code+'）'+(status==='rejected'?'；尚未派发点击或输入，已暂停。继续将提交拒绝结果并重新观察，不重放旧动作。':'；可能已经派发，效果不确定，已暂停且不会自动重放。');
        if(layoutRejected)error=code+'：'+String(cause?.reason||'目标或布局需要重新核对').slice(0,500)+'，未派发动作；自动提交拒绝结果并重新观察，让模型根据最新页面决定下一步，不重放旧动作。';
         log('execution_diagnostic',code+' / '+status+' / '+failureInfo.diagnostic.phase+' / '+failureInfo.diagnostic.dispatch_state+' / '+failureInfo.diagnostic.detail);
      } finally {executor.allowNewContext=false;}
    }
  }
  if(layoutRejected){s.recoveryCount=(s.recoveryCount||0)+1;progress('observing','重新观察并核对目标','未派发旧动作 · 自动恢复 '+s.recoveryCount+'/3');await new Promise(resolve=>setTimeout(resolve,600));}
  else if(status==='executed'){s.recoveryCount=0;s.observeRetries=0;s.autoSkillResumes=0;}
  s.ledger[action.action_id]={status,action:clone(action),time:new Date().toISOString(),...(executionReceipt?.result?{native_result:(({status,method,ok,typed_value,value_corrected,value_mismatch,auto_commit,url,title})=>({status,method,ok,typed_value,value_corrected,value_mismatch,auto_commit,url,title}))(executionReceipt.result)}:{}),...(failureInfo?{diagnostic:clone(failureInfo.diagnostic),...(typeof failureInfo.dispatched==='boolean'?{dispatched:failureInfo.dispatched}:{})}:{}),...(downloadScope?{download_intent:downloadScope.explicit===true}:{}),...(error?{error}:{})};
  s.result={...(executionReceipt?clone(executionReceipt):{}),action_id:action.action_id,status,...(failureInfo?{error_code:failureInfo.code,error_phase:failureInfo.diagnostic.phase,execution_diagnostic:clone(failureInfo.diagnostic),...(typeof failureInfo.dispatched==='boolean'?{dispatched:failureInfo.dispatched}:{})}:{}),...(error?{error}:{}),...(reusedDownload?{dispatched:false,reused_download:clone(reusedDownload),reason:'相同链接已有完成下载回执；未重复点击，请继续其他要求或请求验收。'}:{})};
  s.pendingAction=null;s.approvedAction=null;
  log('action',action.tool+': '+status+' (dispatch is not effect verification).');
  if(terminal.has(s.task?.state)){s.paused=true;s.state=s.task.state;}
  else if(s.cancelRequested||run!==generation){s.paused=true;s.state=s.cancelRequested?'cancelled':'paused';}
  else if((status==='uncertain'||status==='rejected')&&!layoutRejected){s.paused=true;s.state='paused';s.error=error;}
  else if(s.paused)s.state='paused';else s.state='running';
  await commit();
  if(Number.isInteger(executionReceipt?.follow_tab_id)&&!s.paused&&!s.cancelRequested&&run===generation)await followExplicitTaskTab(executionReceipt,action);
  s.expectedTabClosure=null;
  if(status==='executed'&&downloadScope?.explicit)await waitForDownloadCreation(downloadScope);
  await settleCausalTabWindow(causalWindow,status);
}
let contextCommandBusy=false;
// 命令桥 SW 内部入口：command-bridge.js 直调（sendMessage 在 SW 内部无法投递给自己）。
// 走完整 command() 纪律（expectedTabId 校验、waitForIdle、串行队列），sender 视作侧栏。
globalThis.BrowserAgentCommand = message => command(message,{id:chrome.runtime.id,url:chrome.runtime.getURL('sidepanel.html')});
async function command(message,sender){
 if(['flushProjectLogs'].includes(message?.type)||message?.type==='getState'||message?.type==='devBootstrap'||message?.type==='testModelProfile'||message?.type==='setObservationMode'&&(busy||cancellationBusy))return commandImpl(message,sender);
 await ready;const expected=panelTargetCommands.has(message?.type)?panelTabId:viewTabId;if(message?.expectedTabId!=null&&expected!==null&&message.expectedTabId!==expected)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});await waitForIdle();contextCommandBusy=true;
 try{return await commandImpl(message,sender);}finally{contextCommandBusy=false;schedule();}
}
async function commandImpl(message,sender) {
  await ready;
  // Content scripts and websites cannot acquire authority, credentials or state.
  if(sender?.id===chrome.runtime.id&&sender?.url?.split('#')[0]===chrome.runtime.getURL('sidepanel.html')){
    if(message.type==='flushProjectLogs'){try{await taskRecords.flush();await flushProjectContexts();await save();return {projectLogs:taskRecords.status};}catch{return {projectLogs:taskRecords.status};}}
     if(message.type==='setProjectLogDirectory'){try{await taskRecords.setDirectory(message.directory);return {projectLogs:taskRecords.status};}catch(error){return {projectLogs:taskRecords.status,error:String(error?.message||'项目日志目录设置失败')};}}
   }
  if (sender?.id!==chrome.runtime.id || sender?.url!==chrome.runtime.getURL('sidepanel.html')) throw Error('Only the extension side panel document may issue commands.');
  if (!message || typeof message.type!=='string') throw Error('Invalid message.');
  // 命令桥（command-bridge.js SW 内部转发）：start/pause/resume/cancel/newTask/getState 复用侧栏同一路径。
  if(message.type==='bridgeStart'||message.type==='bridgeCommand'){
    const inner={...message,type:message.type==='bridgeStart'?'start':String(message.command||'')};
    delete inner.command;
    // ensureBootstrap：无侧栏引导——锚定标签 + 自动连接（LOCAL 免 token），不触发任务。
    if(inner.type==='ensureBootstrap'){
      if(Number.isInteger(message.tabId))await updatePanelIdentity(message.tabId);
      if(!s.connected){
        if(s.server!==BrowserAgentLocal.LOCAL){
          // 远程模式未配置过：仅报告状态，不擅自连接（连接目标需用户在设置里确认过）
          return publicState();
        }
        s.autoAuth=true;
        const caps=await api('browser_capabilities',{}, {server:s.server,token});
        if(caps.ready!==true)throw Object.assign(Error(),{uiCode:'MODEL_SETTINGS_FAILED'});
        s.connected=true;
      }
      if(!s.task&&!s.request&&!s.submission&&!s.result){s.state=s.connected?(s.tabId==null?'connected':'authorized'):'disconnected';}
      await refreshPopupPolicy();await commit();
      return publicState();
    }
    // 桥的 start 默认后台新标签（command-bridge.js 已设 start_mode），授权目标沿用当前绑定 tab
    if(inner.type==='start'){if(!Number.isInteger(s.tabId))throw Object.assign(Error(),{uiCode:'TAB_MISSING'});inner.expectedTabId=s.tabId;}
    return commandImpl(inner,{id:chrome.runtime.id,url:chrome.runtime.getURL('sidepanel.html')});
  }
  if(message.type==='setObservationMode'&&(busy||cancellationBusy))throw Object.assign(Error(),{uiCode:'TASK_BUSY'});
  if(message.type==='getState'){if(!busy){void refreshRemoteProgress();downloadEvent(async()=>{await recoverDownloadEvents();await refreshDownloads();await flushDownloadOutbox();});}return publicState();}
  if(message.type==='devBootstrap'&&Number.isInteger(message.tabId)&&busy){await updatePanelIdentity(message.tabId);return publicState();}
  if(message.type!=='devBootstrap'){
    if(panelTargetCommands.has(message.type)){
      const target=await validatePanelTarget(message);await waitForIdle();await switchTabContext(target);activateContext(target);
    }else{
      if(message.expectedTabId!=null&&message.expectedTabId!==viewTabId&&viewTabId!==null)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
      await waitForIdle();if(viewTabId!==null)activateContext(viewTabId);
    }
  }
  const scoped=new Set(['start','approve','resume','pause','cancel','newTask','authorize','allowSitePopups','revealDownload']);
  if(scoped.has(message.type)&&(pendingTabId!==null||switchingTab||(message.expectedTabId!=null&&message.expectedTabId!==s.tabId)))throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
  switch(message.type) {
    case 'selectTask': {
      const target=[s,...Object.values(tabContexts)].find(c=>c?.task?.task_id===message.taskId);if(!target)throw Object.assign(Error(),{uiCode:'TAB_MISSING'});
      viewTabId=target.tabId;activateContext(target.tabId);await commit();break;
    }
    case 'newTask': {
      if(busy||cancellationBusy||s.request||s.submission||s.result||s.resumeRequest||(s.task&&!terminal.has(s.task.state)))throw Object.assign(Error(),{uiCode:'TASK_ACTIVE'});
      await persistProjectContext(clone(s));
      generation++;executor.invalidate();s.task=null;s.pendingAction=null;s.approvedAction=null;s.ledger={};s.downloads=[];s.downloadOutbox=null;s.downloadAcks=[];s.downloadReconciliation=null;s.downloadHold=false;s.downloadDiagnostics=null;s.downloadRecoveryAttempted=false;s.downloadBaselineIds=null;s.lastSubmission=null;s.instruction='';s.progress=null;s.captureStatus=null;s.grounding=null;s.monitorStatus=null;s.waitingMessage='';s.timing=null;s.error=null;s.errorCode=null;s.errorPhase=null;s.cancelRequested=false;s.cancelTaskId=null;s.autoCount=0;s.paused=true;s.state=s.connected?(s.tabId==null?'connected':'authorized'):'disconnected';s.log=[];await commit();break;
    }
    case 'getModelProfiles': return {...publicState(),modelProfiles:await readModelProfiles()};
    case 'saveModelProfiles': return {...publicState(),modelProfiles:await writeModelProfiles(message.roles)};
    case 'resetModelProfiles': return {...publicState(),modelProfiles:await writeModelProfiles({decision:{mode:'default'},verification:{mode:'default'},grounding:{mode:'dom'}},true)};
    case 'testModelProfile': {
      if(!['decision','grounding','verification'].includes(message.role))throw Object.assign(Error('无效的角色'),{uiCode:'MODEL_TEST_FAILED'});
      let base;try{const u=new URL(message.endpoint||'');if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.search||u.hash)throw Error();base=u.href.replace(/\/$/,'');}catch{throw Object.assign(Error('接口地址无效'),{uiCode:'MODEL_TEST_FAILED'});}
      if(typeof message.model!=='string'||!message.model.trim())throw Object.assign(Error('请填写模型名称'),{uiCode:'MODEL_TEST_FAILED'});
      const protocol=message.protocol||'openai';
      if(!['openai','systemone','anthropic','responses'].includes(protocol)||protocol==='systemone'&&message.role!=='verification')throw Object.assign(Error('不支持的模型协议'),{uiCode:'MODEL_TEST_FAILED'});
      const saved=s.server===BrowserAgentLocal.LOCAL?(await localRuntime.profiles()).roles[message.role]:(await storedModelProfiles())[s.server]?.roles?.[message.role];
      const profile=BrowserAgentLocal.mergeProfileKey(saved,{mode:'custom',endpoint:base,model:message.model.trim(),protocol,api_key:typeof message.api_key==='string'?message.api_key:'',clear_key:message.clear_key===true,...(message.role==='verification'?{selection_policy:message.selection_policy||'maximum_probability'}:{})});
      if(profile.api_key&&(/[\r\n]/.test(profile.api_key)||profile.api_key.length>8192))throw Object.assign(Error('API Key 格式无效'),{uiCode:'MODEL_TEST_FAILED'});
      try{
        return await localRuntime.testProfile(message.role,profile);
      }catch(error){
        const descriptions={timeout:'连接超时',http_status:'接口返回 HTTP '+(error.status||'错误'),transport_error:'无法连接模型服务',invalid_response:'接口未返回完整、有效的文本应答',invalid_json:'模型未返回有效 JSON',invalid_review:'System One 未返回有效的就绪判断',response_truncated:'模型输出被截断，请检查服务的生成上限',response_refused:'模型拒绝了测试请求',provider_error:'模型服务返回错误'};
        throw Object.assign(Error(descriptions[error?.safeCode]||'模型测试失败'),{uiCode:'MODEL_TEST_FAILED'});
      }
    }
    case 'setObservationMode': {
      if(!['auto','dom','gui'].includes(message.mode))throw Error('Invalid observation mode');
      if(busy||cancellationBusy)throw Object.assign(Error(),{uiCode:'TASK_BUSY'});
      s.observationMode=s.server===BrowserAgentLocal.LOCAL?'auto':message.mode;captureUnavailable.clear();
      await chrome.storage.local.set({browserAgentObservationMode:s.observationMode});
      // Do not clear or mutate request/submission/result journals, including retained images.
      log('observation','Observation mode changed for future fresh observations: '+message.mode);await commit();break;
    }
    case 'setPermissionMode': {
      if(!['auto','confirm'].includes(message.mode))throw Error('Invalid permission mode');
      s.permissionMode=message.mode;await chrome.storage.local.set({browserAgentPermissionMode:message.mode});
      if(message.mode==='confirm'){s.approvedAction=null;if(s.pendingAction&&mutating.has(s.pendingAction.tool)&&!s.paused)s.state='pending_confirmation';}
      else if(s.state==='pending_confirmation'&&!s.paused){s.state='running';schedule();}
      log('permission',message.mode==='auto'?'Automatic current-website actions enabled.':'Step confirmation enabled.');await commit();break;
    }
    case 'allowSitePopups': await allowCurrentSitePopups();await commit();break;
    case 'allowAllSitePopups': await allowAllSitePopups();await commit();break;
    case 'popupGlobalStatus': return {allowed:await popupsGlobalAllowed()};
    case 'resetPopupPermissions': await resetSitePopupPermissions();await commit();break;
    case 'returnToContinuedTask': {
      const c=selectedContext();if(message.expectedTabId!==c.tabId||message.taskId!==c.continuedTaskId)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
      const target=[s,...Object.values(tabContexts)].find(item=>item.task?.task_id===c.continuedTaskId&&item.tabId!==c.tabId);if(!target)throw Object.assign(Error(),{uiCode:'TAB_MISSING'});
      const tab=await chrome.tabs.get(target.tabId);await chrome.tabs.update(tab.id,{active:true});if(chrome.windows?.update)await chrome.windows.update(tab.windowId,{focused:true});break;
    }
    case 'revealDownload': {
      if(!Number.isInteger(message.downloadId)||message.downloadId<0)throw Object.assign(Error(),{uiCode:'DOWNLOAD_NOT_AVAILABLE'});
      if(message.expectedTaskId!==s.task?.task_id||message.expectedTabId!==s.tabId)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
      const receipt=s.downloads?.find(r=>r.download_id===message.downloadId&&r.state==='complete'&&['exact_url','tab_request','task_event'].includes(r.attribution));
      if(!receipt||s.task?.state!=='completed'||s.task?.outcome?.verification_status!=='passed')throw Object.assign(Error(),{uiCode:'DOWNLOAD_NOT_AVAILABLE'});
      const items=await chrome.downloads.search({id:receipt.download_id});const item=items?.find(i=>i.id===receipt.download_id);
      if(!item||item.state!=='complete'||item.exists===false||!['safe','accepted','allowlisted','deepScannedSafe'].includes(item.danger||'safe'))throw Object.assign(Error(),{uiCode:'DOWNLOAD_NOT_AVAILABLE'});
      if(message.expectedTaskId!==s.task?.task_id||message.expectedTabId!==s.tabId||!s.downloads?.some(r=>r.download_id===item.id&&r.state==='complete'))throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
      await chrome.downloads.show(item.id);break;
    }
    case 'getState': void refreshRemoteProgress();downloadEvent(async()=>{await recoverDownloadEvents();await flushDownloadOutbox();});return publicState();
    case 'devBootstrap': {
      if(Number.isInteger(message.tabId))await updatePanelIdentity(message.tabId);
      // Switching only changes conversation context; execution remains disarmed.
      if(!s.connected){
         if(s.server===BrowserAgentLocal.LOCAL){s.autoAuth=true;}else if(!token){const r=await fetch(s.server+'/extension/session',{method:'POST',mode:'cors',credentials:'omit',cache:'no-store',headers:{'Content-Type':'application/json'},body:'{}'});if(!r.ok)throw Error('Current workstation not authorized.');s.autoAuth=true;}
        const caps=await api('browser_capabilities',{}, {server:s.server,token});
        if(caps.ready!==true)throw Error('Remote model not ready.');
        s.connected=true;
      }
      if(!s.task&&!s.request&&!s.submission&&!s.result){s.state=s.connected?(s.tabId==null?'connected':'authorized'):'disconnected';}
      await refreshPopupPolicy();await commit();break;
    }

    case 'connect': {
      if (busy || (s.connected && (s.request || s.submission || (s.task&&!terminal.has(s.task.state)&&!s.cancelRequested)))) throw Error('Cancel or reconcile the existing run before changing connection.');
      const server=serverURL(message.server);
      if((s.request||s.submission)&&server!==s.server)throw Error('Reconnect to the retained request server to reconcile it first.');
      if (server!==BrowserAgentLocal.LOCAL&&!await chrome.permissions.contains({origins:[new URL(server).protocol+'//'+new URL(server).hostname+'/*']})) throw Error('Grant server host permission during Connect.');
       const provided=typeof message.token==='string'?message.token.trim():'';
       let automatic=false;
       if(server===BrowserAgentLocal.LOCAL){automatic=true;}else if(!provided){const r=await fetch(server+'/extension/session',{method:'POST',mode:'cors',credentials:'omit',cache:'no-store',headers:{'Content-Type':'application/json'},body:'{}'});if(!r.ok)throw Error('Current workstation not authorized.');automatic=true;}
       const remoteCapabilities=await api('browser_capabilities',{}, {server,token:provided,autoAuth:automatic});
       if(remoteCapabilities.ready!==true)throw Error('Remote model not configured.');
       await chrome.storage.local.set({browserAgentRemembered:{server},browserAgentRuntimeChosen:true});token=provided;s.autoAuth=automatic;s.server=server;s.connected=true;s.paused=true;s.state='connected';s.error=null;s.errorCode=null;s.errorPhase=null;log('connection',automatic?'开发机自动连接，无需访问令牌。':'已连接。');await commit();break;
     }
     case 'authorize': {
      if(busy||s.request||s.submission||(s.task&&!terminal.has(s.task.state)&&!s.cancelRequested))throw Object.assign(Error(),{uiCode:'TASK_ACTIVE'});
      await persistProjectContext(clone(s));
      if(!Number.isInteger(message.tabId))throw Object.assign(Error(),{uiCode:'TAB_MISSING'});
      let tab;
      try{tab=await chrome.tabs.get(message.tabId);}catch(_){throw Object.assign(Error(),{uiCode:'TAB_MISSING'});}
      if(!tab.url)throw Object.assign(Error(),{uiCode:'TAB_URL_UNAVAILABLE'});
      if(tab.url!=='about:blank'){try{origin(tab.url);}catch(_){throw Object.assign(Error(),{uiCode:'TAB_UNSUPPORTED'});}}
      await executor.detach();s.tabId=tab.id;s.tabUrl=tab.url;s.task=null;s.pendingAction=null;s.ledger={};s.result=null;s.request=null;s.submission=null;s.lastSubmission=null;s.cancelRequested=false;s.recovered=false;
      s.tabSessions[String(tab.id)] ||= s.sessionId+':'+tab.id;
      s.paused=true;s.state='authorized';s.error=null;s.errorCode=null;s.errorPhase=null;log('authority','Explicitly bound to tab '+tab.id+'. Active-tab changes do not retarget this executor.');await commit();break;
    }
    case 'start': {
      await taskRecords.initialize();if(taskRecords.status.status!=='ready')throw Object.assign(Error(),{uiCode:'PROJECT_LOG_UNAVAILABLE'});
      await flushProjectContexts();
      const newBackground=message.start_mode==='new_tab';if(!['current','new_tab',undefined].includes(message.start_mode)||newBackground&&s.server!==BrowserAgentLocal.LOCAL)throw Error('Invalid start mode');
      let requestedStart='about:blank';if(newBackground&&message.start_url){if(typeof message.start_url!=='string')throw Error('Invalid start URL');const u=new URL(message.start_url);if(!['http:','https:'].includes(u.protocol)||u.username||u.password)throw Error('Invalid start URL');requestedStart=u.href;}
      if(!s.connected||!Number.isInteger(s.tabId))throw Error('Connect and explicitly authorize a tab first.');
      if(busy||!newBackground&&(s.request||s.submission||(s.task&&!terminal.has(s.task.state)&&!s.cancelRequested)))throw Error('An existing task/request must be cancelled or reconciled first.');
      if(typeof message.instruction!=='string'||!message.instruction.trim()||message.instruction.length>10000)throw Error('Instruction must contain 1..10000 characters.');
      if(s.server!==BrowserAgentLocal.LOCAL&&s.observationMode==='gui'&&chrome.permissions?.contains&&!await chrome.permissions.contains({origins:['<all_urls>']})){
         const target=await chrome.tabs.get(s.tabId),[active]=await chrome.tabs.query({active:true,windowId:target.windowId});
         if(active?.id!==s.tabId)throw Object.assign(Error(),{uiCode:'CAPTURE_SETUP_REQUIRED'});
         try{await chrome.tabs.captureVisibleTab(target.windowId,{format:'jpeg',quality:10});}
         catch(_){throw Object.assign(Error(),{uiCode:'CAPTURE_SETUP_REQUIRED'});}
       }
       let tab=await chrome.tabs.get(s.tabId);const allowed=s.server===BrowserAgentLocal.LOCAL?['*']:[origin(tab.url)];
      if(!newBackground&&tab.url!=='about:blank'&&!allows(allowed,tab.url))throw Error('Authorized tab is outside the requested origins.');
      const modelProfiles=await ensureModelProfiles();
      if(message.expectedTabId!=null&&(s.tabId!==message.expectedTabId||panelTabId!==message.expectedTabId))throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
       await validatePanelTarget(message);
      const modelTab=await chrome.tabs.get(s.tabId);if(modelTab.url!==tab.url)throw Object.assign(Error(),{uiCode:'TAB_CONTEXT_CHANGED'});
      if(newBackground){if(tab.incognito)throw Error('Use a regular browser window');const created=await chrome.tabs.create({windowId:tab.windowId,url:requestedStart,active:false});
        // 截图/原生输入都要求标签在窗口内可见：非 DOM 观测时把任务标签置前，避免 capture_failed / NATIVE_INPUT_TIMEOUT
        if((message.observationMode||s.observationMode||'auto')!=='dom'){try{await chrome.tabs.update(created.id,{active:true});await chrome.windows.update(tab.windowId,{focused:true});}catch(_){}}
        try{await switchTabContext(created.id);activateContext(created.id);tab=created;s.tabUrl=created.url||requestedStart;}catch(error){await chrome.tabs.remove(created.id).catch(()=>{});throw error;}}
      s.startMode=newBackground?'new_tab':'current';s.allowBlankStart=newBackground&&requestedStart==='about:blank';
      s.modelGroundingCheckEnabled=modelProfiles?.roles?.grounding?.mode==='custom';
      s.initialNavigationRetries=0;s.recoveryCount=0;s.log=[];s.timing={startedAt:Date.now(),activeMs:0,activeSince:null,endedAt:null};s.waitingMessage='';
      s.instruction=message.instruction.trim();s.monitorDom=message.monitorDom!==false;s.monitorScreenshot=s.server===BrowserAgentLocal.LOCAL||s.observationMode!=='dom';s.monitorStatus=null;s.captureStatus=null;
      progress('starting','正在创建任务',s.server===BrowserAgentLocal.LOCAL?'本机直连 · 决策/定位模型 · 独立核查':'远程任务服务');
      generation++;s.continuedTaskId=null;s.continuationTabId=null;s.floatingPosition=null;s.originTabId=s.tabId;s.backgroundWaiting=false;s.allowedOrigins=allowed;s.paused=false;s.cancelRequested=false;s.cancelTaskId=null;s.task=null;s.pendingAction=null;s.result=null;s.lastSubmission=null;s.lastSubmittedObservation=null;s.ledger={};s.downloads=[];s.downloadOutbox=null;s.downloadAcks=[];s.downloadReconciliation=null;s.downloadHold=false;s.downloadDiagnostics=null;s.downloadRecoveryAttempted=false;s.downloadBaselineIds=null;await captureDownloadBaseline(s);s.approvedAction=null;s.recovered=false;s.autoCount=0;s.resumeRequest=null;s.error=null;s.errorCode=null;s.errorPhase=null;s.state='starting';
      s.taskTabIds=[s.tabId];s.taskWindowId=tab.windowId;
      const taskSchemas=s.server===BrowserAgentLocal.LOCAL?{...schemas,...BrowserAgentSkillRegistry.toolSchemas()}:Object.fromEntries(Object.entries(schemas).filter(([name])=>!['browser_visual_click','browser_scroll'].includes(name)));
      s.request={tool:'browser_task_create',arguments:{instruction:message.instruction,client_session_id:s.tabSessions[String(s.tabId)]||(s.tabSessions[String(s.tabId)]=s.sessionId+':'+s.tabId),idempotency_key:uid(),allowed_origins:allowed,capabilities:Object.keys(taskSchemas),tool_schemas:taskSchemas,max_steps:40,timeout_s:1800,runtime:{extension_version:chrome.runtime.getManifest().version,merge_direction:'extension_into_colleague',start_mode:s.startMode,initial_tab_id:s.tabId,popup_implementation:'web_navigation_source_v1',web_navigation_listener_available:!!chrome.webNavigation?.onCreatedNavigationTarget}}};
      executor.invalidate();await commit();schedule();break;
    }
    case 'approve': {
      if(s.paused||s.cancelRequested||s.state!=='pending_confirmation'||!s.pendingAction||message.actionId!==s.pendingAction.action_id)throw Error('Approve requires the exact currently displayed action ID.');
      if(!mutating.has(s.pendingAction.tool)||s.ledger[message.actionId])throw Error('Action cannot be approved or replayed.');
      s.approvedAction=message.actionId;s.autoCount=0;s.recoveryCount=0;s.observeRetries=0;s.autoSkillResumes=0;s.state='running';log('approval','User approved exactly action '+message.actionId+'.');await commit();schedule();break;
    }
    case 'pause': generation++;interruptLocal();s.paused=true;s.approvedAction=null;s.state='paused';log('control','Paused locally; a dispatched input cannot be rolled back.');await commit();break;
    case 'resume': {
     s.pauseReason='';
      await taskRecords.initialize();if(taskRecords.status.status!=='ready')throw Object.assign(Error(),{uiCode:'PROJECT_LOG_UNAVAILABLE'});
      await flushProjectContexts();
      if(!s.connected||s.cancelRequested||(!s.task&&!s.request))throw Error('No resumable connected task.');
      if(terminal.has(s.task?.state))throw Error('Task is terminal.');
      await ensureModelProfiles();
      if(s.downloadHold&&!s.downloadOutbox){const completed=currentDownloadReceipts().filter(r=>r.state==='complete'&&['exact_url','tab_request','task_event'].includes(r.attribution));if(completed.length){s.downloadOutbox={tool:'browser_task_downloads',arguments:{task_id:s.task.task_id,submission_id:uid(),downloads:clone(completed)}};s.downloadReconciliation={status:'pending',label:'正在重新核对已完成的浏览器下载'};}}
      s.downloadRecoveryAttempted=false;
      s.paused=false;s.approvedAction=null;s.error=null;s.errorCode=null;s.errorPhase=null;s.autoCount=0;s.recoveryCount=0;s.observeRetries=0;s.autoSkillResumes=0;s.state='running';
      if(s.recovered){executor.invalidate();s.recovered=false;}
      if(s.server===BrowserAgentLocal.LOCAL&&s.task){
       // Discard only an unacknowledged model observation. Preserve its actual
       // browser receipt so resume reviews a dispatched action without replay.
       if(s.submission){s.result ||= s.submission.arguments.action_result||null;s.submission=null;}
       const pending=localRuntime.tasks[s.task.task_id]?.pending_action,ledger=pending&&s.ledger[pending.action_id];const receipt=s.result||(ledger?{action_id:pending.action_id,status:ledger.status==='executing'?'uncertain':ledger.status,...(ledger.error?{error:ledger.error}:{})}:null);s.pendingAction=null;s.resumeRequest={task_id:s.task.task_id,request_id:uid(),...(receipt?{action_result:clone(receipt)}:{})};
      }else if(s.task?.state==='waiting_user'&&!s.submission&&!s.request)s.resumeRequest ||= {task_id:s.task.task_id,request_id:uid()};
      log('control','Manual resume: reconcile retained requests/results first; automatic mode continues without per-action approval.');await commit();schedule();break;
    }
    case 'cancel': {
      if(s.task&&terminal.has(s.task.state)&&!s.request&&!s.submission&&!s.result){s.state=s.task.state;await commit();break;}
      generation++;interruptLocal(true);s.cancelRequested=true;s.paused=true;s.approvedAction=null;s.pendingAction=null;s.state='cancelled';executor.invalidate();log('control','Cancelled locally. Already dispatched effects cannot be revoked; remote cancellation will be attempted.');await commit();void finishCancellation();break;
    }
    case 'disconnect': {
      generation++;s.paused=true;s.cancelRequested=true;s.approvedAction=null;s.pendingAction=null;s.state='disconnected';
      const credentials={server:s.server,token,autoAuth:s.autoAuth},taskId=s.task?.task_id;
      s.connected=false;s.autoAuth=false;token='';await chrome.storage.local.remove('browserAgentRemembered');await executor.detach();
      log('connection','Disconnected; session credential erased. Unacknowledged journal retained, never replayed.');await commit();
      if(taskId&&(credentials.token||credentials.autoAuth))void api('browser_task_cancel',{task_id:taskId},credentials).catch(()=>{});break;
    }
    default:throw Error('Unknown command.');
  }
  return publicState();
}
async function floatingCommand(){throw Error('Floating task controls are disabled; use the shared side panel.');}
chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
 if(['floatingReturn','floatingPosition'].includes(message?.type)){floatingCommand(message,sender).then(()=>sendResponse({ok:true}),()=>sendResponse({ok:false,error:'任务或原页面已不可用。'}));return true;}
  // Pause of the currently executing/viewed task must not wait behind model calls.
  if(['pause','cancel'].includes(message?.type)&&s&&sender?.id===chrome.runtime.id&&sender?.url===chrome.runtime.getURL('sidepanel.html')&&viewTabId===s.tabId&&(message.expectedTabId==null||message.expectedTabId===s.tabId)){
    const cancel=message.type==='cancel';generation++;interruptLocal(cancel);s.paused=true;s.approvedAction=null;s.state=cancel?'cancelled':'paused';if(cancel){s.cancelRequested=true;s.pendingAction=null;executor.invalidate();void finishCancellation();}log('control','Stopped immediately; already dispatched effects are not replayed.');
    commit().then(()=>sendResponse({ok:true,state:publicState()}),()=>sendResponse({ok:false,error:'暂停状态保存失败。'}));return true;
  }
  // Queue short context-changing commands; never replay interrupted input.
  const work=commandQueue.then(()=>command(message,sender));
  commandQueue=work.catch(()=>{});
  work.then(state=>sendResponse({ok:true,state}),err=>{
    const messages={PROJECT_LOG_UNAVAILABLE:'项目日志组件不可用，任务尚未启动。请检查组件后点击同步项目日志。',PROJECT_LOG_TIMEOUT:'项目日志写入超时，请检查项目目录。',PROJECT_LOG_WRITE_FAILED:'项目日志写入失败，请检查目录及本机组件。',MODEL_SETTINGS_FAILED:'模型设置未保存或服务未确认，请检查地址与模型名称；密钥不会在界面回显。',DOWNLOAD_NOT_AVAILABLE:'文件已删除、下载记录已清理或尚未安全完成，无法打开所在位置。',POPUP_PERMISSION_REQUIRED:'请先在侧栏设置中授权站点弹窗管理权限。',POPUP_POLICY_BLOCKED:'Chrome未确认允许弹窗；可能受企业策略控制。未重新点击，请检查浏览器站点设置。',POPUP_ORIGIN_NOT_AUTHORIZED:'当前站点不在本任务授权范围，未修改弹窗设置。',CAPTURE_SETUP_REQUIRED:'Chrome尚未授予可用的截图许可。任务未创建；请打开右上角设置，点击“一次授权网站与截图”并允许，然后重新发送。',TASK_BUSY:'任务正在处理观察或执行动作；请先暂停并等待当前步骤结束再切换观察模式。',TASK_CONTEXT_LIMIT:'已有5个保留中的标签页任务，请先切回并完成或取消任务，再切换新会话。',TAB_CONTEXT_CHANGED:'当前标签页会话正在切换或已改变，请在目标页面重新确认操作。',TASK_ACTIVE:'当前仍有运行中任务或未确认请求，请先取消或恢复核对，再授权页面。',TAB_MISSING:'当前标签页不存在，请回到目标网页后重试。',TAB_URL_UNAVAILABLE:'浏览器未提供当前页地址。请在扩展管理页重新加载0.1.1版并确认新增权限，再回到普通网页授权。',TAB_UNSUPPORTED:'当前页不是可授权的HTTP(S)网页，请切换到普通网站，不要选择扩展管理页或浏览器设置页。'};
    sendResponse({ok:false,state:publicState(),error_code:err?.uiCode||'COMMAND_REJECTED',error:err?.uiCode==='MODEL_TEST_FAILED'?err.message:messages[err?.uiCode]||'操作被拒绝。请检查连接权限、当前任务状态及操作编号。'});
  });
  return true;
});
if(chrome.webNavigation?.onCreatedNavigationTarget)chrome.webNavigation.onCreatedNavigationTarget.addListener(details=>{
 BrowserAgentTaskTabs.navigation(causalTabWindow,details);
});
if(chrome.tabs.onCreated)chrome.tabs.onCreated.addListener(tab=>{recordCausalChild(tab);});
chrome.tabs.onActivated.addListener(info=>{void ready.then(async()=>{try{await updatePanelIdentity(info.tabId);}catch{};});});
chrome.tabs.onUpdated.addListener((tabId,change)=>{void ready.then(async()=>{
 if(tabId===panelTabId&&(change.url||change.title||change.status==='complete')){try{const tab=await chrome.tabs.get(tabId);panelTabUrl=tab.url||'';panelTabTitle=tab.title||'';}catch{}publish();}
 const context=tabId===s.tabId?s:tabContexts[String(tabId)];if(!context)return;
 if(change.status==='complete'){floatingSignatures.delete(tabId);void syncFloatingCard(clone(context));}
 if(!change.url)return;floatingSignatures.delete(tabId);
 context.tabUrl=change.url;if(change.url!=='about:blank')context.allowBlankStart=false;tabExecutors.get(tabId)?.invalidate();if(tabId===s.tabId)executor.invalidate();
 try{if(change.url!=='about:blank'&&context.task&&!terminal.has(context.task.state)&&!allows(context.allowedOrigins,change.url))throw Error();}catch{notePause('ORIGIN_LEFT','页面已离开任务授权站点（'+String(change.url||'').slice(0,80)+'），执行已停止。',context);}
 await save();publish();
});});
chrome.tabs.onRemoved.addListener(tabId=>{void ready.then(async()=>{if(tabId===s.expectedTabClosure)return;const context=tabId===s.tabId?s:tabContexts[String(tabId)];if(!context)return;if(context.task&&terminal.has(context.task.state))return;notePause('TAB_CLOSED','任务标签页已关闭，请取消此任务。',context);tabExecutors.get(tabId)?.invalidate();tabExecutors.delete(tabId);if(tabId===s.tabId){executor.invalidate();executor.attached=false;}await save();publish();schedule();});});
if(chrome.sidePanel?.setOptions)void chrome.sidePanel.setOptions({path:'sidepanel.html',enabled:true}).catch(()=>{});
if(chrome.sidePanel?.setPanelBehavior)void chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:false}).catch(()=>{});
// 重载后自动重开侧栏：sidepanel.js 在重载前存下窗口 ID，这里读回并恢复。
void (async()=>{
  try{
    const {reopenSidePanelWindowId}=await chrome.storage.local.get('reopenSidePanelWindowId');
    if(reopenSidePanelWindowId==null)return;
    await chrome.storage.local.remove('reopenSidePanelWindowId');
    let alive=false;
    try{await chrome.windows.get(reopenSidePanelWindowId);alive=true;}catch{alive=false;}
    if(alive)await chrome.sidePanel.open({windowId:reopenSidePanelWindowId});
  }catch{}
})();
chrome.action.onClicked.addListener(tab=>{
  if(Number.isInteger(tab.windowId))void chrome.sidePanel.open({windowId:tab.windowId}).catch(()=>{});
});

chrome.permissions?.onAdded?.addListener(()=>{captureUnavailable.clear();});

chrome.commands?.onCommand?.addListener(name=>{
 if(name!=='stop-current-task')return;
 void ready.then(async()=>{
  const [active]=await chrome.tabs.query({active:true,lastFocusedWindow:true});
  const target=active?.id===s.tabId?s:tabContexts[String(active?.id)];
  if(!target||(!target.task&&!target.request)||terminal.has(target.state))return;
  if(target===s){generation++;interruptLocal();}
  else if(target.task?.task_id)localRuntime.interrupt(target.task.task_id,{receipt:target.result});
  notePause('STOP_SHORTCUT','快捷键停止了当前任务。',target);
  if(target.task&&localRuntime.tasks[target.task.task_id])target.task=localRuntime.public(localRuntime.tasks[target.task.task_id]);
  await commit();publish();
 }).catch(()=>{});
});
