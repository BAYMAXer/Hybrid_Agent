/* A owns structured task memory and a bounded, in-memory screenshot history.
 * Model output is a proposal until a browser receipt and review confirm it. */
(() => {
  'use strict';
  class Memory {
    constructor(){this.frames=new Map();}
    initialize(task) {
      task.memory=(task.memory||[]).map(value=>typeof value==='string'?this.entry(task,'legacy',{status:'unverified',summary:value}):value).slice(-40);
      task.planStepIndex ||= 0;task.replanCount ||= 0;
    }
    entry(task,kind,data={}) {
      return {...data,schemaVersion:'memory.v1',kind,at:new Date().toISOString(),taskId:task.task_id,planRevision:task.plan?.revision||null,planStepId:data.planStepId||BrowserAgentContracts.currentStep(task)?.id||null,actionId:data.actionId||null,observationId:data.observationId||null,status:data.status||'unknown',summary:String(data.summary||'').slice(0,2000)};
    }
    append(task,kind,data) {
      const value=this.entry(task,kind,data);task.memory.push(value);task.memory=task.memory.slice(-40);return value;
    }
    recordAction(task,observation,action,summary) {
      return this.append(task,'action',{actionId:action.action_id,planStepId:action.plan_step_id,observationId:observation.snapshot_id,status:'proposed',summary:summary||action.reason||action.tool,action:{tool:action.tool,arguments:JSON.parse(JSON.stringify(action.arguments)),plan_step_id:action.plan_step_id,plan_revision:action.plan_revision}});
    }
    recordReview(task,observation,review) {
      return this.append(task,'review',{step:task.step,planStepId:review.completed_step_id||task.pending_action?.plan_step_id,actionId:task.pending_action?.action_id,observationId:observation.snapshot_id,status:review.status,summary:review.reason||review.code||'动作核查已返回。',action:task.pending_action?JSON.parse(JSON.stringify(task.pending_action)):undefined,execution:task.last_result?JSON.parse(JSON.stringify(task.last_result)):undefined,...(review.subgoal?{subgoal:JSON.parse(JSON.stringify(review.subgoal))}:{}),...(review.code?{errorCode:review.code}:{})});
    }
    context(task){
      const memory=new BrowserAgentEvidence.StructuredMemory(task.instruction);
      for(const record of task.memory||[])if(record.kind==='review')memory.recordOutcome({step:record.step??null,subtask_id:record.planStepId,action:BrowserAgentPolicy.normalizeAction(record.action),summary:record.summary,reason:record.summary,executed:record.execution?.status==='executed'?true:record.execution?.dispatched===false||record.execution?.status==='rejected'?false:'unknown',signal:{passed:'success',failed:'failure',unconfirmed:'unconfirmed'}[record.status]||'pending',observation_id:record.observationId});
      const steps=(task.plan?.steps||[]).map((step,index)=>({...step,status:index<(task.planStepIndex||0)?'completed':index===(task.planStepIndex||0)?'running':'pending',review:task.acceptedSteps?.[step.id],observation_id:task.acceptedSteps?.[step.id]?.observation_id}));
      return {...memory.snapshot({steps,current_index:task.planStepIndex||0}),records:task.memory.slice(-5)};
    }
    observe(task,observation) {
      const dataUrl=BrowserAgentPolicy.imageOf(observation);if(!dataUrl)return;
      const frame={imageId:observation.snapshot_id+':screenshot',observationId:observation.snapshot_id,dataUrl,label:'current'};
      const frames=(this.frames.get(task.task_id)||[]).filter(x=>x.observationId!==frame.observationId);
      frames.push(frame);this.frames.set(task.task_id,frames.slice(-2));
      while(this.frames.size>10)this.frames.delete(this.frames.keys().next().value);
    }
    async images(task,observation,mode) {
      const dataUrl=BrowserAgentPolicy.imageOf(observation);
      let current=null;
      if(dataUrl){
        // 标注图：把每个可交互元素的 AX ref 画在对应位置上，模型可直接把「图上那块」与「AX 列表里的 ref」对应，
        // 不必靠肉眼估坐标。标注失败/超时（createImageBitmap 可能对异常图永不返回）一律回退原图，绝不阻塞主流程。
        let painted=dataUrl;
        try{
          const annotator=globalThis.BrowserAgentImageAnnotator;
          if(annotator){
            const id=observation.snapshot_id;
            painted=await Promise.race([
              annotator.cached(id,()=>annotator.annotate(dataUrl,BrowserAgentPolicy.nodes(observation),observation.viewport)),
              new Promise(resolve=>setTimeout(()=>resolve(null),20000))])||dataUrl;
          }
        }catch(_){painted=dataUrl;}
        current={imageId:observation.snapshot_id+':screenshot',observationId:observation.snapshot_id,dataUrl:painted,label:'current'};
      }
      const previous=mode==='gui'?(this.frames.get(task.task_id)||[]).filter(f=>f.observationId!==observation.snapshot_id).slice(-2).map((f,i,a)=>({...f,label:i===a.length-1?'previous-action':'two-actions-ago'})):[];
      return [...previous,...(current?[current]:[])];
    }
    release(taskId){this.frames.delete(taskId);}
  }
  globalThis.BrowserAgentMemory={Memory};
})();
