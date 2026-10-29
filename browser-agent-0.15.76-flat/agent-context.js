/* A owns decision context and GUI/DOM prompt selection, never provider formats. */
(() => {
  'use strict';
  class Context {
    constructor({modelsForTask,memory}){this.modelsForTask=modelsForTask;this.memory=memory;}
    async decide(task,observation,route,input) {
      const revision=task.revision||0;
      if(route.mode==='gui'&&!BrowserAgentPolicy.imageOf(observation))throw Object.assign(Error('GUI requires a current screenshot'),{safeCode:'grounding_image_missing'});
      const finishOnly=false; // 始终提供全部工具：下载错误等情况下模型仍可输出动作纠正，不必被 finish 锁死
      const routeGuidance='优先使用 DOM ref（browser_click/browser_type 等）；仅当目标无法用 DOM 定位时，用 browser_visual_* 描述截图目标。';
      const schemas=task.schemas;
      let context={...input,current_plan_step:BrowserAgentContracts.currentStep(task),memory:this.memory.context(task,{records:5}),tools:schemas,route,available_skills:BrowserAgentSkillRegistry.applicable(task,observation).map(s=>({id:BrowserAgentSkillRegistry.toolName(s.id),name:s.meta?.name,description:s.meta?.description}))};
      const result=await this.modelsForTask(task).callDecisionModel({purpose:'act',systemPrompt:BrowserAgentPrompts.decision(routeGuidance),input:BrowserAgentPolicy.boundState(context,60000),images:this.memory.images(task,observation,route.mode),outputSchema:BrowserAgentContracts.decisionSchema(schemas,{finishOnly})},{trace:{taskId:task.task_id,stepId:String(task.step),observationId:observation.snapshot_id},deadlineAt:task.deadline,timeoutMs:180000});
      BrowserAgentPolicy.assertCurrent(task,revision);
      const decision=BrowserAgentContracts.unwrapModelResult(result);
      this.memory.observe(task,observation);
      return decision;
    }
  }
  globalThis.BrowserAgentContext={Context};
})();
