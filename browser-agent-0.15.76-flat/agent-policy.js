/* A owns navigation, observation evidence and recovery policy. No model HTTP. */
(() => {
'use strict';
const pad2=n=>String(n).padStart(2,'0');
const currentTimeContext=()=>{const d=new Date();return {current_date:`${d.getFullYear()}-${pad2(d.getMonth()+1)}-${pad2(d.getDate())}`,current_weekday:['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'][d.getDay()],current_time:d.toString(),time_zone:'browser local time'};};
function imageOf(o){const s=o?.screenshot;return typeof s==='string'?s:s?.data_url||s?.dataUrl||(s?.data_base64?'data:'+s.mime_type+';base64,'+s.data_base64:null);}
function tabContext(o){return {...(Number.isInteger(o?.tab_id)?{tab_id:o.tab_id}:{}),...(Number.isInteger(o?.window_id)?{window_id:o.window_id}:{}),task_tabs:(o?.task_tabs||[]).filter(t=>Number.isInteger(t.tab_id??t.id)).map(t=>({tab_id:t.tab_id??t.id,url:String(t.url||'').slice(0,4096),title:String(t.title||'').slice(0,300)}))};}
function evidence(o){return {...tabContext(o),url:o?.url,title:o?.title,visible_text:String(o?.visible_text||'').slice(0,3000),snapshot:String(o?.snapshot||'').slice(0,6000),downloads:(o?.downloads||[]).slice(-12).map(d=>Object.fromEntries(['download_id','id','state','filename','file_path','exists','bytes_received','received_bytes','source_task_id','source_action_id','url','danger'].filter(k=>d[k]!==undefined).map(k=>[k,d[k]])))};}
function boundState(input,maximum=28500){
 const value=JSON.parse(JSON.stringify(input));
 const frames=[value.before,value.after,value.observation,...(value.checkpoints||[]).map(item=>item.observation)].filter(x=>x&&typeof x==='object');
 while(JSON.stringify(value).length>maximum){
  const list=[value.checkpoints,value.observed_pages,value.known_navigation_links,value.memory?.records,value.memory?.action_history,value.memory?.recent_events].find(x=>Array.isArray(x)&&x.length>1);
  if(list){list.shift();continue;}
  let shortened=false;
  for(const frame of frames)for(const key of ['visible_text','snapshot'])if(typeof frame[key]==='string'&&frame[key].length>500){frame[key]=frame[key].slice(0,Math.max(500,Math.floor(frame[key].length/2)));frame.evidence_truncated=true;shortened=true;break;}
  if(!shortened)throw Object.assign(Error('Evidence exceeds bounded request size'),{safeCode:'invalid_observation'});
 }
 return value;
}
function assertCurrent(t,revision){if(t.state==='cancelled'||t.paused||revision!==(t.revision||0))throw Object.assign(Error('Task changed during model request'),{safeCode:'cancelled'});}
function nodes(o){
 if(Array.isArray(o?.nodes))return o.nodes;
 return String(o?.snapshot||'').split('\n').flatMap(line=>{
  const m=line.match(/- ([\w-]+) ("(?:[^"\\]|\\.)*").*?\[ref=([^\]]+)\]/);if(!m)return [];
  let name;try{name=JSON.parse(m[2]);}catch{return [];}
  const n={ref:m[3],role:m[1].toLowerCase(),name};
  for(const key of ['checked','selected','disabled','readonly','focused','expanded']){const v=line.match(new RegExp('(?:^|\\s)'+key+'=(true|false)'));if(v)n[key]=v[1]==='true';}
  for(const key of ['value','href']){const v=line.match(new RegExp('(?:^|\\s)'+key+'=("(?:[^"\\\\]|\\\\.)*")'));if(v)try{n[key]=JSON.parse(v[1]);}catch{}}
  return [n];
 });
}
function normalizeObservation(o){return {...o,observation_id:o?.snapshot_id,text:o?.visible_text||'',screenshot:imageOf(o),nodes:nodes(o)};}
function normalizeAction(action){const a=action?.arguments||{},type={browser_click:'click',browser_double_click:'double_click',browser_visual_click:'click',browser_visual_double_click:'double_click',browser_hover:'hover',browser_visual_hover:'hover',browser_type:'type',browser_visual_type:'type',browser_insert_text:'type',browser_select:'select',browser_navigate:'navigate',browser_scroll:'scroll',browser_press_key:'press',browser_back:'back',browser_forward:'forward',browser_reload:'reload',browser_wait_for:'wait'}[action?.tool]||action?.tool;
 return {type,observation_id:action?.observation_id,...(a.target?{ref:a.target}:{}),...(a.description?{target:a.description}:{}),...(a.text!==undefined?{text:a.text,clear:action?.tool==='browser_insert_text'?a.clear===true:a.clear!==false,...(a.submit?{submit_key:'Enter'}:{})}:{}),...(a.value!==undefined?{value:a.value}:{}),...(a.url?{url:a.url}:{}),...(a.key?{key:a.key}:{}),...(action?.tool==='browser_scroll'?{delta_y:['down','up'].includes(a.direction)?(a.direction==='up'?-1:1)*a.pixels:0,delta_x:['left','right'].includes(a.direction)?(a.direction==='left'?-1:1)*a.pixels:0}:{})};
}
function pagePending(o){return o?.ready==='loading'||o?.ready===false||o?.page_readiness?.loading===true||o?.downloads?.some(d=>d.state==='in_progress')||o?.tab_status==='loading';}
function fingerprint(o){return JSON.stringify({url:o?.url,text:o?.visible_text,nodes:nodes(o).map(({ref,rect,...n})=>n),downloads:o?.downloads,image:imageOf(o),pending:pagePending(o)});}
function localEffect(t,o){const r=t.last_result||{},action=normalizeAction(t.pending_action);if(t.pending_action?.tool?.startsWith('browser_visual_')&&r.action_id===t.pending_action.action_id&&r.status==='executed'&&[r.x,r.y].every(Number.isFinite)){action.x=r.x;action.y=r.y;}return BrowserAgentEvidence.localEffect(normalizeObservation(t.before),normalizeObservation(o),action,{...r,executed:r.status==='executed'?true:r.dispatched===false?false:r.status==='uncertain'?'unknown':undefined});}
function subgoalEvidence(step,o){
 const result=BrowserAgentEvidence.codeReview({...step,expected_evidence:step?.doneWhen},normalizeObservation(o));
 if(result.status!=='passed')return result;
 const description=String(step?.goal||'')+' '+String(step?.doneWhen||''),predicates=step?.verification||[];
 // A planner can choose an underspecified predicate. The presence of a source
 // button/entry is not proof that it was clicked or that its destination opened.
 const actionGoal=/点击|打开|进入|导航|导出|提交|发送|确认(?:导出|操作|提交)|\b(?:click|open|enter|navigate|export|submit|send|confirm)\b/i.test(description);
 if(actionGoal&&predicates.some(p=>p.kind==='text_present')){
  return {...result,status:'unknown',reason:'入口或按钮文字存在不能单独证明已完成动作和目标后置条件，需独立语义核验。'};
 }
 const urls=goalUrls(step);
 if(predicates.some(p=>p.kind==='url_host')&&!predicates.some(p=>p.kind==='url_equals')&&(!urls.length||!urls.some(url=>exactGoalUrl(url,o?.url))))
  return {...result,status:'unknown',reason:'域名相同不能单独证明已到达本子目标要求的具体页面。'};
 return result;
}
function goalUrls(step){
 return [...String(step?.doneWhen||'').matchAll(/https?:\/\/[^\s<>"'`，。；！？、（）【】]+/g)].flatMap(match=>{
  try{const u=new URL(instructionUrl(match[0]));return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password?[u.href]:[];}catch{return [];}
 });
}
function instructionUrl(raw){
 // Keep Unicode paths intact. Only split an explicit Chinese task continuation
 // glued immediately after a slash, such as "#/在这个网页找到…".
 return raw.replace(/(\/)(?=在(?:这个|该|此)(?:网页|页面|网站)(?:上)?(?:找到|查找|搜索|点击|选择|打开|帮我|进行|完成)).*$/,'$1').replace(/[),.;!?]+$/,'');
}
function exactGoalUrl(expected,actual){
 try{const left=new URL(expected),right=new URL(actual);return left.origin===right.origin&&left.pathname===right.pathname&&left.search===right.search&&left.hash===right.hash;}catch{return false;}
}
function preflightEvidence(step,o){
 const unknown={status:'unknown',method:'code',reason:'当前子目标尚无足够的无动作完成证据。'};
 if(!step||pagePending(o))return unknown;
 const predicates=step.verification||[],goal=String(step.goal||''),description=goal+' '+String(step.doneWhen||'');
 // Only explicit state predicates can skip a business action. In particular,
 // text_present and model-proposed visual conditions never skip a click here.
 if(!predicates.length||predicates.some(p=>!['url_equals','url_host','element_state'].includes(p.kind)))return unknown;
 const navigation=predicates.every(p=>['url_equals','url_host'].includes(p.kind))&&/打开|访问|前往|进入|导航|到达|\b(?:open|visit|navigate|reach|go\s+to)\b/i.test(goal);
 const selection=predicates.every(p=>p.kind==='element_state'&&Object.keys(p.states||{}).every(key=>['checked','selected'].includes(key)))&&/勾选|选中|选择|取消|\b(?:select|choose|check|uncheck|tick)\b/i.test(goal)&&!/然后|随后|并(?:点击|确认|提交|导出)|\band\s+(?:confirm|submit|export|click)\b/i.test(description);
 if(!navigation&&!selection)return unknown;
 if(navigation&&predicates.some(p=>p.kind==='url_host')){
  const expected=goalUrls(step);if(expected.length&&!expected.some(url=>exactGoalUrl(url,o?.url)))return unknown;
  if(!expected.length&&!predicates.some(p=>p.kind==='url_equals'))return unknown;
 }
 const proof=subgoalEvidence(step,o);return proof.status==='passed'?{...proof,precondition:true,reason:'执行前已从当前页面核实该子目标，省略重复动作。'}:unknown;
}
function preflightCandidate(step,o){
 if(!step||pagePending(o))return false;
 const raw=BrowserAgentEvidence.codeReview({...step,expected_evidence:step.doneWhen},normalizeObservation(o));
 return raw.status==='passed'&&(step.verification||[]).some(p=>['url_equals','url_host','text_present'].includes(p.kind));
}
function recoverySelection(step,o,before,action){
 const description=String(step?.goal||'')+' '+String(step?.doneWhen||'');
 const predicates=step?.verification||[],targetNode=nodes(before).find(n=>n.ref===action?.arguments?.target);
 if(!['checkbox','radio','switch','option','menuitemcheckbox','menuitemradio'].includes(targetNode?.role)&&!/勾选|选中|选择|下拉|复选|\b(?:select|selected|choose|uncheck|tick)\b|\bcheck(?:ed)?\s+(?:the\s+)?(?:box|checkbox|radio|option)\b/i.test(description)&&!predicates.some(p=>p.kind==='element_state'&&Object.keys(p.states||{}).some(k=>['selected','checked'].includes(k))))return null;
 const named=predicates.filter(p=>['element_state','text_present'].includes(p.kind)).map(p=>p.name||p.text).filter(Boolean);
 const target=targetNode?.name;
 const names=[...new Set(named.length?named:target?[target]:[])];
 const explicit=predicates.filter(p=>p.kind==='element_state').flatMap(p=>Object.entries(p.states||{}).filter(([key])=>['selected','checked'].includes(key)).map(([,value])=>value));
 const wanted=explicit.length&&explicit.every(value=>value===explicit[0])?explicit[0]:!/取消|不勾选|\b(?:uncheck|unchecked|untick|unselected)\b/i.test(description);
 if(names.length!==1)return {status:'unknown',reason:'派发状态未知，选择目标缺少唯一名称和实际选中状态，不能仅凭文字继续。'};
 return BrowserAgentEvidence.codeReview({goal:description,verification:[{kind:'element_state',name:names[0],states:{selected:wanted}}]},normalizeObservation(o));
}
function recoveryFingerprint(step,o,before,action){
 // Screenshot encodings, observation IDs, ref numbers and focus animation do
 // not justify another adjudication of the same uncertain dispatch.
 const choice=recoverySelection(step,o,before,action);
 const names=new Set((step?.verification||[]).map(p=>p.name||p.text).filter(Boolean));
 const target=nodes(before).find(n=>n.ref===action?.arguments?.target)?.name;if(target)names.add(target);
 const selected=nodes(o).filter(n=>!choice||names.has(n.name)).map(({ref,rect,focused,...node})=>node);
 return JSON.stringify({url:o?.url,nodes:selected,text:choice?undefined:o?.visible_text,downloads:o?.downloads,pending:pagePending(o)});
}
function navigationRequirements(instruction){
 const targets=[];
 const pattern=/(?:打开|访问|前往|进入|导航至|导航到|\bopen\s+|\bvisit\s+|\bgo\s+to\s+)\s*(https?:\/\/[^\s<>"'`，。；！？、（）【】]+)/gi;
 for(const match of String(instruction).matchAll(pattern)){
  if(/(?:不要|不能|无需|禁止|不必|do not|don't)\s*$/i.test(String(instruction).slice(Math.max(0,match.index-12),match.index)))continue;
  try{const u=new URL(instructionUrl(match[1]));if(!u.username&&!u.password&&!targets.includes(u.href))targets.push(u.href);}catch{}
 }
 return targets;
}
// SPA 的 hash 路由单独比较：hash 里的 path 要一致，query 参数按「目标为子集」比对，
// 否则 #/createMeeting?a=1 与 #/createMeeting?a=1&b=2 会被误判为没到达。
function parseHash(u){
 const raw=String(u.hash||'').replace(/^#/,''),qi=raw.indexOf('?');
 const path=(qi<0?raw:raw.slice(0,qi)).replace(/\/$/,'')||'/';
 return {path,params:new URLSearchParams(qi<0?'':raw.slice(qi+1))};
}
function matchesNavigation(target,actual){
 try{const a=new URL(target),b=new URL(actual);
  if(a.origin!==b.origin)return false;
  if(a.pathname.replace(/\/$/,'')!==b.pathname.replace(/\/$/,''))return false;
  if(![...a.searchParams].every(([k,v])=>b.searchParams.getAll(k).includes(v)))return false;
  if(!a.hash)return true;                       // 目标是应用入口，实际带上默认路由也算到达
  const ha=parseHash(a),hb=parseHash(b);
  if(ha.path==='/')return true;                 // 目标就是应用根路由#/，进入任意子路由都算到达
  return ha.path===hb.path&&[...ha.params].every(([k,v])=>hb.params.getAll(k).includes(v));
 }catch{return false;}
}
function navigationEvidence(t,o){
 const seen=[...(t.visited_urls||[]),o?.url].filter(Boolean);
 return navigationRequirements(t.instruction).map(url=>({url,observed:seen.some(actual=>matchesNavigation(url,actual))||(t.navigation_receipts||[]).some(r=>matchesNavigation(url,r.requested)&&seen.includes(r.observed))}));
}

function observedLinks(o){
 const urls=[];
 for(const match of String(o?.snapshot||'').matchAll(/ href=("(?:[^"\\]|\\.)*")/g)){
  try{const u=new URL(JSON.parse(match[1]),o.url);if(['http:','https:'].includes(u.protocol))urls.push(u.href);}catch{}
 }
 return urls;
}
function accessibilityText(o){
 return String(o?.snapshot||'').split('\n').flatMap(line=>{
  const m=line.match(/- (?:StaticText|heading|cell|caption|paragraph|link|button) ("(?:[^"\\]|\\.)*")/);
  if(!m)return [];try{return [JSON.parse(m[1])];}catch{return [];}
 }).join('\n').slice(0,16000);
}
function relevantNavigationLinks(t,query){
 const text=String(query||'').toLowerCase();
 return (t.known_links||[]).map((url,index)=>{
  let parts=[];try{parts=decodeURIComponent(new URL(url).pathname).toLowerCase().split(/[^\p{L}]+/u).filter(x=>x.length>2&&!['html','index','catalogue','category','books'].includes(x));}catch{}
  return {url,score:parts.reduce((s,p)=>s+(text.includes(p)?p.length:0),0),index};
 }).filter(x=>x.score>0).sort((a,b)=>b.score-a.score||b.index-a.index).slice(0,30).map(x=>x.url);
}

function rememberSource(t,o){
 const fresh=evidence(o),axText=accessibilityText(o);if(axText)fresh.visible_text+='\n\nDOM/AX 页面文本（可包含屏幕外内容）：\n'+axText;t.sources ||= [];t.known_links=[...new Set([...(t.known_links||[]),...observedLinks(o)])].slice(-1500);
 const existing=t.sources.find(s=>s.url===fresh.url);
 if(existing){
  const old=existing.visible_text||'',next=fresh.visible_text||'';
  let text=old.includes(next)?old:next.includes(old)?next:old+'\n\n'+next;
  if(text.length>16000)text=text.slice(0,4000)+'\n…\n'+text.slice(-12000);
  Object.assign(existing,fresh,{visible_text:text});
 }else t.sources.push(fresh);
 // Keep one source per URL, not the last few scroll frames. Early facts survive navigation.
 t.sources=t.sources.slice(-50);
}
function knownNavigation(t,o,url){
 let u;try{u=new URL(url);}catch{return false;}
 if(u.pathname==='/'&&!u.search&&!u.hash)return true;
 // 同一文档内的 hash 路由（SPA 内部跳转）：只有 # 之后不同，不产生新的服务器请求，
 // 也跳不出当前页面，风险只是可能落到空路由、下一步观察就能发现。会议系统、门户这类
 // 应用的「创建/列表」页几乎都是这种 hash 路由，原先要求精确 href 匹配会把正常的
 // 「跳转页面」全拦掉（模型只能对着毫无 href 的菜单项干点）。
 try{
  const current=new URL(o?.url||'');
  if(current.origin===u.origin&&current.pathname===u.pathname&&current.search===u.search&&u.hash&&current.href!==u.href)return true;
 }catch{}
 const supplied=[...String(t.instruction).matchAll(/https?:\/\/[^\s<>"'`，。；！？、（）【】]+/g)].map(m=>instructionUrl(m[0]));
 // 规划阶段知识库检索出的候选网址（plan.knowledgeRefs 的 id/source）视为已知导航目标，
 // 支撑「指令无明确网址、靠知识库冷启动导航」的场景。
 const knowledge=(t.plan?.knowledgeRefs||[]).flatMap(k=>[k.id,k.source]).filter(x=>/^https?:\/\//i.test(String(x||'')));
 return [...supplied,...(t.visited_urls||[]),...(t.known_links||[]),...observedLinks(o),o.url,...knowledge].some(x=>{try{return new URL(x).href===u.href;}catch{return false;}});
}

// 页面表单校验文案：出现这些提示说明「点提交」不会成功，必须先修数据。
// 典型：日期显示正确但组件内部值没更新 → 创建时提示「在线会议不能预约过去时间」。
const FORM_ERROR_TEXT=/(?:不能预约过去时间|不能预约过去|不能选择过去|过去时间|无效时间|时间无效|不能早于|早于开始时间|结束时间不能|开始时间不能|日期格式|格式不正确|请选择(?:开始|结束)?(?:日期|时间)|不能为空|必填项)/;
function pageValidationError(o){
  for(const raw of String(o?.visible_text||'').split('\n')){
    const line=raw.trim();
    if(!line||line.length>200)continue;
    const match=line.match(FORM_ERROR_TEXT);
    if(!match)continue;
    return line.slice(match.index,match.index+48).replace(/[|｜]\s*$/,'').trim();
  }
  return null;
}
// 决策理由里用「」引起来的通常是它自认为的目标控件名；用来核对 ref 是否指对了元素。
function quotedLabels(value){
  const found=[];
  for(const match of String(value||'').matchAll(/[「『"“]([^」』"”]{2,24})[」』"”]/g)){
    const label=match[1].trim();
    if(label&&!found.includes(label))found.push(label);
  }
  return found;
}
function failedLinkRecovery(t,o,review){
 const a=t.pending_action;
 if(t.requires_download||t.last_result?.status!=='executed'||review?.status!=='failed'||a?.tool!=='browser_click'||!t.before||o.url!==t.before.url||!/进入|打开|导航|visit|open|navigate/i.test(a.reason||'')){t.link_failure_streak=null;return null;}
 const line=String(t.before.snapshot||'').split('\n').find(l=>l.includes('[ref='+a.arguments.target+']')&&/- link /.test(l));
 const url=observedLinks({url:t.before.url,snapshot:line})[0];
 if(!url||url===o.url||/\.(?:pdf|zip|csv|xlsx?|docx?)(?:[?#]|$)|download/i.test(url)){t.link_failure_streak=null;return null;}
 const key=o.url+' → '+url;t.link_failure_streak={key,count:t.link_failure_streak?.key===key?t.link_failure_streak.count+1:1};
 t.recovered_links ||= [];
 if(t.link_failure_streak.count<2||t.recovered_links.includes(key))return null;
 t.recovered_links.push(key);return {url,reason:'连续两次链接点击已派发但未跳转，独立核查均失败；改用该链接已观察到的真实 URL 导航，不再重复点击。'};
}

globalThis.BrowserAgentPolicy={currentTimeContext,imageOf,tabContext,evidence,navigationRequirements,matchesNavigation,navigationEvidence,observedLinks,accessibilityText,relevantNavigationLinks,rememberSource,knownNavigation,failedLinkRecovery,pageValidationError,quotedLabels,assertCurrent,nodes,normalizeObservation,normalizeAction,pagePending,fingerprint,localEffect,subgoalEvidence,preflightEvidence,preflightCandidate,recoverySelection,recoveryFingerprint,boundState};
})();
