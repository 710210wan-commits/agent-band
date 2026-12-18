'use strict';
const $ = id => document.getElementById(id);
const names = {codex:'Codex', kimi:'Kimi Code', gemini:'Gemini'};
const key = location.hash.slice(1) || sessionStorage.getItem('band');
if (key) sessionStorage.setItem('band',key);
history.replaceState(null,'','/');
let data=null, info=null, hidden=sessionStorage.getItem('hide')==='yes', due=0, busy=false, stopped=false, failed=false;
const el=(tag,text,cls)=>{
  const e=document.createElement(tag);
  if (text!==undefined) e.textContent=text;
  if (cls) e.className=cls;
  return e;
};
async function request(endpoint, body={}, timeout=32000) {
  if (!key || stopped) throw new Error('offline');
  const r=await fetch('/api/'+endpoint,{method:'POST',cache:'no-store',credentials:'omit',
    headers:{'Content-Type':'application/json','X-Band-Key':key},body:JSON.stringify(body),
    signal:AbortSignal.timeout(timeout)});
  if (!r.ok) {
    const report=await r.json().catch(()=>({}));
    throw new Error(report.error || String(r.status));
  }
  return r.json();
}
function span(minutes) {
  return ({300:'5 小时',10080:'7 天'})[minutes] || (minutes ? minutes+' 分钟':'未知窗口');
}
function left(seconds) {
  if (seconds<60) return '不足 1 分钟';
  const m=Math.floor(seconds/60);
  if (m>=1440) return Math.floor(m/1440)+' 天 '+Math.floor(m%1440/60)+' 小时';
  return (m>=60 ? Math.floor(m/60)+' 小时 ':'')+m%60+' 分钟';
}
function pct(n) {
  if (n===null) return '未知';
  if (hidden) return '•••';
  if (n>0 && n<0.01) return '<0.01%';
  if (n<20 && n>=19.995) return '<20%';
  return n.toFixed(2).replace(/\.00$/,'')+'%';
}
function draw(){
  if(stopped)return;
  const now=Date.now();
  let available=0;
  $('cards').replaceChildren();
  for (const [id,name] of Object.entries(names)){
    const service=data?.[id], rows=service?.windows || [];
    const values=rows.map(w=> Number.isFinite(w.remaining_pct) && Date.parse(w.resets_at)>now ? w.remaining_pct:null);
    const known=values.filter(n=>n!==null), lowest=known.length ? Math.min(...known):null;
    const card=el('article',undefined,id), head=el('div',undefined,'identity');
    const stale=failed || (service && now-Date.parse(service.sampled_at)>Math.max(600000,Number($('period').value)*2000));
    const low=!hidden && lowest!==null && lowest<20;
    let badge=busy&&!data?'读取中':stale?'上次采样':lowest===null?'未知':low?'额度偏低':known.length<rows.length?'部分可用':'已获取';
    head.append(el('span',name[0],'logo'),el('h3',name),el('span',badge,'flag '+(stale||low?'warn':lowest!==null?'ok':'')));
    const hero=el('div',undefined,'big');
    hero.append(el('strong',!data&&busy?'—':pct(lowest)),el('small',known.length>1?'最低剩余':'剩余额度'));
    card.append(head,hero);
    const summary=el('progress',undefined,(low?'low ':'')+'summarybar');
    summary.max=100;summary.value=hidden?0:lowest??0;
    summary.setAttribute('aria-label','最低剩余 '+pct(lowest));card.append(summary);
    if (known.length) available++;
    if (!rows.length) card.append(el('p',!data&&busy?'等待服务返回…':'未取得额度，请检查登录、网络和本机客户端。'));
    rows.forEach((w,i)=>{
      const n=values[i], line=el('div',undefined,'row line');
      line.append(el('span',span(w.minutes)),el('b',pct(n)));
      const bar=el('progress',undefined,!hidden&&n!==null&&n<20?'low':'');
      bar.max=100; bar.value=hidden?0:n??0;
      bar.setAttribute('aria-label',span(w.minutes)+'剩余 '+pct(n));
      const reset=n!==null ? w.resets_at.slice(5,16).replace('T',' ')+' 重置 · '+left((Date.parse(w.resets_at)-now)/1000):
        w.resets_at?'已到重置时间，请刷新':'重置时间未知';
      card.append(line,bar,el('small',reset));
    });
    card.append(el('div',undefined,'gap'));
    const stamp=el('div',undefined,'row stamp');
    stamp.append(el('small',({codex:'Codex Desktop',kimi:'Claude Code',gemini:'Antigravity'})[id]),
      el('small',service?.sampled_at?'采样 '+service.sampled_at.slice(11,19):'尚未采样'));
    card.append(stamp);
    $('cards').append(card);
  }
  $('status').textContent=busy?'正在同步账户额度…':failed?(data?'刷新失败，保留上次采样。':'连接失败，请用启动器重新打开看板。'):
    '已取得 '+available+' / 3 个账户的额度';
}
function schedule(){
  const delay=Number($('period').value);
  due=delay ? Date.now()+delay*1000:0;
}
async function refresh(){
  if(busy || stopped) return;
  busy=true;$('refresh').disabled=true;draw();
  try{data=await request('quota');failed=false}
  catch{failed=true}
  finally{busy=false;if(!stopped){$('refresh').disabled=false;schedule();draw();
    if(info&&!$('profiles').hidden)simulateProfiles();
    if(info&&!$('research').hidden)researchChanged();
    if(typeof found!=='undefined'&&found&&!detecting&&!$('setup').hidden)drawSetup();
  }}
}
const roles=['architect','impl','test','panel','mode'];
const descriptions=['根据额度和任务量调度','实现与测试均交给 Kimi','Kimi 实现，Gemini 测试','反向分工，三席深审'];
let picking='',sending=false;
const defaultsNote='保存后用于后续开发，预设本身不授予发送权限。';
function draft(){
  return {roles:Object.fromEntries(roles.map(k=>[k,$(k).value])),
          models:{kimi:$('kimi').value,gemini:$('gemini').value}};
}
function dirty(){
  if(!info || !picking)return false;
  const t=draft(), saved=info.teams[picking];
  return roles.some(k=>saved.roles[k]!==t.roles[k]) ||
    Object.keys(t.models).some(k=>saved.models[k]!==t.models[k]);
}
function previewTeam(){
  const r=draft().roles, label=k=>k==='auto'?'自动':names[k]||info.providers[k].name;
  const trio=r.panel==='trio', writers=[r.impl,r.test], flow=$('flow');
  $('strategy').textContent=writers.includes('auto')?'按任务调度':r.impl===r.test?'单席串行':'双席并行';
  const lines=[
    '架构  ·  '+(r.architect==='manual'?'自行设计':r.architect==='codex'?'Codex 主控':label(r.architect)+' 提方案，主控核实'),
    '实现  '+label(r.impl)+'　/　测试  '+label(r.test),
    '验证  ·  Windows 隔离测试',
    (r.mode==='deep'?'深审':'普通审查')+'  ·  Codex + Kimi'+(trio?' + Gemini':'')];
  flow.replaceChildren();
  lines.forEach((line,i)=>flow.append(el('b',String(i+1)),el('span',line)));
  const notes=[];
  const external=[...new Set([r.architect,...writers].filter(k=>info.providers[k]))];
  for(const k of external)notes.push(info.providers[k].name+' 使用 '+info.providers[k].model+'，需授权 '+k+'。');
  if(trio || [r.architect,...writers].includes('gemini'))notes.push('宿主机 Gemini 需单独授权。');
  const overlap=[...new Set(writers.filter(k=>k==='kimi'||(k==='gemini'&&trio)))];
  if(overlap.length)notes.push(overlap.map(label).join('、')+' 也参与审查，自审意见须单列。');
  if(!notes.length)notes.push('自动分配仅在已授权的席位中选择。');
  if(writers.includes('auto')&&Object.keys(info.profiles).length)notes.push('已启用能力档案，可在档案页查看推荐理由。');
  $('warning').textContent=notes.join(' ');
}
function changed(){
  const modified=dirty(), builtin=info.builtins.includes(picking), v=draft().models;
  const full=Object.keys(info.teams).length-info.builtins.length>=info.limit;
  const missing=Object.keys(v).some(k=>!info.options[k].includes(v[k]));
  $('save').textContent=modified?(builtin?'另存并启用':'更新并启用'):(picking===info.active?'已启用':'启用预设');
  $('save').disabled=sending||missing||(!modified && picking===info.active)||(modified&&builtin&&full);
  $('copy').disabled=sending||missing||full;
  $('restore').disabled=sending||!modified;
  $('delete').hidden=builtin;
  $('draft').textContent=picking+(modified?' · 未保存':'');
  $('saved').textContent=defaultsNote;
  const notes=[];
  if(full)notes.push('自定义预设已满，请更新或删除已有预设。');
  if(v.kimi.includes('highspeed'))notes.push('高速版可能消耗更多额度。');
  if(missing)notes.push('已存型号本次未列出，请选择可用型号。');
  if(Object.keys(v).some(k=>v[k]!==info.defaults[k]))notes.push('备选型号未做推理验证，实际响应型号不符将阻断。');
  $('notice').textContent=notes.join(' ');
  previewTeam();
}
function pick(name,force=false){
  const oldCustom=info.builtins.includes(picking)?'':picking;
  if(!force && dirty() && !confirm('切换将放弃当前未保存的修改，继续吗？')){
    $('custom').value=oldCustom;return;
  }
  picking=name;
  const team=info.teams[name];
  $('custom').value=info.builtins.includes(name)?'':name;
  for(const b of $('templates').children)b.setAttribute('aria-pressed',String(b.dataset.name===name));
  for(const key of roles)$(key).value=team.roles[key];
  $('choices').replaceChildren();
  for(const [k,title] of Object.entries(names)){
    const label=el('label',title+(k==='codex'?' · 审查固定':' · 开发型号'));
    if(k==='codex')label.append(el('span',info.defaults[k],'fixed'));
    else {
      const select=el('select');select.id=k;
      for(const id of new Set([info.defaults[k],...info.options[k],team.models[k]])){
        const option=new Option(id,id);option.disabled=!info.options[k].includes(id);select.add(option);
      }
      select.value=team.models[k];select.onchange=changed;label.append(select);
    }
    $('choices').append(label);
  }
  changed();
}
function models(result){
  if(stopped)return;
  info=result;
  renderProviders();
  if(!$('profiles').hidden)renderProfiles();
  if(!$('research').hidden)renderResearch();
  $('active').textContent='生效中 · '+info.active;
  $('templates').replaceChildren();
  info.builtins.forEach((name,i)=>{
    const b=el('button');b.dataset.name=name;b.onclick=()=>pick(name);
    b.append(el('strong',name),el('small',descriptions[i]));$('templates').append(b);
  });
  const custom=Object.keys(info.teams).filter(k=>!info.builtins.includes(k));
  const placeholder=new Option('我的预设 · '+custom.length,'');placeholder.disabled=true;
  $('custom').replaceChildren(placeholder,...custom.map(k=>new Option(k,k)));
  $('custom').disabled=!custom.length;
  $('catalog').replaceChildren();
  let count=0;
  for(const [k,title] of Object.entries(names)){
    const ids=result.catalogs[k];count+=ids.length;
    $('catalog').append(el('h3',title+' · '+ids.length));
    if(!ids.length)$('catalog').append(el('p','本次未取得目录，保留已配置的默认型号。'));
    for(const id of ids)$('catalog').append(el('code',id));
  }
  $('count').textContent=String(count);
  $('editor').hidden=false;pick(info.active,true);
}
function nameTeam(){
  $('teamName').value='';
  $('nameError').textContent='可用中文、字母、数字、空格、点、下划线和短横线。';
  $('naming').showModal();$('teamName').focus();
}
async function commit(action,name){
  if(sending)return;
  const body={action,name,revision:info.revision};
  if(action==='create'||action==='update')body.team=draft();
  sending=true;$('studio').inert=true;$('create').disabled=true;
  try{
    const result=await request('team',body);
    if(stopped)return;
    sending=false;$('naming').close();models(result);
    $('saved').textContent=action==='delete'?'已删除，生效预设为 '+info.active:'已启用，下次开发预览时生效。';
  }catch(e){
    if(stopped)return;
    const message=e.message==='409'?'其他窗口已更新预设，请重载后再试。':'保存失败，请检查名称、型号和本地权限。';
    $($('naming').open?'nameError':'saved').textContent=message;
  }finally{
    sending=false;
    if(!stopped){$('studio').inert=false;$('create').disabled=false}
  }
}
$('expand').onclick=()=>{
  const compact=document.querySelector('main').classList.toggle('compact');
  $('expand').textContent=compact?'展开额度明细':'收起额度明细';
  $('expand').setAttribute('aria-expanded',String(!compact));
};
for(const k of roles)$(k).onchange=changed;
$('custom').onchange=()=>pick($('custom').value);
$('restore').onclick=()=>pick(picking,true);
$('save').onclick=()=>{
  if(!dirty())return commit('activate',picking);
  if(info.builtins.includes(picking))return nameTeam();
  if(confirm('覆盖并启用「'+picking+'」？'))commit('update',picking);
};
$('copy').onclick=nameTeam;
$('dismiss').onclick=()=>$('naming').close();
$('newTeam').onsubmit=e=>{
  e.preventDefault();
  const name=$('teamName').value.trim();
  if(!/^[\p{L}\p{N}_][\p{L}\p{N}_ .-]{0,31}$/u.test(name) ||
     Object.keys(info.teams).some(k=>k.toLowerCase()===name.toLowerCase())){
    $('nameError').textContent='名称无效或已存在，请换一个名称。';return;
  }
  commit('create',name);
};
$('delete').onclick=()=>{
  const note=info.active===picking?'删除后将启用自动均衡。':'';
  if(confirm('确定删除「'+picking+'」？'+note))commit('delete',picking);
};
$('privacy').textContent=hidden?'显示额度':'隐藏额度';
$('privacy').onclick=()=>{hidden=!hidden;sessionStorage.setItem('hide',hidden?'yes':'no');$('privacy').textContent=hidden?'显示额度':'隐藏额度';draw()};
$('period').onchange=schedule;$('refresh').onclick=refresh;
$('stop').onclick=()=>$('confirm').showModal();
$('cancel').onclick=()=>$('confirm').close();
$('end').onclick=async()=>{
  $('confirm').close();
  try{await request('stop');stopped=true;sessionStorage.removeItem('band');clearInterval(timer);
    document.body.replaceChildren(el('main','服务已停止。可以关闭本页。','wrap'))}
  catch{$('status').textContent='无法确认服务状态，请检查本机启动窗口。'}
};
let ticks=0;
const timer=setInterval(()=>{
  const seconds=Math.ceil((due-Date.now())/1000);
  $('next').textContent=busy?'正在刷新':!due?'仅手动刷新':'下次刷新 '+Math.max(0,seconds)+' 秒';
  if(due && seconds<=0 && !document.hidden)refresh();
  if(++ticks%15===0)draw();
},1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden && due && due<=Date.now())refresh()});
const initialQuota=refresh();
const initialModels=request('models').then(models).catch(()=>{if(!stopped)$('templates').textContent='读取失败，请检查登录和本地偏好后重载。'});

const providerNames={openai:'OpenAI 兼容',deepseek:'DeepSeek',qwen:'Qwen',ollama:'Ollama'};
const errors={
  endpoint:'地址不符合所选服务，检查域名、路径和协议。远程接口须为 HTTPS。',
  auth:'此地址不支持所选认证方式，请重新选择。',credential:'密钥为空、格式无效或当前 Windows 用户无法解密。',
  unauthorized:'服务拒绝访问，请检查 API Key、地域和模型权限。',rate_limit:'服务限流或额度不足。',
  connection:'连接失败，请检查服务地址、网络与证书。',timeout:'请求超时。',oversize:'返回内容超过限制。',
  invalid:'请检查名称与型号 ID，名称不能包含密钥或特殊符号。',duplicate:'名称或同一型号连接已存在。',
  binding:'如需更改地址、认证方式或型号，请另建连接。',limit:'已达到接入数量上限。',
  invalid_response:'响应格式不兼容，或服务返回了工具调用。',incomplete:'模型没有完整返回文本。',
  model_mismatch:'响应型号不匹配，未接受结果。请核实厂商返回的实际型号。',in_use:'预设正在使用此模型，请先更改相关预设。',
  '409':'另一窗口已修改配置，请刷新本页。',http_404:'未找到接口，检查 Base URL 或手动填写型号。'
};
function problem(err){
  return errors[err.message] || (/^http_\d{3}$/.test(err.message)?'服务返回 HTTP '+err.message.slice(5):'操作失败，请检查配置和本机服务。');
}
let kind='', editing='',working=false;
function switchPage(center,setup=false,profiles=false,research=false){
  if(!$('research').hidden&&!research&&(savingResearch||(researchDirty()&&!confirm('放弃未保存的调研分工？'))))return false;
  if(!$('profiles').hidden&&!profiles&&!allowProfileExit())return false;
  $('research').hidden=!research;
  $('showResearch').setAttribute('aria-pressed',String(research));
  if(research&&info)renderResearch();
  $('profiles').hidden=!profiles;
  $('showProfiles').setAttribute('aria-pressed',String(profiles));
  if(profiles&&info)renderProfiles();
  $('setup').hidden=!setup;
  $('providers').hidden=research||profiles||setup||!center;$('studio').hidden=research||profiles||setup||center;
  $('showTeams').setAttribute('aria-pressed',String(!research&&!profiles&&!setup&&!center));
  $('showProviders').setAttribute('aria-pressed',String(!setup&&center));
  $('showSetup').setAttribute('aria-pressed',String(setup));
  return true;
}
$('showTeams').onclick=$('backTeam').onclick=()=>switchPage(false);
$('showProviders').onclick=()=>switchPage(true);
let savingResearch=false;
const researchKinds=['search','read'];
function researchDraft(){
  return Object.fromEntries(researchKinds.map(k=>[k,Array.from(
    $('researchRows').querySelectorAll('input[name="'+k+'"]:checked'),box=>box.value)]));
}
function researchDirty(){
  if(!info||!$('researchRows').childElementCount)return false;
  const draft=researchDraft();
  return researchKinds.some(k=>draft[k].slice().sort().join()!==info.research[k].slice().sort().join());
}
let flowVersion=0;
async function previewResearch(d,ok){
  const v=++flowVersion, root=$('flowSteps'), hint=$('flowHint');
  root.replaceChildren();hint.textContent=ok?'本机推演中…':'请补全候选席位。';
  if(!ok)return;
  try{
    const pages=Number($('flowPages').value);
    const capacity=Object.fromEntries(['codex','gemini','kimi'].map(k=>[k,quotaState(k)]));
    const {steps,blocked}=await request('research-preview',{research:d,pages,capacity});
    if(v!==flowVersion)return;
    if(blocked){hint.textContent=blocked;return}
    const labels={search:'搜索资料',read:'核对原文',challenge:'反向质疑',synthesis:'汇总结论'};
    let page=0;
    for(const step of steps){
      const block=el('div'), label=labels[step.role]+(step.role==='read'?' '+(++page):'');
      block.append(el('small',label),el('b',names[step.worker]),el('small',step.reason));
      root.append(block);
    }
    const total=new Set(steps.map(s=>s.worker)).size;
    hint.textContent=total+' 席 · 预计 '+steps.length+' 次模型调用 · 按已保存档案、最近额度与本机历史推演。'+
      (total===1?'同一模型兼任，缺少独立复核。':'')+(pages?'':'无原文时仅使用搜索候选，结论待核实。');
  }catch(err){if(v===flowVersion)hint.textContent=problem(err)}
}
$('flowPages').onchange=researchChanged;
function researchChanged(){
  const d=researchDraft(),ok=d.search.length&&d.read.length,modified=researchDirty();
  previewResearch(d,ok);
  $('saveResearch').disabled=!modified||!ok;
  $('undoResearch').disabled=!modified;
  $('researchInfo').textContent=ok?'搜索 '+d.search.length+' 席 · 核对 '+d.read.length+' 席'+
    (modified?' · 待保存':' · 当前默认分工'):'搜索与核对各需保留至少一席。';
}
function renderResearch(){
  const root=$('researchRows');root.replaceChildren();
  const details={codex:'Codex 实时搜索',kimi:'Kimi Code 原生搜索 · Claude Code 整理',gemini:'Antigravity 搜索 · 原文由本机提供'};
  for(const w of Object.keys(details)){
    const row=el('div',undefined,'researchRow'),meta=el('div');
    meta.append(el('strong',names[w]),el('code',info.researchModels[w]),el('small',details[w]));
    row.append(meta);
    for(const k of researchKinds){
      const label=el('label'),box=el('input');
      box.type='checkbox';box.name=k;box.value=w;box.checked=info.research[k].includes(w);
      const text=k==='search'?'搜索资料':'核对原文';
      box.setAttribute('aria-label',names[w]+' · '+text);box.onchange=researchChanged;
      label.append(box,document.createTextNode(text));row.append(label);
    }
    root.append(row);
  }
  researchChanged();
}
$('showResearch').onclick=()=>{if($('research').hidden&&!sending&&!working)switchPage(false,false,false,true)};
$('undoResearch').onclick=renderResearch;
$('researchForm').onsubmit=async e=>{
  e.preventDefault();
  if(savingResearch||!info||$('saveResearch').disabled)return;
  savingResearch=true;$('researchForm').inert=true;
  try{
    info=await request('research-settings',{revision:info.revision,research:researchDraft()});
    renderResearch();$('researchInfo').textContent='已保存，下一次调研预览生效。';
  }catch(err){$('researchInfo').textContent=err.message==='409'?'分工已在其他窗口更改，请刷新。':problem(err)}
  finally{savingResearch=false;$('researchForm').inert=false}
};
window.addEventListener('beforeunload',e=>{
  if(!$('research').hidden&&researchDirty()){e.preventDefault();e.returnValue=''}
});
function providerButton(text,fn,cls=''){
  const b=el('button',text,cls);b.onclick=fn;return b;
}
function renderProviders(){
  const records=Object.entries(info.providers);
  $('providerCount').textContent=records.length;
  $('slots').textContent=records.length+' / '+info.maxProviders;
  for(const role of ['architect','impl','test']){
    const menu=$(role), value=menu.value;
    menu.querySelectorAll('option[data-external]').forEach(o=>o.remove());
    for(const [id,rec] of records){
      const option=new Option(rec.name+' · '+rec.model,id);
      option.dataset.external='1';menu.add(option);
    }
    if([...menu.options].some(o=>o.value===value))menu.value=value;
  }
  for(const b of $('kinds').children)b.disabled=records.length>=info.maxProviders;
  $('registry').replaceChildren();
  if(!records.length)$('registry').append(el('p','尚未添加模型。选择上方服务开始接入。','empty'));
  for(const [id,rec] of records){
    const line=el('div',undefined,'connectionRow'), a=el('div'), b=el('div'), controls=el('div',undefined,'controls');
    const used=Object.entries(info.teams).filter(([,v])=>Object.values(v.roles).includes(id)).map(([name])=>name);
    a.append(el('b',rec.name),el('small',providerNames[rec.kind]+' · '+({none:'无密钥',saved:'Windows 加密',env:'环境变量'})[rec.auth]),el('small',id));
    b.append(el('b',rec.model),el('small',rec.base));
    if(rec.response)b.append(el('small','校验 '+rec.response));
    if(used.length)b.append(el('small','用于 '+used.join('、')));
    const remove=providerButton('删除',()=>removeProvider(id),'remove');
    remove.disabled=used.length>0;
    if(remove.disabled)remove.title='请先从预设中移除此模型';
    controls.append(providerButton('测试响应',()=>ping(id)),providerButton('编辑',()=>openProvider(rec.kind,id)),remove);
    line.append(a,b,controls);$('registry').append(line);
  }
  $('providerStatus').textContent='';
}
function resetFound(){
  $('foundModels').hidden=true;$('foundModels').replaceChildren();$('suggestions').replaceChildren();
  $('connectStatus').textContent='';
}
function authNote(){
  const method=$('auth').value;
  $('keyField').hidden=method!=='saved';$('apiKey').required=method==='saved'&&!editing;
  $('apiKey').placeholder=editing?'留空保留原密钥':'输入后仅保存在本机';
  $('authNote').textContent=method==='saved'?'由 Windows 当前用户加密保存，不能跨账户复制。':
    method==='env'?'将从进程或 Windows 用户变量读取 '+info.env[kind]+'。':'不发送认证头，请确认这是可信服务。';
  $('apiKey').value='';resetFound();
}
function openProvider(type,id=''){
  if(!info||working)return;
  kind=type;editing=id;
  const record=info.providers[id];
  $('connectTitle').textContent=(id?'编辑':'添加')+' · '+providerNames[kind];
  $('connectionName').value=record?.name||'';
  $('base').value=record?.base||info.endpoints[kind];
  $('baseHint').textContent=({ollama:'只连接回环地址，不填 /api。请确认所选模型是否使用云端。',openai:'填写 API 根地址，通常以 /v1 结束。仅本机可使用 HTTP。',deepseek:'使用 DeepSeek 官方 API。',qwen:'可填写百炼控制台提供的工作空间兼容地址，需与密钥地域匹配。'})[kind];
  const methods=kind==='ollama'?['none']:kind==='openai'?['saved','none','env']:['saved','env'];
  $('auth').replaceChildren(...methods.map(k=>new Option(({saved:'输入 API Key',env:'读取环境变量',none:'无需密钥'})[k],k)));
  if(record)$('auth').value=record.auth;
  for(const k of ['auth','base','modelId','responseModel'])$(k).disabled=Boolean(id);
  $('fetchModels').hidden=Boolean(id);$('advanced').open=Boolean(record?.response);
  $('modelId').value=record?.model||'';$('responseModel').value=record?.response||'';
  $('saveConnection').textContent=id?'保存修改':'保存模型';
  authNote();$('connection').showModal();
}
function fields(){
  return {kind,base:$('base').value.trim(),auth:$('auth').value,name:$('connectionName').value.trim(),
    model:$('modelId').value.trim(),response:$('responseModel').value.trim()};
}
function lockProvider(value){
  working=value;$('providers').inert=value;$('connectForm').inert=value;
  $('showTeams').disabled=value;
}
async function ping(id){
  const rec=info.providers[id];
  if(!confirm('向 '+rec.base+' 的 '+rec.model+' 发送固定短句测试？可能产生费用，不发送项目内容。'))return;
  lockProvider(true);$('providerStatus').textContent='等待 '+rec.name+' 返回…';
  try{
    const result=await request('probe',{action:'ping',revision:info.revision,id});
    if(!stopped)$('providerStatus').textContent=rec.name+(result.exact?' · 连接成功，响应型号与测试文本一致。':' · 型号一致，回复未严格匹配测试短句。');
  }catch(e){if(!stopped)$('providerStatus').textContent=problem(e)}
  finally{if(!stopped)lockProvider(false)}
}
async function changeConnection(body){
  lockProvider(true);
  try{
    const next=await request('provider',{...body,revision:info.revision});
    if(stopped)return;
    $('connection').close();info=next;renderProviders();changed();
    if(!$('setup').hidden)drawSetup();
    $('providerStatus').textContent=body.action==='delete'?'已删除。':'已保存。返回协作分工即可从角色下拉框中选择。';
  }catch(e){if(!stopped)$($('connection').open?'connectStatus':'providerStatus').textContent=problem(e)}
  finally{if(!stopped)lockProvider(false)}
}
function removeProvider(id){
  if(Object.values(draft().roles).includes(id)){$('providerStatus').textContent='当前草稿正在使用此模型，请先更改分工。';return}
  if(confirm('删除「'+info.providers[id].name+'」及本机保存的能力档案和关联密钥？'))changeConnection({action:'delete',id});
}
for(const b of $('kinds').children){b.disabled=true;b.onclick=()=>openProvider(b.dataset.kind)}
$('connection').onclose=()=>{$('apiKey').value=''};
$('connection').oncancel=e=>{if(working)e.preventDefault()};
$('closeConnect').onclick=$('cancelConnect').onclick=()=>$('connection').close();
$('auth').onchange=authNote;
$('base').oninput=()=>{$('apiKey').value='';resetFound()};
$('fetchModels').onclick=async()=>{
  resetFound();
  if(!$('base').reportValidity()||!$('apiKey').reportValidity())return;
  lockProvider(true);$('connectStatus').textContent='正在读取目录…';
  try{
    const res=await request('probe',{action:'list',spec:fields(),key:$('apiKey').value});
    if(stopped)return;
    const ids=res.models;
    $('foundModels').replaceChildren(new Option('选择型号 · '+ids.length+' 个',''),...ids.map(id=>new Option(id,id)));
    $('foundModels').hidden=!ids.length;
    $('suggestions').replaceChildren(...ids.map(id=>new Option(id,id)));
    $('connectStatus').textContent=ids.length?'请选择型号，也可手动填写 ID。':'服务已连接，未发现可用型号。';
  }catch(e){if(!stopped)$('connectStatus').textContent=problem(e)}
  finally{if(!stopped)lockProvider(false)}
};
$('foundModels').onchange=()=>{if($('foundModels').value)$('modelId').value=$('foundModels').value};
$('connectForm').onsubmit=e=>{
  e.preventDefault();
  if(!working)changeConnection({action:editing?'update':'create',id:editing,spec:fields(),key:$('apiKey').value});
};
