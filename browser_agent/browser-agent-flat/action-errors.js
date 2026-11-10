/* Execution diagnostics preserve the dispatch boundary. Page messages are data. */
(()=>{'use strict';
 const preparation=new Set(['validation','durable_boundary','dom_grounding','model_grounding','prepare_dispatch']);
 const messages={
  PAGE_EVALUATE_TIMEOUT:'页面脚本执行超时（页面无响应或已跳转）',PAGE_NAVIGATE_TIMEOUT:'页面跳转超时',
  ACTION_PREPARATION_FAILED:'动作前置检查失败',EXECUTION_INTERRUPTED:'动作执行被中断',
  SKILL_FAILED:'技能执行失败',SKILL_NOT_FOUND:'没有找到该技能',SKILL_DISARMED:'技能执行中任务被暂停或取消',
  PROJECT_LOG_WRITE_FAILED:'项目日志写入失败',EXECUTION_DISARMED:'动作派发前任务已暂停或取消',
  ATTENTION_TARGET_MISSING:'目标或其关联输入控件已不可用',ATTENTION_TARGET_CHANGED:'输入焦点已改变',
  INVALID_SCRIPT_RESULT:'页面检查没有返回有效结果',SCRIPT_INJECTION_DENIED:'Chrome拒绝页面检查脚本',
  NATIVE_INPUT_FAILED:'浏览器原生输入接口失败',NATIVE_INPUT_TIMEOUT:'浏览器原生输入超时',
  INPUT_NOT_FOCUSED:'当前没有已确认的输入焦点',INPUT_DISABLED:'输入控件不可编辑',
  SENSITIVE_INPUT:'目标属于受保护输入',IFRAME_INPUT_UNSUPPORTED:'此输入位于不可直接读取的iframe内',
  SELECT_INVALID:'原生下拉框不可用',OPTION_MISSING:'指定选项不存在或不可用',
  TAB_NOT_AUTHORIZED:'目标标签不属于当前任务',TAB_UNAVAILABLE:'任务标签已关闭或不可访问',
  ORIGIN_NOT_ALLOWED:'目标地址不在授权范围',LAST_TASK_TAB:'不能关闭任务的最后一个标签',NO_HISTORY_ENTRY:'没有可用的历史页面',
  STALE_COORDINATE:'坐标目标或附近画面已变化',STALE_VIEWPORT:'视口已变化',COORDINATE_UNVERIFIED:'坐标目标无法可靠确认',
  STALE_OBSERVATION:'观察已过期',STALE_REF:'目标引用已过期',HIDDEN_TARGET:'目标不可见',OCCLUDED_TARGET:'目标被遮挡',
  GROUNDING_SERVICE_UNAVAILABLE:'定位模型服务未正常返回',GROUNDING_REJECTED:'定位模型判定目标不匹配',GROUNDING_NOT_VERIFIED:'定位模型未确认当前目标',
  LAYOUT_CHANGED:'观察后的视口、滚动或目标布局已改变',TARGET_OBSCURED:'目标被其他元素遮挡',TARGET_UNAVAILABLE:'目标不可见或没有可点击尺寸',
  TARGET_DISABLED:'目标按钮已禁用',TARGET_MISSING:'目标已被页面替换',STALE_SNAPSHOT:'页面引用已过期',DOCUMENT_CHANGED:'页面或地址已变化',
  DOWNLOAD_UNSUPPORTED:'当前执行器不支持此下载方式',NEW_CONTEXT_UNSUPPORTED:'目标新窗口未获授权',CROSS_ORIGIN_LINK:'目标地址超出授权范围',
  PROTECTED_INPUT:'目标属于受保护输入',DOM_EXECUTION_FAILED:'网页动作执行异常'
 };
 const safeCode=value=>typeof value==='string'&&/^[A-Z][A-Z0-9_]{2,79}$/.test(value)?value:null;
 function detail(value){return String(value||'').replace(/[\r\n]+/g,' ').replace(/Bearer\s+[^\s"']+/gi,'Bearer [redacted]')
  .replace(/((?:api[-_]?key|access[-_]?token|password|authorization)["']?\s*[:=]\s*)[^\s,;}]+/gi,'$1[redacted]')
  .replace(/https?:\/\/[^\s<>"']+/g,value=>{try{const u=new URL(value);u.username='';u.password='';u.search='';u.hash='';return u.href;}catch{return '[url]';}}).slice(0,500);}
 function classify(cause,stage){
  const before=preparation.has(stage),raw=safeCode(cause?.code)||safeCode(String(cause?.message||'').match(/^([A-Z][A-Z0-9_]{2,79})(?::|$)/)?.[1]);
  const code=raw||(before?'ACTION_PREPARATION_FAILED':'EXECUTION_INTERRUPTED');
  const dispatched=before?false:typeof cause?.dispatched==='boolean'?cause.dispatched:undefined;
  const phase=typeof cause?.phase==='string'&&/^[a-zA-Z0-9_.:-]{1,80}$/.test(cause.phase)?cause.phase:stage;
  const diagnostic={code,phase,stage,dispatch_state:dispatched===false?'not_dispatched':dispatched===true?'possibly_dispatched':'unknown',
   ...(dispatched!==undefined?{dispatched}:{}),error_type:detail(cause?.name||'Error'),detail:detail(cause?.message),
   ...(typeof cause?.bridge_operation==='string'?{bridge_operation:detail(cause.bridge_operation)}:{}),
   ...(typeof cause?.dispatch_phase==='string'?{dispatch_phase:detail(cause.dispatch_phase)}:{})};
  return {code,status:dispatched===false?'rejected':'uncertain',dispatched,diagnostic,message:messages[code]||(before?'动作前置检查失败':'浏览器动作执行异常')};
 }
 globalThis.BrowserAgentActionErrors={classify};
})();
