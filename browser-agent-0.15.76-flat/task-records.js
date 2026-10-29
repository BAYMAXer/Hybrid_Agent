/* Legacy browser record adapter retained for migration compatibility tests. New writes use project-records.js. */
(()=>{'use strict';
 const KEY='reverseMergeTaskRecordsV1';
 function clean(value,depth=0){
  if(depth>18)return '[depth limit]';
  if(typeof value==='string')return /^data:image\//.test(value)?undefined:value.slice(0,16000);
  if(Array.isArray(value))return value.slice(-100).map(item=>clean(item,depth+1));
  if(!value||typeof value!=='object')return value;
  return Object.fromEntries(Object.entries(value).filter(([k])=>!/(?:api.?key|token|authorization|cookie|credential|profiles|password|screenshot|data_base64)/i.test(k))
   .map(([k,v])=>[k,clean(v,depth+1)]).filter(([,v])=>v!==undefined));
 }
 class Records{
  constructor(storage,traces){this.storage=storage;this.traces=traces;this.queue=Promise.resolve();this.deleted=new Set();}
  serial(fn){const result=this.queue.catch(()=>{}).then(fn);this.queue=result;return result;}
  async all(){return (await this.storage.get(KEY))[KEY]||[];}
  save(context){
   if(!context.task?.task_id)return Promise.resolve();
   const input=clean({id:context.task.task_id,task:context.task,scope:{tab_id:context.tabId,origin_tab_id:context.originTabId,url:context.tabUrl},
    state:context.state,log:context.log,ledger:context.ledger,downloads:context.downloads,timing:context.timing,error:context.error,updated_at:new Date().toISOString()});
   return this.serial(async()=>{if(this.deleted.has(input.id))return;let records=await this.all();const old=records.find(r=>r.id===input.id);
    const record={...old,...input,title:old?.title||input.task.instruction?.slice(0,80),created_at:old?.created_at||input.updated_at,pinned:old?.pinned===true};
    records=records.filter(r=>r.id!==input.id);records.unshift(record);records.sort((a,b)=>Number(b.pinned)-Number(a.pinned)||b.updated_at.localeCompare(a.updated_at));records=records.slice(0,20);
    while(JSON.stringify(records).length>1800000&&records.length>1)records.pop();await this.storage.set({[KEY]:records});await this.traces.pruneTasks(records.map(r=>r.id));});
  }
  list(){return this.serial(async()=> (await this.all()).map(({id,title,state,scope,created_at,updated_at,pinned})=>({id,title,state,scope,created_at,updated_at,pinned})));}
  get(id){return this.serial(async()=>{const record=(await this.all()).find(r=>r.id===id);return record?{...record,frames:await this.traces.list(id)}:null;});}
  update(id,patch){return this.serial(async()=>{const records=await this.all(),item=records.find(r=>r.id===id);if(!item)throw Error('TASK_NOT_FOUND');
   if(typeof patch.title==='string'&&patch.title.trim())item.title=patch.title.trim().slice(0,100);if(typeof patch.pinned==='boolean')item.pinned=patch.pinned;await this.storage.set({[KEY]:records});});}
  remove(id){this.deleted.add(id);return this.serial(async()=>{const records=(await this.all()).filter(r=>r.id!==id);await this.storage.set({[KEY]:records});await this.traces.pruneTasks(records.map(r=>r.id));});}
  image(taskId,frameId){return this.traces.get(taskId,frameId);}
  frame(taskId,o,step){const shot=o.screenshot,data=typeof shot==='string'?shot:shot?.data_base64?`data:${shot.mime_type};base64,${shot.data_base64}`:null;
   if(this.deleted.has(taskId))return Promise.resolve();return this.traces.add(taskId,{...o,observation_id:o.snapshot_id,screenshot:data},{step});}
 }
 globalThis.BrowserAgentRecords={Records,clean};
})();
