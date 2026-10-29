/* Read-only execution inspection with explicit history-management actions. */
(() => {
'use strict';
const $=id=>document.getElementById(id),terminal=new Set(['completed','failed','cancelled']);
const labels={completed:'已完成',failed:'失败',cancelled:'已取消',waiting_user:'待确认',running:'运行中',action_required:'准备执行',observing:'等待观察',paused:'已暂停',passed:'已通过',pending:'处理中',unknown:'未确认',unconfirmed:'目标已核实',progress:'局部进展',executed:'已派发'};
let records=[],selected=null,record=null,frameIndex=-1,generation=0,frameGeneration=0,refreshing=false;
const safeText=value=>typeof value==='string'?value:String(value??'');
const clean=value=>globalThis.BrowserAgentRecords.clean(value);
const json=value=>JSON.stringify(clean(value??{}),null,2);
const site=value=>{try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.origin:'';}catch{return '';}};
const date=value=>{const parsed=new Date(value);return Number.isFinite(parsed.getTime())?parsed.toLocaleString('zh-CN',{hour12:false}):'时间未记录';};
function element(tag,text,className){const node=document.createElement(tag);if(text!==undefined)node.textContent=safeText(text);if(className)node.className=className;return node;}
function error(message){$('error-message').textContent=safeText(message);$('error-banner').hidden=false;}
async function request(type,fields={}){const result=await chrome.runtime.sendMessage({type,...fields});if(result?.state?.projectLogs)renderProjectLogs(result.state.projectLogs);if(!result?.ok)throw Error(result?.error||'记录读取失败，请重新加载扩展后重试。');return result.state||{};}
function renderProjectLogs(info){
 const state=info?.status||'checking',node=$('project-log-status');node.dataset.state=state;
 node.textContent=state==='ready'?'项目日志已连接':state==='migrating'?'正在迁移旧日志':state==='unavailable'?'项目日志连接不可用':'正在连接项目日志…';
 $('project-log-directory').textContent=info?.directory||'尚未取得日志目录';
 $('project-log-detail').textContent=info?.message||(state==='ready'?'执行过程、结果与截图直接写入该目录。':'无法确认磁盘日志，请恢复连接后刷新。');
 $('export-record').disabled=state!=='ready';
}
const run=work=>Promise.resolve().then(work).catch(e=>error(e.message));
function status(node,value){node.textContent=labels[value]||value||'未知';node.dataset.state=value||'unknown';}
function renderList(){
 const query=$('record-search').value.trim().toLowerCase(),origin=$('site-filter').value;
 const items=records.filter(r=>(!origin||site(r.scope?.url)===origin)&&(!query||[r.title,r.scope?.url,r.id].some(value=>safeText(value).toLowerCase().includes(query))));
 $('record-count').textContent=String(records.length);$('list-empty').hidden=items.length>0;
 $('record-list').replaceChildren(...items.map(item=>{const button=element('button',undefined,'record-button');button.type='button';button.dataset.taskId=item.id;button.setAttribute('aria-current',String(item.id===selected));
  button.append(element('span',(item.pinned?'⌖ ':'')+(item.title||'未命名任务'),'record-title'),element('span',(labels[item.state]||item.state||'记录')+' · '+(site(item.scope?.url)||'浏览器页面'),'record-meta'),element('span',date(item.updated_at),'record-meta'));
  button.addEventListener('click',()=>run(()=>selectRecord(item.id)));return button;}));
}
function renderSites(){
 const previous=$('site-filter').value,sites=[...new Set(records.map(r=>site(r.scope?.url)).filter(Boolean))].sort();
 $('site-filter').replaceChildren(new Option('全部网站',''),...sites.map(value=>new Option(value,value)));
 if(sites.includes(previous))$('site-filter').value=previous;
}
function renderPlan(task){
 const steps=task.plan?.steps||[],index=Math.max(0,Math.min(steps.length,task.plan_step_index||0));
 $('plan-empty').hidden=steps.length>0;$('plan-progress').max=steps.length||1;$('plan-progress').value=index;
 $('plan-count').textContent=steps.length?`${index} / ${steps.length} 个子目标已核实`:'';
 $('accepted-steps').textContent=json(task.accepted_steps||{});
 $('plan-list').replaceChildren(...steps.map((step,i)=>{const node=element('li');node.dataset.state=i<index?'completed':i===index?'current':'pending';node.append(element('span',i<index?'✓':i+1,'plan-step-number'));
  const body=element('div');body.append(element('div',step.goal,'plan-step-goal'),element('p',step.doneWhen||step.expected_evidence||'','plan-step-evidence'));node.append(body);return node;}));
}
function renderMemory(task){
 const memory=task.structured_memory||{},latest=memory.latest_outcome;
 $('memory-state').textContent=memory.control?.control_state||'尚无反馈';
 $('memory-goal').textContent=memory.task_state?.current_subgoal||'尚未记录';
 $('memory-outcome').textContent=latest?`${labels[latest.signal]||latest.signal||''} · ${latest.reason||latest.summary||''}`:'尚未记录动作终态';
 const goals=memory.task_state?.completed||[];$('memory-completed').textContent=goals.length?goals.map(item=>item.goal||item.id||'').join('\n'):'尚无已核实子目标';
 $('memory-json').textContent=json(memory);
}
function renderReviews(task){
 const reviews=Array.isArray(task.reviews)?task.reviews:[];$('review-count').textContent=`${reviews.length} 条`;
 $('reviews').replaceChildren(...reviews.slice().reverse().map(item=>{const row=element('article',undefined,'review'),top=element('div',undefined,'review-top'),badge=element('span',undefined,'badge');status(badge,item.status);
  top.append(badge,element('span',`${item.scope==='final'?'整项任务':'动作 / 子目标'}${item.step!=null?' · 第 '+item.step+' 步':''}`,'muted'));row.append(top,element('p',item.reason||'未记录说明','review-reason'));
  const details=element('details');details.append(element('summary','查看证据与判决详情'),element('pre',json(item)));row.append(details);return row;}));
 if(!reviews.length)$('reviews').append(element('p','尚无核验记录。','empty-note'));
 const calls=Array.isArray(task.model_calls)?task.model_calls:[];$('model-count').textContent=`· ${calls.length} 次`;
 $('model-calls').replaceChildren(...calls.slice().reverse().map(call=>{const row=element('tr');for(const value of [call.role,call.model,call.purpose,Number.isFinite(call.elapsed_ms)?`${call.elapsed_ms} ms`:'—'])row.append(element('td',value));const cell=element('td'),details=element('details');details.append(element('summary','详情'),element('pre',json(call)));cell.append(details);row.append(cell);return row;}));
}
function renderRecord(value,preserveFrame){
 const task=value.task||{},priorFrame=record?.id===value.id&&preserveFrame?record.frames?.[frameIndex]?.id:null;record=value;
 $('empty-workspace').hidden=true;$('workspace').hidden=false;
 $('task-title').textContent=value.title||task.instruction||'任务记录';$('task-instruction').textContent=task.instruction||'';
 status($('task-status'),task.state||value.state);$('task-time').textContent=date(value.updated_at);
 $('task-scope').textContent=site(value.scope?.url)||value.scope?.url||'未记录来源页面';$('task-steps').textContent=`已执行 ${task.step||0} 步 · 重规划 ${task.replan_count||0} 次`;
 $('pin-record').textContent=value.pinned?'取消置顶':'置顶';$('pin-record').setAttribute('aria-pressed',String(Boolean(value.pinned)));
 $('delete-record').disabled=!terminal.has(task.state);$('delete-record').title=terminal.has(task.state)?'删除项目文件夹中的任务记录和截图':'请先在侧栏结束任务';
 const note=task.waiting_reason||value.error||'';$('task-note').hidden=!note;$('task-note').textContent=typeof note==='string'?note:json(note);
 renderPlan(task);renderMemory(task);renderReviews(task);
 const answer=task.outcome?.answer||'',verified=task.state==='completed'&&task.finish_result?.status==='passed';
 $('answer-card').hidden=!answer;status($('answer-verdict'),verified?'passed':task.outcome?.verification_status||'unknown');$('answer').replaceChildren(BrowserAgentMarkdown.render(answer));
 $('ledger-json').textContent=json(value.ledger||{});$('log-json').textContent=json(value.log||[]);
 const frames=value.frames||[];$('frame-select').replaceChildren(...frames.map((frame,i)=>new Option(`第 ${frame.step??'?'} 步 · ${date(frame.created_at)}`,String(i))));
 const prior=frames.findIndex(frame=>frame.id===priorFrame);frameIndex=prior>=0?prior:frames.length-1;
 void run(()=>showFrame(frameIndex));
}
async function showFrame(index){
 const frames=record?.frames||[],id=record?.id,token=++frameGeneration;
 frameIndex=Math.max(-1,Math.min(index,frames.length-1));const frame=frames[frameIndex];
 $('frame-count').textContent=`${frame?frameIndex+1:0} / ${frames.length}`;$('previous-frame').disabled=frameIndex<=0;$('next-frame').disabled=frameIndex<0||frameIndex>=frames.length-1;$('frame-select').disabled=!frame;
 if(frame)$('frame-select').value=String(frameIndex);
 $('frame-image').hidden=true;$('frame-image').removeAttribute('src');$('frame-message').hidden=false;$('frame-message').textContent=frame?'正在读取截图…':'尚无页面截图。';
 $('frame-caption').textContent=frame?`${frame.title||'页面观察'} · ${frame.url||''}`:'';
 if(!frame)return;
 const {frame:loaded}=await request('getTaskFrame',{taskId:id,frameId:frame.id});
 if(token!==frameGeneration||record?.id!==id)return;
 if(!loaded?.image||!/^data:image\/(png|jpeg);base64,[A-Za-z0-9+/]+={0,2}$/.test(loaded.image)){$('frame-message').textContent='截图已淘汰或无法读取。';return;}
 $('frame-image').src=loaded.image;$('frame-image').hidden=false;$('frame-message').hidden=true;
}
async function selectRecord(id,{preserveFrame=false}={}){
 const token=++generation;selected=id;renderList();
 const {record:value}=await request('getTaskRecord',{taskId:id});
 if(token!==generation||selected!==id)return;
 if(!value){record=null;selected=null;$('workspace').hidden=true;$('empty-workspace').hidden=false;return;}
 if(location.hash!==`#${encodeURIComponent(id)}`)history.replaceState(null,'',`#${encodeURIComponent(id)}`);
 renderRecord(value,preserveFrame);
}
async function refresh(){
 if(refreshing)return;refreshing=true;
 try{const data=await request('getTaskRecords');records=(data.records||[]).sort((a,b)=>Number(b.pinned)-Number(a.pinned)||String(b.updated_at).localeCompare(String(a.updated_at)));renderSites();renderList();
  const hash=decodeURIComponent(location.hash.slice(1));const id=records.some(r=>r.id===selected)?selected:records.some(r=>r.id===hash)?hash:records[0]?.id;
  if(id)await selectRecord(id,{preserveFrame:!$('follow-live').checked});else{selected=null;record=null;generation++;frameGeneration++;$('workspace').hidden=true;$('empty-workspace').hidden=false;}
  $('board-status').textContent=`已更新 ${records.length} 个任务记录。`;
 }finally{refreshing=false;}
}
async function syncProjectLogs(){
 await request('flushProjectLogs');await refresh();
 $('board-status').textContent='当前任务过程和结果已同步到项目文件夹。';
}
$('record-search').addEventListener('input',renderList);$('site-filter').addEventListener('change',renderList);
$('refresh-records').addEventListener('click',()=>run(refresh));$('dismiss-error').addEventListener('click',()=>{$('error-banner').hidden=true;});
$('previous-frame').addEventListener('click',()=>{ $('follow-live').checked=false;void run(()=>showFrame(frameIndex-1)); });
$('next-frame').addEventListener('click',()=>{ $('follow-live').checked=false;void run(()=>showFrame(frameIndex+1)); });
$('frame-select').addEventListener('change',()=>{ $('follow-live').checked=false;void run(()=>showFrame(Number($('frame-select').value))); });
$('export-record').addEventListener('click',()=>run(syncProjectLogs));
$('pin-record').addEventListener('click',()=>run(async()=>{if(!record)return;await request('updateTaskRecord',{taskId:record.id,pinned:!record.pinned});await refresh();}));
$('rename-record').addEventListener('click',()=>{if(!record)return;$('record-title').value=record.title||'';$('rename-form').hidden=false;$('record-title').focus();});
$('cancel-rename').addEventListener('click',()=>{$('rename-form').hidden=true;});
$('rename-form').addEventListener('submit',event=>{event.preventDefault();void run(async()=>{if(!record)return;await request('updateTaskRecord',{taskId:record.id,title:$('record-title').value});$('rename-form').hidden=true;await refresh();});});
$('delete-record').addEventListener('click',()=>run(async()=>{if(!record||!terminal.has(record.task?.state))return;await request('deleteTaskRecord',{taskId:record.id});record=null;selected=null;generation++;frameGeneration++;await refresh();}));
try{$('runtime-version').textContent=`扩展 v${chrome.runtime.getManifest().version}`;}catch{}
void run(refresh);setInterval(()=>{if(!document.hidden&&$('follow-live').checked&&$('rename-form').hidden)void run(refresh);},3000);
})();
