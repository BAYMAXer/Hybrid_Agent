/* Playwright page 垫片：把插件 CDP 适配成 complete_course.js 期望的 Playwright page 接口。
 * 只实现脚本用到的 API 子集：url/goto/evaluate/locator/mouse/waitForEvent/waitForTimeout。 */
(() => {
  'use strict';
  const PAGE_HELPERS = `function __ql(sel,root){if(typeof sel==='string'&&sel.indexOf('xpath=')===0){var r=document.evaluate(sel.slice(6),root||document,null,XPathResult.ORDERED_NODE_SNAPSHOT_TYPE,null);var a=[];for(var i=0;i<r.snapshotLength;i++)a.push(r.snapshotItem(i));return a;}return Array.prototype.slice.call((root||document).querySelectorAll(sel));}function __locator(steps){var root=document;for(var i=0;i<steps.length;i++){var st=steps[i];var els=__ql(st.selector,root);if(st.hasText){var re=new RegExp(st.hasText.source,st.hasText.flags);els=els.filter(function(e){return re.test(e.textContent||'');});}var isLast=i===steps.length-1;var el=els[st.index||0];if(isLast)return el||null;if(!el)return null;root=el;}return null;}function __locatorAll(steps){var root=document;for(var i=0;i<steps.length;i++){var st=steps[i];var els=__ql(st.selector,root);if(st.hasText){var re=new RegExp(st.hasText.source,st.hasText.flags);els=els.filter(function(e){return re.test(e.textContent||'');});}if(i===steps.length-1)return els;root=els[st.index||0];if(!root)return [];}return [];}`;

  async function attachCdpEvaluate(tabId) {
    await new Promise((resolve, reject) => {
      chrome.debugger.attach({ tabId }, '1.3', () => {
        if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
        else resolve();
      });
    });
    return async (expression) => {
      const result = await chrome.debugger.sendCommand({ tabId }, 'Runtime.evaluate', { expression: String(expression || ''), returnByValue: true, awaitPromise: true });
      if (result.exceptionDetails) throw Object.assign(Error('SKILL_EVAL_FAILED: ' + (result.exceptionDetails.exception?.description || result.exceptionDetails.text || '页面脚本异常')), { code: 'SKILL_EVAL_FAILED' });
      if (result.result?.subtype === 'error') throw Object.assign(Error('SKILL_EVAL_FAILED: ' + (result.result.description || '页面脚本异常')), { code: 'SKILL_EVAL_FAILED' });
      return result.result || { type: 'undefined' };
    };
  }

  async function waitTabLoad(tabId, timeoutMs = 30000) {
    const deadline = Date.now() + timeoutMs;
    return new Promise((resolve) => {
      const done = () => { chrome.tabs.onUpdated.removeListener(listener); resolve(); };
      const listener = (id, info) => { if (id === tabId && info.status === 'complete') done(); };
      chrome.tabs.onUpdated.addListener(listener);
      (async () => { while (Date.now() < deadline) { try { if ((await chrome.tabs.get(tabId)).status === 'complete') { done(); return; } } catch (_) {} await new Promise(r => setTimeout(r, 300)); } done(); })();
    });
  }

  /** 构造一个 page 垫片。
   * opts: {evaluate, navigate, getUrl, close, tabId, hooks} */
  function createPageShim({ evaluate, navigate, getUrl, close, tabId, hooks }) {
    const check = () => hooks.check();

    async function run(code) {
      check();
      const r = await evaluate(PAGE_HELPERS + '\n;' + code);
      return r;
    }

    async function evalExpr(js, arg) {
      check();
      let code;
      if (typeof js === 'function') {
        code = '(' + js.toString() + ')';
        if (arg !== undefined) code += '(' + JSON.stringify(arg) + ')'; else code += '()';
      } else {
        code = '(' + String(js) + ')';
      }
      let r = await run(code);
      if (r && r.type === 'function') r = await run('(' + code + ')()');
      return r ? r.value : undefined;
    }

    class Locator {
      constructor(steps) { this.steps = steps; }
      _steps() { return this.steps.map(s => ({ selector: s.selector, index: s.index || 0, hasText: s.hasText ? { source: s.hasText.source, flags: s.hasText.flags } : null })); }
      nth(i) { const last = this.steps[this.steps.length - 1]; return new Locator(this.steps.slice(0, -1).concat([{ ...last, index: i }])); }
      get first() { return this.nth(0); }
      filter(opts) { const last = this.steps[this.steps.length - 1]; return new Locator(this.steps.slice(0, -1).concat([{ ...last, hasText: opts && opts.hasText ? opts.hasText : null }])); }
      locator(sel) { return new Locator(this.steps.concat([{ selector: sel, index: 0, hasText: null }])); }
      async count() { const r = await run('__locatorAll(' + JSON.stringify(this._steps()) + ').length'); return r ? r.value : 0; }
      async click() { await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(!el) return false; el.scrollIntoView({block:"center"}); el.click(); return true; })()'); }
      // Playwright 的 click({force:true}) 语义：跳过可操作性检查直接点。垫片的 click 本来就是
      // 直接 el.click()，所以两者等价；技能脚本里两种写法都要能跑。
      async clickWithForce() { return this.click(); }
      async isVisible() { const r = await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(!el) return false; const rc = el.getBoundingClientRect(); return rc.width>0 && rc.height>0; })()'); return !!r?.value; }
      async isDisabled() { const r = await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(!el) return true; return !!el.disabled; })()'); return !!r?.value; }
      async getAttribute(name) { const r = await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(!el) return null; return el.getAttribute(' + JSON.stringify(name) + '); })()'); return r ? r.value : null; }
      async scrollIntoViewIfNeeded() { await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(el) el.scrollIntoView({block:"center"}); })()'); }
      async evaluate(fn, arg) {
        const argStr = arg !== undefined ? ', ' + JSON.stringify(arg) : '';
        const r = await run('(() => { const el = __locator(' + JSON.stringify(this._steps()) + '); if(!el) return undefined; return (' + fn.toString() + ')(el' + argStr + '); })()');
        return r ? r.value : undefined;
      }
    }

    const page = {
      url() { return getUrl(); },
      async goto(url) { check(); await navigate(url); },
      async waitForTimeout(ms) { const end = Date.now() + ms; while (Date.now() < end) { check(); await new Promise(r => setTimeout(r, Math.min(250, end - Date.now()))); } },
      evaluate: evalExpr,
      locator: (sel) => new Locator([{ selector: sel, index: 0, hasText: null }]),
      mouse: { async wheel(dx, dy) { await run('(() => { window.scrollBy({left:' + (dx || 0) + ', top:' + (dy || 0) + ', behavior:"instant"}); })()'); } },
      async waitForEvent(type) {
        if (type !== 'popup') return null;
        check();
        // 记录调用前的标签页：有些站点用 window.open / rel=noopener 打开考试页，Chrome 不会
        // 给出 openerTabId，只认 opener 关系会一直等不到，最后 resolve(null)，脚本就会
        // 报「Cannot read properties of null (reading 'waitForLoadState')」。
        let before = null;
        try { before = new Set((await chrome.tabs.query({})).map(t => t.id)); } catch (_) {}
        return new Promise((resolve, reject) => {
          let settled = false;
          const settle = () => {
            settled = true;
            try { chrome.tabs.onCreated.removeListener(listener); } catch (_) {}
            clearTimeout(timer);
            clearInterval(poll);
          };
          const adopt = (id) => {
            if (settled || id === tabId) return;
            settle();
            (async () => {
              try {
                await waitTabLoad(id);
                const popupUrl = (await chrome.tabs.get(id)).url;
                const popupEvaluate = await attachCdpEvaluate(id);
                resolve(createPageShim({
                  evaluate: popupEvaluate,
                  navigate: async (url) => { await chrome.tabs.update(id, { url }); await waitTabLoad(id); },
                  getUrl: () => popupUrl,
                  close: async () => { try { await chrome.tabs.remove(id); } catch (_) {} try { chrome.debugger.detach({ tabId: id }); } catch (_) {} },
                  tabId: id, hooks,
                }));
              } catch (e) {
                reject(Object.assign(new Error('popup_attach_failed: ' + (e?.message || e)), { safeCode: 'popup_attach_failed' }));
              }
            })();
          };
          const listener = (tab) => {
            if (settled || !tab || tab.id === tabId) return;
            if (tab.openerTabId === tabId || (before && !before.has(tab.id))) adopt(tab.id);
          };
          const timer = setTimeout(() => {
            if (settled) return;
            settle();
            reject(Object.assign(new Error('popup_timeout'), { safeCode: 'popup_timeout' }));
          }, 45000);
          // onCreated 有时先于监听注册：每 0.7 秒补一次快照比对
          const poll = setInterval(async () => {
            if (settled || !before) return;
            try {
              const fresh = (await chrome.tabs.query({})).find(t => t.id !== tabId && !before.has(t.id));
              if (fresh) adopt(fresh.id);
            } catch (_) {}
          }, 700);
          chrome.tabs.onCreated.addListener(listener);
        });
      },
      async waitForLoadState() { check(); await waitTabLoad(tabId); },
    };
    return page;
  }

  globalThis.BrowserAgentPageShim = { createPageShim, PAGE_HELPERS };
})();
