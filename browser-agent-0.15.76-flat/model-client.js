/* C owns configuration, credentials, HTTP and provider adapters.
 * The colleague's classic-worker globals and three Model API calls are kept.
 * Browser actions and task persistence remain outside this module. */
(() => {
'use strict';
// 统一网关（apigw）鉴权头：三个模型共用，随 profile 一起下发到请求。
const GATEWAY_HEADERS={'X-HW-APPKEY':'QgPFBtBtU88m2dzBSfZglg==','X-HW-ID':'S00000000000000000000000000002638'};
const SCHEMA_VERSION=2;
// path_mode:'exact' 表示 endpoint 就是完整接口地址，不允许再拼 /chat/completions 之类的后缀。
const defaults=()=>({
 decision:{mode:'custom',protocol:'openai',path_mode:'exact',endpoint:'https://apigw-dgg-b0.huawei.com/api/GUIagent/Qwen27Bnew',model:'Qwen3.6-27B',headers:{...GATEWAY_HEADERS}},
 grounding:{mode:'custom',protocol:'openai',path_mode:'exact',endpoint:'https://apigw-dgg-b0.huawei.com/api/GUIagent/Venusnew',model:'UI-Venus-2-9B',headers:{...GATEWAY_HEADERS}},
 verification:{mode:'custom',protocol:'systemone',path_mode:'exact',endpoint:'https://apigw-dgg-b0.huawei.com/api/GUIagent/Jevd3flash',model:'d3-flash',selection_policy:'maximum_probability',headers:{...GATEWAY_HEADERS}}
});
const fail=code=>Object.assign(Error(code),{safeCode:code});
const MAX_RESPONSE=2*1024*1024;
function modelEndpoint(profile){
 let u;try{u=new URL(profile.endpoint);}catch{throw fail('invalid_configuration');}
 if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.search||u.hash)throw fail('invalid_configuration');
 let path=u.pathname.replace(/\/+$/,''),protocol=profile.protocol||'openai';
 if(profile.path_mode==='exact'){
  if(!path)throw fail('invalid_configuration');
  u.pathname=path;return u.href.replace(/\/$/,'');
 }
 const suffix={openai:'/chat/completions',responses:'/responses',anthropic:'/messages'}[protocol];
 if(suffix&&!path.endsWith(suffix))path+=suffix;
 if(!suffix&&(protocol!=='systemone'||!path.endsWith('/systemone')))throw fail('invalid_configuration');
 u.pathname=path;return u.href.replace(/\/$/,'');
}
function sameModelEndpoint(a,b){
 if(!a?.endpoint||!b?.endpoint||(a.protocol||'openai')!==(b.protocol||'openai'))return false;
 try{return modelEndpoint(a)===modelEndpoint(b);}catch{return false;}
}
function mergeProfileKey(previous,incoming){
 const result={...incoming};
 const key=incoming.clear_key?'':incoming.api_key||(sameModelEndpoint(previous,incoming)?previous.api_key:'')||'';
 if(key)result.api_key=key;else delete result.api_key;
 return result;
}
// 侧栏「测试连接」只回传 endpoint/model/key。端点仍是默认网关时，自动补齐网关鉴权头，
// 否则会出现「正式调用能通、测试连接 401」的错觉。
function inheritGatewayHeaders(profile,role){
 if(!profile||typeof profile!=='object')return profile;
 if(profile.headers&&Object.keys(profile.headers).length)return profile;
 const base=defaults()[role];
 if(!base?.headers||typeof profile.endpoint!=='string')return profile;
 const normalize=value=>String(value||'').trim().replace(/\/+$/,'');
 if(normalize(profile.endpoint)!==normalize(base.endpoint))return profile;
 return {...profile,headers:{...base.headers},path_mode:profile.path_mode||base.path_mode};
}
function normalizeProfile(profile,role){
 if(!profile||typeof profile!=='object'||Array.isArray(profile))throw fail('invalid_configuration');
 const p={...profile,protocol:profile.protocol||'openai'};
 if(!['openai','responses','anthropic','systemone'].includes(p.protocol)||p.protocol==='systemone'&&role!=='verification')throw fail('invalid_configuration');
 if(typeof p.model!=='string'||!p.model.trim()||p.model.length>256||/[\r\n\x00]/.test(p.model))throw fail('invalid_configuration');
 if(p.api_key!==undefined&&(typeof p.api_key!=='string'||p.api_key.length>4096||/[\r\n\x00]/.test(p.api_key)))throw fail('invalid_configuration');
 if(p.path_mode!==undefined&&!['exact','base'].includes(p.path_mode))throw fail('invalid_configuration');
 if(p.headers!==undefined){
  if(!p.headers||typeof p.headers!=='object'||Array.isArray(p.headers))throw fail('invalid_configuration');
  const entries=Object.entries(p.headers);
  if(entries.length>20)throw fail('invalid_configuration');
  for(const [name,value] of entries){
   if(!/^[A-Za-z0-9-]{1,64}$/.test(name)||/^(content-length|host|connection|transfer-encoding)$/i.test(name))throw fail('invalid_configuration');
   if(typeof value!=='string'||!value||value.length>2048||/[\r\n\x00]/.test(value))throw fail('invalid_configuration');
  }
  p.headers={...p.headers};
 }
 modelEndpoint(p);
 if(role==='verification'){
  p.selection_policy=p.selection_policy||'maximum_probability';
  if(!['maximum_probability','threshold'].includes(p.selection_policy))throw fail('invalid_configuration');
 }
 return p;
}
function chatCompletionText(body){
 if(body?.error||body?.error_type)throw fail('provider_error');
 const choice=body?.choices?.[0];
 if(choice?.finish_reason==='length')throw fail('response_truncated');
 if(choice?.finish_reason==='content_filter'||choice?.message?.refusal)throw fail('response_refused');
 if(!Array.isArray(body?.choices)||choice?.finish_reason!=='stop'||choice.message?.tool_calls?.length||choice.message?.function_call||typeof choice.message?.content!=='string'||!choice.message.content.trim())throw fail('invalid_response');
 return choice.message.content;
}
async function boundedJson(response){
 const length=Number(response.headers?.get?.('content-length'));
 if(Number.isFinite(length)&&length>MAX_RESPONSE){void response.body?.cancel?.().catch(()=>{});throw fail('invalid_response');}
 let content='';
 if(response.body?.getReader){
  const reader=response.body.getReader(),decoder=new TextDecoder();let bytes=0;
  try{while(true){const {done,value}=await reader.read();if(done)break;bytes+=value.byteLength;if(bytes>MAX_RESPONSE){await reader.cancel();throw fail('invalid_response');}content+=decoder.decode(value,{stream:true});}content+=decoder.decode();}
  finally{reader.releaseLock();}
 }else if(typeof response.text==='function')content=await response.text();
 else if(typeof response.json==='function')content=JSON.stringify(await response.json());
 else throw fail('invalid_response');
 if(typeof content!=='string'||content.length>MAX_RESPONSE)throw fail('invalid_response');
 let value;try{value=JSON.parse(content);}catch{throw fail('invalid_response');}
 if(!value||typeof value!=='object'||Array.isArray(value))throw fail('invalid_response');
 return value;
}
class Client {
 constructor({profileStorage,fetcher=globalThis.fetch.bind(globalThis),keepAlive=()=>{}}={}){
  this.profileStorage=profileStorage;this.fetcher=fetcher;this.keepAlive=keepAlive;
 }
 async profiles(incoming){
  const storage=this.profileStorage||globalThis.chrome.storage.local,key='browserAgentLocalModelsV1';
  let value=(await storage.get(key))[key];
  if(!value){
   value={revision:0,roles:defaults()};
   const saved=(await storage.get('browserAgentModelProfilesV1')).browserAgentModelProfilesV1||{};
   for(const role of ['decision','grounding']){
    const candidates=Object.values(saved).map(p=>p.roles?.[role]).filter(p=>p?.api_key&&p.endpoint===value.roles[role].endpoint);
    const keys=[...new Set(candidates.map(p=>p.api_key))];if(keys.length===1)value.roles[role].api_key=keys[0];
   }
  }
  // 端点迁移：旧默认是内网直连地址，与网关版不兼容；schema 不同时整体换成新默认（含鉴权头）。
  if(value.schema!==SCHEMA_VERSION){
   value={revision:(value.revision||0)+1,roles:defaults(),schema:SCHEMA_VERSION};
   await storage.set({[key]:value});
  }
  value={...value,roles:{...value.roles}};
  if(incoming){for(const [role,r]of Object.entries(incoming)){
   if(!Object.hasOwn(defaults(),role))throw fail('invalid_configuration');
   const p=inheritGatewayHeaders(r.mode==='custom'?mergeProfileKey(value.roles[role]||{},r):defaults()[role],role);
   delete p.clear_key;value.roles[role]=normalizeProfile(p,role);
  }}
  for(const role of ['decision','grounding','verification'])value.roles[role]=normalizeProfile(value.roles[role]||defaults()[role],role);
  if(incoming){value.revision=(value.revision||0)+1;await storage.set({[key]:value});}
  return value;
 }
 publicProfiles(p){return {revision:p.revision,roles:Object.fromEntries(Object.entries(p.roles).map(([r,v])=>[r,{...v,api_key:undefined,headers:undefined,has_key:!!v.api_key,has_headers:!!v.headers}])),defaults:Object.fromEntries(Object.entries(defaults()).map(([r,v])=>[r,{endpoint:v.endpoint,model:v.model,protocol:v.protocol,path_mode:v.path_mode,...(v.selection_policy?{selection_policy:v.selection_policy}:{})}])),storage:'extension-private',verification_semantics:'Jev System One 或 VLM：路由与独立核验；Jev 默认最高概率',grounding_semantics:'视觉定位（GUI）；DOM 引用由执行器确定性校验'};}
 async raw(url,headers,payload,timeoutMs=180000,signal){
  if(signal?.aborted)throw fail('cancelled');
  if(!Number.isFinite(timeoutMs)||timeoutMs<=0)throw fail('invalid_configuration');
  const controller=new AbortController();let timedOut=false,rejectAbort;
  const abort=()=>controller.abort();signal?.addEventListener('abort',abort,{once:true});
  const timeout=setTimeout(()=>{timedOut=true;controller.abort();},timeoutMs);
  const beat=setInterval(()=>{try{void Promise.resolve(this.keepAlive()).catch(()=>{});}catch{}},20000);
  const aborted=new Promise((_,reject)=>{rejectAbort=()=>reject(fail(timedOut?'timeout':'cancelled'));controller.signal.addEventListener('abort',rejectAbort,{once:true});});
  const request=async()=>{
   const r=await this.fetcher(url,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(payload),credentials:'omit',redirect:'error',cache:'no-store',referrerPolicy:'no-referrer',signal:controller.signal});
   if(!r.ok){void r.body?.cancel?.().catch(()=>{});throw Object.assign(fail('http_status'),{status:r.status});}
   return boundedJson(r);
  };
  try{return await Promise.race([request(),aborted]);}
  catch(e){throw signal?.aborted?fail('cancelled'):timedOut||e.name==='TimeoutError'?fail('timeout'):e.safeCode?e:fail('transport_error');}
  finally{clearInterval(beat);clearTimeout(timeout);signal?.removeEventListener('abort',abort);controller.signal.removeEventListener('abort',rejectAbort);}
 }
 async http(url,payload,key){return this.raw(url,key?{Authorization:'Bearer '+key}:{},payload);}
 async completion(profile,messages,{maxTokens=2048,timeoutMs=180000,signal,purpose}={}){
  if(['anthropic','responses'].includes(profile.protocol))return this.alternateCompletion(profile,messages,{maxTokens,timeoutMs,signal});
  if(profile.protocol&&profile.protocol!=='openai')throw fail('invalid_configuration');
  // Thinking flags differ by provider. glm via the newapi relay needs Zhipu-style
  // switches (the relay does not forward chat_template_kwargs); self-hosted vLLM
  // deployments take chat_template_kwargs; dashscope takes enable_thinking.
  const isGlm=/glm/i.test(profile.model||'');
  const thinkingModel=/glm|deepseek|kimi|qwen/i.test(profile.model||'');
  const knownVllm=Object.values(defaults()).some(p=>p.protocol==='openai'&&p.model===profile.model&&sameModelEndpoint(profile,p));
  const headers={...(profile.headers||{}),...(profile.api_key?{Authorization:'Bearer '+profile.api_key}:{})};
  const body=await this.raw(modelEndpoint(profile),headers,
   {model:profile.model,messages,temperature:profile.role==='decision'?(purpose==='plan'||purpose==='replan'?0.1:0.3):0,max_tokens:maxTokens,stream:false,
    ...(isGlm?{thinking:{type:'disabled'},enable_thinking:false}:thinkingModel||knownVllm?{chat_template_kwargs:{enable_thinking:false}}:{}),...(new URL(profile.endpoint).hostname==='dashscope.aliyuncs.com'?{enable_thinking:false}:{})},timeoutMs,signal);
  return {content:chatCompletionText(body),usage:body.usage||{}};
 }
 async alternateCompletion(profile,messages,{maxTokens,timeoutMs,signal}){
  if(!Array.isArray(messages)||messages.some(m=>!['system','user','assistant'].includes(m.role)))throw fail('invalid_configuration');
  const system=messages.filter(m=>m.role==='system').map(m=>{if(typeof m.content!=='string')throw fail('invalid_configuration');return m.content;}).join('\n\n');
  const encode=content=>(typeof content==='string'?[{type:'text',text:content}]:content).map(part=>{
   if(part.type==='text'&&typeof part.text==='string')return {type:profile.protocol==='anthropic'?'text':'input_text',text:part.text};
   const match=part.type==='image_url'&&String(part.image_url?.url||'').match(/^data:(image\/(?:png|jpeg|webp));base64,([A-Za-z0-9+/]+={0,2})$/);
   if(!match)throw fail('invalid_configuration');
   return profile.protocol==='anthropic'?{type:'image',source:{type:'base64',media_type:match[1],data:match[2]}}:{type:'input_image',image_url:part.image_url.url};
  });
  const input=messages.filter(m=>m.role!=='system').map(m=>({role:m.role,content:encode(m.content)}));
  let body,content;
  if(profile.protocol==='anthropic'){
   body=await this.raw(modelEndpoint(profile),{...(profile.headers||{}),'anthropic-version':'2023-06-01',...(profile.api_key?{'x-api-key':profile.api_key}:{})},
    {model:profile.model,system,messages:input,max_tokens:maxTokens,temperature:0,stream:false},timeoutMs,signal);
   if(body.error||body.error_type)throw fail('provider_error');
   if(body.stop_reason==='max_tokens')throw fail('response_truncated');
   if(!['end_turn','stop_sequence'].includes(body.stop_reason)||!Array.isArray(body.content))throw fail('invalid_response');
   if(body.content.some(p=>p.type==='refusal'))throw fail('response_refused');
   if(body.content.some(p=>p.type!=='text'||typeof p.text!=='string'))throw fail('invalid_response');
   content=body.content.map(p=>p.text).join('');
  }else if(profile.protocol==='responses'){
   body=await this.raw(modelEndpoint(profile),{...(profile.headers||{}),...(profile.api_key?{Authorization:'Bearer '+profile.api_key}:{})},
    {model:profile.model,instructions:system,input,max_output_tokens:maxTokens,temperature:0,stream:false,store:false},timeoutMs,signal);
   if(body.error||body.error_type||body.status==='failed')throw fail('provider_error');
   if(body.status==='incomplete'&&body.incomplete_details?.reason==='max_output_tokens')throw fail('response_truncated');
   if(body.status!=='completed'||!Array.isArray(body.output)||body.output.some(p=>!['message','reasoning'].includes(p.type)))throw fail('invalid_response');
   const outputs=body.output.filter(p=>p.type==='message');
   if(outputs.some(p=>!Array.isArray(p.content)))throw fail('invalid_response');
   const blocks=outputs.flatMap(p=>p.content);
   if(blocks.some(p=>p.type==='refusal'))throw fail('response_refused');
   if(blocks.some(p=>p.type!=='output_text'||typeof p.text!=='string'))throw fail('invalid_response');
   content=blocks.map(p=>p.text).join('');
  }else throw fail('invalid_configuration');
  if(!content.trim())throw fail('invalid_response');
  return {content,usage:body.usage||{}};
 }
 // Keep legacy entry points for colleague runtime callers; all transports now
 // share cancellation, bounded response parsing and the same provider adapter.
 legacyCompletion(profile,system,text,images,{maxTokens=2048,timeoutMs=180000,signal}={}){
  return this.completion(profile,[{role:'system',content:system},{role:'user',content:[{type:'text',text},...images.filter(Boolean).map(url=>({type:'image_url',image_url:{url}}))]}],{maxTokens,timeoutMs,signal});
 }
 legacyGrounding(profile,target,image,options={}){
  return this.legacyCompletion(profile,'You are a UI grounding model. Output only coordinates.',
   'Locate '+String(target||'')+'. Return only [x,y] normalized to 0..1000, or [-1,-1] if unavailable.',[image],{...options,maxTokens:256});
 }
 createApi({profiles,onCall,signal,deadlineAt}={}){
  // Freeze at API creation: changing settings cannot change an in-flight task.
  const frozen=JSON.parse(JSON.stringify(profiles||{}));
  const selection=frozen.verification?.selection_policy||'maximum_probability';
  return new BrowserAgentModels.ModelService({
   getProfile:role=>{const p=frozen[role==='judge'?'verification':role];return p?{...normalizeProfile(p,role==='judge'?'verification':role),role}:null;},
   complete:(profile,messages,options)=>this.completion(profile,messages,options),
   systemOne:(profile,payload,options)=>this.raw(modelEndpoint(profile),{...(profile.headers||{}),...(profile.api_key?{Authorization:'Bearer '+profile.api_key}:{})},payload,options.timeoutMs,options.signal),
   judgeSelectionPolicy:selection,judgeThreshold:.6,judgeMargin:.2,requireEvidence:false,
   onCall,signal,deadlineAt
  });
 }
 async fromSettings(options={}){const {roles}=await this.profiles();return this.createApi({...options,profiles:roles});}
 async testProfile(role,profile){
  const start=Date.now(),p=normalizeProfile(inheritGatewayHeaders(profile,role),role),protocol=p.protocol;
  if(protocol==='systemone'){
   const result=await this.createApi({profiles:{verification:p}}).callJudgeModel({purpose:'custom',input:{ping:true},questions:{ping:{description:'Check only whether the service can respond to this test.',options:{ready:'The service responds to this request.',not_ready:'The service cannot respond.'}}}},{timeoutMs:15000,maxOutputTokens:64});
   if(!result.ok)throw Object.assign(fail(({TIMEOUT:'timeout',CANCELLED:'cancelled',HTTP_ERROR:'http_status',NETWORK_ERROR:'transport_error'})[result.error.code]||'invalid_review'),{status:result.error.status});
   if(result.data.answers.ping.value!=='ready')throw fail('invalid_review');
  }else await this.completion(p,[{role:'user',content:'Reply briefly with OK to confirm this text request works.'}],{maxTokens:64,timeoutMs:15000});
  return {ok:true,latency_ms:Date.now()-start,protocol,validation:'text',vision_verified:false};
 }
}
globalThis.BrowserAgentModelClient={Client,defaults,modelEndpoint,sameModelEndpoint,mergeProfileKey,chatCompletionText,normalizeProfile};
})();

