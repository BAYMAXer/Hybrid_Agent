/* Model requests use the local MCP bridge. Only the MCP process contacts providers. */
(() => {
'use strict';
const ROLES=Object.freeze(['decision','grounding','verification']);
const failure=code=>Object.assign(Error(code),{safeCode:code});
function unavailable(){
  return Object.assign(failure('model_bridge_unavailable'),{uiCode:'MODEL_BRIDGE_UNAVAILABLE'});
}
function chatCompletionText(body){
  if(body?.error||body?.error_type)throw failure('provider_error');
  const choice=body?.choices?.[0];
  if(choice?.finish_reason==='length')throw failure('response_truncated');
  if(choice?.finish_reason==='content_filter'||choice?.message?.refusal)throw failure('response_refused');
  if(!Array.isArray(body?.choices)||choice?.finish_reason!=='stop'||choice.message?.tool_calls?.length||choice.message?.function_call||typeof choice.message?.content!=='string'||!choice.message.content.trim())throw failure('invalid_response');
  return choice.message.content;
}
class Client {
  constructor({getBridge=()=>globalThis.BrowserAgentBridge,keepAlive=()=>{}}={}){
    this.getBridge=getBridge;
    this.keepAlive=keepAlive;
  }
  roles(){return this.getBridge()?.modelRoles?.()||[];}
  requireModels(){
    const roles=this.roles();
    if(!ROLES.every(role=>roles.includes(role)))throw unavailable();
    return roles;
  }
  async request(role,payload,{timeoutMs,signal}){
    const bridge=this.getBridge();
    if(!bridge?.modelRoles?.().includes(role))throw unavailable();
    const beat=setInterval(()=>{try{void Promise.resolve(this.keepAlive()).catch(()=>{});}catch{}},20000);
    try{return await bridge.requestModel(role,payload,{timeoutMs,signal});}
    finally{clearInterval(beat);}
  }
  async completion(role,messages,{maxTokens=4096,timeoutMs=180000,signal,temperature=0}={}){
    const body=await this.request(role,{
      messages,temperature,max_tokens:maxTokens,stream:false
    },{timeoutMs,signal});
    return {content:chatCompletionText(body),usage:body.usage||{}};
  }
  createApi({roles,onCall,signal,deadlineAt}={}){
    return new BrowserAgentModels.ModelService({
      getProfile:requested=>{
        const role=requested==='judge'?'verification':requested;
        if(!roles.includes(role))return null;
        return {role,protocol:role==='verification'?'systemone':'openai'};
      },
      complete:({role},messages,options)=>this.completion(role,messages,{
        ...options,temperature:role==='decision'?(['plan','replan'].includes(options.purpose)?0.1:0.3):0
      }),
      systemOne:({role},payload,limits)=>this.request(role,payload,limits),
      judgeSelectionPolicy:'maximum_probability',judgeThreshold:.6,judgeMargin:.2,requireEvidence:false,
      onCall,signal,deadlineAt
    });
  }
}
globalThis.BrowserAgentModelClient={Client,ROLES};
})();
