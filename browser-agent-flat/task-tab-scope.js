/* Browser-source evidence for task popup handoff. Focus never grants authority. */
(() => {
 'use strict';
 const normalized=value=>{try{return new URL(value).href;}catch{return null;}};
 function created(w,tab){
  if(!w||Date.now()>w.expires||!Number.isInteger(tab?.id))return;
  w.created ||= new Map();w.created.set(tab.id,{...w.created.get(tab.id),...tab});
  if(tab.openerTabId===w.sourceTabId||w.navigation?.get(tab.id)?.sourceTabId===w.sourceTabId)
   w.candidates.set(tab.id,{...w.candidates.get(tab.id),...tab});
  if(w.candidates.size>1)w.blocked=true;
 }
 function navigation(w,event){
  if(!w||Date.now()>w.expires||!Number.isInteger(event?.tabId))return;
  w.navigation ||= new Map();if(w.navigation.size>=100&&!w.navigation.has(event.tabId))return;
  const prior=w.navigation.get(event.tabId);
  if(prior&&(prior.sourceTabId!==event.sourceTabId||normalized(prior.url)!==normalized(event.url))){w.conflicts ||= new Set();w.conflicts.add(event.tabId);}
  w.navigation.set(event.tabId,{...event});
  if(event.sourceTabId===w.sourceTabId&&event.sourceFrameId===0)w.candidates.set(event.tabId,{...w.created?.get(event.tabId),id:event.tabId});
  if(w.candidates.size>1)w.blocked=true;
 }
 function assess(w,source,child){
  if(w.blocked||w.candidates.size>1)return {status:'rejected',reason:'ambiguous_children'};
  if(!w.candidates.size)return {status:'none'};
  if(!source||source.id!==w.sourceTabId||source.url!==w.sourceUrl)return {status:'rejected',reason:'source_changed'};
  if(!child||!w.candidates.has(child.id)||!child.url||child.url==='about:blank')return {status:'waiting',reason:'child_loading'};
  if(child.windowId!==w.windowId)return {status:'rejected',reason:'wrong_window'};
  if(!/^https?:/.test(child.url))return {status:'rejected',reason:'unsupported_target'};
  const nav=w.navigation?.get(child.id);
  if(w.conflicts?.has(child.id))return {status:'rejected',reason:'conflicting_navigation'};
  if(w.fallbackIds?.has(child.id))return {status:'accepted',source:'single_created_tab'};
  if(nav){
   if(nav.sourceTabId!==w.sourceTabId||nav.sourceFrameId!==0)return {status:'rejected',reason:'navigation_mismatch'};
   return {status:'accepted',source:'webNavigation'};
  }
  if(w.navigationAvailable)return {status:'waiting',reason:'navigation_evidence_pending'};
  const expected=normalized(w.expectedUrl),actual=normalized(child.url);
  if(child.openerTabId!==w.sourceTabId||!expected||expected!==actual||new URL(actual).origin!==new URL(w.sourceUrl).origin)
   return {status:'rejected',reason:'fallback_evidence_missing'};
  return {status:'accepted',source:'same_origin_exact_opener'};
 }
 globalThis.BrowserAgentTaskTabs={created,navigation,assess};
})();
