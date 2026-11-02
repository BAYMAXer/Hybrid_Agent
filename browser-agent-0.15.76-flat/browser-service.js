/* B owns browser observation and action dispatch here. No model URLs, protocols,
 * credentials or model HTTP requests belong in this module. Low-level DOM/CDP
 * operations remain in executor.js; durable action ledgers stay in background.js.
 */
(() => {
  'use strict';
  const failure=(code,phase,navigationCode)=>Object.assign(Error(code),{captureCode:code,phase,navigationCode});
  class BrowserService extends BrowserAgentExecutor.Executor {
    /** B's observation entry point. The worker may request DOM first to stabilize
     * the page before taking a screenshot; never reuse an old screenshot. */
    async observe({includeScreenshot=false,captureOptions={}}={}) { // 同时拿到截图和DOM
      const observation=await this.snapshot();
      if(includeScreenshot)observation.screenshot=await this.captureScreenshot(observation,captureOptions);
      return observation;
    }
    /** Dispatch only. A successful return is not proof of a successful task.
     * The caller must persist the action boundary before invoking this method. */
    async executeAction(action) {
      return this.execute(action);
    }
    /** Skill 脚本：注入任意 JS 表达式，返回 CDP result（{type,value}）。仅本机原生模式。 */
    async evaluate(expression, opts) {
      if (this.nativeInput !== true) throw Object.assign(Error('技能仅在本机模式可用'), { code: 'SKILL_LOCAL_ONLY' });
      return this.localAdapter().evaluate(expression, opts);
    }
    /** Converts a browser observation to C's image contract without reading or
     * decoding the image. Missing screenshots are explicit, never substituted. */
    toModelImage(observation,{label='current'}={}) {
      const screenshot=observation?.screenshot;
      if(!screenshot)return null;
      const dataUrl=typeof screenshot==='string'?screenshot:screenshot.data_url||screenshot.dataUrl||(screenshot.data_base64?'data:'+screenshot.mime_type+';base64,'+screenshot.data_base64:null);
      if(!dataUrl||!observation.snapshot_id)throw Object.assign(Error('Invalid observation image'),{code:'INVALID_OBSERVATION_IMAGE'});
      return {imageId:observation.snapshot_id+':screenshot',observationId:observation.snapshot_id,label,dataUrl};
    }
    async verifyObservation(observation) {
      if(this.nativeInput===true){if(observation.snapshot_id!==this.snapshotId||observation.url!==this.localAdapter().observation?.url)throw Object.assign(Error('Observation changed'),{safeCode:'DOCUMENT_CHANGED'});return this.localAdapter().verify();}
      const before=await this.guard();
      if(before.url!==observation.url||this.snapshotId!==observation.snapshot_id)throw Object.assign(Error('Observation changed'),{safeCode:'DOCUMENT_CHANGED'});
      await this.verifyDocument();
      const after=await this.guard();
      if(after.url!==observation.url)throw Object.assign(Error('Observation changed'),{safeCode:'DOCUMENT_CHANGED'});
    }
    async isForeground() {
      const target=await chrome.tabs.get(this.tabId),[active]=await chrome.tabs.query({active:true,windowId:target.windowId});
      return active?.id===this.tabId;
    }
    // CDP 兜底截图：只用「已经存在的」调试会话。
    // 绝不在这里 attach/detach —— 那会和执行器的输入会话打架，导致 NATIVE_INPUT_FAILED。
    async cdpCapture() {
      const target={tabId:this.tabId};
      const guard=promise=>Promise.race([promise,new Promise((_,reject)=>setTimeout(()=>reject(Error('cdp_timeout')),3000))]);
      try{
        const r=await guard(chrome.debugger.sendCommand(target,'Page.captureScreenshot',{format:'jpeg',quality:88,fromSurface:true,captureBeyondViewport:false}));
        return r?.data?'data:image/jpeg;base64,'+r.data:null;
      }catch(_){return null;}
    }
    async pdfFrameReady(dataUrl) {
      // Read-only PDF rendering heuristic. No inference or browser action.
      const bitmap=await createImageBitmap(await (await fetch(dataUrl)).blob());
      try {
        const canvas=new OffscreenCanvas(64,64),ctx=canvas.getContext('2d',{willReadFrequently:true});
        ctx.drawImage(bitmap,bitmap.width*.35,bitmap.height*.18,bitmap.width*.55,bitmap.height*.72,0,0,64,64);
        const pixels=ctx.getImageData(0,0,64,64).data;let dark=0,light=0;
        for(let i=0;i<pixels.length;i+=4){const v=(pixels[i]+pixels[i+1]+pixels[i+2])/3;if(v<180)dark++;if(v>230)light++;}
        return dark>16&&light>120;
      }finally{bitmap.close();}
    }
    async captureScreenshot(observation,{waitForPdf=false,shouldContinue=()=>true,onProgress=()=>{},deadlineAt=Infinity}={}) { // 截图
      if(this.nativeInput===true){
        try{return await this.localAdapter().capture(observation,{waitForPdf,shouldContinue,onProgress,deadlineAt});}
        catch(error){throw failure(error.code||String(error.message||'CAPTURE_CHECK_FAILED').split(':')[0],'cdp_capture',error.code);}
      }
      let phase='target_check';
      const reject=code=>{throw failure(code,phase);};
      const check=()=>{this.check();if(!shouldContinue())reject('CAPTURE_DISARMED');};
      try {
        check();const tabId=this.tabId;
        const before=await chrome.tabs.get(tabId);
        // 标签不是该窗口的活动页时，先把它激活再截图：任务标签本来就是我们自己的。
        let [active]=await chrome.tabs.query({active:true,windowId:before.windowId});
        if(active?.id!==tabId){try{await chrome.tabs.update(tabId,{active:true});await new Promise(r=>setTimeout(r,150));}catch(_){}
          [active]=await chrome.tabs.query({active:true,windowId:before.windowId});}
        if(active?.id!==tabId)reject('TARGET_NOT_ACTIVE');
        if(before.url!==observation.url||this.snapshotId!==observation.snapshot_id)reject('PAGE_CHANGED');
        phase='document_before';await this.verifyDocument();check();
        phase='chrome_capture';let image=null;
        // captureVisibleTab 在窗口被遮挡/最小化、或调用频率过高时会「挂住」而不是报错，
        // 直接等它会把 service worker 卡死（连带 getState 超时）。先限时把窗口提到前台。
        // 只 focused 不改 state：把最大化窗口还原成 normal 会破坏用户窗口布局，且截图并不需要。
        try{await Promise.race([chrome.windows.update(before.windowId,{focused:true}),new Promise(r=>setTimeout(r,600))]);}catch(_){}
        try{image=await Promise.race([chrome.tabs.captureVisibleTab(before.windowId,{format:'jpeg',quality:88}),
          new Promise((_,reject)=>setTimeout(()=>reject(Object.assign(Error('capture_timeout'),{name:'TimeoutError'})),3000))]);}
        catch(captureError){
          image=await this.cdpCapture();
          if(!image)throw captureError;
        }
        check();
        if(waitForPdf&&/\.pdf(?:[?#]|$)|\/pdf\//i.test(observation.url)) {
          const deadline=Date.now()+10000;let ready=await this.pdfFrameReady(image);
          while(!ready&&Date.now()<deadline) {
            check();onProgress({status:'loading',kind:'pdf'});
            await new Promise(resolve=>setTimeout(resolve,800));check();
            phase='document_before';await this.verifyDocument();
            if(!await this.isForeground())reject('TARGET_NOT_ACTIVE');
            phase='chrome_capture';
            try{image=await Promise.race([chrome.tabs.captureVisibleTab(before.windowId,{format:'jpeg',quality:88}),
              new Promise((_,reject)=>setTimeout(()=>reject(Object.assign(Error('capture_timeout'),{name:'TimeoutError'})),3000))]);}
            catch(_){image=(await this.cdpCapture())||image;}
            ready=await this.pdfFrameReady(image);
          }
          if(!ready)onProgress({status:'timeout',kind:'pdf'});
        }
        check();phase='target_after';const [after]=await chrome.tabs.query({active:true,windowId:before.windowId});
        if(this.tabId!==tabId||after?.id!==tabId)reject('TARGET_NOT_ACTIVE');
        if(after.url!==observation.url)reject('PAGE_CHANGED');
        phase='document_after';await this.verifyDocument();check();
        phase='image_validate';
        const data=typeof image==='string'&&image.split(',')[1];
        if(!data||!image.startsWith('data:image/jpeg;base64,'))reject('INVALID_CAPTURE');
        if(data.length>1300000)reject('IMAGE_TOO_LARGE');
        return {mime_type:'image/jpeg',data_base64:data};
      }catch(error) {
        let code=error?.captureCode;
        if(!code&&phase==='chrome_capture') {
          const message=String(error?.message||'');
          code=/activeTab|all_urls|permission|not been invoked/i.test(message)?'CAPTURE_PERMISSION':/MAX_CAPTURE|too many|quota/i.test(message)?'CAPTURE_RATE_LIMIT':/disabled|policy|DLP|capture.*not allowed/i.test(message)?'CAPTURE_BLOCKED':'CHROME_CAPTURE_FAILED';
        }
        if(!code)code=phase.startsWith('document_')?'DOCUMENT_CHECK_FAILED':'CAPTURE_CHECK_FAILED';
        throw failure(code,phase,error?.safeCode||error?.code);
      }
    }
  }
  globalThis.BrowserAgentBrowser={BrowserService};
})();
