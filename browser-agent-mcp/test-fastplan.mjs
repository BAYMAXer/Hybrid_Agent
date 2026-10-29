// test-fastplan.mjs — 检测器单测：本任务指令 + 边界用例
const s = String;
function detailedInstruction(instruction){
 const t=String(instruction||'');
 if(t.length<40)return false;
 const hasUrl=/https?:\/\//.test(t);
 const actionWords=(t.match(/打开|点击|选择|输入|填写|找到|进入|确认|下载|导出|预定|预订|创建|勾选|提交|发送|设置/g)||[]);
 const hasFields=/(?:主题|会议名?称?|时间|标题|名称|日期|地点|参会|密钥?码?)\s*[：:]\s*\S/.test(t)||/(?:主题|会议名?称?|时间|标题|名称|日期|地点|参会|密钥?码?)[^\n，。]{0,8}[「“]/.test(t)||/^\s*[-*·•]\s+/m.test(t)||/^\s*\d+[.、）)]\s+/m.test(t);
 return hasUrl&&actionWords.length>=2&&hasFields;
}
let pass=0,fail=0;
const check=(n,c)=>{c?pass++:fail++;console.log((c?'PASS':'FAIL')+' - '+n)};
const meeting='打开 https://w3.huawei.com/emeeting/#/ 视频会议预定页面，创建一个视频会议预定。会议主题填写为「GUI Agent」，会议时间设置为明天（2026-10-30）晚上 21:00 到 22:00。请完成预定提交，并确认预定成功。';
check('会议预定任务 → fast', detailedInstruction(meeting)===true);
check('纯模糊指令 → full', detailedInstruction('帮我订个会议室，明天下午，人多一点的地方')===false);
check('无URL → full', detailedInstruction('打开会议预定页面，会议主题：GUI Agent，时间：明天14:00，点击创建提交预定申请单')===false);
check('无字段 → full', detailedInstruction('打开 https://w3.huawei.com/emeeting/#/ 页面，随便订个会议')===false);
check('空/短 → full', detailedInstruction('')===false && detailedInstruction('打开页面')===false);
console.log('\n==== '+pass+'/'+(pass+fail)+' passed ====');
process.exit(fail?1:0);
