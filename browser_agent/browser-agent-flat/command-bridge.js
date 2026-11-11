/* 命令桥：插件侧 WebSocket 客户端。本机桌面控制台/HTTP 守护进程（command-bridge/）
 * 通过 127.0.0.1:<port>/ws 下发命令，这里复用 background 的 command() 分发，
 * 并把 log/progress/state 事件回推给桥。无任务状态，只做传输与鉴权。 */
(() => {
'use strict';
const RECONNECT_MIN_MS=2000,RECONNECT_MAX_MS=30000;
// 生产端口 17902；17903 是本地直连测试台。两个都试，谁在听就挂谁——
// 新机器部署只需 17902，测试机器同时开着也不冲突。
const BRIDGE_WS_PORTS=[17902,17903];
let portIndex=0;
let ws=null,backoff=RECONNECT_MIN_MS,timer=null,closedByUs=false;
let modelRoles=[];
let modelStatus='disconnected';
const untrustedPorts=new Set();
const pending=new Map();
let config={enabled:false,port:17901};

function send(obj,socket=ws){try{if(socket&&socket===ws&&socket.readyState===1){socket.send(JSON.stringify(obj));return true;}}catch(_){}return false;}
function reply(socket,id,ok,data,error){send({type:'result',id,ok:!!ok,data:data||{},error:error?String(error).slice(0,500):undefined},socket);}
function emit(event,data){send({type:'event',event,data});}

function modelError(code,status){
  const error=Object.assign(Error(code),{safeCode:code});
  if(code==='model_bridge_unavailable')error.uiCode='MODEL_BRIDGE_UNAVAILABLE';
  if(Number.isInteger(status)&&status>=100&&status<=599)error.status=status;
  return error;
}
function updateModelStatus(roles,status){
  const next=['decision','grounding','verification'].filter(role=>roles.includes(role));
  if(modelStatus===status&&next.join()===modelRoles.join())return;
  modelRoles=next;
  modelStatus=status;
  try{globalThis.BrowserAgentModelStatusChanged?.();}catch{}
}
function getModelStatus(){
  if(!config.enabled)return 'disabled';
  return modelStatus==='ready'&&ws?.readyState!==1?'disconnected':modelStatus;
}
function requestModel(role,payload,{timeoutMs,signal}={}){
  const socket=ws;
  if(signal?.aborted)return Promise.reject(modelError('cancelled'));
  if(!config.enabled||!socket||socket.readyState!==1||!modelRoles.includes(role))return Promise.reject(modelError('model_bridge_unavailable'));
  if(!Number.isFinite(timeoutMs)||timeoutMs<=0)return Promise.reject(modelError('timeout'));
  const id=crypto.randomUUID();
  return new Promise((resolve,reject)=>{
    const finish=(data,error)=>{
      clearTimeout(timeoutId);
      signal?.removeEventListener('abort',abort);
      pending.delete(id);
      if(error)reject(error);else resolve(data);
    };
    const cancel=code=>{
      send({type:'model.cancel',id},socket);
      finish(null,modelError(code));
    };
    const abort=()=>cancel('cancelled');
    const timeoutId=setTimeout(()=>cancel('timeout'),timeoutMs);
    signal?.addEventListener('abort',abort,{once:true});
    pending.set(id,{socket,finish});
    if(!send({type:'model.request',id,role,payload,timeoutMs:Math.ceil(timeoutMs)},socket)){
      finish(null,modelError('model_bridge_unavailable'));
    }
  });
}
const modelErrorCodes=new Set(['invalid_configuration','http_status','timeout','cancelled','transport_error','invalid_response','invalid_json','response_truncated','response_refused','provider_error','model_bridge_unavailable']);
function finishModel(socket,msg){
  const item=pending.get(msg.id);
  if(!item||item.socket!==socket)return;
  if(msg.ok===true&&msg.data&&typeof msg.data==='object'&&!Array.isArray(msg.data))item.finish(msg.data);
  else item.finish(null,modelError(modelErrorCodes.has(msg.error?.code)?msg.error.code:'invalid_response',msg.error?.status));
}

// ---- 项目日志落盘：走同一条 WS 由 MCP 进程写盘（不再需要 Python native-host）----
const logPending=new Map();
function projectLogError(code){return Object.assign(Error(code),{safeCode:code,uiCode:code});}
function projectLogRequest(command,args={},{timeoutMs=20000}={}){
  const socket=ws;
  if(!config.enabled||!socket||socket.readyState!==1)return Promise.reject(projectLogError('PROJECT_LOG_UNAVAILABLE'));
  const id=crypto.randomUUID();
  return new Promise((resolve,reject)=>{
    let timer=null;
    const finish=(data,error)=>{if(timer)clearTimeout(timer);logPending.delete(id);if(error)reject(error);else resolve(data);};
    timer=setTimeout(()=>finish(null,projectLogError('PROJECT_LOG_TIMEOUT')),Math.max(1000,Math.min(120000,timeoutMs)));
    logPending.set(id,{socket,finish});
    if(!send({type:'projectlog',id,command,...args},socket))finish(null,projectLogError('PROJECT_LOG_UNAVAILABLE'));
  });
}
function finishProjectLog(socket,msg){
  const item=logPending.get(msg.id);
  if(!item||item.socket!==socket)return;
  if(msg.ok===true)item.finish(msg.result??null);
  else item.finish(null,projectLogError(msg.error?.code||'PROJECT_LOG_WRITE_FAILED'));
}

async function handle(action,payload){
  // 白名单：ensureReady 供控制台连接时一次性完成「连接 + 锚定标签」引导。
  const allowed=['start','pause','resume','cancel','getState','status','ensureReady','setObservationMode','allowAllSitePopups','reloadExtension'];
  if(!allowed.includes(action))throw Error('BRIDGE_ACTION_FORBIDDEN');
  if(action==='ensureReady')return await ensureReady(payload||{});
  // 自重载：载入扩展目录新代码后无需手动刷新（重载后 SW 重建，会自动重连本桥）
  if(action==='reloadExtension'){setTimeout(()=>{try{chrome.runtime.reload();}catch(_){}},50);return {reloading:true};}
  // SW 冷启动竞态：等 background 顶层代码把 BrowserAgentCommand 挂上（importScripts 同步，
  // 实际只会在这几毫秒内出现；最多等 5 秒）。
  for(let i=0;i<50&&!globalThis.BrowserAgentCommand;i++)await new Promise(r=>setTimeout(r,100));
  if(!globalThis.BrowserAgentCommand)throw Error('BRIDGE_COMMAND_UNAVAILABLE');
  // daemon 的 /api/status 用 action='status'，插件侧命令名是 getState；
  // 注意映射要写进 command 字段（background 的 switch 只认 case 'getState'），
  // 否则 inner.type 仍是 'status' 落到 default: Unknown command
  const mappedAction = action === 'status' ? 'getState' : action;
  const message = { type: mappedAction, ...(payload || {}) };
  if(action==='start'){
    // 外部命令默认后台模式：单独新开页面执行，不抢占当前浏览（可显式 scope:'current' 覆盖）
    message.start_mode=payload?.scope==='current'?'current':'new_tab';
    if(payload?.url)message.start_url=String(payload.url);
    message.instruction=String(payload?.instruction||'').slice(0,10000);
    if(!message.instruction.trim())throw Error('BRIDGE_EMPTY_INSTRUCTION');
    return await globalThis.BrowserAgentCommand(message);
  }
  return await globalThis.BrowserAgentCommand({...message,command:action,type:'bridgeCommand'});
}

// ---- 无侧栏引导：确保已连接（LOCAL 免 token）且 s.tabId 有锚点 ----
// 锚点标签只是任务授权与窗口定位的参照物；后台任务的执行标签由 start 新开。
let ensuring=null;
async function ensureReady(payload){
  if(ensuring)return ensuring;                 // 并发去重
  ensuring=(async()=>{
    const anchor=await pickAnchorTab(payload);
    // SW 内部直调 commandImpl（经 background 暴露的 BrowserAgentCommand），不走 sendMessage
    for(let i=0;i<50&&!globalThis.BrowserAgentCommand;i++)await new Promise(r=>setTimeout(r,100));
    if(!globalThis.BrowserAgentCommand)throw Error('BRIDGE_COMMAND_UNAVAILABLE');
    const response=await globalThis.BrowserAgentCommand({type:'bridgeCommand',command:'ensureBootstrap',tabId:anchor.id,url:anchor.url});
    return {connected:true,anchor:{id:anchor.id,url:anchor.url},state:response};
  })();
  try{return await ensuring;}finally{ensuring=null;}
}
async function pickAnchorTab(payload){
  // 1) 显式指定 2) 当前活动标签（普通网页优先） 3) 新开 about:blank 后台锚
  if(Number.isInteger(payload?.tabId)){
    try{const t=await chrome.tabs.get(payload.tabId);return {id:t.id,url:t.url||''};}catch{}
  }
  try{
    const [active]=await chrome.tabs.query({active:true,lastFocusedWindow:true});
    if(active?.url&&!/^(chrome|edge|about|chrome-extension):/i.test(active.url))return {id:active.id,url:active.url};
    if(active?.id)return {id:active.id,url:active.url||'about:blank'}; // 内部页也可作锚，仅 start_url 才要求 http(s)
  }catch{}
  const created=await chrome.tabs.create({url:'about:blank',active:false});
  return {id:created.id,url:'about:blank'};
}

function connect(){
  clearTimeout(timer);timer=null;
  if(!config.enabled||ws)return;
  const port=BRIDGE_WS_PORTS[portIndex%BRIDGE_WS_PORTS.length];
  let socket;
  try{socket=new WebSocket(`ws://127.0.0.1:${port}/ws`);}catch{portIndex++;schedule();return;}
  ws=socket;
  let handshakeTimer;
  socket.onopen=()=>{
    if(ws!==socket)return;
    // If a legacy control-only daemon occupies this port, try the other port.
    handshakeTimer=setTimeout(()=>socket.close(),5000);
    send({type:'hello',agent:'browser-agent-bridge',version:chrome.runtime.getManifest?.().version||'0',capabilities:['model-rpc-v1']},socket);
    // 连上桥即视为"已部署"：自动完成弹窗放行（contentSettings API 无需用户手势；
    // host 权限已在 manifest 静态声明，安装即授予）。失败不阻塞——侧栏按钮仍可手动做。
    void autoGrantPopups();
  };
  socket.onmessage=event=>{
    if(ws!==socket||!config.enabled)return;
    let msg;try{msg=JSON.parse(event.data);}catch{return;}
    if(msg?.type==='model.ready'&&msg.version===1&&Array.isArray(msg.roles)){
      clearTimeout(handshakeTimer);
      // Trust is evaluated during the WebSocket upgrade. A new connection lets MCP
      // see Preferences written since initial install, or discover the other MCP port.
      if(msg.code==='untrusted_bridge'){
        untrustedPorts.add(port);
        updateModelStatus([],'untrusted_bridge');
        socket.close();
        return;
      }
      untrustedPorts.delete(port);
      const roles=msg.code?[]:['decision','grounding','verification'].filter(role=>msg.roles.includes(role));
      if(roles.length<3&&untrustedPorts.size){
        // A different process with incomplete env must not pin us away from
        // the port where Chrome was still registering this extension.
        updateModelStatus([],'untrusted_bridge');
        socket.close();
        return;
      }
      untrustedPorts.clear();
      backoff=RECONNECT_MIN_MS;
      updateModelStatus(roles,roles.length===3?'ready':'invalid_configuration');
      return;
    }
    if(msg?.type==='model.result'){finishModel(socket,msg);return;}
    if(msg?.type==='projectlog.result'){finishProjectLog(socket,msg);return;}
    if(msg?.type!=='cmd'||typeof msg.id!=='string')return;
    handle(String(msg.action||''),msg.payload||{})
      .then(data=>reply(socket,msg.id,true,{state:data}))
      .catch(error=>reply(socket,msg.id,false,null,error?.message||String(error)));
  };
  socket.onclose=()=>{
    clearTimeout(handshakeTimer);
    for(const item of pending.values())if(item.socket===socket)item.finish(null,modelError('model_bridge_unavailable'));
    for(const item of logPending.values())if(item.socket===socket)item.finish(null,projectLogError('PROJECT_LOG_UNAVAILABLE'));
    if(ws!==socket)return;
    ws=null;
    updateModelStatus([],untrustedPorts.size?'untrusted_bridge':'disconnected');
    portIndex++;schedule();
  };
  socket.onerror=()=>{try{socket.close();}catch(_){}}
}
// 一键授权的自动化：全站弹窗放行写 contentSettings（与侧栏"一键授权"按钮同一后端命令）。
async function autoGrantPopups(){
  try{
    for(let i=0;i<50&&!globalThis.BrowserAgentCommand;i++)await new Promise(r=>setTimeout(r,100));
    if(!globalThis.BrowserAgentCommand)return;
    await globalThis.BrowserAgentCommand({type:'bridgeCommand',command:'allowAllSitePopups'});
  }catch(_){/* 未连接模型/组件未就绪时静默，侧栏手动按钮兜底 */}
}
function schedule(){
  if(!config.enabled||closedByUs)return;
  clearTimeout(timer);
  timer=setTimeout(connect,backoff);
  backoff=Math.min(RECONNECT_MAX_MS,Math.round(backoff*1.5));
}

// ---- 事件回推：把任务日志/进度以节流方式发给桥 ----
let lastPush=0;
function pushEvent(event,data){
  if(!ws||ws.readyState!==1)return;
  const now=Date.now();
  if(event!=='state'&&event!=='action'&&event!=='trace'&&now-lastPush<200)return; // 日志类节流 200ms；动作与轨迹遥测不丢
  lastPush=now;
  emit(event,data);
}

// 桥开关与端口：设置页已不再暴露该开关，桥始终开启（后台默认打开）。
async function loadConfig(){
  try{const stored=await chrome.storage.local.get(['bridgePort']);
      config={enabled:true,port:Number(stored.bridgePort)||17901};
      void chrome.storage.local.set({bridgeEnabled:true,bridgePort:config.port});
  }catch{config={enabled:true,port:17901};}
  connect();
}
async function setConfig(patch){
  config={...config,...patch};
  if(config.enabled){
    closedByUs=false;
    if(modelStatus==='disabled')updateModelStatus([],'disconnected');
    connect();
  }else{
    closedByUs=true;clearTimeout(timer);timer=null;
    untrustedPorts.clear();backoff=RECONNECT_MIN_MS;
    const socket=ws;
    ws=null;updateModelStatus([],'disabled');
    for(const item of pending.values())if(item.socket===socket)item.finish(null,modelError('model_bridge_unavailable'));
    for(const item of logPending.values())if(item.socket===socket)item.finish(null,projectLogError('PROJECT_LOG_UNAVAILABLE'));
    try{socket?.close();}catch{}
  }
  await chrome.storage.local.set({bridgeEnabled:config.enabled,bridgePort:config.port});
  return {...config};
}

// 桥接命令入口：由 background 的 onMessage 路由（bridgeStart/bridgeCommand 已在内部放行）
chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(message?.type==='bridgeGetStatus'){sendResponse({ok:true,enabled:config.enabled,port:config.port,connected:ws?.readyState===1,modelRoles:globalThis.BrowserAgentBridge.modelRoles(),modelStatus:getModelStatus()});return false;}
  if(message?.type==='bridgeSetConfig'){setConfig({enabled:message.enabled,port:message.port}).then(value=>sendResponse({ok:true,config:value}),error=>sendResponse({ok:false,error:String(error)}));return true;}
});

// 对外暴露：背景脚本在 commit/publish 时调用，把状态变化推给桥
globalThis.BrowserAgentBridge={
  notify(event,data){try{pushEvent(event,data);}catch(_){}},
  connected(){return ws?.readyState===1;},
  modelRoles(){return ws?.readyState===1&&config.enabled?[...modelRoles]:[];},
  modelStatus:getModelStatus,
  requestModel,
  projectLogRequest,
};

// SW 冷启动即加载配置并尝试连接（桥在，就一直挂着；MV3 有 WS 活动可保活）
void loadConfig();
// 保活与自愈：SW 休眠后 WS 断开无人重连。chrome.alarms 最短周期 30s，
// 到点唤醒 SW → reload 配置 → connect()；桥未运行时 connect 失败退避，无副作用。
chrome.alarms?.create('bridge-keepalive',{periodInMinutes:0.5});
chrome.alarms?.onAlarm.addListener(alarm=>{if(alarm?.name==='bridge-keepalive'&&config.enabled&&!ws&&!timer)void loadConfig();});
})();
