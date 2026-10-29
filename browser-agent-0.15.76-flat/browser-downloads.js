/* B owns deterministic download evidence. Pure functions, no model requests.
 * The worker supplies chrome.downloads items and an already-associated task scope.
 */
(() => {
  'use strict';
  const safeBaseName=value=>String(value||'').split(/[\\/]/).pop().slice(0,255);
  function matchesName(actual,expected) {
    const clean=value=>safeBaseName(value).normalize('NFC').toLowerCase().replace(/\.[a-z0-9]{1,8}$/,'');
    const a=clean(actual),b=clean(expected);
    if(!a||!b)return false;
    return a===b||a.includes(b)||b.includes(a);
  }
  function receipt(item,scope,attribution) {
    const n=value=>Number.isFinite(value)&&value>=0?Math.floor(value):0;
    return {download_id:item.id,state:['complete','interrupted'].includes(item.state)?item.state:'in_progress',filename:safeBaseName(item.filename),exists:item.exists===true,bytes_received:n(item.bytesReceived),total_bytes:n(item.totalBytes),source_action_id:scope.actionId,source_task_id:scope.taskId,attribution,source:'chrome.downloads',url:String(item.url||'').slice(0,4096),final_url:String(item.finalUrl||'').slice(0,4096),started_at:item.startTime||null,...(item.error?{error:String(item.error).slice(0,100)}:{}),danger:String(item.danger||'unknown').slice(0,60)};
  }
  function evaluate(requirement,items,taskId) {
    const scoped=new Map();
    for(const item of items||[]) {
      if(!Number.isInteger(item.download_id)||item.source!=='chrome.downloads'||!item.source_action_id||!['exact_url','tab_request','task_event'].includes(item.attribution)||!taskId||item.source_task_id!==taskId)continue;
      if(requirement.url&&item.url!==requirement.url&&item.final_url!==requirement.url)continue;
      scoped.set(item.download_id,item);
    }
    let candidates=[...scoped.values()];
    if(requirement.filename){const matched=candidates.filter(item=>matchesName(item.filename,requirement.filename));if(matched.length)candidates=matched;}
    const oversized=item=>Math.max(Number(item.bytes_received)||0,Number(item.total_bytes)||0)>=50*1024*1024,
      complete=candidates.filter(item=>!oversized(item)&&item.state==='complete'&&item.exists===true&&item.bytes_received>0&&['safe','accepted','allowlisted','deepScannedSafe'].includes(item.danger));
    if(complete.length>=(requirement.minCount||1))return {status:'passed',reason:'已取得匹配的浏览器下载完成回执。',downloadIds:complete.map(item=>item.download_id)};
    if(candidates.some(oversized))return {status:'failed',reason:'匹配的下载达到或超过单文件 50 MiB 限制。',downloadIds:complete.map(item=>item.download_id)};
    if(candidates.some(item=>item.state==='in_progress'))return {status:'pending',reason:'匹配的下载仍在进行中。',downloadIds:complete.map(item=>item.download_id)};
    if(candidates.some(item=>item.state==='interrupted'))return {status:'failed',reason:'下载被浏览器报告为中断。若点击后弹出了“另存为/文件夹选择”对话框，请在 Chrome 设置 → 下载 中关闭“下载前询问每个文件的保存位置”，然后取消并重试任务。',downloadIds:complete.map(item=>item.download_id)};
    return {status:'unknown',reason:'缺少满足文件、数量或来源要求的下载完成证据。',downloadIds:complete.map(item=>item.download_id)};
  }
  globalThis.BrowserAgentDownloads={receipt,evaluate,matchesName};
})();
