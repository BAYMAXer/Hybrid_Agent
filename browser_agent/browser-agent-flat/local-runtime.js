/* Local task orchestration. The MCP bridge runs model requests. Actions still use Executor. */
(() => {
'use strict';
const LOCAL='local://browser', KEY='browserAgentLocalRuntimeV1';
const copy=x=>JSON.parse(JSON.stringify(x));
const {ROLES}=BrowserAgentModelClient;
const fail=code=>Object.assign(Error(code),{safeCode:code});
// 模型常把 JSON 包进 ```json 代码块，或在前后加一句解释；这里做三层容错：
// 整段解析 → 去围栏解析 → 取第一个括号平衡的 JSON 对象。
function parse(text){
 const raw=String(text||'').trim();
 const strip=s=>s.replace(/^```(?:json|JSON)?\s*/,'').replace(/\s*```$/,'');
 try{return JSON.parse(strip(raw));}catch{}
 const body=strip(raw),start=body.indexOf('{');
 if(start>=0){
  let depth=0,inString=false,escaped=false;
  for(let i=start;i<body.length;i++){
   const c=body[i];
   if(escaped){escaped=false;continue;}
   if(c==='\\'){escaped=true;continue;}
   if(c==='"'){inString=!inString;continue;}
   if(inString)continue;
   if(c==='{')depth++;
   else if(c==='}'){depth--;if(depth===0){try{return JSON.parse(body.slice(start,i+1));}catch{break;}}}
  }
 }
 throw fail('invalid_json');
}
function choice(a){
 const entries=Object.entries(a?.probabilities||{}).sort((x,y)=>y[1]-x[1]);
 if(a?.type!=='choice'||entries.length!==4||entries.some(([k,v])=>!['passed','failed','pending','unknown'].includes(k)||!Number.isFinite(v)||v<0||v>1)||Math.abs(entries.reduce((s,e)=>s+e[1],0)-1)>.03)throw fail('invalid_review');
 const [label,probability]=entries[0],margin=probability-entries[1][1];
 return {status:label,label,probability,margin,probabilities:a.probabilities};
}
// UI-Venus-2 定位输出：[x,y] 或 [x1,y1,x2,y2]（归一化0..1000），不可行时 [-1,-1]；兼容圆括号与正文中的坐标。
function venusCoord(text){
 const t=String(text||'');
 let m=t.match(/[\[(]\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*[\])]/);
 if(m){const [x1,y1,x2,y2]=m.slice(1).map(Number);if(0<=x1&&x1<=x2&&x2<=1000&&0<=y1&&y1<=y2&&y2<=1000)return {x:(x1+x2)/2,y:(y1+y2)/2};}
 m=t.match(/[\[(]\s*(-?\d+)\s*,\s*(-?\d+)\s*[\])]/);
 if(m){const [x,y]=m.slice(1).map(Number);if(0<=x&&x<=1000&&0<=y&&y<=1000)return {x,y};}
 return null;
}
const {currentTimeContext,imageOf,evidence,navigationRequirements,matchesNavigation,navigationEvidence,observedLinks,accessibilityText,relevantNavigationLinks,rememberSource,knownNavigation,failedLinkRecovery}=BrowserAgentPolicy;
const {simpleSearchProof}=BrowserAgentFinish;

function stripLegacyProfiles(tasks){
 let changed=false;
 for(const task of Object.values(tasks||{})){
  if(!task||typeof task!=='object'||!Object.hasOwn(task,'profiles'))continue;
  delete task.profiles;
  task.modelRoles=[...ROLES];
  changed=true;
 }
 return changed;
}
class Runtime {
 constructor({storage,knowledgeProvider,finishService,getBridge,emit=()=>{},keepAlive=()=>{}}){this.storage=storage;this.emit=emit;this.tasks={};this.inflight=new Map();this.controllers=new Map();this.loaded=false;this.modelClient=new BrowserAgentModelClient.Client({getBridge,keepAlive});
  const modelsForTask=t=>this.models(t);
  this.memory=new BrowserAgentMemory.Memory();
  this.planner=new BrowserAgentPlanner.Planner({modelsForTask,knowledgeProvider});
  this.context=new BrowserAgentContext.Context({modelsForTask,memory:this.memory});
  this.loop=new BrowserAgentStrategy.AgentLoop({modelsForTask,planner:this.planner,memory:this.memory,context:this.context,finishService:finishService||new BrowserAgentFinish.FinishService(),emit:this.emit,save:()=>this.save(),publicTask:t=>this.public(t)});
 }
 async load(){
  if(!this.loading)this.loading=this.loadTasks().catch(error=>{this.loading=null;throw error;});
  await this.loading;
 }
 async loadTasks(){
  const local=globalThis.chrome?.storage?.local;
  if(local){
   await local.remove(['browserAgentModelProfilesV1','browserAgentLocalModelsV1']);
   const old=(await local.get(KEY))[KEY];
   if(stripLegacyProfiles(old))await local.set({[KEY]:old});
  }
  this.tasks=(await this.storage.get(KEY))[KEY]||{};
  if(stripLegacyProfiles(this.tasks))await this.storage.set({[KEY]:this.tasks});
  this.loaded=true;
 }
 async save(){await this.load();await this.storage.set({[KEY]:this.tasks});}
 requireModels(){return this.modelClient.requireModels();}
 taskSignal(t){
  if(!this.controllers.has(t.task_id))this.controllers.set(t.task_id,new AbortController());
  return this.controllers.get(t.task_id).signal;
 }
 async skillAnswer(t,{messages,max_tokens=2048}={}){
  if(!t||this.tasks[t.task_id]!==t)throw fail('task_not_found');
  if(t.paused||['completed','failed','cancelled'].includes(t.state))throw fail('cancelled');
  if(!Array.isArray(messages)||!messages.length||!Number.isInteger(max_tokens)||max_tokens<1||max_tokens>16384)throw fail('invalid_request');
  const timeoutMs=Math.min(180000,t.deadline-Date.now());
  if(!(timeoutMs>0))throw fail('timeout');
  const answer=await this.modelClient.completion('decision',messages,{maxTokens:max_tokens,timeoutMs,signal:this.taskSignal(t),temperature:0});
  return answer.content;
 }
  models(t){
   const api=this.modelClient.createApi({roles:t.modelRoles||ROLES,signal:this.taskSignal(t),deadlineAt:t.deadline,onCall:meta=>{
    const role=meta.role==='judge'?'verification':meta.role;
    t.calls.push({role,call_id:meta.callId,purpose:meta.purpose,elapsed_ms:meta.durationMs,usage:meta.usage||{}});t.calls=t.calls.slice(-100);
   }});
   // 内网网关偶发连不上：可重试的网络/超时错误自动重试 2 次，避免整任务因一次抖动停摆。
   const RETRY_CODES=new Set(['NETWORK_ERROR','TIMEOUT']);
   const wrap=fn=>async(...args)=>{
    let last;
    for(let attempt=0;attempt<3;attempt++){
     last=await fn(...args);
     if(last?.ok!==false||!RETRY_CODES.has(last?.error?.code))return last;
     if(this.controllers.get(t.task_id)?.signal?.aborted)return last;
     await new Promise(r=>setTimeout(r,500*(attempt+1)));
    }
    return last;
   };
   // 注意：createApi 返回的是类实例，方法在原型上——必须用 Object.create 继承，
   // 直接 {...api} 展开会丢掉所有方法，导致任务一启动就崩。
   const wrapped=Object.create(api);
   wrapped.callDecisionModel=wrap(api.callDecisionModel.bind(api));
   wrapped.callJudgeModel=wrap(api.callJudgeModel.bind(api));
   // grounding（UI-Venus）同样走内网网关，抖动时一次失败就会把任务停成
   // GROUNDING_SERVICE_UNAVAILABLE；与 decision/judge 同样自动重试。
   wrapped.callGroundingModel=wrap(api.callGroundingModel.bind(api));
   return wrapped;
  }
  modelImages(values,observationId){
   const frames=values.filter(Boolean);
   return frames.map((value,i)=>({imageId:(observationId||'frame')+':'+i,dataUrl:value,...(observationId?{observationId}:{}),label:i===frames.length-1?'current':'history'}));
  }
  modelData(result){
   if(result.ok)return result.data;
   const codes={INVALID_ARGUMENT:'invalid_decision',NOT_CONFIGURED:'invalid_configuration',UNSUPPORTED_PROTOCOL:'invalid_configuration',TIMEOUT:'timeout',CANCELLED:'cancelled',HTTP_ERROR:'http_status',NETWORK_ERROR:'transport_error',INVALID_RESPONSE:'invalid_response',INVALID_JSON:'invalid_json',SCHEMA_MISMATCH:'invalid_review',OUTPUT_TRUNCATED:'response_truncated',REFUSED:'response_refused',PROVIDER_ERROR:'provider_error'};
   throw Object.assign(fail(codes[result.error.code]||'invalid_response'),{status:result.error.status});
  }
 // Adapters for existing A orchestration; new A/B code uses models(t) directly.
 async chat(t,role,system,state,images=[]){
  this.emit(role==='grounding'?'grounding':'planning',role==='grounding'?'定位模型正在定位或核对目标':'决策模型正在分析页面');
  return this.modelData(await this.models(t).callDecisionModel({purpose:'custom',systemPrompt:system,input:state,images:this.modelImages(images),outputSchema:{type:'object'}}));
 }
 async locate(t,description,image){
  const data=this.modelData(await this.models(t).callGroundingModel({target:description,image:{imageId:'grounding:'+t.step,dataUrl:image}}));
  return data.point?JSON.stringify([data.point.x,data.point.y]):'[-1,-1]';
 }
 review(...args){return this.loop.review(...args);}
 route(...args){return this.loop.route(...args);}
 public(t){
  // 终止/等待状态各发一次「结束」轨迹，保证 0 步任务也有可读记录。
  const key=t.state+':'+t.step;
  if(key!==t._traceStateKey&&['completed','failed','cancelled','waiting_user'].includes(t.state)){
   t._traceStateKey=key;
   try{
    const at=new Date().toLocaleString('sv-SE',{timeZone:'Asia/Shanghai',hour12:false}).replace(' ','T')+'+08:00';
    BrowserAgentBridge?.notify?.('trace',{task_id:t.task_id,kind:'final',at,state:t.state,step:t.step,instruction:t.instruction,
      outcome:t.outcome||null,waiting_reason:t.waiting_reason||null,step_total:t.step,
      calls_count:(t.calls||[]).length,reviews:(t.reviews||[]).slice(-3)});
   }catch(_){}
  }
  return copy({contracts_version:BrowserAgentContracts.VERSION,task_id:t.task_id,instruction:t.instruction,state:t.state,step:t.step,plan_step_index:t.planStepIndex||0,replan_count:t.replanCount||0,accepted_steps:t.acceptedSteps||{},pending_action:t.reviewPending?null:t.pending_action,review_pending:!!t.reviewPending,next_observation_at:t.nextObservationAt||0,plan:t.plan,structured_memory:this.memory.context(t),outcome:t.outcome,finish_result:t.finishResult,waiting_reason:t.waiting_reason,model_calls:t.calls,reviews:t.reviews,runtime:t.runtime,download_diagnostics:t.downloadDiagnostics||null,required_download:t.requires_download===true,downloads:(t.downloads||[]).slice(-12)});}
 interrupt(taskId,{cancel=false,receipt}={}){
  const t=this.tasks[taskId];if(!t)return;
  t.revision=(t.revision||0)+1;t.paused=true;this.controllers.get(taskId)?.abort();
  if(receipt&&receipt.action_id===t.pending_action?.action_id){t.last_result=copy(receipt);t.reviewPending=receipt.status==='executed'||receipt.status==='uncertain';}
  if(cancel){
   if(t.pending_action&&t.reviewPending)this.memory.recordReview(t,t.before||{}, {status:'unknown',reason:'任务已取消，已派发动作效果尚未确认；不能重放。',executed:t.last_result?.status==='executed'?true:'unknown'});
   t.state='cancelled';t.pending_action=null;t.before=null;t.reviewPending=false;delete t.pendingFinish;this.memory.release(taskId);this.loop.progress.delete(taskId);
  }else if(!t.reviewPending){t.pending_action=null;t.before=null;}
 }
 interruptCreation(key,options){for(const t of Object.values(this.tasks))if(t.create_key===key)this.interrupt(t.task_id,options);}
 async api(tool,args){
  await this.load();if(tool==='browser_capabilities'){
   const roles=this.modelClient.roles();
   return {ready:ROLES.every(role=>roles.includes(role)),execution_mode:'local',model_roles:roles};
  }
  const requestKey=args.submission_id||args.idempotency_key||args.request_id;
  if(tool==='browser_task_create'){
   const old=Object.values(this.tasks).find(t=>t.create_key===args.idempotency_key);if(old)return this.public(old);
   const modelRoles=this.requireModels();
   const t={task_id:crypto.randomUUID(),create_key:args.idempotency_key,instruction:args.instruction,allowed_origins:args.allowed_origins,schemas:args.tool_schemas,modelRoles,state:'running',step:0,max_steps:Math.min(args.max_steps||40,100),deadline:Date.now()+(args.timeout_s||1800)*1000,calls:[],reviews:[],sources:[],memory:[],downloads:[],responses:{},revision:0,paused:false,runtime:args.runtime,requires_download:/(?:下载|导出|保存|download|export|save)/i.test(args.instruction.replace(/(?:不(?:需要|要求|用|必|要)?|无需)(?:下载|导出|保存)|(?:do not|don't|no need to) (?:download|export|save)/gi,''))};
   const completed=Object.values(this.tasks).filter(x=>['completed','failed','cancelled'].includes(x.state));for(const old of completed.slice(0,Math.max(0,Object.keys(this.tasks).length-5)))delete this.tasks[old.task_id];
   this.tasks[t.task_id]=t;this.memory.initialize(t);await this.save();
   try{t.plan=await this.planner.createPlan(t,null);t.planStepIndex=0;t.requires_download=t.requires_download||t.plan.completion.criteria.some(c=>c.required&&c.kind==='download');if(t.requires_download&&!t.plan.completion.criteria.some(c=>c.kind==='download'))t.plan.completion.criteria.push({id:'required-download',kind:'download',description:'取得与当前任务关联的真实下载完成回执。',required:true});}
   catch(error){if(!t.paused&&t.state!=='cancelled'){t.state='waiting_user';t.waiting_reason='首次纯文本规划未完成：'+(error.modelError?.message||error.safeCode||'planning_unavailable');}}
   await this.save();return this.public(t);
  }
  const t=this.tasks[args.task_id];if(!t)throw fail('task_not_found');
  if(tool==='browser_task_cancel'){if(['completed','failed','cancelled'].includes(t.state)){await this.save();return this.public(t);}this.interrupt(t.task_id,{cancel:true});await this.save();return this.public(t);}
  if(t.state==='cancelled')return this.public(t);
  if(requestKey&&t.responses[requestKey])return copy(t.responses[requestKey]);
  if(['completed','failed'].includes(t.state))return this.public(t);
  if(tool==='browser_task_download_status'){
   // 诊断必须落盘：否则「明明下载了却没归属上」只能靠猜（0b3f4cf9 复盘时就卡在这）。
   const status=args.status&&typeof args.status==='object'?copy(args.status):{reason:String(args.status||'')};
   t.downloadDiagnostics={...status,at:new Date().toISOString()};
   t.downloadDiagnosticHistory=[...(t.downloadDiagnosticHistory||[]),t.downloadDiagnostics].slice(-20);
   await this.save();return {accepted:true};
  }
  if(tool==='browser_task_downloads'){
   this.mergeDownloads(t,args.downloads);await this.save();
   // Receipt is a transport fact, not whole-task acceptance. Let decision handle extra requirements.
   return {task_id:t.task_id,state:t.state,download_reconciliation:{accepted:true,verification_status:'received',reason:'下载传输已完成；继续核对任务要求'}};
  }
  if(tool==='browser_task_resume'){if(args.action_result&&args.action_result.action_id===t.pending_action?.action_id){t.last_result=copy(args.action_result);t.reviewPending=true;}t.paused=false;t.revision=(t.revision||0)+1;this.controllers.set(t.task_id,new AbortController());t.state=t.reviewPending?'observing':'running';t.waiting_reason='';if(!t.reviewPending){t.pending_action=null;t.before=null;}if(!t.plan){try{t.plan=await this.planner.createPlan(t,null);t.planStepIndex=0;t.requires_download ||= t.plan.completion.criteria.some(c=>c.required&&c.kind==='download');if(t.requires_download&&!t.plan.completion.criteria.some(c=>c.kind==='download'))t.plan.completion.criteria.push({id:'required-download',kind:'download',description:'取得与当前任务关联的真实下载完成回执。',required:true});}catch(error){if(!t.paused&&t.state!=='cancelled'){t.state='waiting_user';t.waiting_reason='首次纯文本规划未完成：'+(error.modelError?.message||error.safeCode||'planning_unavailable');}}}await this.save();return this.public(t);}
  if(tool!=='browser_task_advance')throw fail('unsupported_tool');
  if(this.inflight.has(t.task_id))return this.inflight.get(t.task_id);
  const revision=t.revision;
  const job=this.advance(t,args).catch(error=>{if(t.paused||t.state==='cancelled')return this.public(t);throw error;}).then(async response=>{if(t.state==='cancelled'||t.paused||revision!==t.revision)response=this.public(t);if(requestKey&&!t.paused&&revision===t.revision)t.responses[requestKey]=copy(response);if(['completed','failed','cancelled'].includes(t.state)){t.before=null;this.memory.release(t.task_id);this.controllers.get(t.task_id)?.abort();}await this.save();return response;}).finally(()=>this.inflight.delete(t.task_id));this.inflight.set(t.task_id,job);return job;
 }
 mergeDownloads(t,items){for(const d of items||[]){if(!Number.isInteger(d.download_id))continue;const i=t.downloads.findIndex(x=>x.download_id===d.download_id);if(i>=0)t.downloads[i]={...t.downloads[i],...d};else t.downloads.push(d);}t.downloads=t.downloads.slice(-30);}
 advance(t,args){this.mergeDownloads(t,args.observation?.downloads);return this.loop.advance(t,args);}
 finish(...args){return this.loop.finish(...args);}
 validateAction(...args){return this.loop.validateAction(...args);}
 async grounding(args){
  await this.load();const t=this.tasks[args.task_id],a=t?.pending_action;if(!a||a.action_id!==args.action_id||a.observation_id!==args.observation?.snapshot_id)throw fail('invalid_decision');
  if(a.tool.startsWith('browser_visual_')){
    const img=imageOf(args.observation);if(!img)throw fail('grounding_image_missing');
    this.emit('grounding','定位模型正在定位目标坐标');
    const out=String((await this.locate(t,a.arguments.description,img))||'').trim();const coord=venusCoord(out);
   t.last_grounding={raw:out,point:coord,step:t.step,tool:a.tool};await this.save();
   const matched=coord!==null;
   return {mode:'model',status:matched?'matched':'rejected',matched,reason:matched?'':('定位无坐标/拒答：'+out.slice(0,120)),...(matched?{point:coord,coordinate_space:'normalized_1000'}:{})};
  }
  // DOM ref 已由执行器确定性校验（ref 存在 + hit test），无需语义模型再核查。
  t.last_grounding={matched:true,step:t.step,tool:a.tool,method:'deterministic'};await this.save();
  return {mode:'model',matched:true,status:'matched',reason:'DOM ref 由执行器确定性校验'};
 }
}
globalThis.BrowserAgentLocal={Runtime,LOCAL,choice,venusCoord,simpleSearchProof,navigationRequirements,matchesNavigation,navigationEvidence,rememberSource,knownNavigation,failedLinkRecovery,accessibilityText,relevantNavigationLinks};
})();
