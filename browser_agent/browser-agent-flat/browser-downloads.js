/* B owns deterministic download evidence. Pure functions, no model requests.
 * The worker supplies chrome.downloads items and an already-associated task scope.
 */
(() => {
  'use strict';
  // 单文件自动验收上限。原框架写死 50 MiB，方案中心「下载全部」的完整包常有
  // 60~200 MiB（58232d0f 就卡在 58.8 MiB 的 Z项目 zip），合法下载被判超限、
  // 任务被停成 waiting_user。放宽到 1 GiB：文档/方案包放得下，仍能拦住误点
  // 下载映像这类离谱文件；换算与提示语统一走下面的 mib()。
  const ACCEPT_LIMIT_BYTES = 1024 * 1024 * 1024;
  const mib = value => (Math.max(0, Number(value) || 0) / 1048576).toFixed(1);
  const safeBaseName=value=>String(value||'').split(/[\\/]/).pop().slice(0,255);
  // Chrome 在部分平台只给 basename。能确认是绝对路径时才透出 file_path，
  // 避免「Downloads\x.pdf」这类相对残留被当成保存位置。
  const isAbsolutePath=value=>/^[a-z]:[\\/]/i.test(value)||/^\\\\[^\\]/.test(value)||/^\/(home|users|root)\//i.test(value);
  function matchesName(actual,expected) {
    const clean=value=>safeBaseName(value).normalize('NFC').toLowerCase().replace(/\.[a-z0-9]{1,8}$/,'');
    const a=clean(actual),b=clean(expected);
    if(!a||!b)return false;
    return a===b||a.includes(b)||b.includes(a);
  }
  function receipt(item,scope,attribution) {
    const n=value=>Number.isFinite(value)&&value>=0?Math.floor(value):0;
    const filePath=String(item.filename||'');
    return {download_id:item.id,state:['complete','interrupted'].includes(item.state)?item.state:'in_progress',filename:safeBaseName(filePath),file_path:isAbsolutePath(filePath)?filePath.slice(0,1024):'',exists:item.exists===true,bytes_received:n(item.bytesReceived),total_bytes:n(item.totalBytes),source_action_id:scope.actionId,source_task_id:scope.taskId,attribution,source:'chrome.downloads',url:String(item.url||'').slice(0,4096),final_url:String(item.finalUrl||'').slice(0,4096),started_at:item.startTime||null,...(item.error?{error:String(item.error).slice(0,100)}:{}),danger:String(item.danger||'unknown').slice(0,60)};
  }
  function evaluate(requirement,items,taskId) {
    const scoped=new Map();
    for(const item of items||[]) {
      if(!Number.isInteger(item.download_id)||item.source!=='chrome.downloads'||!item.source_action_id||!['exact_url','tab_request','task_event','temporal'].includes(item.attribution)||!taskId||item.source_task_id!==taskId)continue;
      if(requirement.url&&item.url!==requirement.url&&item.final_url!==requirement.url)continue;
      scoped.set(item.download_id,item);
    }
    let candidates=[...scoped.values()];
    if(requirement.filename){const matched=candidates.filter(item=>matchesName(item.filename,requirement.filename));if(matched.length)candidates=matched;}
    const oversized=item=>Math.max(Number(item.bytes_received)||0,Number(item.total_bytes)||0)>ACCEPT_LIMIT_BYTES,
      complete=candidates.filter(item=>!oversized(item)&&item.state==='complete'&&item.exists===true&&item.bytes_received>0&&['safe','accepted','allowlisted','deepScannedSafe'].includes(item.danger));
    if(complete.length>=(requirement.minCount||1))return {status:'passed',reason:'已取得匹配的浏览器下载完成回执。',downloadIds:complete.map(item=>item.download_id)};
    if(candidates.some(oversized)){
      const biggest=candidates.reduce((max,item)=>Math.max(max,Number(item.bytes_received)||0,Number(item.total_bytes)||0),0);
      return {status:'failed',reason:`匹配的下载 ${mib(biggest)} MiB 超过单文件自动验收上限 ${mib(ACCEPT_LIMIT_BYTES)} MiB，请人工确认文件是否正确。`,downloadIds:complete.map(item=>item.download_id)};
    }
    if(candidates.some(item=>item.state==='in_progress'))return {status:'pending',reason:'匹配的下载仍在进行中。',downloadIds:complete.map(item=>item.download_id)};
    if(candidates.some(item=>item.state==='interrupted'))return {status:'failed',reason:'下载被浏览器报告为中断。若点击后弹出了“另存为/文件夹选择”对话框，请在 Chrome 设置 → 下载 中关闭“下载前询问每个文件的保存位置”，然后取消并重试任务。',downloadIds:complete.map(item=>item.download_id)};
    return {status:'unknown',reason:'缺少满足文件、数量或来源要求的下载完成证据。',downloadIds:complete.map(item=>item.download_id)};
  }
  // 多条件汇总：任一 failed 即 failed；否则 pending > unknown > passed。
  // checks 保留每条完成条件的独立结论，finish 的 evidence.downloadIds 取并集。
  function evaluateAll(criteria,items,taskId) {
    const list=(criteria||[]).filter(criterion=>criterion&&criterion.kind==='download');
    if(!list.length)return null;
    const checks=[],downloadIds=[];
    for(const criterion of list) {
      const verdict=evaluate(criterion.download||{},items,taskId);
      checks.push({id:criterion.id,status:verdict.status,reason:verdict.reason});
      downloadIds.push(...(verdict.downloadIds||[]));
    }
    const rank={passed:0,unknown:1,pending:2,failed:3};
    const worst=checks.reduce((worst,check)=>rank[check.status]>rank[worst]?check.status:worst,'passed');
    const reasons=[...new Set(checks.filter(check=>check.status!=='passed').map(check=>check.reason).filter(Boolean))];
    return {status:worst,checks,downloadIds:[...new Set(downloadIds)],
      reason:worst==='passed'?'本次任务的下载已由浏览器报告 complete。':reasons.slice(0,2).join(' ')||'下载完成证据不足。'};
  }
  // 把计划步骤里的 download_complete 谓词换算成下载回执证据。
  // 步骤用 criterion_id 指向 completion.criteria 里的下载条件，这里复用同一套
  // evaluate 语义（来源/task 归属/完成状态/大小限制），避免两处口径不一致。
  // actionId 只在「待核验动作就属于当前步骤」时传入：此时只认这次动作产生的回执；
  // 重规划后动作归属丢失时（不传 actionId）退化为整个任务范围内匹配。
  function stepEvidence(step,plan,items,taskId,options) {
    const predicates=(step?.verification||[]).filter(predicate=>predicate&&predicate.kind==='download_complete');
    if(!predicates.length)return null;
    const criteria=(plan?.completion?.criteria||[]).filter(criterion=>criterion&&criterion.kind==='download');
    const actionId=options?.actionId;
    const scoped=actionId?(items||[]).filter(item=>item.source_action_id===actionId):(items||[]);
    const checks=[],downloadIds=[];
    for(const predicate of predicates) {
      // 兼容规划模型的两种写法：criterion_id 或 value（规范化在 agent-contracts 里做，
      // 这里再兜一层，避免旧任务/旧计划里 value 写法的下载条件永远匹配不到 criterion）。
      const criterionId=predicate.criterion_id??predicate.value;
      const criterion=criteria.find(item=>item.id===criterionId);
      if(!criterion){checks.push({id:criterionId,status:'unknown',reason:`下载完成条件 ${criterionId} 不在计划的 completion 里，无法核对。`});continue;}
      const verdict=evaluate(criterion.download||{},scoped,taskId);
      checks.push({id:criterion.id,status:verdict.status,reason:verdict.reason});
      downloadIds.push(...(verdict.downloadIds||[]));
    }
    const rank={passed:0,unknown:1,pending:2,failed:3};
    const worst=checks.reduce((worst,check)=>rank[check.status]>rank[worst]?check.status:worst,'passed');
    const reason=checks.find(check=>check.status===worst)?.reason||'下载完成证据不足。';
    return {method:'browser_download',status:worst,checks,downloadIds:[...new Set(downloadIds)],
      criterionIds:[...new Set(checks.map(check=>check.id))],
      reason:worst==='passed'?`步骤下载回执已确认：${[...new Set(downloadIds)].length} 个文件完成。`:reason};
  }
  globalThis.BrowserAgentDownloads={receipt,evaluate,evaluateAll,stepEvidence,matchesName,acceptLimitBytes:ACCEPT_LIMIT_BYTES};
})();
