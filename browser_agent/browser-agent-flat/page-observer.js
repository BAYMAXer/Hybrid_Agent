// Private browser capabilities adapted from the user extension; public B contract stays unchanged.
(() => {
'use strict';
/** Fixed, extension-owned code executed only in Chrome's ISOLATED world.
 * No server-provided script, selector, expression or function is evaluated.
 */
function pageBridge(operation, args = {}) {
  // Chrome resolves an injected function that throws with result:null. Preserve
  // the structured error inside the isolated call instead of losing it in IPC.
  // Ordinary direct callers keep the original return/throw contract.
  if (args.__yaeroEnvelope === true) {
    const input = {...args}; delete input.__yaeroEnvelope;
    try { return {bridge: 'yaero.v1', ok: true, value: pageBridge(operation, input)}; }
    catch (error) {
      const code = String(error?.code || error?.message || '').match(/\b([A-Z][A-Z_]{2,})(?::|$)/)?.[1] || 'PAGE_BRIDGE_FAILED';
      return {bridge: 'yaero.v1', ok: false, error: {code, detail:String(error?.browserAgentDetail || '').slice(0, 200)}};
    }
  }
  const key = '__yaero_agent_isolated_state_v1__';
  let state = globalThis[key];
  if (!state || state.document !== document || state.coordinateGuardVersion !== 1) {
    state?.observer?.disconnect();
    state = {document, token:typeof crypto.randomUUID==='function'?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''), revision: 0, nodes: new Map(), observationId: null, coordinateGuardVersion: 1};
    const overlayNode = node => {
      for (let current = node.nodeType === 1 ? node : node.parentElement || node.host;
        current; current = current.parentElement || current.getRootNode?.().host) {
        if (current.matches?.('[data-browser-agent-overlay]')) return true;
      }
      return false;
    };
    state.observer = new MutationObserver(changes => {
      if (state.overlayHideDepth) {
        // A progress card can mount while a screenshot or input is in flight.
        // Hide new hosts too, including pages whose CSP rejects inline stylesheets.
        for (const element of document.querySelectorAll('[data-browser-agent-overlay]')) {
          if (!state.hiddenOverlays.has(element)) state.hiddenOverlays.set(element, [element.style.getPropertyValue('visibility'), element.style.getPropertyPriority('visibility')]);
          if (element.style.visibility !== 'hidden' || element.style.getPropertyPriority('visibility') !== 'important') element.style.setProperty('visibility', 'hidden', 'important');
        }
      }
      if (changes.some(change => !overlayNode(change.target) &&
          !(change.type === 'childList' && [...change.addedNodes, ...change.removedNodes].length &&
            [...change.addedNodes, ...change.removedNodes].every(overlayNode)))) state.revision += 1;
      // An existing transparent element can become the top hit by DOM reordering
      // without changing its pixels or rectangle. Track moved element roots;
      // unrelated text/child-list changes never invalidate the whole page.
      if (state.coordinateMoved) for (const change of changes) {
        if (change.type !== 'childList' || overlayNode(change.target)) continue;
        for (const node of [...change.addedNodes, ...change.removedNodes]) {
          if (node.nodeType === 1 && !overlayNode(node)) state.coordinateMoved.add(node);
        }
      }
    });
    state.observer.observe(document, {childList: true, subtree: true, attributes: true, characterData: true});
    globalThis[key] = state;
  }
  const clean = (value, max = 240) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, max);
  const sensitive = element => Boolean(element && (
    element.matches?.('input[type="password"],input[autocomplete="current-password"],input[autocomplete="new-password"],input[autocomplete="one-time-code"],input[autocomplete^="cc-"]') ||
    /pass(?:word|wd)?|secret|token|credential|api.?key|otp|one.time|验证码|密码|口令|密钥|身份证|银行卡|credit.?card/i.test(
      [element.getAttribute?.('name'), element.getAttribute?.('autocomplete'), element.getAttribute?.('aria-label'), element.id].join(' '))
  ));
  const active = () => {
    let element = document.activeElement;
    while (element?.shadowRoot?.activeElement) element = element.shadowRoot.activeElement;
    return element;
  };
  const viewport = () => ({width: innerWidth, height: innerHeight, dpr: devicePixelRatio,
    scroll_x: scrollX, scroll_y: scrollY, scale: visualViewport?.scale || 1});
  const metadata = () => ({document_token: state.token, revision: state.revision, url: location.href,
    title: document.title, viewport: viewport(), ready: document.readyState, platform: navigator.platform});
  const role = element => element.getAttribute('role') || ({A: 'link', BUTTON: 'button', INPUT: ({checkbox: 'checkbox', radio: 'radio', range: 'slider', button: 'button', submit: 'button'}[element.type] || 'textbox'), TEXTAREA: 'textbox', SELECT: 'combobox', SUMMARY: 'button'}[element.tagName]) || (element.isContentEditable ? 'textbox' : 'generic');
  const iconName = element => {
    const icons = Array.from(element.querySelectorAll('svg,img')).slice(0, 3);
    for (const icon of icons) {
      const label = icon.getAttribute('aria-label') || icon.getAttribute('title') || icon.getAttribute('alt') || icon.querySelector('title')?.textContent;
      if (label?.trim()) return clean(label);
    }
    const hints = [element.getAttribute('class'), element.getAttribute('href'),
      ...icons.flatMap(icon => [icon.getAttribute('class'),
      ...Array.from(icon.querySelectorAll('use')).slice(0, 4).map(use => use.getAttribute('href') || use.getAttribute('xlink:href'))])].filter(Boolean).join(' ');
    if (/download|下载|xiazai|\bdown\b|export|save|cloud-download/i.test(hints)) return '下载（图标）';
    if (/preview|预览|yulan|chakan|\beye\b|\blook\b|\bbrowse\b|(?:^|[\s_#-])view(?:$|[\s_-])/i.test(hints)) return '预览（图标）';
    return '';
  };
  const name = element => {
    const labelled = (element.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .map(id => document.getElementById(id)?.textContent || '').join(' ');
    return clean(element.getAttribute('aria-label') || labelled || Array.from(element.labels || []).map(label => label.innerText).join(' ') ||
      element.getAttribute('alt') || element.getAttribute('title') || element.getAttribute('data-tooltip') || element.getAttribute('data-tooltip-content') || element.getAttribute('placeholder') ||
      (['INPUT', 'TEXTAREA', 'SELECT'].includes(element.tagName) ?
        (['button', 'submit', 'reset'].includes(element.type) ? element.value : '') : element.innerText) || iconName(element) || element.getAttribute('name') || element.id);
  };
  const labelControl = element => element?.tagName === 'LABEL' && element.control?.isConnected && element.control.ownerDocument === document ? element.control : null;
  const choiceControl = element => { const control = labelControl(element); return control?.tagName === 'INPUT' && ['checkbox', 'radio'].includes(control.type) ? control : null; };
  const semantics = element => { const control = choiceControl(element); return control && !visible(control) ? control : element; };
  const info = element => {
    const semantic = semantics(element), control = labelControl(element);
    return {role: role(semantic), name: name(element), sensitive: sensitive(element) || sensitive(control),
      readonly: Boolean(element.readOnly || element.getAttribute('aria-readonly') === 'true'),
      disabled: Boolean(element.disabled || element.matches(':disabled') || element.getAttribute('aria-disabled') === 'true' || control?.disabled || control?.matches(':disabled') || control?.getAttribute('aria-disabled') === 'true')};
  };
  const rectOf = element => {
    const rect = element.getBoundingClientRect();
    return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
  };
  const visible = element => {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    for (let current = element; current; current = current.parentElement || current.getRootNode?.().host) {
      const style = getComputedStyle(current);
      if (current.matches('[hidden],[inert],[aria-hidden="true"],[data-browser-agent-overlay]') ||
          ['hidden', 'collapse'].includes(style.visibility) || style.display === 'none' || Number(style.opacity) === 0) return false;
    }
    return true;
  };
  const composedContains = (parent, child) => {
    for (let node = child; node; node = node.parentElement || node.getRootNode?.().host) if (parent === node) return true;
    return false;
  };
  const composedParent = element => element.parentElement || element.getRootNode?.().host || null;
  const coordinateText = element => ['BODY', 'HTML'].includes(element.tagName) ? '' :
    clean(Array.from(element.childNodes).filter(node => node.nodeType === 3).map(node => node.textContent).join(' '), 1000);
  const coordinateSignature = element => {
    const style = getComputedStyle(element);
    // This is private hit-test evidence, never serialized into model context.
    // Do not include innerText: changing a clock elsewhere inside body/main is
    // unrelated to the target. The executor separately compares target pixels.
    const attributes = ['id', 'name', 'role', 'type', 'href', 'target', 'download', 'for', 'form', 'formaction', 'formmethod', 'formtarget',
      'contenteditable', 'tabindex', 'disabled', 'readonly', 'hidden', 'inert', 'autocomplete', 'src',
      'aria-disabled', 'aria-checked', 'aria-selected', 'aria-expanded', 'aria-label', 'aria-labelledby', 'aria-haspopup', 'aria-hidden', 'onclick'];
    return JSON.stringify([
      element.tagName, ...attributes.map(attribute => element.getAttribute(attribute)),
      Boolean(element.disabled || element.matches(':disabled')), Boolean(element.readOnly), Boolean(element.isContentEditable),
      'checked' in element ? element.checked : null, 'selected' in element ? element.selected : null,
      'value' in element && !sensitive(element) ? String(element.value) : null,
      element.matches('a[href],button,input,textarea,select,summary,[role="button"],[role="link"],[role="menuitem"],[role="option"],[role="tab"]') ? name(element) : null,
      typeof element.href === 'string' ? element.href : null,
      element.form ? [element.form.action, element.form.method, element.form.target] : null,
      labelControl(element) ? [labelControl(element).type, labelControl(element).id, labelControl(element).checked, labelControl(element).disabled, labelControl(element).matches(':disabled'), sensitive(labelControl(element))] : null,
      ...['display', 'visibility', 'pointerEvents', 'position', 'zIndex', 'transform', 'opacity', 'clipPath', 'overflowX', 'overflowY', 'filter']
        .map(property => style[property]),
    ]);
  };
  const deepHit = (x, y) => {
    let element = document.elementFromPoint(x, y);
    const seen = new Set();
    while (element?.shadowRoot?.elementFromPoint && !seen.has(element)) {
      seen.add(element);
      const inner = element.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === element) break;
      element = inner;
    }
    return element;
  };
  const activeModal = () => Array.from(document.querySelectorAll('dialog[open],[role="dialog"][aria-modal="true"]')).filter(visible).at(-1) || null;
  const inViewport = element => {
    const r = element.getBoundingClientRect();
    return visible(element) && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  };
  const visibleText = root => {
    if (!root) return '';
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const lines = []; let count = 0, size = 0;
    while (walker.nextNode() && ++count < 16000 && size < 16000) {
      const node = walker.currentNode, parent = node.parentElement, value = clean(node.textContent, 2000);
      if (!value || !parent || parent.closest('script,style,noscript,input,textarea,select,[contenteditable],[data-browser-agent-overlay]') || !visible(parent)) continue;
      const range = document.createRange(); range.selectNodeContents(node);
      if (!Array.from(range.getClientRects()).some(r => r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth)) continue;
      lines.push(value); size += value.length;
    }
    return lines.join('\n').slice(0, 16000);
  };
  const readiness = () => {
    const masks = Array.from(document.querySelectorAll('.el-loading-mask,.ant-spin-spinning,[aria-busy="true"],[role="progressbar"]'));
    const blockingMask = masks.some(element => {
      if (!inViewport(element) || element.closest('header,footer,nav,button,[role="button"]')) return false;
      const r = element.getBoundingClientRect(); return r.width * r.height >= 10000 && r.width >= 100 && r.height >= 40;
    });
    const loadingText = Array.from(document.body?.querySelectorAll('*') || []).slice(0, 6000).some(element =>
      !element.childElementCount && inViewport(element) && !element.closest('header,footer,nav,button,[role="button"]') &&
      /^(?:加载中[.。…\s]*|loading[.\s…]*)$/i.test(clean(element.textContent)));
    return {loading: document.readyState === 'loading' || blockingMask || loadingText,
      reason: blockingMask ? 'visible_loading_overlay' : loadingText ? 'visible_loading_text' : document.readyState === 'loading' ? 'document_loading' : 'no_loading_signal'};
  };
  const check = () => {
    if (args.document_token !== state.token || args.observation_id !== state.observationId || args.url !== location.href) throw new Error('STALE_OBSERVATION: 页面已变化，请重新观察');
  };
  if (operation === 'meta') return metadata();
  if (operation === 'overlay_visibility') {
    if (args.hidden) {
      state.overlayHideDepth = (state.overlayHideDepth || 0) + 1;
      state.hiddenOverlays ||= new Map();
      if (!state.overlayStyle?.isConnected) {
        state.overlayStyle = document.createElement('style');
        state.overlayStyle.setAttribute('data-browser-agent-overlay', 'visibility-guard');
        state.overlayStyle.textContent = '[data-browser-agent-overlay]{visibility:hidden!important;pointer-events:none!important}';
        document.documentElement.append(state.overlayStyle);
      }
      for (const element of document.querySelectorAll('[data-browser-agent-overlay]')) {
        if (!state.hiddenOverlays.has(element)) state.hiddenOverlays.set(element, [element.style.getPropertyValue('visibility'), element.style.getPropertyPriority('visibility')]);
        element.style.setProperty('visibility', 'hidden', 'important');
      }
    } else {
      state.overlayHideDepth = Math.max(0, (state.overlayHideDepth || 0) - 1);
      if (state.overlayHideDepth) return {ok: true};
      for (const [element, [value, priority]] of state.hiddenOverlays || []) {
        if (value) element.style.setProperty('visibility', value, priority); else element.style.removeProperty('visibility');
      }
      state.hiddenOverlays = null;
      state.overlayStyle?.remove(); state.overlayStyle = null;
    }
    return {ok: true};
  }
  if (operation === 'readiness') return {...metadata(), ...readiness()};
  if (operation === 'observe') {
    state.observationId = args.observation_id;
    state.nodes = new Map();
    state.coordinateNodes = new Map();
    state.coordinateAncestors = new Map();
    state.coordinateMoved = new WeakSet();
    const nodes = [];
    let total = 0;
    const modal = activeModal();
    const roots = [modal || document];
    let seen = 0;
    while (roots.length && seen < 15000) {
      const root = roots.shift();
      // Document observers do not cross shadow boundaries. Observe discovered
      // open roots too so transparent in-root reordering cannot evade hit checks.
      if (root.nodeType === 11) state.observer.observe(root, {childList: true, subtree: true, attributes: true, characterData: true});
      for (const element of [...(root.nodeType === 1 ? [root] : []), ...root.querySelectorAll('*')]) {
        if (++seen > 15000) break;
        if (element.shadowRoot) roots.push(element.shadowRoot);
        if (inViewport(element)) {
          state.coordinateNodes.set(element, {rect: rectOf(element), text: coordinateText(element)});
          for (let ancestor = element; ancestor && !state.coordinateAncestors.has(ancestor); ancestor = composedParent(ancestor)) {
            state.coordinateAncestors.set(ancestor, {parent: composedParent(ancestor), control: labelControl(ancestor), signature: coordinateSignature(ancestor)});
          }
        }
        const clickable = element.hasAttribute('onclick') || (getComputedStyle(element).cursor === 'pointer' &&
          (!element.parentElement || getComputedStyle(element.parentElement).cursor !== 'pointer'));
        if ((!element.matches('a[href],button,input:not([type="hidden"]),textarea,select,summary,[role],[contenteditable="true"],[tabindex]') && !clickable && !(choiceControl(element) && !visible(choiceControl(element)))) || !visible(element)) continue;
        total += 1;
        if (nodes.length >= 500) continue;
        const ref = `n${nodes.length + 1}`;
        const identity = info(element);
        state.nodes.set(ref, {element, identity, control: labelControl(element), controlChecked: choiceControl(element)?.checked});
        const node = {ref, ...identity, rect: rectOf(element), in_viewport: inViewport(element)};
        const semantic = semantics(element);
        if ('value' in semantic) node.value = identity.sensitive ? '[REDACTED]' : clean(semantic.value, 500);
        if ('checked' in semantic) node.checked = Boolean(semantic.checked);
        if ('selected' in semantic) node.selected = Boolean(semantic.selected);
        for (const field of ['checked', 'selected', 'expanded']) {
          const value = semantic.getAttribute(`aria-${field}`);
          if (value === 'true' || value === 'false') node[field] = value === 'true';
          else if (value === 'mixed') delete node[field];
        }
        node.focused = active() === semantic;
        if (element.tagName === 'SELECT') node.options = Array.from(element.options).slice(0, 100).map(option => ({value: option.value, label: clean(option.text), selected: option.selected}));
        if (element.tagName === 'A') node.href = element.href;
        nodes.push(node);
      }
    }
    const text = visibleText(modal || document.body), page_readiness = readiness();
    return {...metadata(), ready: page_readiness.loading ? 'loading' : document.readyState, page_readiness,
      nodes, text, visible_text: text, modal_active: Boolean(modal), truncated: total > nodes.length || seen > 15000 || text.length >= 16000,
      node_count: total, capabilities: {dom_frames: 'top_level_and_open_shadow_roots', iframe_actions: 'visual_click_only', password_input: false}};
  }
  if (operation === 'verify') {
    check();
    return metadata();
  }
  if (operation === 'native_action_guard' || operation === 'native_attention') {
    check();
    let element=args.ref?state.nodes.get(args.ref)?.element:
      Number.isFinite(args.x)&&Number.isFinite(args.y)?deepHit(args.x,args.y):state.nativeAttention;
    const surface = element;
    let label = element; while(label && label.tagName !== 'LABEL') label = composedParent(label);
    const control = labelControl(label);
    if(control)element=control;
    if (operation === 'native_attention' && args.mode === 'remember') {
      if (!element?.isConnected || sensitive(element)) throw new Error('ATTENTION_TARGET_MISSING');
      state.nativeAttention=element;
      return {ok:true};
    }
    const isVisual = Number.isFinite(args.x) && Number.isFinite(args.y) && !args.ref;
    if (!isVisual && (!element?.isConnected || element.ownerDocument!==document || !visible(operation === 'native_action_guard' ? surface : element))) throw new Error('ATTENTION_TARGET_MISSING');
    if (sensitive(element) || sensitive(surface)) throw new Error('PROTECTED_INPUT');
    if (element.disabled || element.matches(':disabled') || element.getAttribute('aria-disabled') === 'true' || surface.getAttribute('aria-disabled') === 'true') throw new Error('TARGET_DISABLED');
    if (operation === 'native_attention') {
      const focused=active();
      if (!focused || !(focused===element || composedContains(element,focused))) throw new Error('ATTENTION_TARGET_CHANGED');
    }
    const rejectOrigin=(value,why)=>{const error=new Error('ORIGIN_NOT_ALLOWED');error.browserAgentDetail='href='+String(value).slice(0,160)+' '+why;return error;};
    const allowed=value=>{let parsed;try{parsed=new URL(value,document.baseURI);}catch{throw rejectOrigin(value,'unparsable');}
      // javascript: 伪链接不产生页面跳转（附件下载按钮常用这种写法），交给页面脚本执行，不算越权。
      if(parsed.protocol==='javascript:')return parsed.href;
      // blob: 是页面内生成的下载链接（附件常用），协议虽是 blob，但 origin 仍指向真实站点：
      // 只按 origin 判定，避免把同站 blob 附件误判成"越权地址"而在点击前就拒掉。
      const protocolOk=['http:','https:'].includes(parsed.protocol)||(parsed.protocol==='blob:'&&!!parsed.origin&&parsed.origin!=='null');
      if(!protocolOk||parsed.username||parsed.password||!Array.isArray(args.allowed)||
        !(args.allowed.includes('*')||args.allowed.includes(parsed.origin)))throw rejectOrigin(value,'protocol='+parsed.protocol+' origin='+parsed.origin+' allowed='+JSON.stringify(args.allowed||null).slice(0,80));
      return parsed.href;};
    let link=null;for(let item=element;item;item=composedParent(item))if(item.matches?.('a[href],area[href]')){link=item;break;}
    let downloadIntent;
    if(link){const url=allowed(link.href),target=(link.getAttribute('target')||document.querySelector('base[target]')?.getAttribute('target')||'').toLowerCase();
      if(target&&target!=='_self'&&!(target==='_blank'&&args.allowNewContext===true))throw new Error('NEW_CONTEXT_UNSUPPORTED');
      if(link.hasAttribute('download'))downloadIntent={url,filename:(link.getAttribute('download')||'').slice(0,1000)};}
    const form=element.form||element.closest?.('form');
    // 只有“这次动作会提交表单”才需要校验 form 的 action/target：
    // 单纯往输入框填值不会提交，也不该因为表单 target=_blank 被判成“要开新窗口”。
    const formSubmits=args.submitIntent!==false;
    if(form&&formSubmits){allowed(element.getAttribute('formaction')||form.action||location.href);
      const target=(element.getAttribute('formtarget')||form.target||'').toLowerCase();
      if(target&&target!=='_self'&&!(target==='_blank'&&args.allowNewContext===true))throw new Error('NEW_CONTEXT_UNSUPPORTED');}
    return {ok:true,...(downloadIntent?{downloadIntent}:{})};
  }
  if (operation === 'coordinate_guard') {
    check();
    const {x, y} = args;
    if (![x, y].every(Number.isFinite) || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) throw new Error('STALE_COORDINATE: 坐标已超出当前视口');
    const element = deepHit(x, y);
    const rect = element ? rectOf(element) : {x, y, width: 1, height: 1};
    const current = element ? info(element) : {role: 'generic', name: '', disabled: false, sensitive: false};
    let requiresVisualGuard = !element || (current.role === 'generic' && !clean(element.innerText || ''));
    for (let ancestor = element; ancestor && !requiresVisualGuard; ancestor = composedParent(ancestor)) {
      requiresVisualGuard = ['CANVAS', 'IFRAME', 'SVG', 'IMG', 'OBJECT', 'EMBED', 'VIDEO'].includes(ancestor.tagName?.toUpperCase()) ||
        ancestor.tagName?.includes('-') || (ancestor.tagName === 'INPUT' && ancestor.type === 'image') ||
        getComputedStyle(ancestor).backgroundImage !== 'none';
    }
    return {x, y, rect, ...current, requiresVisualGuard};
  }
  if (operation === 'target') {
    check();
    const entry = state.nodes.get(args.ref);
    if (!entry?.element?.isConnected) throw new Error('STALE_REF: 元素已失效');
    const element = entry.element;
    if (entry.control !== labelControl(element)) throw new Error('STALE_REF: 标签关联控件已变化');
    if (entry.controlChecked !== choiceControl(element)?.checked) throw new Error('STALE_REF: 标签关联控件选择状态已变化');
    const current = info(element);
    if (current.role !== entry.identity.role || current.name !== entry.identity.name || current.disabled) throw new Error('STALE_REF: 元素身份或可用状态已变化');
    if (!visible(element)) throw new Error('HIDDEN_TARGET: 目标不可见');
    const modal = activeModal();
    if (modal && !composedContains(modal, element)) throw new Error('OCCLUDED_TARGET: 请先处理当前模态对话框');
    if (args.scroll) element.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    const rect = rectOf(element);
    const candidates = [];
    const add = r => {
      const left = Math.max(0, r.left), right = Math.min(innerWidth, r.right);
      const top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom);
      if (right > left && bottom > top && candidates.length < 32) candidates.push({x: (left + right) / 2, y: (top + bottom) / 2});
    };
    // A multiline link or partly occluded button can have a safe text rectangle
    // even when the center of its bounding box is covered or in empty space.
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let checked = 0;
    while (walker.nextNode() && ++checked < 100 && candidates.length < 24) {
      const node = walker.currentNode;
      if (!clean(node.textContent) || !visible(node.parentElement)) continue;
      const range = document.createRange(); range.selectNodeContents(node);
      for (const r of range.getClientRects()) add(r);
    }
    for (const r of element.getClientRects()) add(r);
    for (const point of candidates) {
      let hit = document.elementFromPoint(point.x, point.y);
      while (hit?.shadowRoot?.elementFromPoint) {
        const inner = hit.shadowRoot.elementFromPoint(point.x, point.y);
        if (!inner || inner === hit) break;
        hit = inner;
      }
      if (hit && composedContains(element, hit)) return {...point, rect, ...current};
    }
    throw new Error('OCCLUDED_TARGET: 目标被遮挡或在视口外');
  }
  if (operation === 'input_guard') {
    check();
    let element = active();
    let before = String(element?.isContentEditable ? element.textContent : element?.value ?? '').trim();
    // 打字：按 ref 用 JS 直接聚焦并全选目标（与原版 native_prepare 一致，不靠物理点击）
    if (args.ref) {
      let target = state.nodes.get(args.ref)?.element;
      if (target?.isConnected && target.ownerDocument === document) {
        // 目标本身不是可编辑控件时，找内部嵌套的 input/textarea/contenteditable（自定义搜索框常见）
        if (!(target.matches?.('input,textarea') || target.isContentEditable)) {
          const nested = target.querySelector?.('input,textarea,[contenteditable="true"]');
          if (nested) target = nested;
        }
        if (target.matches?.('input,textarea') || target.isContentEditable) {
          try {
            target.focus({preventScroll: true});
            // 清空之前先记住原值：后面的 dateLike 判定要靠它（清空之后值就空了，看不出是不是日期框）
            before = String(target.value ?? target.textContent ?? '').trim();
            // 显式清空，确保后续 insertText 是「替换」而不是「追加」（select 对部分自定义组件不生效）。
            // clear:false 表示模型明确要在现有内容上续写（例如搜索框追加筛选词），此时保留原值。
            if (args.clear !== false) {
              if (target.tagName === 'INPUT' && !['checkbox','radio','file','range','color','button','submit','reset','image','hidden'].includes(target.type)) {
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(target, '');
                target.dispatchEvent(new Event('input', {bubbles: true}));
              } else if (target.tagName === 'TEXTAREA') {
                Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(target, '');
                target.dispatchEvent(new Event('input', {bubbles: true}));
              } else if (target.isContentEditable) {
                target.textContent = '';
              }
            }
            target.select?.();
          } catch {}
          element = active();
          state.lastTyped = {ref: args.ref, element: target};
        }
      }
    }
    if (element?.tagName === 'IFRAME') throw new Error('IFRAME_INPUT_UNSUPPORTED: 请手动输入 iframe 内的内容');
    if (sensitive(element)) throw new Error('SENSITIVE_INPUT: 密码和验证码请手动输入');
    if (!element || (!element.matches('input,textarea') && !element.isContentEditable) ||
      (element.tagName === 'INPUT' && ['file', 'checkbox', 'radio', 'button', 'submit', 'reset', 'image', 'range', 'color', 'hidden'].includes(element.type))) throw new Error('INPUT_NOT_FOCUSED: 当前没有可输入控件');
    if (element.disabled || element.readOnly) throw new Error('INPUT_DISABLED: 控件不可编辑');
    // dateLike：日期/时间选择器（Element Plus el-date-editor、antd picker 等）把输入文本放在
    // 组件内部的 userInput 里，只有回车/失焦/面板选中才会写回模型值；仅派发 input+change
    // 只改显示文本，提交时用的还是旧值（现象：日期看着对，创建却报「不能预约过去时间」）。
    // 上层据此在输入后补一次真实回车，让组件收下值。关键：用 before（清空前的原值）判断，
    // 只看当前值会永远是空串，日期框就会被漏判（这是上一版 auto_commit 没触发的直接原因）。
    const current = String(element.isContentEditable ? element.textContent : element.value ?? '').trim();
    const traits = [element.getAttribute?.('placeholder'), element.getAttribute?.('aria-label'), element.getAttribute?.('name'), element.getAttribute?.('id'), element.className, element.type].filter(Boolean).join(' ');
    const looksMoment = value => /^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$/.test(value) || /^\d{1,2}:\d{2}(?::\d{2})?$/.test(value);
    const dateLike = Boolean(
      element.closest?.('[class*="date-editor"],[class*="datepicker"],[class*="date-picker"],[class*="timepicker"],[class*="time-picker"],[class*="el-date"],[class*="el-time"],[class*="ant-picker"],[class*="picker-panel"]') ||
      ['date', 'time', 'datetime-local', 'month', 'week'].includes(String(element.type || '').toLowerCase()) ||
      /日期|时间|date|time/i.test(traits) ||
      looksMoment(before) || looksMoment(current));
    return {platform: navigator.platform, role: role(element), value: current, before, dateLike};
  }
  if (operation === 'press_guard') {
    check();
    const element = active();
    if (element?.tagName === 'IFRAME' || sensitive(element)) throw new Error('SENSITIVE_INPUT: 密码、验证码及 iframe 输入请手动操作');
    return {platform: navigator.platform};
  }
  // 输入收尾：CDP 的 Input.insertText 只改 DOM 文本，受控组件（Element/Ant 等）常在下一帧
  // 用模型里的旧值把 input.value 覆盖回去，于是出现「框里显示对、提交的是旧值」——
  // 典型症状就是「日期明明填了明天，创建却提示不能预约过去时间」。
  // 这里在输入后立刻核对 DOM 值，不一致就整值重写，并补发 input + change 让组件收下新值。
  if (operation === 'type_settle') {
    check();
    const wanted = String(args.text ?? '');
    const append = args.mode === 'append';
    const editable = element => Boolean(element?.isConnected && element.ownerDocument === document &&
      (element.matches?.('input,textarea') || element.isContentEditable));
    let element = args.ref ? state.nodes.get(args.ref)?.element : null;
    if (!editable(element)) element = state.lastTyped?.element;
    if (!editable(element)) element = active();
    if (!editable(element)) return {applied: false, corrected: false, value: null, reason: 'INPUT_NOT_FOCUSED'};
    const disabled = element.tagName === 'INPUT' && ['file','checkbox','radio','button','submit','reset','image','range','color','hidden'].includes(element.type);
    if (disabled) return {applied: false, corrected: false, value: null, reason: 'INPUT_NOT_EDITABLE'};
    const read = () => element.isContentEditable ? (element.textContent || '') : String(element.value ?? '');
    const write = value => {
      if (element.isContentEditable) element.textContent = value;
      else if (element.tagName === 'TEXTAREA') Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(element, value);
      else Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(element, value);
      element.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
    };
    const current = read();
    // append 模式（clear:false / browser_insert_text）只在文本确实没进去时才补写，避免把中间插入的结果改成尾部拼接。
    const expected = append ? (current.includes(wanted) ? current : current + wanted) : wanted;
    let corrected = false;
    if (current !== expected) { write(expected); corrected = true; }
    // 显式 change：日期/时间选择器只有在 change 时才解析 userInput 并写回组件模型。
    element.dispatchEvent(new Event('change', {bubbles: true}));
    let value = read();
    if (value !== expected) { write(expected); value = read(); corrected = true; }
    state.lastTyped = {ref: args.ref, element};
    return {applied: true, corrected, value: String(value ?? ''), expected, mode: append ? 'append' : 'replace', ref: args.ref ?? null};
  }
  // 只读回读：用于输入提交后确认组件没有把值回填成旧值（不写、不派发事件）。
  if (operation === 'type_state') {
    check();
    const usable = element => Boolean(element?.isConnected && element.ownerDocument === document &&
      (element.matches?.('input,textarea') || element.isContentEditable));
    let element = args.ref ? state.nodes.get(args.ref)?.element : null;
    if (!usable(element)) element = state.lastTyped?.element;
    if (!usable(element)) element = active();
    if (!usable(element)) return {value: null, editable: false};
    const value = element.isContentEditable ? (element.textContent || '') : String(element.value ?? '');
    return {value, editable: true, focused: document.activeElement === element};
  }
  if (operation === 'select') {
    check();
    const entry = state.nodes.get(args.ref);
    const element = entry?.element;
    if (!element?.isConnected || element.tagName !== 'SELECT' || element.disabled) throw new Error('SELECT_INVALID: 需要有效的原生下拉框');
    if (info(element).name !== entry.identity.name) throw new Error('STALE_REF: 下拉框身份已变化');
    if (!Array.from(element.options).some(option => option.value === args.value && !option.disabled)) throw new Error('OPTION_MISSING: 下拉选项不存在或不可用');
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set;
    setter.call(element, args.value);
    element.dispatchEvent(new Event('input', {bubbles: true}));
    element.dispatchEvent(new Event('change', {bubbles: true}));
    return {value: element.value};
  }
  throw new Error('不支持的本地页面操作');
}

globalThis.BrowserAgentPageObserver={pageBridge};
})();
