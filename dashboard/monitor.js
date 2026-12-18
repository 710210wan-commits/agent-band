'use strict';
const $=id=>document.getElementById(id);
const key=location.hash.slice(1)||sessionStorage.getItem('watch');
if(key)sessionStorage.setItem('watch',key);
history.replaceState(null,'','/');
const stages={preview:'任务预览',design:'架构建议',run:'实现与测试',retry:'失败任务重派',verify:'隔离验证',review:'候选审查',diff:'差异审查',apply:'补丁写回',research:'独立调研'};
const states={busy:'进行中',done:'已完成',empty:'无差异',stale:'已失联',blocked:'已阻止',cancelled:'已取消',incomplete:'未完成',
  queued:'排队中',running:'执行中',ok:'已生成',timeout:'超时',exhausted:'额度耗尽',unavailable:'不可用',failed:'失败'};
const warnings=new Set(['stale','blocked','incomplete','cancelled','failed','timeout','unavailable','exhausted']);
function el(tag,text,cls){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  if(cls)node.className=cls;
  return node;
}
function badge(state,mock=false){
  const tone=warnings.has(state)?'warn':mock?'':state==='ok'?'done':state==='running'?'busy':state;
  return el('span',states[state],'badge '+tone);
}
function timeOf(seconds){
  const d=new Date(seconds*1000);
  return (d.toDateString()===new Date().toDateString()?'':(d.getMonth()+1)+'/'+d.getDate()+' ')+d.toTimeString().slice(0,8);
}
function label(r){
  return (r.mock?'模拟 · ':'')+stages[r.stage]+({dual:' · 双审',trio:' · 三审'}[r.panel]||'');
}
const ref=r=>r.stage==='research'?'调研 '+r.plan:'项目 '+r.project+(r.plan?'  /  计划 '+r.plan:'');
function duration(r){
  const n=Math.max(0,Math.floor((r.state==='busy'?Date.now()/1000:r.updated)-r.started));
  return (n>=60?Math.floor(n/60)+' 分 ':'')+n%60+' 秒';
}
function focusRow(r){
  const a=el('article'), head=el('div',undefined,'heading');
  head.append(el('strong',label(r)),badge(r.state,r.mock));
  a.append(head,el('p',ref(r)+' · '+duration(r)));
  if(r.jobs.length){
    const count=r.jobs.filter(j=>j[2]==='ok').length;
    const research=r.stage==='research';
    const bar=el('progress');bar.max=r.jobs.length;bar.value=count;bar.setAttribute('aria-label',research?'调研进度':'候选文件生成进度');
    a.append(bar,el('small',research?'已返回 '+count+' / '+r.jobs.length+' 项结果':'已生成 '+count+' / '+r.jobs.length+' 个候选文件'));
    for(const [role,worker,status] of r.jobs){
      const line=el('div',undefined,'role');
      const [kind,id]=worker.split('-');
      const who=({codex:'Codex',kimi:'Kimi Code',gemini:'Gemini',openai:'OpenAI 兼容',ollama:'Ollama',qwen:'Qwen',
        deepseek:'DeepSeek',ext:'外接模型'}[kind]||'待分配')+(id?' · '+id:'');
      const state=r.state!=='busy'&&['queued','running'].includes(status)?'incomplete':status;
      const label={impl:'代码实现',test:'编写测试',search:'搜索资料',read:'核对原文',challenge:'反向质疑',synthesis:'汇总结论'}[role];
      const mark=badge(state);if(research&&state==='ok')mark.textContent='已返回';
      line.append(el('span',label),el('b',who),mark);a.append(line);
    }
  }
  return a;
}
function render(rows){
  const live=rows.filter(r=>r.state==='busy'), past=rows.filter(r=>r.state!=='busy');
  $('current').replaceChildren(el('h2',live.length?'正在执行 · '+live.length:rows.length?'最近阶段':'等待协作'));
  if(!rows.length)$('current').append(el('p','在原 Agent 中提出多模型开发或交叉审查需求，任务启动后会自动显示。','empty'));
  for(const r of live.length?live:past.slice(0,1))$('current').append(focusRow(r));
  $('recent').replaceChildren();
  for(const r of past.slice(0,12)){
    const row=el('div',undefined,'entry'), detail=el('div');
    detail.append(el('b',label(r)),el('small',ref(r)+' · '+duration(r).replaceAll(' ','\u00a0')));
    row.append(el('time',timeOf(r.updated)),detail,badge(r.state,r.mock));$('recent').append(row);
  }
  if(!past.length)$('recent').append(el('p','暂无已结束的阶段。','empty'));
  const alerts=[],notified=new Set(live.filter(r=>r.plan).map(r=>r.project+'/'+r.plan));
  for(const r of past){
    const key=r.project+'/'+r.plan;
    if(r.plan&&notified.has(key))continue;
    if(r.plan)notified.add(key);
    let text=warnings.has(r.state)?'请回原 Agent 查看原因。':r.mock?'仅为模拟结果，不计入正式审查。':
      r.state==='done'?({run:'候选补丁已生成。',retry:'重派已返回，请查看验证进度。',verify:'隔离验证通过。',review:'请在原会话查看审查结论。',diff:'请在原会话查看审查结论。',research:'请在原会话核对来源。',apply:'已写回获准的补丁。'})[r.stage]:null;
    if(!text)continue;
    const line=el('div',undefined,'alert');
    line.append(el('time',timeOf(r.updated)+' · '+r.project),el('strong',label(r)+' · '+states[r.state],warnings.has(r.state)?'led':''),el('p',text));
    alerts.push(line);if(alerts.length===5)break;
  }
  $('notices').replaceChildren(...(alerts.length?alerts:[el('p','有新的结果或异常时会显示在这里。','empty')]));
  document.title=(live.length?'执行中 · ':warnings.has(past[0]?.state)?'需要关注 · ':'')+'Agent Band · 协作进度';
}
let last='';
async function tick(){
  try{
    const res=await fetch('/api/activity',{cache:'no-store',credentials:'omit',headers:{'X-Band-Key':key},signal:AbortSignal.timeout(5000)});
    if(!res.ok)throw Error();
    const rows=await res.json(), value=JSON.stringify(rows);
    if(last!==value||rows.some(r=>r.state==='busy'))render(rows);
    last=value;
    $('online').className='';$('online').textContent='实时同步';
    $('stamp').textContent='更新于 '+timeOf(Date.now()/1000);
  }catch{
    $('online').className='lost';$('online').textContent='已断开';
    $('stamp').textContent='同步已停止，请重新打开监视器。';
    $('current').replaceChildren(el('h2','当前进度未知'));last='';
    document.title='已断开 · Agent Band';
  }
  setTimeout(tick,2000);
}
tick();
