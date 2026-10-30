/* A owns decision context and GUI/DOM prompt selection, never provider formats. */
(() => {
  'use strict';
  class Context {
    constructor({modelsForTask,memory}){this.modelsForTask=modelsForTask;this.memory=memory;}
    async decide(task,observation,route,input) {
      const revision=task.revision||0;
      if(route.mode==='gui'&&!BrowserAgentPolicy.imageOf(observation))throw Object.assign(Error('GUI requires a current screenshot'),{safeCode:'grounding_image_missing'});
      const finishOnly=false; // 始终提供全部工具：下载错误等情况下模型仍可输出动作纠正，不必被 finish 锁死
      const routeGuidance='优先使用 DOM ref（browser_click/browser_type 等）；仅当目标无法用 DOM 定位时，用 browser_visual_* 描述截图目标。需要在页面里定位具体条目（文档/课程/会议/文件）时，先找搜索框输入关键词再操作；页面出现「创建/新建/报名」等主流程按钮时，先点它进入下一步表单。输入框的 ref 只在「需要输入文字」时才用 browser_type，点按钮/链接/菜单一律用 browser_click。截图上的红色方框与编号就是各元素的 ref，图上的编号与 AX 列表里的 ref 一一对应。page_template 表示当前页面所处阶段，next 是建议的下一步集合；若与页面实际不符，以页面证据为准。若 suggested_navigation 非空且当前页面还不是目标页，直接 browser_navigate 打开它——不要反复点击同一个导航入口试探。';
      const schemas=task.schemas;
      let context={...input,current_plan_step:BrowserAgentContracts.currentStep(task),memory:this.memory.context(task),tools:schemas,route,available_skills:BrowserAgentSkillRegistry.applicable(task,observation).map(s=>({id:BrowserAgentSkillRegistry.toolName(s.id),name:s.meta?.name,description:s.meta?.description})),site_hints:BrowserAgentPlaybooks.hintsFor(task,observation),page_template:BrowserAgentPlaybooks.templateFor(task,observation),suggested_navigation:BrowserAgentPlaybooks.suggestedUrl(task,observation)};
      const result=await this.modelsForTask(task).callDecisionModel({purpose:'act',systemPrompt:BrowserAgentPrompts.decision(routeGuidance),input:BrowserAgentPolicy.boundState(context,60000),images:await this.memory.images(task,observation,route.mode),outputSchema:BrowserAgentContracts.decisionSchema(schemas,{finishOnly})},{trace:{taskId:task.task_id,stepId:String(task.step),observationId:observation.snapshot_id},deadlineAt:task.deadline,timeoutMs:180000});
      BrowserAgentPolicy.assertCurrent(task,revision);
      const decision=BrowserAgentContracts.unwrapModelResult(result);
      this.memory.observe(task,observation);
      return decision;
    }
  }
  globalThis.BrowserAgentContext={Context};
})();
