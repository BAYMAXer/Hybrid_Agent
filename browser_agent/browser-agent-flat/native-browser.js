/* Local browser capability adapter. The colleague Executor/BrowserService and
 * snake_case action contract remain public; remote DOM compatibility stays in
 * executor.js. No task scheduler, model client or download event collector here. */
(() => {
  'use strict';
  const keyNames={Enter:['Enter',13],Tab:['Tab',9],Escape:['Escape',27],Backspace:['Backspace',8],Delete:['Delete',46],
    ArrowLeft:['ArrowLeft',37],ArrowUp:['ArrowUp',38],ArrowRight:['ArrowRight',39],ArrowDown:['ArrowDown',40],
    Home:['Home',36],End:['End',35],PageUp:['PageUp',33],PageDown:['PageDown',34],Space:['Space',32]};
  function parseKey(value){
    if(typeof value!=='string'||value.length>40)throw Error('UNSUPPORTED_KEY');
    const parts=value.split('+');let name=parts.pop(),modifiers=0;
    for(const part of parts){const flag={ctrl:2,control:2,meta:4,cmd:4,command:4,shift:8}[part.toLowerCase()];if(!flag||(modifiers&flag))throw Error('UNSUPPORTED_KEY');modifiers|=flag;}
    if(modifiers&6){if(modifiers===2&&['s','S'].includes(name))return {key:'s',code:'KeyS',windowsVirtualKeyCode:83,modifiers};if(!['a','A'].includes(name)||![2,4].includes(modifiers))throw Error('UNSUPPORTED_KEY');return {key:'a',code:'KeyA',windowsVirtualKeyCode:65,modifiers};}
    if(keyNames[name])return {key:name==='Space'?' ':name,code:keyNames[name][0],windowsVirtualKeyCode:keyNames[name][1],modifiers};
    if(/^[a-z0-9]$/i.test(name)&&!modifiers)return {key:name,code:/[0-9]/.test(name)?`Digit${name}`:`Key${name.toUpperCase()}`,windowsVirtualKeyCode:name.toUpperCase().charCodeAt(0),modifiers:0};
    throw Error('UNSUPPORTED_KEY');
  }
  const quote=value=>JSON.stringify(String(value??'').slice(0,2000));
  function snapshotText(nodes){return nodes.map(node=>`- ${node.role||'generic'} ${quote(node.name)} [ref=${node.ref}]`+
    ['value','href'].filter(key=>node[key]!==undefined).map(key=>` ${key}=${quote(node[key])}`).join('')+
    ['checked','selected','expanded','disabled','readonly','focused','in_viewport'].filter(key=>typeof node[key]==='boolean').map(key=>` ${key}=${node[key]}`).join('')).join('\n').slice(0,30000);}
  const codeOf=error=>error?.code||String(error?.message||'NATIVE_INPUT_FAILED').match(/\b([A-Z][A-Z_]{2,})(?::|$)/)?.[1]||'NATIVE_INPUT_FAILED';
  class NativeBrowserAdapter{
    constructor(owner){this.owner=owner;this.observation=null;this.authorizedTabs=new Set();}
    invalidate(){this.observation=null;}
    args(){const o=this.observation;return {observation_id:o?.observation_id,document_token:o?.document_token,url:o?.url};}
    async bridge(operation,args={}){
      const tab=await this.owner.guard();
      const wireArgs={...args,__yaeroEnvelope:true};
      let result;
      try{if(tab.url==='about:blank'&&this.owner.allowBlankStart===true){
        if(!['observe','meta','verify','readiness','overlay_visibility'].includes(operation))throw Error('BLANK_NAVIGATION_REQUIRED');
        await this.owner.ensureNativeSession();
        const tree=await this.send('Page.getFrameTree');
        const world=await this.send('Page.createIsolatedWorld',{frameId:tree.frameTree.frame.id,worldName:'yaero-controlled-blank'});
        const evaluated=await this.send('Runtime.callFunctionOn',{executionContextId:world.executionContextId,functionDeclaration:BrowserAgentPageObserver.pageBridge.toString(),arguments:[{value:operation},{value:wireArgs}],returnByValue:true});
        if(evaluated.exceptionDetails)throw Error('INVALID_SCRIPT_RESULT');result=[{frameId:0,result:evaluated.result?.value}];
      }else result=await chrome.scripting.executeScript({target:{tabId:this.owner.tabId,frameIds:[0]},world:'ISOLATED',
        func:BrowserAgentPageObserver.pageBridge,args:[operation,wireArgs]});}
      catch(error){const msg=String(error?.message||'');const code=/cannot access|chrome:\/\/|denied|\u65e0\u6cd5|\u62d2\u7edd|\u6ca1\u6709\u6743\u9650/i.test(msg)?'SCRIPT_INJECTION_DENIED':codeOf(error);throw Object.assign(Error(code),{code,dispatched:false,phase:'page_bridge',bridge_operation:operation});}
      this.owner.check();const frame=result?.find(item=>item.frameId===0);
      const envelope=frame?.result;
      if(!envelope||envelope.bridge!=='yaero.v1'||typeof envelope.ok!=='boolean'||envelope.ok&&(envelope.value===null||envelope.value===undefined||typeof envelope.value!=='object'))throw Object.assign(Error('INVALID_SCRIPT_RESULT'),{code:'INVALID_SCRIPT_RESULT',dispatched:false,phase:'page_bridge',bridge_operation:operation});
      if(!envelope.ok){const code=/^[A-Z][A-Z_]{2,}$/.test(envelope.error?.code||'')?envelope.error.code:'PAGE_BRIDGE_FAILED';const pageDetail=String(envelope.error?.detail||'').slice(0,200);throw Object.assign(Error(code+(pageDetail?': '+pageDetail:'')),{code,dispatched:false,phase:'page_bridge',bridge_operation:operation});}
      return envelope.value;
    }
    async send(method,params={}){
      await this.owner.guard();
      for(let attempt=0;attempt<2;attempt++){
        let timer;
        try{
          const result=await Promise.race([chrome.debugger.sendCommand({tabId:this.owner.tabId},method,params),
            new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(Error('NATIVE_INPUT_TIMEOUT'),{code:'NATIVE_INPUT_TIMEOUT'})),12000);})]);
          this.owner.check();return result;
        }catch(error){
          // 调试器会话可能静默失效（页面崩溃/被外部 attach）：重挂一次再重试，避免整个任务暂停
          if(error?.code!=='NATIVE_INPUT_TIMEOUT'||attempt>0)throw error;
          // 轻量重挂：不动当前观测（避免 invalidate 后调用方读到已失效的 observation）
          this.owner.nativeAttached=false;
          try{await chrome.debugger.detach({tabId:this.owner.tabId});}catch(_){}
          await this.owner.ensureNativeSession();
          await this.owner.guard();
        }finally{clearTimeout(timer);}
      }
    }
    /** Skill 脚本专用：在页面里执行 JS 表达式，返回 CDP 的 result（含 type/value），供 page 垫片用。 */
    async evaluate(expression,{timeoutMs=60000}={}){
      await this.owner.ensureNativeSession();
      let timer;
      try{
        const result=await Promise.race([chrome.debugger.sendCommand({tabId:this.owner.tabId},'Runtime.evaluate',{expression:String(expression||''),returnByValue:true,awaitPromise:true}),
          new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(Error('SKILL_EVAL_TIMEOUT'),{code:'SKILL_EVAL_TIMEOUT'})),timeoutMs);})]);
        this.owner.check();
        if(result.exceptionDetails)throw Object.assign(Error('SKILL_EVAL_FAILED: '+(result.exceptionDetails.exception?.description||result.exceptionDetails.text||'页面脚本异常')),{code:'SKILL_EVAL_FAILED'});
        if(result.result?.subtype==='error')throw Object.assign(Error('SKILL_EVAL_FAILED: '+(result.result.description||'页面脚本异常')),{code:'SKILL_EVAL_FAILED'});
        return result.result||{type:'undefined'};
      }finally{clearTimeout(timer);}
    }
    /** 输入后强制「落值」：CDP insertText 之后核对并重写 DOM 值，避免受控组件把旧值覆盖回去
     *  （现象：输入框显示新值，提交时用的却是旧日期/旧时间）。mode='append' 对应 clear:false。
     *  每次写入后隔 200ms 再只读回读一次，确保不是「刚写完就被组件回填」。 */
    async settleType(ref,text,mode){
      const wanted=String(text??'');
      let last=null,corrected=false;
      for(let attempt=0;attempt<3;attempt++){
        try{last=await this.bridge('type_settle',{...this.args(),...(ref?{ref}:{}),text:wanted,mode:mode==='append'?'append':'replace'});}
        catch(_){return {value:null,corrected:false,mismatch:false,skipped:true};}
        corrected=corrected||last?.corrected===true;
        if(!last||last.applied===false)break;
        await new Promise(resolve=>setTimeout(resolve,200));
        let confirmed=null;
        try{confirmed=await this.bridge('type_state',{...this.args(),...(ref?{ref}:{})});}
        catch(_){return {value:last.value,corrected,mismatch:false,skipped:true};}
        const settled=String(confirmed?.value??'');
        if(settled===String(last.expected??wanted))return {value:settled,corrected,mismatch:false};
        // 组件把值回填成旧值：再写一次，最多三轮
      }
      return {value:last?.value??null,corrected,mismatch:true};
    }
    async observe(){
      await this.owner.ensureNativeSession();const epoch=this.owner.epoch;
      const id=crypto.randomUUID(),snapshot=await this.bridge('observe',{observation_id:id}),o={...snapshot,observation_id:id};
      const tab=await this.owner.guard();
      // 必须带 code：后台的瞬时观察重试是按 error.code 判断的，只给 message（旧写法）会被当成
      // 未知错误直接暂停任务。dispatched=false 表示这次只是读取，没有派发任何网页动作。
      if(epoch!==this.owner.epoch||tab.url!==o.url)throw Object.assign(Error('DOCUMENT_CHANGED'),{code:'DOCUMENT_CHANGED',dispatched:false});
      if(o.viewport.scale!==1)throw Object.assign(Error('PINCH_ZOOM_UNSUPPORTED'),{code:'PINCH_ZOOM_UNSUPPORTED',dispatched:false});
      this.observation=o;this.owner.snapshotId=id;this.owner.refs=new Map(o.nodes.map(node=>[node.ref,true]));
      this.owner.document={documentId:o.document_token,url:o.url};this.owner.viewport={...o.viewport,device_pixel_ratio:o.viewport.dpr};
      this.authorizedTabs.add(tab.id);
      const task_tabs=[];for(const id of this.owner.taskTabIds||this.authorizedTabs){
        let known;try{known=await chrome.tabs.get(id);}catch{continue;}this.owner.check();
        if(known.windowId===tab.windowId&&(BrowserAgentExecutor.allows(this.owner.allowed,known.url)||(known.id===tab.id&&known.url==='about:blank'&&this.owner.allowBlankStart===true)))task_tabs.push({tab_id:known.id,url:known.url,title:known.title||'',current:known.id===tab.id});
      }
      return {...o,snapshot_id:id,document_id:o.document_token,tab_id:tab.id,window_id:tab.windowId,
        snapshot:snapshotText(o.nodes),visible_text:o.text||'',viewport:this.owner.viewport,task_tabs};
    }
    async verify(){
      if(!this.observation||this.owner.snapshotId!==this.observation.observation_id)throw Object.assign(Error('STALE_SNAPSHOT'),{code:'STALE_SNAPSHOT',dispatched:false});
      return this.bridge('verify',this.args());
    }
    async rawScreenshot(viewport){
      await this.owner.ensureNativeSession();await this.bridge('overlay_visibility',{hidden:true});
      let response;
      try{response=await this.send('Page.captureScreenshot',{format:'png',fromSurface:true,captureBeyondViewport:false});}
      finally{await this.bridge('overlay_visibility',{hidden:false}).catch(()=>{});}
      if(typeof response?.data!=='string'||response.data.length>16000000)throw Error('INVALID_CAPTURE');
      const bytes=Uint8Array.from(atob(response.data),ch=>ch.charCodeAt(0));
      if(bytes.length<24)throw Error('INVALID_CAPTURE');const header=new DataView(bytes.buffer);
      if(header.getUint32(0)!==0x89504e47)throw Error('INVALID_CAPTURE');
      const width=header.getUint32(16),height=header.getUint32(20);
      if(width===viewport.width&&height===viewport.height)return `data:image/png;base64,${response.data}`;
      if(width*height>40000000||viewport.width*viewport.height>20000000)throw Error('IMAGE_TOO_LARGE');
      const bitmap=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
      try{const canvas=new OffscreenCanvas(viewport.width,viewport.height);canvas.getContext('2d').drawImage(bitmap,0,0,viewport.width,viewport.height);
        const data=new Uint8Array(await(await canvas.convertToBlob({type:'image/png'})).arrayBuffer());let binary='';
        for(let i=0;i<data.length;i+=8192)binary+=String.fromCharCode(...data.subarray(i,i+8192));
        if(data.length*4/3>16000000)throw Error('IMAGE_TOO_LARGE');return `data:image/png;base64,${btoa(binary)}`;
      }finally{bitmap.close();}
    }
    async capture(observation,{waitForPdf=false,shouldContinue=()=>true,onProgress=()=>{},deadlineAt=Infinity}={}){
      const check=()=>{this.owner.check();if(!shouldContinue())throw Error('CAPTURE_DISARMED');};
      check();if(observation.snapshot_id!==this.owner.snapshotId||observation.url!==this.observation?.url)throw Error('PAGE_CHANGED');
      // 视口抖动（下拉动画/自动滚动）会让截图与观察视口不一致：以最新视口重试，最多 3 次
      for(let staleRetries=0;;staleRetries++){
        try{
          await this.verify();let data=await this.rawScreenshot(this.observation.viewport);check();
          if(waitForPdf&&/\.pdf(?:[?#]|$)|\/pdf\//i.test(observation.url)){
            const deadline=Math.min(deadlineAt,Date.now()+10000);let ready=await this.owner.pdfFrameReady(data);
            while(!ready&&Date.now()<deadline){check();onProgress({status:'loading',kind:'pdf'});await new Promise(resolve=>setTimeout(resolve,Math.min(800,Math.max(0,deadline-Date.now()))));
              check();await this.verify();data=await this.rawScreenshot(this.observation.viewport);ready=await this.owner.pdfFrameReady(data);}
            if(!ready)onProgress({status:'timeout',kind:'pdf'});
          }
          const current=await this.verify(),expected=this.observation.viewport;
          if(['width','height','dpr','scale','scroll_x','scroll_y'].some(key=>current.viewport[key]!==expected[key]))throw Error('STALE_VIEWPORT');
          check();this.observation.screenshot=data;
          return {mime_type:'image/png',data_base64:data.split(',')[1]};
        }catch(error){
          const code=codeOf(error);
          if(code==='STALE_VIEWPORT'&&staleRetries<3){await new Promise(resolve=>setTimeout(resolve,250));continue;}
          throw error;
        }
      }
    }
    async coordinate(point,{image=true}={}){
      const check=async()=>{const current=await this.verify(),expected=this.observation.viewport;
        if(['width','height','dpr','scale','scroll_x','scroll_y'].some(key=>current.viewport[key]!==expected[key]))throw Error('STALE_VIEWPORT');
        return this.bridge('coordinate_guard',{...this.args(),x:point.x,y:point.y});};
      return check();
    }
    async point(action){
      if(action.tool.startsWith('browser_visual_')){
        const p=this.owner.visualPoint;if(!p||p.action_id!==action.action_id||p.snapshot_id!==action.observation_id)throw Error('GROUNDING_NOT_VERIFIED');
        return {...await this.coordinate(p),x:p.x,y:p.y,coordinate:true};
      }
      if(!action.arguments.target)return null;
      return this.bridge('target',{...this.args(),ref:action.arguments.target,scroll:true});
    }
    async ground(action){
      try{
      await this.verify();const p=await this.point(action);if(!p)return null;
      const guarded=await this.bridge('native_action_guard',{...this.args(),ref:action.arguments.target,
        allowed:this.owner.allowed,allowNewContext:true,
        submitIntent:action.tool==='browser_type'?(action.arguments?.submit===true):true});
      return {method:'dom_hit_test',snapshot_id:this.owner.snapshotId,target_ref:action.arguments.target,tool:action.tool,
        point:{x:p.x,y:p.y},selected_rect:p.rect,hit_rect:p.rect,viewport:this.owner.viewport,
        ...(guarded.downloadIntent?{download_intent:guarded.downloadIntent}:{})};
      }catch(error){const code=codeOf(error);const raw=String(error?.message||'');const tail=raw.startsWith(code+':')?raw.slice(code.length):'';throw Object.assign(Error(code+tail),{code,dispatched:false,phase:'grounding',...(error.bridge_operation?{bridge_operation:error.bridge_operation}:{})});}
    }
    async execute(action){
      let dispatched=false,phase='prepare',dispatchPhase='none';const args=action.arguments;
      const input=async(method,params)=>{dispatched=true;dispatchPhase=params?.type||method;return this.send(method,params);};
      const key=async value=>{const info=parseKey(value);await input('Input.dispatchKeyEvent',{type:'rawKeyDown',...info});
        if(!info.modifiers&&(info.key.length===1||info.key==='Enter'))await input('Input.dispatchKeyEvent',{type:'char',...info,text:info.key==='Enter'?'\r':info.key,unmodifiedText:info.key==='Enter'?'\r':info.key});
        await input('Input.dispatchKeyEvent',{type:'keyUp',...info});};
      try{
        await this.owner.ensureNativeSession();await this.verify();let detail={};
        if(['browser_click','browser_visual_click','browser_visual_double_click','browser_visual_hover','browser_visual_type','browser_double_click','browser_hover','browser_type','browser_select'].includes(action.tool)){
          phase='locate';
          const p=await this.point(action);if(!p)throw Error('TARGET_MISSING');
          const typing=['browser_type','browser_visual_type'].includes(action.tool),hovering=['browser_hover','browser_visual_hover'].includes(action.tool);
          if(typing&&p.sensitive)throw Error('PROTECTED_INPUT');
          const guardArgs={...this.args(),...(action.tool.startsWith('browser_visual_')?{x:p.x,y:p.y}:{ref:args.target}),allowed:this.owner.allowed,allowNewContext:this.owner.allowNewContext===true,
            submitIntent:typing?(args.submit===true):true};
          phase='pre_input_guard';const guarded=await this.bridge('native_action_guard',guardArgs);
          if(guarded.downloadIntent)detail.downloadIntent=guarded.downloadIntent;
          if(action.tool==='browser_select'){
            dispatched=true;dispatchPhase='select';detail=await this.bridge('select',{...this.args(),ref:args.target,value:args.value});
          }else{
            phase='pointer_move';
            await input('Input.dispatchMouseEvent',{type:'mouseMoved',x:p.x,y:p.y});
            if(!hovering){
              phase='post_hover_guard';
              if(p.coordinate)await this.coordinate(p,{image:p.requiresVisualGuard===true});
              else{const fresh=await this.bridge('target',{...this.args(),ref:args.target,scroll:false});
                if(Math.abs(fresh.x-p.x)>.5||Math.abs(fresh.y-p.y)>.5)throw Error('LAYOUT_CHANGED');}
              await this.bridge('native_action_guard',guardArgs);
              phase='pointer_click';
              if(!typing){for(let i=1;i<=(['browser_double_click','browser_visual_double_click'].includes(action.tool)?2:1);i++){
                await input('Input.dispatchMouseEvent',{type:'mousePressed',x:p.x,y:p.y,button:'left',clickCount:i});
                await input('Input.dispatchMouseEvent',{type:'mouseReleased',x:p.x,y:p.y,button:'left',clickCount:i});}}
              if(typing){
                let guard=null;
                try{ guard=await this.bridge('input_guard',{...this.args(),ref:args.target,clear:args.clear!==false}); }
                catch(error){
                  if(codeOf(error)!=='INPUT_NOT_FOCUSED')throw error;
                  // 自定义搜索框常见：ref 指向包装层/按钮，直接 insertText 没有焦点。
                  // 自动补救：先真点一下目标让它聚焦，再用「当前焦点元素」重试一次校验，
                  // 省掉模型“点一下→再输一次”的两轮往返（16:37 搜索框卡了约 2 分钟就是这个）。
                  await input('Input.dispatchMouseEvent',{type:'mousePressed',x:p.x,y:p.y,button:'left',clickCount:1});
                  await input('Input.dispatchMouseEvent',{type:'mouseReleased',x:p.x,y:p.y,button:'left',clickCount:1});
                  await new Promise(r=>setTimeout(r,120));
                  guard=await this.bridge('input_guard',{...this.args(),clear:args.clear!==false});
                  detail.focus_fallback='click_then_active';
                }
                await input('Input.insertText',{text:args.text});
                // 日期/时间选择器只认回车（或失焦）来解析 userInput；不补这一次回车，
                // 输入框会显示新日期而组件内部仍是旧值，提交时报「不能预约过去时间」。
                const autoCommit=args.submit!==true&&guard?.dateLike===true;
                if(args.submit===true||autoCommit)await key('Enter');
                if(autoCommit)detail.auto_commit='enter';
                const settled=await this.settleType(args.target,args.text,args.clear===false?'append':'replace');
                detail.typed_value=settled.value;detail.value_corrected=settled.corrected;detail.value_mismatch=settled.mismatch;
              }else await this.bridge('native_attention',{...guardArgs,mode:'remember'}).catch(()=>{});
            }
            detail={...detail,x:p.x,y:p.y};
          }
        }else if(action.tool==='browser_insert_text'){
          const guard=await this.bridge('input_guard',{...this.args(),clear:args.clear!==false});
          await input('Input.insertText',{text:args.text});
          const autoCommit=args.submit!==true&&guard?.dateLike===true;
          if(args.submit===true||autoCommit)await key('Enter');
          if(autoCommit)detail.auto_commit='enter';
          const settled=await this.settleType(undefined,args.text,args.clear===true?'replace':'append');
          detail.typed_value=settled.value;detail.value_corrected=settled.corrected;detail.value_mismatch=settled.mismatch;
        }else if(action.tool==='browser_press_key'){
          await this.bridge('press_guard',this.args());await key(args.key);
        }else if(action.tool==='browser_scroll'){
          const v=this.observation.viewport,p=args.target?await this.point(action):{x:v.width/2,y:v.height/2};
          const horizontal=['left','right'].includes(args.direction),amount=args.pixels*(['up','left'].includes(args.direction)?-1:1);
          // 滚轮是幂等动作（多滚/少滚一屏无破坏性）。虚拟滚动列表（ITSC 搜索结果等）
          // 的 wheel 处理器同步重渲染会让 CDP ack 迟迟不返回，但事件本身已派发进
          // 渲染进程队列：2.5 秒竞速后按已派发处理，不把任务拖进 NATIVE_INPUT_TIMEOUT
          // 恢复循环（连续 3 次恢复后会被迫暂停）。
          try{await Promise.race([
            input('Input.dispatchMouseEvent',{type:'mouseWheel',x:p.x,y:p.y,deltaX:horizontal?amount:0,deltaY:horizontal?0:amount}),
            new Promise(resolve=>setTimeout(()=>resolve('WHEEL_ACK_SLOW'),2500))]);}
          catch(scrollError){dispatched=false;throw scrollError;}
        }else if(['browser_back','browser_forward','browser_reload'].includes(action.tool)){
          if(action.tool==='browser_reload'){dispatched=true;await chrome.tabs.reload(this.owner.tabId);this.owner.check();}
          else{const history=await this.send('Page.getNavigationHistory'),entry=history.entries[history.currentIndex+(action.tool==='browser_back'?-1:1)];
            if(!entry)throw Error('NO_HISTORY_ENTRY');if(!BrowserAgentExecutor.allows(this.owner.allowed,entry.url))throw Error('ORIGIN_NOT_ALLOWED');
            dispatched=true;await this.send('Page.navigateToHistoryEntry',{entryId:entry.id});}
        }else if(action.tool==='browser_new_tab'){
          if(!BrowserAgentExecutor.allows(this.owner.allowed,args.url))throw Error('ORIGIN_NOT_ALLOWED');
          const current=await this.owner.guard();dispatched=true;const created=await chrome.tabs.create({url:args.url,windowId:current.windowId,active:false});this.owner.check();
          this.authorizedTabs.add(created.id);this.owner.taskTabIds?.add(created.id);detail={follow_tab_id:created.id,created_tab_id:created.id,source_tab_id:current.id};
        }else if(['browser_switch_tab','browser_close_tab'].includes(action.tool)){
          const authorized=this.owner.taskTabIds||this.authorizedTabs;
          if(!authorized.has(args.tab_id))throw Error('TAB_NOT_AUTHORIZED');
          const current=await this.owner.guard(),target=await chrome.tabs.get(args.tab_id);this.owner.check();
          if(current.windowId!==target.windowId||!BrowserAgentExecutor.allows(this.owner.allowed,target.url))throw Error('TAB_NOT_AUTHORIZED');
          if(action.tool==='browser_switch_tab')detail={follow_tab_id:args.tab_id,source_tab_id:current.id};
          else{if(authorized.size<2)throw Error('LAST_TASK_TAB');let next=current.id;
            if(args.tab_id===current.id){next=[...authorized].find(id=>id!==args.tab_id);const candidate=await chrome.tabs.get(next);this.owner.check();if(candidate.windowId!==current.windowId||!BrowserAgentExecutor.allows(this.owner.allowed,candidate.url))throw Error('TAB_NOT_AUTHORIZED');}
            dispatched=true;await chrome.tabs.remove(args.tab_id);this.owner.check();authorized.delete(args.tab_id);detail={closed_tab_id:args.tab_id,follow_tab_id:next,source_tab_id:current.id};}
        }else throw Error('UNSUPPORTED_ACTION');
        return {ok:true,executed:true,synthetic:false,method:'cdp_input',dispatch_only:true,effect_verified:false,...detail};
      }catch(error){
        // pointer_move 阶段只发过 mouseMoved（悬停移动，无副作用）。此时目标复查失败
        // （遮挡/位移/失效）意味着真正的 click/type 从未发出，必须按「未派发」上报，
        // 否则会把无风险的遮挡误判成 uncertain，直接把任务暂停（T1 弹层场景的根因）。
        const effective=dispatched&&dispatchPhase!=='mouseMoved';
        throw Object.assign(Error(codeOf(error)),{code:codeOf(error),dispatched:effective,phase,dispatch_phase:dispatchPhase,...(error.bridge_operation?{bridge_operation:error.bridge_operation}:{})});
      }
      finally{this.owner.visualPoint=null;this.owner.invalidate();}
    }
  }
  globalThis.BrowserAgentNative={NativeBrowserAdapter,parseKey,snapshotText};
})();
