'use strict';
const talents={impl:'代码实现',test:'编写测试',feature:'新功能',fix:'修复缺陷',refactor:'重构',ui:'界面开发'};
Object.assign(talents,{typescript:'TypeScript',javascript:'JavaScript',csharp:'C#',python:'Python'});
const researchTalents={search:'搜索资料',read:'原文核对',challenge:'反向质疑',synthesis:'汇总结论'};
const origins={unknown:'未确认',openai:'OpenAI',kimi:'Kimi',google:'Google',anthropic:'Anthropic',deepseek:'DeepSeek',qwen:'Qwen',other:'其他'};
const payments={unknown:'未设置',subscription:'订阅',metered:'按量付费',local:'本机 / 自托管'};
let profileId='',profileBusy=false,simulation=0;
function profileName(worker){
  return names[worker]||info.providers[worker]?.name||'外接模型';
}
function profileData(){
  const result={origin:$('origin').value,billing:$('billing').value,reserve:$('reserve').valueAsNumber,
                auto:[],strengths:[],avoid:[]};
  if($('autoImpl').checked)result.auto.push('impl');
  if($('autoTest').checked)result.auto.push('test');
  for(const b of $('talents').querySelectorAll('button[aria-pressed="true"]')){
    if(b.dataset.choice)result[b.dataset.choice].push(b.dataset.tag);
  }
  return result;
}
function profileDirty(){
  if(!profileId||!info.profileCatalog[profileId])return false;
  const base=info.profiles[profileId]||info.profileCatalog[profileId].defaults;
  const current=profileData();
  return Object.keys(current).some(k=>Array.isArray(current[k])?
    current[k].length!==base[k].length||current[k].some(item=>!base[k].includes(item)):current[k]!==base[k]);
}
function allowProfileExit(){
  return !profileBusy&&(!profileDirty()||confirm('放弃未保存的能力档案修改？'));
}
function profileChanged(){
  const dirty=profileDirty();
  $('saveProfile').disabled=$('undoProfile').disabled=!dirty;
  $('resetProfile').disabled=!info.profiles[profileId];
  $('profileStatus').textContent=dirty?'修改尚未保存，推演仍使用上次配置。':'';
}
function selectProfile(id){
  profileId=id;$('profileKey').value=id;
  const item=info.profileCatalog[id], value=info.profiles[id]||item.defaults;
  $('origin').value=value.origin;$('origin').disabled=item.defaults.origin!=='unknown';
  $('billing').value=value.billing;$('reserve').value=value.reserve;
  $('autoImpl').checked=value.auto.includes('impl');$('autoTest').checked=value.auto.includes('test');
  const active=info.teams[info.active], w=item.worker, external=!!info.providers[w];
  const selected=external?Object.values(active.roles).includes(w):active.models[w]===item.model;
  const research=info.researchModels[w]===item.model;
  $('autoRoles').hidden=w==='codex';
  $('profileMeta').textContent=(selected?'当前预设已选':'当前预设未固定此型号')+' · '+
    (external?providerNames[info.providers[w].kind]+' · '+w:w==='kimi'?'Claude Code → Kimi Code':'Antigravity → Gemini');
  if(w==='codex')$('profileMeta').textContent='Codex · 仅影响调研派单';
  $('profileGuard').textContent=external?
    '外接席仍需逐次授权对应连接 ID。开启自动分配不会发送项目内容。':'关闭某个角色后，该型号仍可由预设手动指定。';
  if(research)$('profileGuard').textContent='调研候选在「独立调研」勾选。档案控制自动选人，无法更改固定审查组合。';
  $('talents').replaceChildren();
  const shown={...(w==='codex'?{}:talents),...(research?researchTalents:{})};
  for(const [tag,label] of Object.entries(shown)){
    const line=el('div',undefined,'row talent'), group=el('div');
    const current=value.strengths.includes(tag)?'strengths':value.avoid.includes(tag)?'avoid':'';
    for(const [k,title] of [['strengths','擅长'],['','常规'],['avoid','回避']]){
      const b=el('button',title);b.type='button';b.dataset.tag=tag;b.dataset.choice=k;
      b.setAttribute('aria-label',label+' · '+title);b.setAttribute('aria-pressed',String(k===current));
      b.onclick=()=>{
        for(const other of group.children)other.setAttribute('aria-pressed',String(other===b));
        profileChanged();
      };
      group.append(b);
    }
    line.append(el('span',label),group);$('talents').append(line);
  }
  profileChanged();
}
function renderProfiles(){
  $('profileLoading').hidden=true;$('profileGrid').hidden=false;
  const menu=$('profileKey'), current=info.teams[info.active].models;
  const ids=Object.keys(info.profileCatalog).filter(k=>{
    const {worker:w,model:m}=info.profileCatalog[k];
    return info.providers[w]||info.researchModels[w]===m||info.options[w]?.includes(m)||current[w]===m||info.profiles[k];
  });
  const first=Object.keys(current).map(k=>k+':'+current[k]);
  menu.replaceChildren();
  for(const k of new Set([...first,...ids])){
    const row=info.profileCatalog[k];
    menu.add(new Option(profileName(row.worker)+' · '+row.model+(info.profiles[k]?'  ✓':''),k));
  }
  $('profileCount').textContent='已自定义 '+Object.keys(info.profiles).length+' / '+ids.length+' 个型号';
  selectProfile(ids.includes(profileId)?profileId:'kimi:'+current.kimi);
  simulateProfiles();
}
function recommendSetup(pool,kind,size,wizard){
  return request('recommend',{revision:info.revision,kind,size,wizard,language:wizard?null:$('simLanguage').value||null,
    capacity:Object.fromEntries(pool.map(k=>[k,quotaState(k)]))});
}
async function simulateProfiles(){
  const seq=++simulation, view=$('simResult'), active=info.teams[info.active];
  const pool=['kimi','gemini',...Object.keys(info.providers).filter(k=>
    Object.values(active.roles).includes(k)||info.profiles[k+':'+info.providers[k].model]?.auto.length)];
  $('simTeam').textContent='生效预设 · '+info.active;
  view.replaceChildren(el('p','正在计算…'));
  try{
    const result=await recommendSetup(pool,$('simKind').value,$('simSize').value,false);
    if(seq!==simulation||stopped)return;
    view.replaceChildren(el('b',result.reason));
    for(const d of result.decisions){
      const card=el('div',undefined,'simRole');
      const role=d.id.endsWith('.impl')?'代码实现':'编写测试';
      const model=active.models[d.worker]||info.providers[d.worker]?.model;
      card.append(el('small',role),el('strong',d.worker?profileName(d.worker):'暂无合适席位'));
      if(model)card.append(el('code',model));
      if(d.reasons.length)card.append(el('p',d.reasons.join(' · ')));
      for(const [w,r] of Object.entries(d.excluded))card.append(el('small',profileName(w)+' · '+r));
      view.append(card);
    }
    for(const [w,meta] of Object.entries(result.independence)){
      if(meta.same_origin.length)view.append(el('p',profileName(w)+' 与审查席 '+meta.same_origin.map(profileName).join('、')+' 同源，请另行核实。','sameOrigin'));
      else if(!meta.known)view.append(el('p',profileName(w)+' 的模型来源待确认。','sameOrigin'));
    }
  }catch(e){if(seq===simulation)view.textContent=problem(e)}
}
async function writeProfile(profile){
  if(profileBusy)return;
  profileBusy=true;$('profileForm').inert=true;
  try{
    info=await request('profile',{revision:info.revision,key:profileId,profile});
    renderProfiles();changed();
    $('profileStatus').textContent=profile?'档案已保存，后续任务请重新预览。':'已恢复默认档案。';
  }catch(e){$('profileStatus').textContent=problem(e)}
  finally{profileBusy=false;$('profileForm').inert=false}
}
for(const [key,options] of [['billing',payments],['origin',origins]]){
  for(const [id,label] of Object.entries(options))$(key).add(new Option(label,id));
}
$('showProfiles').onclick=()=>{if($('profiles').hidden&&!sending&&!working)switchPage(false,false,true)};
$('profileKey').onchange=()=>{if(allowProfileExit())selectProfile($('profileKey').value);else $('profileKey').value=profileId};
for(const k of ['origin','billing','reserve','autoImpl','autoTest'])$(k).oninput=profileChanged;
$('profileForm').onsubmit=e=>{e.preventDefault();writeProfile(profileData())};
$('undoProfile').onclick=()=>selectProfile(profileId);
$('resetProfile').onclick=()=>{if(confirm('恢复此型号的默认档案？'))writeProfile(null)};
$('simKind').onchange=$('simSize').onchange=$('simLanguage').onchange=simulateProfiles;
window.addEventListener('beforeunload',e=>{
  if(!$('profiles').hidden&&profileDirty()){e.preventDefault();e.returnValue=''}
});
