/* Project-owned logs — 由 MCP 进程落盘（不再需要 Python native-host）。
   传输：同一条命令桥 WebSocket，`{type:'projectlog', command, ...}` → MCP 写文件。
   落盘是可选能力：MCP 未连接/写失败只降级为「暂不落盘」，绝不让任务起不来。 */
(()=>{'use strict';
 const PROTOCOL='yaero-project-logs.v1',ENABLED_KEY='projectLogsEnabled',UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
 const clone=value=>JSON.parse(JSON.stringify(value));
 const failure=code=>Object.assign(Error(code),{code,safeCode:code,uiCode:code});
 const decode=value=>new TextDecoder().decode(Uint8Array.from(atob(value),ch=>ch.charCodeAt(0)));
 const OFF={status:'disabled',directory:'',message:'任务记录落盘已关闭：不写本地文件，任务照常运行'};
 const NO_BRIDGE='MCP 未连接，项目日志暂不落盘（任务不受影响）';
 function clean(value,depth=0){
  if(depth>24)return '[depth limit]';
  if(typeof value==='string')return /^data:image\//i.test(value)?undefined:value.slice(0,64000);
  if(Array.isArray(value))return value.slice(-10000).map(item=>clean(item,depth+1));
  if(!value||typeof value!=='object')return value;
  return Object.fromEntries(Object.entries(value).filter(([key])=>!/(?:api.?key|authorization|cookie|credential|profiles|password|screenshot|data_base64|(?:^|_)token(?:$|_))/i.test(key)&&!['__proto__','prototype','constructor'].includes(key))
   .map(([key,item])=>[key,clean(item,depth+1)]).filter(([,item])=>item!==undefined));
 }
 // 走命令桥：MCP 进程直接写盘（磁盘布局与旧 native-host 一致）。
 class Client{
  constructor(){this.state={...OFF,message:'尚未连接 MCP 日志服务'};}
  transport(){try{return globalThis.BrowserAgentBridge;}catch{return null;}}
  connected(){try{return Boolean(this.transport()?.connected?.());}catch{return false;}}
  async request(command,args={}){
   const bridge=this.transport();
   if(!bridge||typeof bridge.projectLogRequest!=='function'||!bridge.connected()){
    this.state={...this.state,status:'unavailable',message:NO_BRIDGE};throw failure('PROJECT_LOG_UNAVAILABLE');
   }
   try{return await bridge.projectLogRequest(command,args,{timeoutMs:20000});}
   catch(error){
    const code=error?.safeCode||error?.code||'PROJECT_LOG_WRITE_FAILED';
    this.state={...this.state,status:'unavailable',message:code==='PROJECT_LOG_TIMEOUT'?'写入项目日志超时（任务不受影响）':'项目日志写入失败（任务不受影响）'};
    throw failure(code);
   }
  }
  async health(){
   const result=await this.request('health');
   if(result?.protocol!==PROTOCOL||typeof result.logRoot!=='string'){this.state={...this.state,status:'unavailable',message:'项目日志服务版本不兼容'};throw failure('PROJECT_LOG_PROTOCOL');}
   this.state={status:'ready',directory:result.logRoot,hostDir:'',message:'过程、结果与截图写入项目目录（由 MCP 进程落盘）'};return this.state;
  }
 }
 class Records{
  constructor({client=new Client(),local=chrome.storage.local,session=chrome.storage.session,legacyTraces=new BrowserAgentTraces.TraceStore()}={}){
   Object.assign(this,{client,local,session,legacyTraces});this.queue=Promise.resolve();this.initializing=null;this.initialized=false;this.migrating=false;this.deleted=new Set();this.enabled=null;
  }
  get status(){return {...this.client.state,enabled:this.enabled===true,...(this.migrating?{status:'migrating',message:'正在将浏览器旧记录迁移到项目目录'}:{})};}
  serial(work){const job=this.queue.catch(()=>{}).then(work);this.queue=job;return job;}
  degrade(error){
   this.client.state={...this.client.state,status:'unavailable',message:(error?.code==='PROJECT_LOG_TIMEOUT'?'写入项目日志超时':'项目日志暂不可写')+'（任务不受影响）'};
  }
  async initialize(){
   if(this.initialized)return this.status;
   if(this.initializing)return this.initializing;
   this.initializing=(async()=>{
    try{
     if(this.enabled===null){const stored=await this.local.get(ENABLED_KEY).catch(()=>({}));this.enabled=stored?.[ENABLED_KEY]===true;}
     if(!this.enabled){this.client.state={...OFF};this.initialized=true;}
     else{await this.client.health();this.migrating=true;await this.migrate();this.initialized=true;}
    }catch(error){
     // MCP 还没连上时允许下次再试（例如任务开始前桥才刚连上），不写死成关闭。
     this.client.state={status:'unavailable',directory:'',message:error?.code==='PROJECT_LOG_UNAVAILABLE'?NO_BRIDGE:'项目日志暂不可写（任务不受影响）'};
     this.initialized=false;
    }finally{this.migrating=false;this.initializing=null;}
    return this.status;
   })();return this.initializing;
  }
  async active(){await this.initialize();return this.enabled===true;}
  // 读路径（历史/截图）只在真正就绪时才发请求，否则直接返回空，避免把"没连上"当异常抛出。
  async ready(){await this.initialize();return this.enabled===true&&this.initialized===true&&this.client.state.status==='ready';}
  async setEnabled(value){
   this.enabled=value===true;this.initialized=false;this.initializing=null;
   try{await this.local.set({[ENABLED_KEY]:this.enabled});}catch(_){}
   if(!this.enabled){this.client.state={...OFF};this.initialized=true;return this.status;}
   this.client.state={status:'unavailable',directory:'',message:'正在连接 MCP 日志服务…'};
   return this.initialize();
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
   return this.serial(async()=>{if(!await this.active()||this.deleted.has(record.id))return;try{return await this.client.request('save',{record});}catch(error){this.degrade(error);}});}
  async list(){if(!await this.ready())return [];await this.queue.catch(()=>{});const records=[];let offset=0;
   do{const result=await this.client.request('list',{offset,limit:100});if(!Array.isArray(result?.items))throw failure('PROJECT_LOG_PROTOCOL');records.push(...result.items);offset=result.nextOffset;if(records.length>10000)break;}while(Number.isInteger(offset));return records;}
  async get(id){if(!await this.ready())return null;await this.queue.catch(()=>{});let encoded='',offset=0;
   do{const result=await this.client.request('getRecord',{taskId:id,offset});if(!result)return null;if(typeof result.chunk!=='string')throw failure('PROJECT_LOG_PROTOCOL');encoded+=result.chunk;offset=result.nextOffset;if(encoded.length>32000000)throw failure('PROJECT_LOG_PROTOCOL');}while(Number.isInteger(offset));return JSON.parse(decode(encoded));}
  update(id,patch){return this.serial(async()=>{if(!await this.active())return;try{return await this.client.request('update',{taskId:id,...patch});}catch(error){this.degrade(error);}});}
  remove(id){return this.serial(async()=>{this.deleted.add(id);if(!await this.active())return;try{await this.client.request('remove',{taskId:id});}catch(error){this.degrade(error);}});}
  async image(taskId,frameId){if(!await this.ready())return null;let encoded='',offset=0,metadata,mime;
   do{const result=await this.client.request('getFrame',{taskId,frameId,offset});if(!result)return null;metadata=result.frame;mime=result.mimeType;
    if(typeof result.chunk!=='string'||!['image/png','image/jpeg'].includes(mime))throw failure('PROJECT_LOG_PROTOCOL');encoded+=result.chunk;offset=result.nextOffset;if(encoded.length>16000000)throw failure('PROJECT_LOG_PROTOCOL');}while(Number.isInteger(offset));return {...metadata,image:`data:${mime};base64,${encoded}`};}
  frame(taskId,observation,step){if(!taskId)return Promise.resolve();const o=clone(observation),shot=o.screenshot,data=typeof shot==='string'?shot:shot?.data_base64?`data:${shot.mime_type};base64,${shot.data_base64}`:null;if(!data)return Promise.resolve();
   return this.serial(async()=>{if(!await this.active()||this.deleted.has(taskId))return;const prepared=await BrowserAgentTraces.prepareImage(data,globalThis);
    let url='';try{const u=new URL(o.url);u.username='';u.password='';url=u.href;}catch{}
    const observation=clean(Object.fromEntries(['snapshot_id','url','title','viewport','nodes','visible_text','page_readiness','task_tabs'].map(key=>[key,o[key]])));
    try{return await this.client.request('frame',{taskId,frame:{id:o.snapshot_id,observation_id:o.snapshot_id,created_at:new Date().toISOString(),step,url,title:o.title,tab_id:o.tab_id,observation,...prepared}});}catch(error){this.degrade(error);}});}
  async flush(){await this.queue.catch(()=>{});await this.initialize();if(this.enabled&&this.initialized){try{await this.client.health();}catch(error){this.initialized=false;this.degrade(error);}}return this.status;}
  async setDirectory(directory){
   await this.setEnabled(true);
   if(!this.enabled)throw failure('PROJECT_LOG_UNAVAILABLE');
   try{const result=await this.client.request('setDirectory',{directory});this.client.state={...this.client.state,status:'ready',directory:result.directory,message:'过程、结果与截图保存在项目目录'};this.initialized=true;return this.status;}
   catch(error){this.initialized=false;this.degrade(error);throw failure('PROJECT_LOG_UNAVAILABLE');}
  }
 }
 function runtimeStorage(storage){return {get:key=>storage.get(key),set:values=>storage.set(Object.fromEntries(Object.entries(values).map(([key,tasks])=>[key,Object.fromEntries(Object.entries(tasks).map(([id,t])=>[id,['completed','failed','cancelled'].includes(t.state)?{task_id:id,state:t.state,archived:true,step:t.step,planStepIndex:t.planStepIndex,memory:[],calls:[],reviews:[],downloads:[],responses:{}}:t]))])))};}
 function sessionContext(value){const c=clone(value);if(['completed','failed','cancelled'].includes(c.task?.state)){
  c.task={task_id:c.task.task_id,state:c.task.state,archived:true};c.instruction='';c.log=[];c.ledger={};c.downloads=[];c.lastSubmission=null;c.grounding=null;c.progress=null;
 }return c;}
 globalThis.BrowserAgentProjectLogs={Client,Records,HOST:'mcp',ENABLED_KEY,PROTOCOL,runtimeStorage,sessionContext};
})();
