'use strict';
let setupState, found, detecting=false, opened=false, selected=[];
const excluded=new Set();
const skillWords={installed:'已安装',current:'已就绪',missing:'未安装',preserved:'保留已有版本',unavailable:'无法访问'};
const helpers={
  codex:'https://developers.openai.com/codex/cli/',claude:'https://code.claude.com/docs/en/quickstart',
  kimi:'https://www.kimi.com/code/',gemini:'https://geminicli.com/docs/',
  kimi_cli:'https://moonshotai.github.io/kimi-cli/en/',ollama:'https://ollama.com/download/windows',
  agy:'https://antigravity.google/docs/cli/getting-started/'
};
function device(title,state,detail,key,level=''){
  const row=el('div',undefined,'device'), body=el('div'), line=el('div',undefined,'deviceTitle');
  const link=el('a','指南 ↗');
  link.href=helpers[key];link.target='_blank';link.rel='noopener noreferrer';link.setAttribute('aria-label',title+' 指南');
  line.append(el('b',title),el('span',state,'flag '+level));
  body.append(line,el('p',detail));row.append(body,link);$('devices').append(row);
  return body;
}
function skillRows(skills){
  $('skillRows').replaceChildren();
  for(const [name,word] of Object.entries(skills||{})){
    const line=el('div',undefined,'row');
    line.append(el('span','$'+name),el('small',skillWords[word]));
    $('skillRows').append(line);
  }
  const states=Object.values(skills||{});
  $('addSkills').hidden=!states.includes('missing');
  $('skillHint').textContent=states.includes('preserved')?
    '已有技能版本不同或指向其他目录。请核对路径，详见 docs/d5.3.md。':
    '安装后新开会话。接入其他宿主请运行 Connect-Agent-Band.cmd。';
}
function quotaState(k){
  const values=(failed?[]:data?.[k]?.windows||[]).filter(w=>Number.isFinite(w.remaining_pct)&&Date.parse(w.resets_at)>Date.now());
  return values.length?Math.min(...values.map(w=>w.remaining_pct)):null;
}
function controller(){
  return found.codex?.auth==='signed_in'&&quotaState('codex')!==0?'codex':'manual';
}
let proposed=[],proposalSeq=0;
async function propose(){
  const seq=++proposalSeq, pool=selected.filter(k=>!excluded.has(k));
  proposed=[];$('usePlan').disabled=true;
  let ready=pool,blocked='';
  if(info&&Object.keys(info.profiles).length){
    try{
      const r=await recommendSetup(pool,'general','normal',true);
      if(proposalSeq!==seq)return;
      if(r.mode==='blocked'){
        ready=[];blocked='没有满足档案的完整分工，请核对自动角色与保留额度。';
      }else ready=r.decisions.map(d=>d.worker);
    }catch{if(proposalSeq!==seq)return;ready=[];blocked='读取推荐失败，请刷新设置。'}
  }
  proposed=ready;
  const label=k=>names[k]||info.providers[k]?.name;
  const review=found.codex?.auth==='signed_in'&&selected.includes('kimi')&&quotaState('codex')!==0;
  $('proposal').replaceChildren();
  if(ready.length){
    const lead=controller()==='codex'?'Codex 主控':'自行设计';
    for(const [role,value] of [['架构',lead],['实现',label(ready[0])],['测试',label(ready[1]||ready[0])]]){
      const line=el('div',undefined,'row');
      line.append(el('span',role),el('b',value));$('proposal').append(line);
    }
  }
  $('readiness').textContent=!ready.length?(!selected.length?'暂无可用开发席。可手动接入模型，或运行 Check-Agent-Band.cmd 离线自检。':blocked||'请勾选开发席或核对能力档案。'):
    (review?'默认双审保留，执行前会再次检查。':'开发可独立运行。正式双审需补齐 Codex 和 Kimi。')+
    (ready.includes('gemini')?' 宿主机 Gemini 需另行授权。':'')+
    (!found.git?' 需先安装 Git。':'');
  $('usePlan').disabled=!ready.length||!info||detecting;
}
function makePool(kimi,gemini,local){
  selected=[];
  if(kimi&&quotaState('kimi')!==0)selected.push('kimi');
  if(gemini&&quotaState('gemini')!==0)selected.push('gemini');
  for(const [id,r] of Object.entries(info?.providers||{})){
    if(r.kind==='ollama'&&r.base===info.endpoints.ollama&&local.includes(r.model))selected.push(id);
  }
  $('pool').replaceChildren();
  for(const k of selected){
    const box=el('input'), label=el('label');
    box.type='checkbox';box.checked=!excluded.has(k);
    box.onchange=()=>{if(box.checked)excluded.delete(k);else excluded.add(k);propose()};
    label.append(box,document.createTextNode(names[k]||info.providers[k].name));$('pool').append(label);
  }
  propose();
}
function drawSetup(){
  const {codex:c,claude:a,agy:g,ollama:o}=found;
  $('devices').replaceChildren();
  const codex=c?.auth==='signed_in';
  const runtime=c?.desktop?'桌面版'+(c.standalone?' + 独立 CLI，优先桌面版':''):c?.standalone?'独立 CLI':'';
  device('Codex',codex?'已登录':c?.found?'待核实':'未发现',
    codex?runtime+' · 主控与审查':(runtime||'安装桌面版或签名 CLI')+'，完成登录后重新检测。','codex',codex?'ok':'');
  const native=a?.auth==='signed_in';
  device('Claude Code',native?'已登录':a?.auth==='login'?'未登录':a?.found?'待核实':'未发现',
    a?.verified?'原生 Claude 仅检测登录。Kimi 使用独立凭据。':a?.found?'未核实客户端签名，请检查原生安装。':'安装官方原生客户端可启用 Kimi 通道。',
    'claude',native?'ok':'');
  const kimi=!!(a?.verified&&a.key&&(quotaState('kimi')!==null||info?.catalogs.kimi.length));
  device('Kimi Code',kimi?quotaState('kimi')===0?'额度用尽':'已连接':!a?'检测失败':!a.key?'缺少凭据':'待核实',
    kimi?'通过 Claude Code 调用 · 支持开发和审查':!a?.key?'配置 Windows 用户变量 MOONSHOT_API_KEY 后重新检测。':
    !a.verified?'已找到凭据，还需安装签名版 Claude Code。':'凭据已配置，未取得额度或型号。','kimi',kimi&&quotaState('kimi')!==0?'ok':'warn');
  const gemini=g?.verified&&g.reachable&&g.auth==='signed_in';
  const ag= device('Antigravity',gemini?quotaState('gemini')===0?'额度用尽':'已登录':!g?'检测失败':!g.found?'缺少 agy':!g.verified?'版本不符':!g.reachable?'代理不可用':'待核实',
    gemini?'Gemini 4 Neon High · 支持开发和可选三审':!g?.found?(g?.desktop?'已发现桌面版。':'')+'需要已校验的 agy 1.5.32。':
    !g.verified?'保留现有版本，需配置已校验的 agy 1.5.32。':!g.reachable?'检查下方本机代理。':'请在官方客户端确认登录及网络。','agy',gemini&&quotaState('gemini')!==0?'ok':'warn');
  if(g?.reachable&&!g.found)ag.append(providerButton('安装指定版 agy',installAgy));
  const local=o?.models||[];
  const oll= device('Ollama',o?.online?'已连接':o?.found?'服务未启动':'未发现',
    o?.online?'本机目录 · '+local.length+' 个型号'+(local.length?'':'，请先在 Ollama 下载模型。'):
    o?.found?'打开 Ollama 或运行 ollama serve，再重新检测。':'默认检测 127.0.0.1:11434。','ollama',o?.online?'ok':'');
  const unbound=local.filter(model=>!Object.values(info?.providers||{}).some(
    r=>r.kind==='ollama'&&r.base===info.endpoints.ollama&&r.model===model));
  if(unbound.length&&info){
    const select=el('select');select.setAttribute('aria-label','本机 Ollama 型号');
    select.append(...unbound.map(m=>new Option(m,m)));
    const add=providerButton('接入型号',()=>{
      openProvider('ollama');$('modelId').value=select.value;
      $('connectionName').value=('本机 '+select.value.replace(/[^a-z0-9_.-]/gi,'-')).slice(0,40);
    });
    const row=el('div',undefined,'controls');row.append(select,add);oll.append(row);
  }
  for(const [key,title,link] of [['kimi_cli','Kimi CLI','kimi_cli'],['gemini_cli','Gemini CLI','gemini']]){
    device(title,found[key]?'已发现':found[key]===false?'未发现':'检测失败',
      '独立客户端仅检测安装，不读取登录文件或自动派单。',link);
  }
  $('netStatus').textContent=(setupState.port?'手动指定':'跟随系统')+(g?.port?' · '+g.port+(g.reachable?' 可连接':' 连接失败'):' · 未检测到回环代理')+'。不修改系统设置。';
  $('requirements').textContent='Python 环境就绪 · '+(found.git?'Git 已发现':'未发现 Git');
  const tools=found.languages;
  $('languageTools').replaceChildren();
  for(const [title,value] of [
    ['Python','unittest · 已就绪'],
    ['JavaScript',tools?.javascript?'Node 24 · 已校验':'需 Node 24.14.1 x64'],
    ['TypeScript',tools?.typescript?'TS 5.9 · 已校验':'需 Node 和 TS 工具包'],
    ['C#',!tools?.csharp_compiler?'缺少 Framework csc':tools.csharp_runner==='mono-docker'?
      'csc · 已配置 Mono 容器':'csc · Windows 隔离测试']]){
    const row=el('div',undefined,'row');
    row.append(el('b',title),el('span',tools?value:'待检测'));$('languageTools').append(row);
  }
  $('languageTools').append(el('p','仅确认工具和配置。实际可用性以候选验证为准。配置说明见 docs/d5.5.md。'));
  skillRows(found.skills);
  makePool(kimi,gemini,local);
  $('scanStatus').textContent='检测完成 · '+selected.length+' 个开发席可选。连接状态不代表推理成功。';
}
function message(text){$('setupMessage').textContent=text}
function lockScan(value){
  detecting=value;
  for(const id of ['rescan','setProxy','autoPort','skipSetup','port'])$(id).disabled=value;
  if(value)$('usePlan').disabled=true;
}
async function scan(again=false){
  if(detecting||stopped)return;
  if(again&&dirty()&&!confirm('重新检测会重新加载已保存的分工，放弃当前草稿吗？'))return;
  lockScan(true);message('');
  $('scanStatus').textContent='正在检测客户端、登录和代理…';
  try{
    if(again)setupState=await request('setup',{action:'rescan'});
    const [result]=await Promise.all([request('discover'),again?refresh():initialQuota,
      again?request('models').then(models):initialModels]);
    if(stopped)return;
    found=result;lockScan(false);drawSetup();
  }catch{
    found=null;selected=[];$('devices').replaceChildren();$('pool').replaceChildren();
    $('proposal').replaceChildren();$('readiness').textContent='请重新检测后再生成草稿。';
    $('scanStatus').textContent='检测未完成，请重新检测。';
  }finally{lockScan(false)}
}
async function finish(){
  if(!setupState.complete)setupState=await request('setup',{revision:setupState.revision,complete:true});
  $('setupTitle').textContent='本机环境检测';$('skipSetup').textContent='返回分工';
}
async function openSetup(){
  if(!switchPage(false,true))return;
  opened=true;
  if(!found)await scan();
  else if(!detecting)drawSetup();
}
$('showSetup').onclick=openSetup;
$('rescan').onclick=()=>scan(true);
$('manual').onclick=()=>switchPage(true);
$('skipSetup').onclick=async()=>{
  try{await finish();switchPage(false)}catch{message('请刷新后重试。')}
};
$('usePlan').onclick=async()=>{
  if(!info||detecting||(dirty()&&!confirm('将替换当前未保存的分工草稿，继续吗？')))return;
  const ready=proposed;
  if(!ready.length)return;
  try{
    await finish();
    pick(info.builtins[0],true);
    $('architect').value=controller();
    $('impl').value=ready[0];$('test').value=ready[1]||ready[0];
    changed();switchPage(false);
    $('saved').textContent='推荐草稿 · 尚未保存，确认后另存并启用。';
  }catch{message('配置已更改，请刷新后重新检测。')}
};
$('network').onsubmit=async event=>{
  event.preventDefault();
  if(detecting||!setupState)return;
  if(dirty()){message('请先保存或撤销分工草稿。');return}
  const port=$('port').value===''?null:Number($('port').value);
  try{setupState=await request('setup',{revision:setupState.revision,port});await scan(true)}
  catch{message('代理端口未保存，请检查端口或重载页面。')}
};
$('autoPort').onclick=()=>{$('port').value='';$('network').requestSubmit()};
$('addSkills').onclick=async()=>{
  if(!confirm('将缺失的技能安装到当前用户的 Codex 技能目录，保留已有文件。继续吗？'))return;
  try{found.skills=await request('setup',{action:'install_skills'});skillRows(found.skills);message('已检查技能，安装后请新开 Codex 会话。')}
  catch{message('安装失败，请检查用户目录权限。')}
};
async function installAgy(){
  if(detecting||dirty()){message('请先保存或撤销分工草稿。');return}
  if(!confirm('通过本机代理从 Google 下载约 311 MB 的 agy 1.5.32 到工具目录，验证 SHA-512 和签名。不替换现有程序。继续吗？'))return;
  lockScan(true);$('scanStatus').textContent='正在下载并校验 agy…';
  try{
    await request('setup',{action:'install_agy'},300000);
    lockScan(false);await scan(true);
  }catch{lockScan(false);$('scanStatus').textContent='未确认安装成功，请检查代理、磁盘和版本签名后重新检测。'}
}
request('setup').then(state=>{
  setupState=state;$('port').value=state.port??'';
  if(!state.complete){
    $('setupTitle').textContent='首次设置 · 本机环境';
    $('skipSetup').textContent='完成设置';
    if(!opened&&!dirty())openSetup();
  }
}).catch(()=>message('请检查 .local 中的初始化配置，再重新打开看板。'));
