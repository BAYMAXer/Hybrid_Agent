/* Shared A/B/C business contracts. No Chrome APIs, model transport or task loop.
 * Changes to this file require all three owners to agree on compatibility.
 */
(() => {
  'use strict';
  const VERSION='agent-contracts.v1',PLAN_VERSION='plan.v1',MEMORY_VERSION='memory.v1';
  const clone=value=>JSON.parse(JSON.stringify(value));
  const fail=code=>{throw Object.assign(Error(code),{safeCode:code});};
  const string={type:'string',minLength:1,maxLength:4000};
  const downloadSchema={type:'object',additionalProperties:false,properties:{filename:{type:'string',minLength:1,maxLength:255},url:{type:'string',minLength:1,maxLength:4096},minCount:{type:'integer',minimum:1,maximum:20}}};
  const planSchema={type:'object',required:['schemaVersion','revision','objective','steps','completion','knowledgeRefs'],additionalProperties:false,properties:{
    schemaVersion:{const:PLAN_VERSION},revision:{type:'integer',minimum:1,maximum:100},objective:string,
    steps:{type:'array',minItems:1,maxItems:32,items:{type:'object',required:['id','goal','doneWhen'],additionalProperties:false,properties:{id:{type:'string',minLength:1,maxLength:64},goal:string,doneWhen:string,verification:{type:'array',minItems:1,maxItems:8,items:{type:'object',required:['kind'],additionalProperties:false,properties:{kind:{enum:['visual','url_equals','url_host','text_present','element_state','download_complete']},description:{type:'string',maxLength:4000},value:{type:'string',maxLength:1000},url:{type:'string'},host:{type:'string'},text:{type:'string'},name:{type:'string'},role:{type:'string'},criterion_id:{type:'string',maxLength:120},states:{type:'object',additionalProperties:false,properties:{checked:{type:'boolean'},selected:{type:'boolean'},expanded:{type:'boolean'},disabled:{type:'boolean'},focused:{type:'boolean'}}}}}}}}},
    completion:{type:'object',required:['description','criteria'],additionalProperties:false,properties:{description:string,criteria:{type:'array',minItems:1,maxItems:12,items:{type:'object',required:['id','kind','description','required'],additionalProperties:false,properties:{id:{type:'string',minLength:1,maxLength:64},kind:{enum:['page','download']},description:string,required:{type:'boolean'},download:downloadSchema}}}}},
    knowledgeRefs:{type:'array',maxItems:20,items:{type:'object',required:['id','summary'],additionalProperties:false,properties:{id:{type:'string',minLength:1,maxLength:128},summary:string,source:{type:'string',maxLength:4096}}}}
  }};
  // 只校验域名（url_host）无法证明「已打开目标页面」：起始页常年与目标同域
  // （本次 01dc6ab8 起始就在 w3.huawei.com/next/indexa.html，导航步被前置核验直接判过，一次导航都没发）。
  // 步骤文本里已经写明精确网址时，把域名条件升级为地址条件；地址匹配语义见
  // agent-evidence.js sameTarget（同源+同路径+hash 根路由宽容），不会因为 SPA 默认子路由而永假。
  function urlInText(value) {
    const match = String(value || '').match(/https?:\/\/[^\s<>"'`，。；！？、（）【】]+/);
    if (!match) return null;
    const trimmed = match[0]
      .replace(/(\/)(?=在(?:这个|该|此)(?:网页|页面|网站)(?:上)?(?:找到|查找|搜索|点击|选择|打开|帮我|进行|完成)).*$/, '$1')
      .replace(/[),.;!?]+$/, '');
    try { const u = new URL(trimmed); return ['http:', 'https:'].includes(u.protocol) && !u.username && !u.password ? u.href : null; } catch { return null; }
  }
  function strengthenNavigation(plan) {
    for (const step of plan.steps) {
      const verification = Array.isArray(step?.verification) ? step.verification : [];
      if (!verification.some(p => p.kind === 'url_host') || verification.some(p => p.kind === 'url_equals')) continue;
      const target = urlInText(`${step.goal || ''} ${step.doneWhen || ''}`);
      if (!target) continue;
      const upgraded = verification.map(p => p.kind === 'url_host' ? {kind: 'url_equals', url: target} : p);
      try { step.verification = BrowserAgentEvidence.normalizeVerification(upgraded); } catch { /* keep the original plan shape */ }
    }
  }
  function validatePlan(plan) {
    const text=x=>typeof x==='string'&&x.trim().length>0;
    if(!plan||plan.schemaVersion!==PLAN_VERSION||!Number.isInteger(plan.revision)||plan.revision<1||!text(plan.objective)||!Array.isArray(plan.steps)||!plan.steps.length||plan.steps.length>32||!plan.completion||!text(plan.completion.description)||!Array.isArray(plan.completion.criteria)||!plan.completion.criteria.length||plan.completion.criteria.length>12)fail('invalid_plan');
    if(plan.steps.some(s=>!s||!text(s.id)||!text(s.goal)||!text(s.doneWhen))||new Set(plan.steps.map(s=>s.id)).size!==plan.steps.length)fail('invalid_plan');
    // 校验的同时把验收条件规范化（value → url/host/text/criterion_id）并写回：
    // 之前只校验不写回，规划模型给的 {kind:'url_equals',value:…} 会在核验时读不到 url，
    // 永远「结构化证据不足」，只能等判定模型施舍一个 passed（241ebe2f 就卡在这里）。
    for(const step of plan.steps)if(step.verification!==undefined){try{step.verification=BrowserAgentEvidence.normalizeVerification(step.verification);}catch{fail('invalid_plan');}}
    strengthenNavigation(plan);
    const criteria=plan.completion.criteria;
    if(criteria.some(c=>!c||!text(c.id)||!['page','download'].includes(c.kind)||!text(c.description)||typeof c.required!=='boolean')||new Set(criteria.map(c=>c.id)).size!==criteria.length||!criteria.some(c=>c.required))fail('invalid_plan');
    if(!Array.isArray(plan.knowledgeRefs)||plan.knowledgeRefs.length>20||plan.knowledgeRefs.some(k=>!text(k?.id)||!text(k?.summary)))fail('invalid_plan');
    for(const c of criteria)if(c.download){
      if(c.kind!=='download'||c.download.minCount!==undefined&&(!Number.isInteger(c.download.minCount)||c.download.minCount<1||c.download.minCount>20))fail('invalid_plan');
      if(c.download.url){let u;try{u=new URL(c.download.url);}catch{fail('invalid_plan');}if(!['http:','https:'].includes(u.protocol)||u.username||u.password)fail('invalid_plan');}
      if(c.download.filename&&(/[\\/]/.test(c.download.filename)||!text(c.download.filename)))fail('invalid_plan');
    }
    return clone(plan);
  }
  /** Migration only: old stored string plans gain explicit, conservative criteria.
   * New model-generated plans must pass planSchema and validatePlan. */
  function migratePlan(value,{instruction='',requiresDownload=false}={}) {
    if(!Array.isArray(value))return validatePlan(value);
    if(!value.length||value.some(x=>typeof x!=='string'||!x.trim()))fail('invalid_plan');
    const criteria=[{id:'original-task',kind:'page',description:instruction||value.join('；'),required:true}];
    if(requiresDownload)criteria.push({id:'required-download',kind:'download',description:'取得与当前任务关联的真实下载完成回执。',required:true});
    return validatePlan({schemaVersion:PLAN_VERSION,revision:1,objective:instruction||value.join('；'),steps:value.map((goal,i)=>({id:'step-'+(i+1),goal,doneWhen:goal})),completion:{description:instruction||value.join('；'),criteria},knowledgeRefs:[]});
  }
  function currentStep(task) {
    if(!task.plan)return null;
    const plan=Array.isArray(task.plan)?migratePlan(task.plan,{instruction:task.instruction,requiresDownload:task.requires_download}):task.plan;
    return plan.steps[task.planStepIndex||0]||null;
  }
  function decisionSchema(schemas,{finishOnly=false}={}) {
    const common={summary:{type:'string',maxLength:4000},reason:{type:'string',maxLength:4000}};
    const variants=[
      {type:'object',required:['finish','answer'],properties:{...common,finish:{const:true},answer:{type:'string',minLength:1,maxLength:20000}}},
      {type:'object',required:['wait_user'],properties:{...common,wait_user:{type:'string',minLength:1,maxLength:4000}}}
    ];
    if(!finishOnly)for(const [tool]of Object.entries(schemas||{}))variants.push({type:'object',required:['tool','arguments'],properties:{...common,tool:{const:tool},arguments:{type:'object'}}});
    return {anyOf:variants};
  }
  function unwrapModelResult(result) {
    if(result.ok)return result.data;
    const codes={INVALID_ARGUMENT:'invalid_decision',NOT_CONFIGURED:'invalid_configuration',UNSUPPORTED_PROTOCOL:'invalid_configuration',TIMEOUT:'timeout',CANCELLED:'cancelled',HTTP_ERROR:'http_status',NETWORK_ERROR:'transport_error',INVALID_RESPONSE:'invalid_response',INVALID_JSON:'invalid_json',SCHEMA_MISMATCH:'invalid_decision',OUTPUT_TRUNCATED:'response_truncated',REFUSED:'response_refused',PROVIDER_ERROR:'provider_error'};
    throw Object.assign(Error(result.error.code),{safeCode:codes[result.error.code]||'invalid_response',modelError:clone(result.error),callId:result.meta?.callId,status:result.error.status});
  }
  function assertObservation(value) {
    if(!value||typeof value.snapshot_id!=='string'||!value.snapshot_id||typeof value.url!=='string'||typeof value.snapshot!=='string')fail('invalid_observation');
    return value;
  }
  // Schemas are returned as copies, so one owner cannot mutate another call's contract.
  globalThis.BrowserAgentContracts={VERSION,PLAN_VERSION,MEMORY_VERSION,planSchema:()=>clone(planSchema),validatePlan,migratePlan,currentStep,decisionSchema,unwrapModelResult,assertObservation};
})();
