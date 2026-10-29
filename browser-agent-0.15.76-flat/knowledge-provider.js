/* A-owned optional knowledge provider. Lazy-loads a small navigation catalog into
 * an in-memory inverted index and returns the best matching entries, so planning
 * can route to the most relevant page when the task has no explicit URL.
 * No Chrome APIs, model transport or task runtime. */
(() => {
  'use strict';

  // 检索时剔除的动作词与虚词，避免动词污染匹配
  const STOPWORDS = new Set(['打开','前往','访问','进入','查找','搜索','检索','下载','查看','获取','查询','办理','提交','申请','帮我','帮忙','请','一下','一个','这个','那个','一些','相关','如何','怎么','哪里','的','了','在','和','与','或','并','去','到','上','下','页面','网站','网页','网址','首页','门户','链接','入口','本月','上月','今年','今天','明天','昨天','最近','当前','现在']);

  function tokenize(text) {
    const tokens = [];
    const str = String(text || '').toLowerCase();
    // 英文/数字 token（含 SPN、w3、itsc 等缩写与域名片段）
    for (const m of str.matchAll(/[a-z0-9][a-z0-9.\-]*/g)) {
      const w = m[0];
      if (w.length >= 2) tokens.push(w);
    }
    // 中文 token：连续汉字段拆成 bi-gram，短段（≤6）再保留全段
    for (const m of str.matchAll(/[\u4e00-\u9fa5]+/g)) {
      const seg = m[0];
      if (seg.length === 1) { tokens.push(seg); continue; }
      for (let i = 0; i < seg.length - 1; i++) tokens.push(seg.slice(i, i + 2));
      if (seg.length <= 6) tokens.push(seg);
    }
    return tokens.filter(t => t && !STOPWORDS.has(t));
  }

  function buildIndex(items) {
    const titleIndex = new Map(), descIndex = new Map();
    items.forEach((item, i) => {
      for (const t of tokenize(item.title)) {
        let arr = titleIndex.get(t); if (!arr) titleIndex.set(t, arr = []); arr.push(i);
      }
      for (const t of tokenize(item.description)) {
        let arr = descIndex.get(t); if (!arr) descIndex.set(t, arr = []); arr.push(i);
      }
    });
    return { items, titleIndex, descIndex };
  }

  class NavKnowledgeProvider {
    constructor({url, fetcher = (...args) => globalThis.fetch(...args)} = {}) {
      this.url = url;
      this.fetcher = fetcher;
      this.loading = null;
      this.index = null;
    }
    load() {
      if (!this.loading) {
        this.loading = (async () => {
          if (!this.url) return null;
          const response = await this.fetcher(this.url);
          if (!response.ok) throw Object.assign(Error('Knowledge catalog unavailable'), {safeCode: 'invalid_knowledge'});
          const items = await response.json();
          if (!Array.isArray(items)) throw Object.assign(Error('Invalid knowledge catalog'), {safeCode: 'invalid_knowledge'});
          this.index = buildIndex(items);
          return this.index;
        })();
      }
      return this.loading;
    }
    async retrieve({taskId, instruction} = {}) {
      // 任务已含明确网址：不调用知识库，交给模型直接导航
      if (/https?:\/\//i.test(String(instruction || ''))) return [];
      const index = await this.load();
      if (!index) return [];
      const query = tokenize(instruction);
      if (!query.length) return [];
      const scores = new Map();
      for (const token of query) {
        const th = index.titleIndex.get(token), dh = index.descIndex.get(token);
        if (th) for (const i of th) scores.set(i, (scores.get(i) || 0) + 3);
        if (dh) for (const i of dh) scores.set(i, (scores.get(i) || 0) + 1);
      }
      const ranked = [...scores.entries()].sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, 5);
      return ranked.map(([i]) => {
        const item = index.items[i];
        return { id: item.link, summary: item.title + '：' + item.description + '（' + item.link + '）', source: item.link };
      });
    }
  }

  globalThis.BrowserAgentKnowledge = { NavKnowledgeProvider, tokenize, buildIndex };
})();
