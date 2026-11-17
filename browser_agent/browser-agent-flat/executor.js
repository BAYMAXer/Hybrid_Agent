/* MV3 DOM adapter: fixed ISOLATED main-frame code, never server JavaScript.
 * Local mode uses validated DOM targets + trusted CDP input. Remote mode retains
 * synthetic DOM compatibility. No OS shell/file or embedded-frame support. */
(() => {
  'use strict';
  const objectSchema = (properties = {}, required = []) => ({type: 'object', properties, required, additionalProperties: false});
  const text = {type: 'string'};
  const targets = {target: text, element: text};
  const keys = ['Enter', 'Escape', 'Space', 'ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'];
  const schemas = {
    browser_snapshot: objectSchema(),
    browser_navigate: objectSchema({url: text}, ['url']),
    browser_click: objectSchema({...targets, button: {enum: ['left']}, doubleClick: {enum: [false]}, modifiers: {type: 'array', maxItems: 0}}, ['target']),
    browser_type: objectSchema({...targets, text: {type: 'string', maxLength: 20000}, clear:{type:'boolean'}, submit: {enum: [false, true]}, slowly: {enum: [false]}}, ['target', 'text']),
    browser_insert_text: objectSchema({text:{type:'string',maxLength:20000},clear:{type:'boolean'},submit:{type:'boolean'}},['text']),
    browser_press_key: objectSchema({key: {type:'string',maxLength:40}}, ['key']),
    browser_visual_click: objectSchema({description:{type:'string',maxLength:500}},['description']),
    browser_visual_double_click: objectSchema({description:{type:'string',maxLength:500}},['description']),
    browser_visual_hover: objectSchema({description:{type:'string',maxLength:500}},['description']),
    browser_visual_type: objectSchema({description:{type:'string',maxLength:500},text:{type:'string',maxLength:20000},clear:{type:'boolean'},submit:{type:'boolean'}},['description','text']),
    browser_double_click: objectSchema({...targets},['target']),
    browser_hover: objectSchema({...targets},['target']),
    browser_select: objectSchema({...targets,value:{type:'string',maxLength:2000}},['target','value']),
    browser_scroll: objectSchema({direction:{enum:['down','up','left','right']},pixels:{type:'number',minimum:1,maximum:3000},target:text},['direction','pixels']),
    browser_back: objectSchema(),browser_forward: objectSchema(),browser_reload: objectSchema(),
    browser_new_tab: objectSchema({url:text},['url']),
    browser_switch_tab: objectSchema({tab_id:{type:'integer',minimum:0}},['tab_id']),
    browser_close_tab: objectSchema({tab_id:{type:'integer',minimum:0}},['tab_id']),
    browser_wait_for: objectSchema({time: {type: 'number', minimum: 0.1, maximum: 5}}, ['time'])
  };

  function failure(code, dispatched = false, detail) {
    const error = new Error(detail ? `${code}: ${detail}` : code);
    error.code = code;
    error.dispatched = dispatched;
    if (detail) error.detail = String(detail).slice(0, 200);
    return error;
  }

  function origin(value) {
    let url;
    try { url = new URL(value); } catch (_) { throw failure('INVALID_ORIGIN'); }
    // blob: 附件/下载链接：协议是 blob，但 origin 由内层 https 地址决定，按真实站点判定。
    const blob = url.protocol === 'blob:' && !!url.origin && url.origin !== 'null';
    if ((!['http:', 'https:'].includes(url.protocol) && !blob) || url.username || url.password) throw failure('INVALID_ORIGIN');
    return url.origin;
  }

  function allows(values, value) {
    try { const site=origin(value);return values.includes('*')||values.includes(site); } catch (_) {return false;}
  }

  function origins(values) {
    if (Array.isArray(values) && values.length===1 && values[0]==='*') return ['*'];
    if (!Array.isArray(values) || !values.length || values.length > 30) throw failure('INVALID_ORIGIN_LIST');
    return [...new Set(values.map(value => {
      let url;
      try { url = new URL(value); } catch (_) { throw failure('INVALID_ORIGIN'); }
      if (typeof value !== 'string' || value.includes('*') || url.pathname !== '/' || url.search || url.hash) throw failure('INVALID_ORIGIN');
      return origin(value);
    }))].sort();
  }

  /* executeScript serializes this function. Keep all page-world helpers inside.
   * Payload consists of validated data, not functions, code, or selectors. */
  function isolatedDispatcher(payload) {
    'use strict';
    const stateKey = '__browserAgentDomExecutorV1';
    const safeCodes = new Set(['DOCUMENT_CHANGED', 'STALE_SNAPSHOT', 'TARGET_MISSING',
      'TARGET_UNAVAILABLE', 'TARGET_OBSCURED', 'TARGET_DISABLED', 'LAYOUT_CHANGED', 'UNSUPPORTED_FRAME',
      'UNSUPPORTED_SHADOW', 'PROTECTED_INPUT', 'UNSUPPORTED_INPUT', 'UNSUPPORTED_KEY',
      'CROSS_ORIGIN_LINK', 'NEW_CONTEXT_UNSUPPORTED', 'DOWNLOAD_UNSUPPORTED',
      'ORIGIN_NOT_ALLOWED', 'UNSUPPORTED_ACTION', 'INVALID_DOCUMENT', 'ATTENTION_TARGET_MISSING', 'ATTENTION_TARGET_CHANGED']);
    let dispatched = false;
    const fail = code => { throw {browserAgentCode: code}; };
    try {
      if (window.top !== window || !document.documentElement) fail('INVALID_DOCUMENT');
      // blob: 文档（比如以 blob 打开的 PDF）同样属于真实站点，按 origin 判定而不是只看协议。
      const docProtocolOk = ['http:', 'https:'].includes(location.protocol) || (location.protocol === 'blob:' && location.origin !== 'null');
      if (!docProtocolOk || !(payload.allowed.includes('*') || payload.allowed.includes(location.origin))) fail('ORIGIN_NOT_ALLOWED');
      let state = globalThis[stateKey];
      if (!state || state.document !== document) {
        state = {document, documentId: crypto.randomUUID(), snapshotId: null, url: null,
          attention: null, refs: new Map(), refByElement: new WeakMap()};
        globalThis[stateKey] = state;
      }
      if (state.attentionScope !== payload.attentionScope) {state.attentionScope = payload.attentionScope;state.attention = null;}
      const quote = value => JSON.stringify(String(value || '').slice(0, 2000))
        .replace(/:/g, '\\u003a').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
      const excluded = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'META', 'LINK']);
      const editable = element => element.isContentEditable || element.hasAttribute('contenteditable');
      const hidden = element => {
        if (element.hidden || element.getAttribute('aria-hidden') === 'true' || element.closest('[data-browser-agent-overlay]')) return true;
        const style = getComputedStyle(element);
        return style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse';
      };
      const viewport = () => ({width: innerWidth, height: innerHeight, device_pixel_ratio: devicePixelRatio, scroll_x: scrollX, scroll_y: scrollY});
      const rectData = rect => ({x: rect.x, y: rect.y, width: rect.width, height: rect.height});
      const sameGeometry = (a,b) => !!a && !!b && Object.keys(a).every(key => Math.abs(a[key]-b[key]) < 0.75);
      const rendered = element => Array.from(element.getClientRects()).some(rect => rect.width > 0 && rect.height > 0);
      const activeModal = () => Array.from(document.querySelectorAll('dialog[open], [role="dialog"][aria-modal="true"]'))
        .filter(element => !hidden(element) && !element.closest('[hidden], [inert], [aria-hidden="true"]') && rendered(element)).at(-1) || null;
      const interactiveElement = element => element.tabIndex >= 0 || element.hasAttribute('onclick') || getComputedStyle(element).cursor === 'pointer';
      // These labels are page-provided hints, not authority or download receipts.
      const iconName = element => {
        const icons = Array.from(element.querySelectorAll('svg, img')).slice(0, 8);
        if (!icons.length || icons.length > 2) return '';
        const ownText = Array.from(element.childNodes).filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent || '').join('').trim();
        const labelledDescendant = Array.from(element.querySelectorAll('*')).filter(node => node instanceof HTMLElement && !['SCRIPT', 'STYLE', 'TEMPLATE'].includes(node.tagName)).some(node => Array.from(node.childNodes).some(child => child.nodeType === Node.TEXT_NODE && (child.textContent || '').trim()));
        if (ownText || labelledDescendant) return '';
        const directIcon = icons.some(icon => icon.parentElement === element);
        if (!directIcon && !interactiveElement(element) && !['BUTTON', 'A'].includes(element.tagName)) return '';
        for (const icon of icons) {
          if (hidden(icon)) continue;
          const label = icon.getAttribute('aria-label') || icon.getAttribute('title') || icon.getAttribute('alt') || icon.querySelector('title')?.textContent;
          if (label?.trim()) return label.trim().slice(0, 200);
        }
        const tokens = [element.getAttribute('class') || '', ...icons.flatMap(icon => [icon.getAttribute('class') || '', ...Array.from(icon.querySelectorAll('use')).slice(0, 4).map(use => use.getAttribute('href') || use.getAttribute('xlink:href') || '')])].join(' ');
        if (/download|下载/i.test(tokens)) return '下载（图标）';
        if (/preview|(?:^|[\s_#-])view(?:$|[\s_-])|预览/i.test(tokens)) return '预览（图标）';
        return '';
      };
      // Never read input value properties or text inside editable descendants.
      const safeText = element => {
        let result = '';
        let visited = 0;
        const collect = node => {
          if (++visited > 1000 || result.length >= 2000) return;
          if (node.nodeType === Node.TEXT_NODE) { result += ' ' + (node.textContent || ''); return; }
          if (!(node instanceof Element) || excluded.has(node.tagName) || hidden(node) ||
              ['INPUT', 'TEXTAREA', 'SELECT', 'IFRAME', 'FRAME'].includes(node.tagName) || editable(node)) return;
          for (const child of node.childNodes) collect(child);
        };
        collect(element);
        return result.replace(/\s+/g, ' ').trim().slice(0, 2000);
      };
      const roleOf = element => {
        const explicit = (element.getAttribute('role') || '').split(/\s+/)[0];
        if (/^[a-zA-Z][\w-]{0,40}$/.test(explicit)) return explicit;
        const tag = element.tagName;
        if (tag === 'BUTTON') return 'button';
        if (tag === 'A' && element.hasAttribute('href')) return 'link';
        if (/^H[1-6]$/.test(tag)) return 'heading';
        if (tag === 'TEXTAREA') return 'textbox';
        if (tag === 'SELECT') return 'combobox';
        if (tag === 'IMG') return 'img';
        if (tag === 'INPUT') {
          if (['button', 'submit', 'reset'].includes(element.type)) return 'button';
          if (element.type === 'checkbox') return 'checkbox';
          if (element.type === 'radio') return 'radio';
          return 'textbox';
        }
        return ({NAV: 'navigation', MAIN: 'main', HEADER: 'banner', FOOTER: 'contentinfo',
          FORM: 'form', UL: 'list', OL: 'list', LI: 'listitem', TABLE: 'table', TR: 'row',
          TH: 'columnheader', TD: 'cell', P: 'paragraph'})[tag] || 'generic';
      };
      const nameOf = element => {
        if (element instanceof HTMLInputElement && ['password', 'file', 'hidden'].includes(element.type)) return '';
        if (editable(element)) return '';
        if (element instanceof HTMLInputElement && ['button','submit','reset'].includes(element.type)) return element.getAttribute('aria-label') || element.value || (element.type==='submit'?'提交':'');
        if (element.getAttribute('aria-label')) return element.getAttribute('aria-label');
        const ids = (element.getAttribute('aria-labelledby') || '').trim().split(/\s+/).slice(0, 10);
        const labelled = ids.map(id => id && document.getElementById(id)).filter(Boolean).map(safeText).join(' ');
        if (labelled) return labelled;
        if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || element instanceof HTMLSelectElement) {
          return Array.from(element.labels || []).slice(0, 5).map(safeText).join(' ') || element.getAttribute('placeholder') || '';
        }
        if (editable(element)) return '';
        const tooltip = element.getAttribute('title') || element.getAttribute('data-tooltip') || element.getAttribute('data-tooltip-content');
        if (tooltip) return tooltip.slice(0, 200);
        if (element.tagName === 'IMG') return element.getAttribute('alt') || '';
        if (['BUTTON', 'A', 'LABEL', 'SUMMARY'].includes(element.tagName) || /^H[1-6]$/.test(element.tagName)) return safeText(element) || iconName(element);
        return iconName(element);
      };
      const verify = () => {
        const expected = payload.expected;
        if (!expected || state.documentId !== expected.documentId || state.document !== document ||
            state.url !== expected.url || location.href !== expected.url) fail('DOCUMENT_CHANGED');
        if (!state.snapshotId || state.snapshotId !== expected.snapshotId) fail('STALE_SNAPSHOT');
      };

      if (payload.operation === 'readiness') {
        // Fixed read-only probe: never executes page scripts, enters input, or creates refs.
        const visible = element => {
          if (!(element instanceof HTMLElement) || element.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
          for (let ancestor=element;ancestor;ancestor=ancestor.parentElement) {
            if(hidden(ancestor)||Number(getComputedStyle(ancestor).opacity)===0)return false;
          }
          const r=element.getBoundingClientRect();
          return r.width>0&&r.height>0&&r.bottom>0&&r.right>0&&r.top<innerHeight&&r.left<innerWidth;
        };
        const nodes=Array.from(document.body?.querySelectorAll('*')||[]).slice(0,6000);
        let resultCount=null;
        for(const element of nodes){
          if(element.childElementCount>2||!visible(element))continue;
          const text=safeText(element);if(text.length>120)continue;
          const match=text.match(/共\s*([0-9]+)\s*条|([0-9]+)\s+results?\b/i);
          if(match){const count=Number(match[1]||match[2]);if(resultCount===null||count>resultCount)resultCount=count;}
        }
        const masks=Array.from(document.querySelectorAll('.el-loading-mask,.ant-spin-spinning,[aria-busy="true"],[role="progressbar"]'));
        const blockingMask=masks.some(element=>{
          if(!visible(element)||element.closest('header,footer,nav,button,[role="button"]'))return false;
          const r=element.getBoundingClientRect();
          return r.width*r.height>=10000 && r.width>=100 && r.height>=40;
        });
        const loadingText=resultCount>0?false:nodes.some(element=>{
          if(element.childElementCount||!visible(element)||element.closest('header,footer,nav,button,[role="button"]'))return false;
          return /^(?:加载中[.。…\s]*|loading[.\s…]*)$/i.test(safeText(element));
        });
        const mainNode=document.querySelector('main,[role="main"]')||document.body;
        const content=safeText(mainNode);
        const blank=!content&&nodes.length<=8;
        const loading=document.readyState==='loading'||blockingMask||loadingText||blank;
        let signature=2166136261;for(let i=0;i<content.length;i++)signature=Math.imul(signature^content.charCodeAt(i),16777619);
        return {ok:true,documentId:state.documentId,url:location.href,loading,
          reason:blockingMask?'visible_loading_overlay':loadingText?'visible_loading_text':blank?'blank_page':document.readyState==='loading'?'document_loading':'ready',
          signature:String(signature>>>0)+':'+nodes.length+':'+(document.documentElement.scrollHeight||0)+':'+resultCount};
      }

      if (payload.operation === 'snapshot') {
        const url = location.href;
        const visibleLines=[];let visibleLength=0,checkedText=0;
        const walker=document.createTreeWalker(document.body||document.documentElement,NodeFilter.SHOW_TEXT);
        while(walker.nextNode()&&checkedText++<16000&&visibleLength<12000){
          const node=walker.currentNode,parent=node.parentElement,value=(node.textContent||'').replace(/\s+/g,' ').trim();
          if(!value||!parent||parent.closest('script,style,noscript,input,textarea,select,[contenteditable],[hidden],[aria-hidden="true"],[data-browser-agent-overlay]')||hidden(parent))continue;
          const range=document.createRange();range.selectNodeContents(node);
          if(!Array.from(range.getClientRects()).some(r=>r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth))continue;
          visibleLines.push(value);visibleLength+=value.length;
        }
        const visibleText=visibleLines.join('\n').slice(0,12000);
        const snapshotId = crypto.randomUUID();
        const refs = new Map();
        const refByElement = new WeakMap();
        const geometry = new Map();
        const elementGeometry = new WeakMap();
        const lines = [];
        const notice = '- note "Snapshot truncated; omitted nodes have no refs."';
        let length = 0;
        let visited = 0;
        let truncated = false;
        const append = line => {
          if (length + line.length + notice.length + 2 > 45000) { truncated = true; return false; }
          lines.push(line); length += line.length + 1; return true;
        };
        append(`- RootWebArea ${quote(document.title)}`);
        const walk = (node, depth) => {
          if (truncated) return;
          if (++visited > 12000 || depth > 40) { truncated = true; return; }
          if (node.nodeType === Node.TEXT_NODE) {
            const range = document.createRange();range.selectNodeContents(node);
            if (!Array.from(range.getClientRects()).some(rect => rect.width > 0 && rect.height > 0)) return;
            const value = (node.textContent || '').replace(/\s+/g, ' ').trim();
            if (value) append(`${'  '.repeat(Math.min(depth, 30))}- StaticText ${quote(value)}`);
            return;
          }
          if (!(node instanceof Element) || excluded.has(node.tagName.toUpperCase()) || hidden(node)) return;
          // SVG has no native HTMLElement.click; expose its safe HTML wrapper instead.
          if (!(node instanceof HTMLElement)) return;
          if (!rendered(node)) {for (const child of node.childNodes) walk(child, depth);return;}
          const padding = '  '.repeat(Math.min(depth, 30));
          if (['IFRAME', 'FRAME'].includes(node.tagName)) { append(`${padding}- iframe "Unsupported embedded frame"`); return; }
          if (node.shadowRoot) { append(`${padding}- generic "Unsupported shadow component"`); return; }
          if (node instanceof HTMLInputElement && node.type === 'hidden') return;
          elementGeometry.set(node,rectData(node.getBoundingClientRect()));
          const role = roleOf(node);let name = nameOf(node);
          // Layout-only wrappers consume the DOM budget but carry no actionable evidence.
          const interactive = node.tabIndex >= 0 || node.hasAttribute('onclick') || (getComputedStyle(node).cursor === 'pointer' && (!node.parentElement || getComputedStyle(node.parentElement).cursor !== 'pointer'));
          if(role==='generic'&&!name&&interactive){const text=safeText(node);if(text&&text.length<=160)name=text;}
          const structural = role === 'generic' && !name;
          if (structural) {for (const child of node.childNodes) walk(child, depth);return;}
          const ref = `e${refs.size + 1}`;
          // Ordinary editable values are effect evidence, never password/credential evidence.
          const inputType=node instanceof HTMLInputElement?node.type:'';
          const isTextValue=node instanceof HTMLTextAreaElement||node instanceof HTMLInputElement&&['text','search'].includes(inputType);
          const sensitiveHint=[name,node.getAttribute('autocomplete'),node.getAttribute('name'),node.id].join(' ');
          const sensitive=/pass(?:word|wd)?|secret|token|credential|api.?key|otp|one.time|验证码|密码|口令|密钥|验证码|身份证|银行卡|credit.?card|cc-(?:number|csc|exp)/i.test(sensitiveHint)||!!node.form?.querySelector('input[type="password"],input[autocomplete="one-time-code"],input[autocomplete^="cc-"]');
          const href=node instanceof HTMLAnchorElement&&/^https?:/.test(node.href)?' href='+quote(node.href):'';
          const rect=node.getBoundingClientRect();
          const visibility=' in_viewport='+String(rect.width>0&&rect.height>0&&rect.bottom>0&&rect.top<innerHeight&&rect.right>0&&rect.left<innerWidth);
          const valueEvidence=isTextValue&&!sensitive?' value='+quote(String(node.value).slice(0,160)):'';
          if (!append(`${padding}- ${role}${name ? ' ' + quote(name) : ''} [ref=${ref}]${valueEvidence}${href}${visibility}`)) return;
          refs.set(ref, node); refByElement.set(node, ref); geometry.set(ref, rectData(node.getBoundingClientRect()));
          if (editable(node) || ['INPUT', 'TEXTAREA', 'SELECT'].includes(node.tagName)) return;
          for (const child of node.childNodes) walk(child, depth + 1);
        };
        const modal = activeModal();
        if (modal) append('- note "Active modal dialog only; underlying page is not an action target."');
        if (modal || document.body) walk(modal || document.body, 1);
        if (truncated) lines.push(notice);
        if (location.href !== url) fail('DOCUMENT_CHANGED');
        state.snapshotId = snapshotId; state.url = url; state.refs = refs; state.refByElement = refByElement; state.geometry = geometry; state.elementGeometry=elementGeometry; state.viewport = viewport(); state.prepared=null;
        return {ok: true, documentId: state.documentId, snapshotId, url,
          visible_text:visibleText,viewport: state.viewport, title: String(document.title || '').slice(0, 1000), snapshot: lines.join('\n'), refs: [...refs.keys()]};
      }

      verify();
      if (payload.operation === 'verify') return {ok: true};
      const {tool, arguments: args} = payload.action || {};
      const protectedInput = element => {
        if (element instanceof HTMLInputElement && ['password', 'file', 'hidden'].includes(element.type)) fail('PROTECTED_INPUT');
      };
      const validElement = element => {
        if (!(element instanceof HTMLElement) || !element.isConnected || element.ownerDocument !== document) fail('TARGET_UNAVAILABLE');
        if (element.getRootNode() !== document) fail('UNSUPPORTED_SHADOW');
        if (['IFRAME', 'FRAME'].includes(element.tagName)) fail('UNSUPPORTED_FRAME');
        if (hidden(element) || element.closest('[hidden], [inert], [aria-hidden="true"]')) fail('TARGET_UNAVAILABLE');
        if (element.matches(':disabled') || element.getAttribute('aria-disabled') === 'true') fail('TARGET_DISABLED');
        const modal = activeModal();if (modal && element !== modal && !modal.contains(element)) fail('TARGET_OBSCURED');
        protectedInput(element);
        if (element instanceof HTMLLabelElement && element.control) protectedInput(element.control);
      };
      const verifyLayout = element => {
        // DOM identity + unchanged target rectangle + live hit test remain mandatory.
        // Chrome's debugger banner can change ONLY viewport height without moving
        // a top-anchored target. Coordinate-only visual actions still require all dimensions.
        const current=viewport(), previous=state.viewport;
        const viewportStable=element&&previous
          ? ['width','scroll_x','scroll_y','device_pixel_ratio'].every(k=>Math.abs(previous[k]-current[k])<0.75)
          : sameGeometry(previous,current);
        if (!viewportStable) fail('LAYOUT_CHANGED');
        if (element) {
          const ref=state.refByElement.get(element);
          if (!sameGeometry(state.geometry?.get(ref),rectData(element.getBoundingClientRect()))) fail('LAYOUT_CHANGED');
        }
      };
      if(payload.operation==='native_visual_prepare'){
        verifyLayout();const p=payload.point;
        if(!p||!Number.isFinite(p.x)||!Number.isFinite(p.y)||p.x<0||p.y<0||p.x>=innerWidth||p.y>=innerHeight)fail('TARGET_UNAVAILABLE');
        const hit=document.elementFromPoint(p.x,p.y);if(!hit)fail('TARGET_UNAVAILABLE');
        protectedInput(hit);if(hit instanceof HTMLLabelElement&&hit.control)protectedInput(hit.control);
        return {ok:true};
      }
      const hitTest = element => {
        validElement(element);verify();verifyLayout(element);
        const candidates=[];
        const add = (rect,source) => {
          if(rect.width<=0||rect.height<=0)return;
          const left=Math.max(0,rect.left),top=Math.max(0,rect.top),right=Math.min(innerWidth,rect.right),bottom=Math.min(innerHeight,rect.bottom);
          if(right<=left||bottom<=top)return;
          candidates.push({x:(left+right)/2,y:(top+bottom)/2,source});
        };
        const collect = (node,depth=0) => {
          if(candidates.length>=32||depth>12)return;
          if(node.nodeType===Node.TEXT_NODE){
            if(!(node.textContent||'').trim())return;
            const range=document.createRange();range.selectNodeContents(node);
            for(const rect of range.getClientRects())add(rect,'text');return;
          }
          if(!(node instanceof Element)||hidden(node)||excluded.has(node.tagName)||editable(node)||['INPUT','TEXTAREA','SELECT','IFRAME','FRAME'].includes(node.tagName))return;
          for(const child of node.childNodes)collect(child,depth+1);
        };
        collect(element);
        for(const rect of element.getClientRects())add(rect,'client_rect');
        if(!candidates.length){
          const rect=element.getBoundingClientRect();
          if(rect.width>0&&rect.height>0){element.scrollIntoView({block:'center',inline:'center',behavior:'instant'});fail('LAYOUT_CHANGED');}
          fail('TARGET_UNAVAILABLE');
        }
        for(const point of candidates){
          const hit=document.elementFromPoint(point.x,point.y);
          if(!hit||!(hit===element||element.contains(hit)))continue;
          protectedInput(hit);verify();verifyLayout(element);
          let hitElement=hit;while(hitElement&&!(hitElement instanceof HTMLElement))hitElement=hitElement.parentElement;
          const previous=state.elementGeometry?.get(hitElement);
          if(previous&&!sameGeometry(previous,rectData(hitElement.getBoundingClientRect())))fail('LAYOUT_CHANGED');
          return {hit,point};
        }
        fail('TARGET_OBSCURED');
      };
      const linkGuard = element => {
        const link = element.closest('a[href], area[href]');
        if (link) {
          const isDownload = link.hasAttribute('download');
          const base = document.querySelector('base[target]');
          const target = (link.getAttribute('target') || base?.getAttribute('target') || '').toLowerCase();
          // _blank 默认允许（后面还有 allowed-origin 校验）；只有具名窗口才要求显式 allowNewContext
          if (target && target !== '_self' && target !== '_blank' && payload.allowNewContext !== true) fail('NEW_CONTEXT_UNSUPPORTED');
          let destination;
          try { destination = new URL(link.getAttribute('href'), document.baseURI); } catch (_) { fail('CROSS_ORIGIN_LINK'); }
          if (!['http:', 'https:'].includes(destination.protocol) || !(payload.allowed.includes('*') || payload.allowed.includes(destination.origin)) || destination.username || destination.password) fail('CROSS_ORIGIN_LINK');
          if (isDownload) return {url: destination.href, filename: (link.getAttribute('download') || '').slice(0, 1000)};
        }
        const form = element.form || element.closest('form');
        if (form) {
          const destination = new URL(element.getAttribute('formaction') || form.action || location.href, document.baseURI);
          if (!(payload.allowed.includes('*') || payload.allowed.includes(destination.origin)) || !['http:', 'https:'].includes(destination.protocol)) fail('CROSS_ORIGIN_LINK');
          const target = (element.getAttribute('formtarget') || form.target || '').toLowerCase();
          if (target && target !== '_self' && target !== '_blank' && payload.allowNewContext !== true) fail('NEW_CONTEXT_UNSUPPORTED');
        }
      };
      if (tool === 'browser_press_key') {
        const keyMap = {Enter: 'Enter', Escape: 'Escape', Space: ' ', ArrowDown: 'ArrowDown',
          ArrowUp: 'ArrowUp', ArrowLeft: 'ArrowLeft', ArrowRight: 'ArrowRight'};
        if (!Object.hasOwn(keyMap, args.key)) fail('UNSUPPORTED_KEY');
        // Keyboard authority follows our last confirmed DOM target, never ambient user focus.
        const element = state.attention;
        if (!element) fail('ATTENTION_TARGET_MISSING');
        validElement(element);verifyLayout();
        element.focus({preventScroll: true});verify();
        if (document.activeElement !== element) fail('ATTENTION_TARGET_CHANGED');
        if (args.key === 'Enter' || args.key === 'Space') linkGuard(element);
        verify();
        if(payload.operation==='native_prepare')return {ok:true};
        // Synthetic keys notify site listeners; no native default-action guarantee.
        dispatched = true;
        element.dispatchEvent(new KeyboardEvent('keydown', {key: keyMap[args.key], code: args.key,
          bubbles: true, cancelable: true, composed: false}));
        verify();
        element.dispatchEvent(new KeyboardEvent('keyup', {key: keyMap[args.key], code: args.key,
          bubbles: true, cancelable: true, composed: false}));
        return {ok: true, synthetic: true, dispatch_only: true, effect_verified: false,
          keyboard_events_dispatched: ['keydown', 'keyup'], key: args.key,
          submission_effect: args.key === 'Enter' ? 'not_verified' : 'not_requested'};
      }
      const element = state.refs.get(args?.target);
      if (!element) fail('TARGET_MISSING');
      validElement(element);
      if (tool === 'browser_click') {
        linkGuard(element);const resolved = hitTest(element),hit=resolved.hit;verify();
        // A parent ref authorizes its visible hit descendant, not a second fallback click.
        // SVG nodes lack HTMLElement.click; use their nearest HTML ancestor within the ref.
        let clickTarget = hit;
        while (clickTarget && !(clickTarget instanceof HTMLElement)) clickTarget = clickTarget.parentElement;
        if (!clickTarget || !(clickTarget === element || element.contains(clickTarget))) fail('TARGET_OBSCURED');
        validElement(element);validElement(clickTarget);
        const downloadIntent = linkGuard(clickTarget);
        verify();verifyLayout(element);
        const grounding={method:'dom_hit_test',snapshot_id:state.snapshotId,target_ref:args.target,tool,
          selected_rect:rectData(element.getBoundingClientRect()),hit_rect:rectData(hit.getBoundingClientRect()),
          point:{x:resolved.point.x,y:resolved.point.y},point_source:resolved.point.source,viewport:viewport()};
        if(payload.operation==='ground'){
          state.prepared={snapshotId:state.snapshotId,target:args.target,tool,hit:resolved.hit,x:resolved.point.x,y:resolved.point.y};
          return {ok:true,grounding:{...grounding,...(downloadIntent?{download_intent:downloadIntent}:{})}};
        }
        const prepared=state.prepared;
        if(prepared&&prepared.snapshotId===state.snapshotId&&prepared.target===args.target&&prepared.tool===tool&&
          (prepared.hit!==resolved.hit||Math.abs(prepared.x-resolved.point.x)>=0.75||Math.abs(prepared.y-resolved.point.y)>=0.75))fail('LAYOUT_CHANGED');
        if(payload.operation==='native_prepare'){state.attention=clickTarget;return {ok:true,grounding,...(downloadIntent?{downloadIntent}:{})};}
        dispatched = true;
        state.attention = clickTarget;
        HTMLElement.prototype.click.call(clickTarget);
        return {ok: true, synthetic: true, grounding, ...(downloadIntent ? {downloadIntent} : {})};
      }
      if (tool === 'browser_type') {
        if (!(element instanceof HTMLInputElement) && !(element instanceof HTMLTextAreaElement)) fail('UNSUPPORTED_INPUT');
        if (element instanceof HTMLInputElement && !['text', 'search', 'email', 'url', 'tel'].includes(element.type)) fail('UNSUPPORTED_INPUT');
        if (element.readOnly || element.disabled) fail('TARGET_DISABLED');
        if (args.submit === true) linkGuard(element);
        const resolved=hitTest(element);
        const grounding={method:'dom_hit_test',snapshot_id:state.snapshotId,target_ref:args.target,tool,selected_rect:rectData(element.getBoundingClientRect()),hit_rect:rectData(resolved.hit.getBoundingClientRect()),point:{x:resolved.point.x,y:resolved.point.y},point_source:resolved.point.source,viewport:viewport()};
        if(payload.operation==='ground'){
          state.prepared={snapshotId:state.snapshotId,target:args.target,tool,hit:resolved.hit,x:resolved.point.x,y:resolved.point.y};
          return {ok:true,grounding};
        }
        const prepared=state.prepared;
        if(prepared&&prepared.snapshotId===state.snapshotId&&prepared.target===args.target&&prepared.tool===tool&&
          (prepared.hit!==resolved.hit||Math.abs(prepared.x-resolved.point.x)>=0.75||Math.abs(prepared.y-resolved.point.y)>=0.75))fail('LAYOUT_CHANGED');
        element.focus({preventScroll: true}); verify();
        validElement(element);verifyLayout(element);
        if (element.readOnly || element.disabled) fail('TARGET_DISABLED');
        if (document.activeElement !== element) fail('TARGET_UNAVAILABLE');
        if(payload.operation==='native_prepare'){state.attention=element;element.select();return {ok:true,grounding};}
        const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(prototype, 'value')?.set;
        if (!setter) fail('UNSUPPORTED_INPUT');
        dispatched = true;
        state.attention = element;
        setter.call(element, args.text);
        element.dispatchEvent(new Event('input', {bubbles: true, composed: false})); verify();
        element.dispatchEvent(new Event('change', {bubbles: true, composed: false}));
        if (args.submit === true) {
          // This is one at-most-once action: a failure after the setter is uncertain,
          // never a reason to replay typing. Do not redirect Enter to ambient focus.
          const verifySubmissionTarget = () => {
            verify();validElement(element);
            if (element.readOnly || element.disabled) fail('TARGET_DISABLED');
            if (state.attention !== element || document.activeElement !== element) fail('ATTENTION_TARGET_CHANGED');
            linkGuard(element);
          };
          verifySubmissionTarget();
          const enter = type => new KeyboardEvent(type, {key: 'Enter', code: 'Enter',
            keyCode: 13, which: 13, charCode: type === 'keypress' ? 13 : 0,
            bubbles: true, cancelable: true, composed: false, repeat: false});
          const continueDefault = element.dispatchEvent(enter('keydown'));
          verifySubmissionTarget();
          if (continueDefault) {element.dispatchEvent(enter('keypress'));verifySubmissionTarget();}
          element.dispatchEvent(enter('keyup'));
          // Synthetic Enter notifies JS handlers, but has no native form default.
          // Never requestSubmit/click as a fallback: that could submit twice.
          return {ok: true, synthetic: true, dispatch_only:true,effect_verified:false,submission_default_supported:false,atomic_submit: true, submission_event: 'Enter',
            input_value_matches_requested:element.value===args.text,input_event_dispatched:true,
            change_event_dispatched:true,submission_effect:'not_verified'};
        }
        return {ok: true, synthetic: true};
      }
      fail('UNSUPPORTED_ACTION');
    } catch (error) {
      return {ok: false, dispatched, code: safeCodes.has(error?.browserAgentCode) ? error.browserAgentCode : 'DOM_EXECUTION_FAILED'};
    }
  }

  class Executor {
    constructor() {
      this.tabId = null;
      this.allowed = [];
      this.attached = false; // DOM binding; native CDP session tracked separately.
      this.nativeAttached=false;this.nativeAttaching=null;
      this.nativeDetachListener=(source)=>{if(source.tabId===this.tabId){this.nativeAttached=false;this.invalidate();}};
      this.refs = new Map();
      this.snapshotId = null;
      this.document = null;
      this.epoch = 0;
      this.attentionScope = crypto.randomUUID();
      this.check = () => {};
      this.allowBackground = false; // Explicit worker opt-in; screenshot selection stays foreground-only.
    }
    invalidate() {
      this.refs.clear(); this.snapshotId = null; this.document = null; this.epoch++;
      this.nativeAdapter?.invalidate();
    }
    localAdapter(){
      if(!globalThis.BrowserAgentNative)throw failure('NATIVE_ADAPTER_UNAVAILABLE');
      return this.nativeAdapter ||= new BrowserAgentNative.NativeBrowserAdapter(this);
    }
    async bind(tabId, allowed) {
      if (this.tabId !== null && this.tabId !== tabId) await this.detach();
      this.tabId = tabId; this.allowed = origins(allowed); this.attentionScope = crypto.randomUUID(); this.invalidate();
      if(this.nativeAdapter)this.nativeAdapter.authorizedTabs=new Set([tabId]);
      await this.guard();
    }
    async guard() {
      this.check();
      if (!Number.isInteger(this.tabId)) throw failure('NO_AUTHORIZED_TAB');
      let tab;
      try { tab = await chrome.tabs.get(this.tabId); } catch (_) { throw failure('TAB_UNAVAILABLE'); }
      let allowed = false;
      try { allowed = allows(this.allowed, tab.url || ''); } catch (_) {}
      if(this.nativeInput===true&&this.allowBlankStart===true&&tab.url==='about:blank')allowed=true;
      if(this.allowBlankStart===true&&tab.url!=='about:blank')this.allowBlankStart=false;
      if (!allowed) { this.invalidate(); throw failure('ORIGIN_NOT_ALLOWED'); }
      if (tab.active === false && this.allowBackground !== true) throw failure('TARGET_NOT_ACTIVE');
      this.check(); return tab;
    }
    async attach() { await this.guard(); this.attached = true; }
    async ensureNativeSession(){
      if(this.nativeAttached)return;
      if(this.nativeAttaching)return this.nativeAttaching;
      const target={tabId:this.tabId};
      this.nativeAttaching=(async()=>{
        let timer,expired=false;
        const attachment=chrome.debugger.attach(target,'1.3');
        attachment.then(()=>{if(expired)void chrome.debugger.detach(target).catch(()=>{});},()=>{});
        try{
          await Promise.race([attachment,new Promise((_,reject)=>{timer=setTimeout(()=>{expired=true;reject(failure('NATIVE_INPUT_TIMEOUT'));},10000);})]);
          this.nativeAttached=true;chrome.debugger.onDetach?.addListener(this.nativeDetachListener);
          if(this.dialogListener){chrome.debugger.onEvent?.removeListener(this.dialogListener);this.dialogListener=null;}
          // 原生 JS 对话框会阻塞渲染进程，使后续 CDP 命令超时：自动接受并记录
          this.dialogListener=(source,method)=>{"use strict";if(source?.tabId!==target.tabId||method!=='Page.javascriptDialogOpening')return;
            void chrome.debugger.sendCommand({tabId:target.tabId},'Page.handleJavaScriptDialog',{accept:true}).catch(()=>{});};
          chrome.debugger.onEvent?.addListener(this.dialogListener);
          void chrome.debugger.sendCommand(target,'Page.enable').catch(()=>{});
          // Observe only after Chrome's debugger infobar has stopped changing the viewport.
          let previous='',stable=0;
          for(let i=0;i<12;i++){
            await this.guard();
            const result=this.allowBlankStart===true?(await chrome.debugger.sendCommand(target,'Runtime.evaluate',{expression:'[innerWidth,innerHeight,devicePixelRatio]',returnByValue:true})).result?.value:await chrome.scripting.executeScript({target:{tabId:this.tabId,frameIds:[0]},func:()=>[innerWidth,innerHeight,devicePixelRatio]});
            this.check();
            const next=JSON.stringify(this.allowBlankStart===true?result:result[0]?.result);
            stable=next===previous?stable+1:0;previous=next;if(stable>=2)break;
            await new Promise(resolve=>setTimeout(resolve,100));
          }
        }catch(error){await this.detachNativeSession();throw error.code?error:failure('NATIVE_INPUT_FAILED',false,(error?.message?String(error.message).slice(0,200):undefined));}
        finally{clearTimeout(timer);}
      })().finally(()=>{this.nativeAttaching=null;});
      return this.nativeAttaching;
    }
    async detachNativeSession(){
      if(!this.nativeAttached)return;
      this.nativeAttached=false;chrome.debugger.onDetach?.removeListener(this.nativeDetachListener);
      if(this.dialogListener){chrome.debugger.onEvent?.removeListener(this.dialogListener);this.dialogListener=null;}
      this.invalidate();
      await chrome.debugger.detach({tabId:this.tabId}).catch(()=>{});
    }
    async detach() {
      this.invalidate(); this.attached = false;
      await this.detachNativeSession();
    }
    async inject(payload) {
      await this.guard();
      let results;
      try {
        results = await chrome.scripting.executeScript({target: {tabId: this.tabId, frameIds: [0]},
          world: 'ISOLATED', func: isolatedDispatcher, args: [{...payload, attentionScope: this.attentionScope, allowed: [...this.allowed]}]});
      } catch (error) { throw failure(/showing error page/i.test(error?.message||'')?'BROWSER_ERROR_PAGE':'SCRIPT_INJECTION_DENIED', payload.operation === 'execute'); }
      const result = results?.find(entry => entry.frameId === 0)?.result;
      if (!result || result.ok !== true) throw failure(result?.code || 'INVALID_SCRIPT_RESULT', result ? result.dispatched !== false : payload.operation === 'execute');
      this.check(); return result;
    }
    validate(action) {
      const schema = action && schemas[action.tool];
      const args = action?.arguments;
      if (!schema || !args || typeof args !== 'object' || Array.isArray(args)) throw failure('UNSUPPORTED_ACTION');
      if (Object.keys(args).some(key => !Object.hasOwn(schema.properties, key)) ||
          schema.required.some(key => !Object.hasOwn(args, key))) throw failure('INVALID_ARGUMENTS');
      for (const [key, value] of Object.entries(args)) {
        const rule = schema.properties[key];
        if (rule.type === 'string' && (typeof value !== 'string' || (rule.maxLength && value.length > rule.maxLength))) throw failure('INVALID_ARGUMENTS');
        if (rule.enum && !rule.enum.includes(value)) throw failure('INVALID_ARGUMENTS');
        if (rule.type === 'array' && (!Array.isArray(value) || value.length)) throw failure('INVALID_ARGUMENTS');
        if (rule.type === 'number' && (typeof value !== 'number' || !Number.isFinite(value) || value < rule.minimum || value > rule.maximum)) throw failure('INVALID_ARGUMENTS');
        if (rule.type === 'integer' && (!Number.isSafeInteger(value)||value<(rule.minimum??0))) throw failure('INVALID_ARGUMENTS');
        if (rule.type === 'boolean' && typeof value!=='boolean') throw failure('INVALID_ARGUMENTS');
      }
      if (['browser_navigate','browser_new_tab'].includes(action.tool) && !allows(this.allowed,args.url)) throw failure('ORIGIN_NOT_ALLOWED');
      if(action.tool==='browser_press_key'){
        try{if(this.nativeInput===true)BrowserAgentNative.parseKey(args.key);else if(!keys.includes(args.key))throw Error();}catch{throw failure('UNSUPPORTED_KEY');}
      }
      if ('target' in args && (action.observation_id !== this.snapshotId || !this.refs.has(args.target))) throw failure('STALE_SNAPSHOT');
      if (!['browser_snapshot','browser_wait_for'].includes(action.tool) && action.observation_id !== this.snapshotId) throw failure('STALE_SNAPSHOT');
    }
    async verifyDocument() {
      if(this.nativeInput===true)return this.localAdapter().verify();
      if (!this.document) throw failure('STALE_SNAPSHOT');
      const tab = await this.guard();
      if (tab.url !== this.document.url) { this.invalidate(); throw failure('DOCUMENT_CHANGED'); }
      await this.inject({operation: 'verify', expected: {...this.document, snapshotId: this.snapshotId}});
    }
    async readiness() {
      if(this.nativeInput===true){const result=await this.localAdapter().bridge('readiness');const tab=await this.guard();
        return {...result,documentId:result.document_token,loading:result.loading||tab.status==='loading'&&tab.pendingUrl&&tab.pendingUrl!==tab.url};}
      const epoch=this.epoch,result=await this.inject({operation:'readiness'}),tab=await this.guard();
      if(epoch!==this.epoch||tab.url!==result.url)throw failure('DOCUMENT_CHANGED');
      if(tab.status==='loading'&&tab.pendingUrl&&tab.pendingUrl!==tab.url)return {...result,loading:true,reason:'browser_navigation'};
      return result;
    }
    async waitForReadiness({timeoutMs=60000,pollMs=500,onProgress=()=>{},shouldContinue=()=>true}={}) {
      // Budget belongs to a document/URL, not to each observation. A permanent spinner
      // cannot charge another minute on every subsequent model round.
      this.readinessBudgets ||= new Map();
      const started=Date.now();let sawLoading=false,stableSince=0,lastSignature=null;
      while(true){
        if(!shouldContinue())return {status:'disarmed',waited_ms:Date.now()-started};
        const probe=await this.readiness(),key=probe.documentId+'|'+probe.url;
        if(!this.readinessBudgets.has(key)){
          if(this.readinessBudgets.size>=20)this.readinessBudgets.delete(this.readinessBudgets.keys().next().value);
          this.readinessBudgets.set(key,Date.now());
        }
        const budgetStarted=this.readinessBudgets.get(key),now=Date.now();
        if(!probe.loading){
          if(!sawLoading){this.readinessBudgets.delete(key);return {status:'ready',waited_ms:now-started};}
          if(probe.signature!==lastSignature){stableSince=now;lastSignature=probe.signature;}
          if(now-stableSince>=500){this.readinessBudgets.delete(key);return {status:'ready',waited_ms:now-started};}
        }else{sawLoading=true;stableSince=0;lastSignature=null;}
        if(now-budgetStarted>=timeoutMs)return {status:'loading_timeout',waited_ms:now-started,reason:probe.reason};
        onProgress({status:'loading',waited_ms:now-started,reason:probe.reason});
        await new Promise(resolve=>setTimeout(resolve,Math.min(pollMs,Math.max(1,timeoutMs-(now-budgetStarted)))));
      }
    }
    async snapshot() {
      if(this.nativeInput===true)return this.localAdapter().observe();
      await this.attach();
      if(this.nativeInput===true)await this.ensureNativeSession();
      const epoch = this.epoch;
      const result = await this.inject({operation: 'snapshot'});
      const tab = await this.guard();
      if (epoch !== this.epoch || tab.url !== result.url) throw failure('DOCUMENT_CHANGED');
      this.refs = new Map(result.refs.map(ref => [ref, true])); this.snapshotId = result.snapshotId;
      this.document = {documentId: result.documentId, url: result.url};this.viewport={...result.viewport};
      return {snapshot_id: result.snapshotId, url: result.url.slice(0, 4096), title: result.title,
        visible_text:result.visible_text||'',snapshot: result.snapshot || '- generic "Empty document"', viewport: result.viewport};
    }
    async groundAction(action) {
      if(this.nativeInput===true){this.validate(action);return this.localAdapter().ground(action);}
      await this.attach();this.validate(action);
      if(!['browser_click','browser_type'].includes(action.tool))return null;
      await this.verifyDocument();
      const result=await this.inject({operation:'ground',expected:{...this.document,snapshotId:this.snapshotId},allowNewContext:true,action:{tool:action.tool,arguments:action.arguments}});
      return result.grounding;
    }
    async executeNative(action,expected) {
      if(globalThis.BrowserAgentNative)return this.localAdapter().execute(action);
      const target={tabId:this.tabId};let dispatched=false;
      const bounded=async promise=>{let timer;try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(failure('NATIVE_INPUT_TIMEOUT',dispatched)),10000);})]);}finally{clearTimeout(timer);}};
      try {
        // The same CDP session spans observation, grounding and input.
        // Reattaching after a screenshot would move the viewport under visual coordinates.
        await this.ensureNativeSession();
        const send=(method,params)=>bounded(chrome.debugger.sendCommand(target,method,params));
        await this.verifyDocument();
        const visual=action.tool==='browser_visual_click';
        if(visual&&(!this.visualPoint||this.visualPoint.action_id!==action.action_id||this.visualPoint.snapshot_id!==action.observation_id))throw failure('GROUNDING_NOT_VERIFIED');
        if(visual)await this.inject({operation:'native_visual_prepare',expected,point:this.visualPoint});
        const prepared=['browser_scroll','browser_visual_click'].includes(action.tool)?null:await this.inject({operation:'native_prepare',expected,allowNewContext:this.allowNewContext===true,action:{tool:action.tool,arguments:action.arguments}});
        const key=async value=>{const codes={Enter:13,Escape:27,Space:32,ArrowDown:40,ArrowUp:38,ArrowLeft:37,ArrowRight:39};const data={key:value==='Space'?' ':value,code:value,windowsVirtualKeyCode:codes[value],...(value==='Enter'?{text:'\r'}:{})};dispatched=true;await send('Input.dispatchKeyEvent',{type:'keyDown',...data});await send('Input.dispatchKeyEvent',{type:'keyUp',...data,text:undefined});};
        if(action.tool==='browser_click'||visual){
          const {x,y}=visual?this.visualPoint:prepared.grounding.point;dispatched=true;
          await send('Input.dispatchMouseEvent',{type:'mousePressed',x,y,button:'left',clickCount:1});
          await send('Input.dispatchMouseEvent',{type:'mouseReleased',x,y,button:'left',clickCount:1});
        }else if(action.tool==='browser_type'){
          dispatched=true;await send('Input.insertText',{text:action.arguments.text});if(action.arguments.submit)await key('Enter');
        }else if(action.tool==='browser_press_key')await key(action.arguments.key);
        else {dispatched=true;await send('Input.dispatchMouseEvent',{type:'mouseWheel',x:Math.max(1,Math.floor(this.viewport.width/2)),y:Math.max(1,Math.floor(this.viewport.height/2)),deltaX:0,deltaY:action.arguments.pixels*(action.arguments.direction==='up'?-1:1)});}
        return {ok:true,synthetic:false,method:'cdp_input',dispatch_only:true,effect_verified:false,...(prepared?.downloadIntent?{downloadIntent:prepared.downloadIntent}:{})};
      }catch(error){throw failure(error.code||'NATIVE_INPUT_FAILED',dispatched);}
      finally {this.visualPoint=null;this.invalidate();}
    }
    async execute(action) {
      await this.attach(); this.validate(action);
      if(this.allowBlankStart===true&&!['browser_navigate','browser_snapshot','browser_wait_for'].includes(action.tool))throw failure('BLANK_NAVIGATION_REQUIRED');
      if (action.tool === 'browser_snapshot') return;
      if (action.tool === 'browser_wait_for') {
        // 模型偶尔给出超范围/缺失的 time：钳到合法区间而不是拒绝整条动作——
        // 等待动作本身无副作用，拒绝后暂停任务代价远大于多等/少等几秒。
        const raw=Number(action.arguments.time);
        const time=Number.isFinite(raw)?Math.min(5,Math.max(0.5,raw)):2;
        await new Promise(resolve => setTimeout(resolve, time * 1000));
        await this.guard(); return;
      }
      await this.verifyDocument();
      const expected = {...this.document, snapshotId: this.snapshotId};
      if (action.tool === 'browser_navigate') {
        const destination = new URL(action.arguments.url);
        if (!allows(this.allowed,destination.href)) throw failure('ORIGIN_NOT_ALLOWED');
        const tab = await this.guard();
        if (tab.url !== expected.url) throw failure('DOCUMENT_CHANGED');
        this.invalidate();
        try { await chrome.tabs.update(this.tabId, {url: destination.href});this.check();this.allowBlankStart=false; }
        catch (_) { throw failure('NAVIGATION_FAILED', true); }
        return;
      }
      if(this.nativeInput===true)return this.executeNative(action,expected);
      if(action.tool==='browser_scroll'){
        await chrome.scripting.executeScript({target:{tabId:this.tabId},func:(dy)=>window.scrollBy({top:dy,behavior:'instant'}),args:[action.arguments.pixels*(action.arguments.direction==='up'?-1:1)]});this.invalidate();return {ok:true,method:'dom_scroll'};
      }
      const result = await this.inject({operation: 'execute', expected, allowNewContext: this.allowNewContext === true, action: {tool: action.tool, arguments: action.arguments}});
      // Ref set is single-use after mutation. Fresh observation is mandatory.
      this.invalidate();
      return result;
    }
  }

  function canReobserve(code,dispatched,permissionMode,attempts=0){
    // NATIVE_INPUT_TIMEOUT 在未派发时（如幂等的滚轮被钳回 dispatched=false）属于可重试；
    // INPUT_DISABLED/INPUT_NOT_FOCUSED 即使已派发也只是焦点问题，重观察无风险。
    // GROUNDING_NOT_VERIFIED 也属于「还没派发、重新看一眼就能继续」：定位模型没确认
    // 当前目标时，正确动作是重新观察再决策，不是把任务停成 waiting_user 等人来点继续。
    return (dispatched===false||['INPUT_DISABLED','INPUT_NOT_FOCUSED','NATIVE_INPUT_TIMEOUT'].includes(code)) && permissionMode==='auto' && attempts<3 &&
      ['GROUNDING_NOT_VERIFIED','GROUNDING_REJECTED','GROUNDING_SERVICE_UNAVAILABLE','LAYOUT_CHANGED','STALE_SNAPSHOT','STALE_OBSERVATION','STALE_REF','STALE_COORDINATE','STALE_VIEWPORT','COORDINATE_UNVERIFIED','DOCUMENT_CHANGED','TARGET_MISSING','TARGET_UNAVAILABLE','TARGET_OBSCURED','TARGET_DISABLED','HIDDEN_TARGET','OCCLUDED_TARGET','INPUT_DISABLED','INPUT_NOT_FOCUSED','NATIVE_INPUT_TIMEOUT'].includes(code);
  }
  globalThis.BrowserAgentExecutor = {Executor, schemas, capabilities: Object.keys(schemas), origin, origins, allows, canReobserve};
})();
