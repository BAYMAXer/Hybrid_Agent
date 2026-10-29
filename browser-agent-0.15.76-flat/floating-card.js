/* Fixed extension UI only. No webpage HTML, URLs, or model-generated code. */
(()=>{
 'use strict';
 const KEY='__browserAgentFloatingCard';
 if(globalThis[KEY])return;
 let current=null,host=null,card=null,heading=null,badge=null,label=null,detail=null,step=null,close=null,drag=null,position=null;
 const terminal=new Set(['completed','failed','cancelled']);
 const clamp=(n,min,max)=>Math.min(Math.max(n,min),Math.max(min,max));
 const text=(value,max=180)=>String(value??'').slice(0,max);
 const send=message=>{try{const p=chrome.runtime.sendMessage(message);p?.catch?.(()=>{});}catch{}};
 const savePosition=()=>{if(current&&position)send({type:'floatingPosition',taskId:current.taskId,position:{x:position.x,y:position.y}});};
 function place(value){
  if(!host||!card)return;
  const r=card.getBoundingClientRect(),margin=8;
  position={x:clamp(Number.isFinite(value?.x)?value.x:innerWidth-r.width-16,margin,innerWidth-r.width-margin),y:clamp(Number.isFinite(value?.y)?value.y:16,margin,innerHeight-r.height-margin)};
  host.style.left=position.x+'px';host.style.top=position.y+'px';host.style.right='auto';
 }
 function remove(taskId){if(taskId&&current?.taskId!==taskId)return;host?.remove();host=null;card=null;drag=null;current=null;position=null;}
 function mount(){
  if(host?.isConnected)return;
  host=document.createElement('div');host.setAttribute('data-browser-agent-overlay','true');
  host.style.cssText='all:initial;position:fixed;left:0;top:0;width:min(280px,calc(100vw - 16px));max-width:calc(100vw - 16px);z-index:2147483647;pointer-events:none;';
  const root=host.attachShadow({mode:'closed'}),style=document.createElement('style');
  style.textContent=':host{color-scheme:light}*{box-sizing:border-box}.card{pointer-events:auto;background:#fff;border:1px solid #dce9e1;border-radius:14px;box-shadow:0 8px 30px #173c2524;color:#34473c;font:12px/1.6 "Segoe UI","Microsoft YaHei",sans-serif;overflow:hidden;width:100%;animation:arrive .2s ease-out}.handle{display:flex;align-items:center;gap:8px;padding:11px 12px;background:#f5faf7;cursor:grab;touch-action:none;user-select:none}.handle:active{cursor:grabbing}.handle:focus-visible,button:focus-visible{outline:2px solid #76ab8a;outline-offset:-2px}.mark{display:grid;place-items:center;width:24px;height:24px;flex:none;background:#e5f2e9;color:#347451;border-radius:7px;font-size:15px}.title{font-size:12px;font-weight:650;flex:1}.badge{font-size:10px;color:#748e7d}.body{padding:10px 13px 12px}.step{color:#91a097;font-size:10px;margin-bottom:3px}.label{font-weight:600;overflow-wrap:anywhere}.detail{color:#7d8e83;font-size:11px;margin:4px 0 10px;overflow-wrap:anywhere;white-space:pre-wrap}.actions{display:flex;align-items:center;justify-content:space-between;gap:8px}button{font:inherit;border:1px solid #dce9e1;background:#f6faf7;color:#407957;border-radius:7px;padding:5px 9px;cursor:pointer}button:hover{background:#eaf4ee}.close{padding:4px 8px;background:transparent;color:#8b998f;border-color:transparent}.close[hidden]{display:none}.done .badge{color:#39825a}.failed .badge{color:#aa6862}@keyframes arrive{from{opacity:0;transform:translateY(-4px)}to{opacity:1;transform:translateY(0)}}@media(prefers-reduced-motion:reduce){.card{animation:none}}';
  card=document.createElement('section');card.className='card';card.setAttribute('role','complementary');card.setAttribute('aria-label','浏览器助手任务进度');
  const handle=document.createElement('div');handle.className='handle';handle.tabIndex=0;handle.setAttribute('role','group');handle.setAttribute('aria-label','拖动任务卡片，或使用方向键移动');
  const mark=document.createElement('span');mark.className='mark';mark.textContent='✳';mark.setAttribute('aria-hidden','true');heading=document.createElement('span');heading.className='title';heading.textContent='浏览器助手';badge=document.createElement('span');badge.className='badge';handle.append(mark,heading,badge);
  const body=document.createElement('div');body.className='body';step=document.createElement('div');step.className='step';label=document.createElement('div');label.className='label';detail=document.createElement('div');detail.className='detail';label.setAttribute('aria-live','polite');label.setAttribute('aria-atomic','true');
  const actions=document.createElement('div');actions.className='actions';const back=document.createElement('button');back.type='button';back.textContent='返回原页面';back.addEventListener('click',event=>{if(event.isTrusted&&current)send({type:'floatingReturn',taskId:current.taskId});});
  close=document.createElement('button');close.type='button';close.className='close';close.textContent='关闭';close.setAttribute('aria-label','关闭已结束的任务卡片');close.addEventListener('click',event=>{if(event.isTrusted&&current&&terminal.has(current.state))remove(current.taskId);});actions.append(back,close);body.append(step,label,detail,actions);card.append(handle,body);root.append(style,card);(document.documentElement||document.body).append(host);
  handle.addEventListener('pointerdown',event=>{if(!event.isTrusted||event.button!==0)return;const r=host.getBoundingClientRect();drag={id:event.pointerId,x:event.clientX,y:event.clientY,left:r.left,top:r.top};handle.setPointerCapture(event.pointerId);event.preventDefault();});
  handle.addEventListener('pointermove',event=>{if(drag?.id!==event.pointerId)return;place({x:drag.left+event.clientX-drag.x,y:drag.top+event.clientY-drag.y});});
  const end=event=>{if(drag?.id!==event.pointerId)return;drag=null;savePosition();};handle.addEventListener('pointerup',end);handle.addEventListener('pointercancel',end);
  handle.addEventListener('keydown',event=>{if(!event.isTrusted||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;event.preventDefault();place({x:position.x+(event.key==='ArrowRight'?12:event.key==='ArrowLeft'?-12:0),y:position.y+(event.key==='ArrowDown'?12:event.key==='ArrowUp'?-12:0)});savePosition();});
 }
 function update(value){
  if(!value||typeof value.taskId!=='string'||!value.taskId||value.taskId.length>160)return;
  const fresh=current?.taskId!==value.taskId;current={taskId:value.taskId,state:text(value.state,40)};mount();
  const verified=current.state==='completed'&&value.verificationStatus==='passed',ended=terminal.has(current.state);
  badge.textContent=verified?'已核查完成':current.state==='completed'?'已结束·待核查':current.state==='cancelled'?'已取消':current.state==='failed'?'任务失败':'执行中';
  card.classList.toggle('done',verified);card.classList.toggle('failed',current.state==='failed');
  step.textContent='任务步骤 '+(Number.isInteger(value.step)&&value.step>=0?value.step:0);label.textContent=text(value.label)||badge.textContent;detail.textContent=text(value.detail);close.hidden=!ended;
  place(fresh?value.position:position||value.position);
 }
 const api={update,remove};Object.defineProperty(globalThis,KEY,{value:api,configurable:false});
 chrome.runtime.onMessage.addListener((message,sender)=>{if(sender?.id!==chrome.runtime.id)return;if(message?.type==='browserAgentFloatingUpdate')update(message.payload);else if(message?.type==='browserAgentFloatingRemove')remove(message.taskId);});
 addEventListener('resize',()=>{if(host?.isConnected)place(position);});
})();
