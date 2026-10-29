/* 脚本型 Skill 注册表：每个 skill 是 skills/<id>/complete_course.js 里注册的 {meta, script}。
 * 框架只认统一契约，对具体业务一无所知。新增 skill = 新增一个文件夹。 */
(() => {
  'use strict';
  globalThis.__skillScripts = globalThis.__skillScripts || {};

  function toolName(id) { return 'skill:' + id; }

  function matchesSync(meta, task, observation) {
    const trig = (meta && meta.trigger) || {};
    if (trig.taskKeywords) {
      try { if (!trig.taskKeywords.test(String((task && task.instruction) || ''))) return false; } catch (_) { return false; }
    }
    if (trig.urlPattern) {
      try { if (!trig.urlPattern.test(String((observation && observation.url) || ''))) return false; } catch (_) { return false; }
    }
    return true;
  }

  globalThis.BrowserAgentSkillRegistry = {
    get(id) { return globalThis.__skillScripts[id] || null; },
    list() { return Object.keys(globalThis.__skillScripts).map(id => ({ id, ...globalThis.__skillScripts[id] })); },
    applicable(task, observation) { return this.list().filter(s => matchesSync(s.meta, task, observation)); },
    toolSchemas() { const out = {}; for (const [id, s] of Object.entries(globalThis.__skillScripts)) out[toolName(id)] = (s.meta && s.meta.schema) || { type: 'object', additionalProperties: false }; return out; },
    toolName,
  };
})();
