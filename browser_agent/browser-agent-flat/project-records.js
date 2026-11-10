/* Project-owned logs. The native host can only write its configured log directory. */
(()=>{'use strict';
 const HOST='com.yaero.project_logs',UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
 const clone=value=>JSON.parse(JSON.stringify(value));
 const failure=code=>Object.assign(Error(code),{code,safeCode:code,uiCode:code});
 const decode=value=>new TextDecoder().decode(Uint8Array.from(atob(value),ch=>ch.charCodeAt(0)));
 function clean(value,depth=0){
  if(depth>24)return '[depth limit]';
  if(typeof value==='string')return /^data:image\//i.test(value)?undefined:value.slice(0,64000);
  if(Array.isArray(value))return value.slice(-10000).map(item=>clean(item,depth+1));
  if(!value||typeof value!=='object')return value;
  return Object.fromEntries(Object.entries(value).filter(([key])=>!/(?:api.?key|authorization|cookie|credential|profiles|password|screenshot|data_base64|(?:^|_)token(?:$|_))/i.test(key)&&!['__proto__','prototype','constructor'].includes(key))
   .map(([key,item])=>[key,clean(item,depth+1)]).filter(([,item])=>item!==undefined));
 }
 class Client{
  constructor(runtime=chrome.runtime){this.runtime=runtime;this.port=null;this.pending=new Map();this.state={status:'unavailable',directory:'',message:'尚未连接项目日志写入组件'};}
  connect(){
   if(this.port)return this.port;
   try{const port=this.runtime.connectNative(HOST);this.port=port;
    port.onMessage.addListener(message=>{const pending=this.pending.get(message?.id);if(!pending)return;clearTimeout(pending.timer);this.pending.delete(message.id);
     if(message.ok===true)pending.resolve(message.result);else {this.state={...this.state,status:'unavailable',message:'项目日志读写失败，请检查目录权限和磁盘空间后重试'};pending.reject(failure(message.error?.code||'PROJECT_LOG_WRITE_FAILED'));}});
    port.onDisconnect.addListener(()=>{void this.runtime.lastError;if(this.port===port)this.port=null;this.state={...this.state,status:'unavailable',message:'项目日志写入组件已断开，请检查本机组件后重试'};
     for(const item of this.pending.values()){clearTimeout(item.timer);item.reject(failure('PROJECT_LOG_UNAVAILABLE'));}this.pending.clear();});return port;
   }catch{this.state={...this.state,status:'unavailable',message:'无法连接本机项目日志组件'};throw failure('PROJECT_LOG_UNAVAILABLE');}
  }
  request(command,args={}){
   return new Promise((resolve,reject)=>{let port;try{port=this.connect();}catch(error){reject(error);return;}const id=crypto.randomUUID();
    const timer=setTimeout(()=>{this.pending.delete(id);this.state={...this.state,status:'unavailable',message:'写入项目日志超时，任务已停止继续派发'};reject(failure('PROJECT_LOG_TIMEOUT'));},15000);
    this.pending.set(id,{resolve,reject,timer});try{port.postMessage({id,command,...args});}catch{clearTimeout(timer);this.pending.delete(id);this.state={...this.state,status:'unavailable',message:'无法发送项目日志，请检查本机组件后重试'};reject(failure('PROJECT_LOG_UNAVAILABLE'));}
   });
  }
  async health(){const result=await this.request('health');if(result?.protocol!=='yaero-project-logs.v1'||typeof result.logRoot!=='string'){this.state={...this.state,status:'unavailable',message:'项目日志组件版本不兼容'};throw failure('PROJECT_LOG_PROTOCOL');}
   this.state={status:'ready',directory:result.logRoot,hostDir:result.hostDir||'',message:'过程、结果与截图保存在项目目录'};return this.state;}
 }
 class Records{
  constructor({client=new Client(),local=chrome.storage.local,session=chrome.storage.session,legacyTraces=new BrowserAgentTraces.TraceStore()}={}){
   Object.assign(this,{client,local,session,legacyTraces});this.queue=Promise.resolve();this.initializing=null;this.initialized=false;this.migrating=false;this.deleted=new Set();
  }
  get status(){return {...this.client.state,...(this.migrating?{status:'migrating',message:'正在将浏览器旧记录迁移到项目目录'}:{})};}
  serial(work){const job=this.queue.catch(()=>{}).then(work);this.queue=job;return job;}
  async initialize(){
   if(this.initialized){if(this.client.state.status!=='ready')await this.client.health();return this.status;}
   if(this.initializing)return this.initializing;
   this.initializing=(async()=>{
    try{await this.client.health();this.migrating=true;await this.migrate();this.initialized=true;}
    catch(error){this.client.state={...this.client.state,status:'unavailable',message:'项目日志迁移或写入失败，旧数据未清理；请检查本机组件'};throw error;}
    finally{this.migrating=false;this.initializing=null;}
    return this.status;
   })();return this.initializing;
  }
  async legacyId(key){if(UUID.test(key||''))return key;const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode('yaero-legacy:'+key));const b=Array.from(new Uint8Array(hash).slice(0,16));b[6]=(b[6]&15)|80;b[8]=(b[8]&63)|128;const h=b.map(x=>x.toString(16).padStart(2,'0')).join('');return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;}
  async migrate(){
   const keys=['reverseMergeTaskRecordsV1','browserAgentTaskLibraryV1'],old=await this.local.get(keys),transcripts=(await this.session.get('browserAgentTranscriptV1')).browserAgentTranscriptV1;
   const records=Array.isArray(old.reverseMergeTaskRecordsV1)?old.reverseMergeTaskRecordsV1:[],seen=new Set(),deleted=new Set(old.browserAgentTaskLibraryV1?.deleted||[]);
   for(const record of records){if(!UUID.test(record.id||''))throw failure('PROJECT_LOG_LEGACY_RECORD');await this.client.request('import',{record:clean(record)});seen.add(record.id);
    for(const meta of await this.legacyTraces.list(record.id)){const frame=await this.legacyTraces.get(record.id,meta.id);if(frame?.image)await this.client.request('frame',{taskId:record.id,frame:{...meta,image:frame.image}});}
   }
   const turns=Array.isArray(transcripts)?transcripts:Array.isArray(transcripts?.turns)?transcripts.turns:[];
   for(const oldRecord of [...(old.browserAgentTaskLibraryV1?.records||[]),...turns]){
    const key=oldRecord?.key;if(!key||deleted.has(key))continue;const id=await this.legacyId(key);if(seen.has(id))continue;seen.add(id);
    const created=new Date(Number(oldRecord.createdAt)||Date.now()).toISOString(),updated=new Date(Number(oldRecord.updatedAt)||Date.now()).toISOString();
    const record=clean({id,title:oldRecord.title||oldRecord.instruction,pinned:oldRecord.pinned===true,created_at:created,updated_at:updated,state:oldRecord.state||'unknown',
     task:{task_id:id,instruction:oldRecord.instruction||'',state:oldRecord.state||'unknown',outcome:{answer:oldRecord.answer||'',verification_status:oldRecord.verification||'unknown'}},scope:{},log:[],ledger:{},downloads:[],migration:{source:'legacy-browser-history'}});
    await this.client.request('import',{record});
   }
   // Clear only after all records and images have been acknowledged on disk.
   if(records.length||old.browserAgentTaskLibraryV1||transcripts){await this.legacyTraces.pruneTasks([]);await this.local.remove(keys);await this.session.remove('browserAgentTranscriptV1');}
  }
  save(context){if(!context.task?.task_id)return Promise.resolve();const record=clean({id:context.task.task_id,task:context.task,
   scope:{tab_id:context.tabId,origin_tab_id:context.originTabId,url:context.tabUrl},state:context.state,log:context.log,ledger:context.ledger,downloads:context.downloads,timing:context.timing,error:context.error,updated_at:new Date().toISOString()});
   return this.serial(async()=>{await this.initialize();if(this.deleted.has(record.id))return;return this.client.request('save',{record});});}
  async list(){await this.initialize();await this.queue.catch(()=>{});const records=[];let offset=0;
   do{const result=await this.client.request('list',{offset,limit:100});if(!Array.isArray(result?.items))throw failure('PROJECT_LOG_PROTOCOL');records.push(...result.items);offset=result.nextOffset;if(records.length>10000)break;}while(Number.isInteger(offset));return records;}
  async get(id){await this.initialize();await this.queue.catch(()=>{});let encoded='',offset=0;
   do{const result=await this.client.request('getRecord',{taskId:id,offset});if(!result)return null;if(typeof result.chunk!=='string')throw failure('PROJECT_LOG_PROTOCOL');encoded+=result.chunk;offset=result.nextOffset;if(encoded.length>32000000)throw failure('PROJECT_LOG_PROTOCOL');}while(Number.isInteger(offset));return JSON.parse(decode(encoded));}
  update(id,patch){return this.serial(async()=>{await this.initialize();return this.client.request('update',{taskId:id,...patch});});}
  remove(id){return this.serial(async()=>{await this.initialize();await this.client.request('remove',{taskId:id});this.deleted.add(id);});}
  async image(taskId,frameId){await this.initialize();let encoded='',offset=0,metadata,mime;
   do{const result=await this.client.request('getFrame',{taskId,frameId,offset});if(!result)return null;metadata=result.frame;mime=result.mimeType;
    if(typeof result.chunk!=='string'||!['image/png','image/jpeg'].includes(mime))throw failure('PROJECT_LOG_PROTOCOL');encoded+=result.chunk;offset=result.nextOffset;if(encoded.length>16000000)throw failure('PROJECT_LOG_PROTOCOL');}while(Number.isInteger(offset));return {...metadata,image:`data:${mime};base64,${encoded}`};}
  frame(taskId,observation,step){const o=clone(observation),shot=o.screenshot,data=typeof shot==='string'?shot:shot?.data_base64?`data:${shot.mime_type};base64,${shot.data_base64}`:null;if(!data)return Promise.resolve();
   return this.serial(async()=>{await this.initialize();if(this.deleted.has(taskId))return;const prepared=await BrowserAgentTraces.prepareImage(data,globalThis);
    let url='';try{const u=new URL(o.url);u.username='';u.password='';url=u.href;}catch{}
    const observation=clean(Object.fromEntries(['snapshot_id','url','title','viewport','nodes','visible_text','page_readiness','task_tabs'].map(key=>[key,o[key]])));
    return this.client.request('frame',{taskId,frame:{id:o.snapshot_id,observation_id:o.snapshot_id,created_at:new Date().toISOString(),step,url,title:o.title,tab_id:o.tab_id,observation,...prepared}});});}
  async flush(){await this.queue.catch(()=>{});await this.initialize();await this.client.health();return this.status;}
  setDirectory(directory){return this.serial(async()=>{const result=await this.client.request('setDirectory',{directory});this.client.state={...this.client.state,status:'ready',directory:result.directory,message:'过程、结果与截图保存在项目目录'};this.initialized=true;this.migrating=false;return this.status;});}
 }
 function runtimeStorage(storage){return {get:key=>storage.get(key),set:values=>storage.set(Object.fromEntries(Object.entries(values).map(([key,tasks])=>[key,Object.fromEntries(Object.entries(tasks).map(([id,t])=>[id,['completed','failed','cancelled'].includes(t.state)?{task_id:id,state:t.state,archived:true,step:t.step,planStepIndex:t.planStepIndex,memory:[],calls:[],reviews:[],downloads:[],responses:{}}:t]))])))};}
 function sessionContext(value){const c=clone(value);if(['completed','failed','cancelled'].includes(c.task?.state)){
  c.task={task_id:c.task.task_id,state:c.task.state,archived:true};c.instruction='';c.log=[];c.ledger={};c.downloads=[];c.lastSubmission=null;c.grounding=null;c.progress=null;
 }return c;}
 globalThis.BrowserAgentProjectLogs={Client,Records,HOST,runtimeStorage,sessionContext};
})();
