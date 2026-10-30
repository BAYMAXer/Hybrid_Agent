/* A owns planning and the optional knowledge provider. C only generates JSON. */
(() => {
  'use strict';
  class Planner {
    constructor({modelsForTask,knowledgeProvider}={}){this.modelsForTask=modelsForTask;this.knowledgeProvider=knowledgeProvider;}
    async createPlan(task,observation,{previousPlan=null,reason=null}={}) {
      const taskRevision=task.revision||0;
      let knowledgeRefs=[];
      if(this.knowledgeProvider) {
        const refs=await this.knowledgeProvider.retrieve({taskId:task.task_id,instruction:task.instruction});
        BrowserAgentPolicy.assertCurrent(task,taskRevision);
        if(!Array.isArray(refs))throw Object.assign(Error('Invalid knowledge result'),{safeCode:'invalid_knowledge'});
        knowledgeRefs=refs.slice(0,20).map(ref=>({id:String(ref.id||'').slice(0,128),summary:String(ref.summary||'').slice(0,4000),...(ref.source?{source:String(ref.source).slice(0,4096)}:{})}));
      }
      const revision=(previousPlan?.revision||0)+1,schema=BrowserAgentContracts.planSchema();
      schema.properties.revision={const:revision};schema.properties.objective={const:task.instruction};
      let feedback=reason;
      for(let attempt=0;attempt<2;attempt++){
        try{
          const result=await this.modelsForTask(task).callDecisionModel({purpose:previousPlan?'replan':'plan',systemPrompt:BrowserAgentPrompts.plan,input:{...BrowserAgentPolicy.currentTimeContext(),task:task.instruction,revision,previousPlan,feedback,knowledge:knowledgeRefs,allowed_origins:task.allowed_origins,tools:Object.keys(task.schemas),skills:BrowserAgentSkillRegistry.list().map(s=>({id:BrowserAgentSkillRegistry.toolName(s.id),name:s.meta?.name,description:s.meta?.description})),site_hints:BrowserAgentPlaybooks.hintsFor(task,null)},images:[],outputSchema:schema},{trace:{taskId:task.task_id},deadlineAt:task.deadline,timeoutMs:180000,maxOutputTokens:4096});
          BrowserAgentPolicy.assertCurrent(task,taskRevision);
          const plan=BrowserAgentContracts.unwrapModelResult(result);
          if(plan.objective!==task.instruction||plan.revision!==revision)throw Object.assign(Error('Planner changed the task'),{safeCode:'invalid_plan'});
          plan.knowledgeRefs=knowledgeRefs;
          return BrowserAgentContracts.validatePlan(plan);
        }catch(error){
          BrowserAgentPolicy.assertCurrent(task,taskRevision);
          if(attempt||!['invalid_plan','invalid_decision','invalid_json','invalid_response'].includes(error.safeCode))throw error;
          feedback={reason,format_error:String(error.message||'Invalid plan').slice(0,500)};
        }
      }
    }
  }
  globalThis.BrowserAgentPlanner={Planner};
})();
