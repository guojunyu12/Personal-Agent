'use strict';
const $ = id => document.getElementById(id);
const state = {scopes: [], page: '', userOffset: 0, auditOffset: 0, modelStatus: {}};
const pages = {overview: '总览', users: '用户', models: '模型配置', knowledge: '健身知识库', routes: '模型路由', prompts: '提示词', audit: '审计'};
const permissions = {users: 'users:read', models: 'models:read', knowledge: 'models:read', audit: 'audit:read'};
const upcoming = key => key === 'routes' || key === 'prompts';
const can = scope => !scope || state.scopes.includes('*') || state.scopes.includes(scope);
const el = (tag, text, className) => { const node = document.createElement(tag); if(text !== undefined) node.textContent = text; if(className) node.className = className; return node; };
const json = value => JSON.stringify(value, null, 2);
const wrap = fn => async (...args) => { try { await fn(...args); } catch(e) { $('message').textContent = e.message; if($('drawer').open) { const p = el('p', e.message); p.setAttribute('role', 'alert'); $('detail').prepend(p); } } };
function button(text, fn, scope, kind) { const b = el('button', text, kind); b.type = 'button'; b.disabled = !can(scope); if(b.disabled) b.title = `需要 ${scope} 权限`; b.addEventListener('click', wrap(fn)); return b; }
function input(value = '', type = 'text') { const n = el('input'); n.type = type; n.value = value; return n; }
function label(text, control) { const n = el('label', text); n.append(control); return n; }
function select(options, value) { const n = el('select'); for(const [v,t] of options) { const o = el('option',t); o.value=v; n.append(o); } n.value=value; return n; }
function table(headers, rows) { const box = el('div', undefined, 'table-wrap'), t = el('table'), head=el('tr'), body=el('tbody'); headers.forEach(h=>head.append(el('th',h))); const th=el('thead'); th.append(head); t.append(th); for(const row of rows) { const tr=el('tr'); row.forEach(v=> {const td=el('td'); v instanceof Node ? td.append(v) : td.textContent=String(v ?? '—'); tr.append(td);}); body.append(tr); } t.append(body); box.append(t); if(!rows.length) box.append(el('p','暂无记录','empty')); return box; }
function drawer(title) { $('detail').replaceChildren(el('h2',title)); if(!$('drawer').open) $('drawer').showModal(); return $('detail'); }
function actions(...children) { const n=el('div',undefined,'actions'); n.append(...children); return n; }
function confirmAction(text) { $('confirm-text').textContent=text; $('confirm-input').value=''; $('confirm-ok').disabled=true; $('confirm').returnValue=''; $('confirm').showModal(); return new Promise(resolve=>$('confirm').addEventListener('close',()=>resolve($('confirm').returnValue==='yes'),{once:true})); }
$('confirm-input').addEventListener('input',()=>{$('confirm-ok').disabled=$('confirm-input').value!=='确认';});
$('close-drawer').onclick=()=>$('drawer').close();
async function api(path, method='GET', body) { const response=await fetch('/api/admin/'+path,{method,cache:'no-store',credentials:'omit',headers:{Authorization:'Bearer '+(sessionStorage.getItem('adminToken')||''),'Content-Type':'application/json'},body:body === undefined ? undefined : JSON.stringify(body)}); const data=await response.json().catch(()=>({})); if(!response.ok) { if(response.status===401) logout(); throw new Error(data.detail?.message || (typeof data.detail==='string' ? data.detail : `请求失败（${response.status}）`)); } return data.data || data; }
function logout(){$('confirm').close(); sessionStorage.removeItem('adminToken'); state.scopes=[]; state.modelStatus={}; $('token').value=''; $('drawer').close(); $('console').hidden=true; $('login').hidden=false; $('content').replaceChildren(); $('detail').replaceChildren();}
$('logout').onclick=logout;
$('login-form').addEventListener('submit',async e=>{e.preventDefault(); sessionStorage.setItem('adminToken',$('token').value.trim()); $('token').value=''; try {await boot();} catch(err) {logout(); $('login-error').textContent=err.message;}});
async function boot(){ const me=await api('me'); state.scopes=me.scopes; $('principal').textContent=me.principal; $('login').hidden=true; $('console').hidden=false; $('nav').replaceChildren(); for(const [key,title] of Object.entries(pages)){if(upcoming(key)){ const stub=el('span',title+' · 下一期','muted'); stub.setAttribute('aria-disabled','true'); $('nav').append(stub); continue; } if(!can(permissions[key]))continue; const a=el('a',title); a.href='#'+key; a.dataset.page=key; $('nav').append(a);} await render(); }
async function render(){state.page=location.hash.slice(1)||location.pathname.split('/')[2]||'overview'; if(!pages[state.page])state.page='overview'; $('title').textContent=pages[state.page]; $('message').textContent=''; $('content').replaceChildren(); document.querySelectorAll('nav a').forEach(n=>n.classList.toggle('active',n.dataset.page===state.page)); if(!can(permissions[state.page])) { $('content').append(el('p','当前令牌没有此页面的读取权限。')); return;} if(upcoming(state.page)){ $('content').append(el('p','下一期')); return; } await ({overview,users,models,knowledge,audit}[state.page])();}
window.addEventListener('hashchange',wrap(async()=>{if(state.scopes.length)await render();}));
async function overview(){ const c=el('section',undefined,'card'); c.append(el('h2','管理服务已连接'),el('p','当前管理员鉴权与访问审计正常。可查看用户和审计记录；用量统计、模型路由及提示词管理将在后续提供。')); c.append(el('p',`当前身份：${$('principal').textContent}`)); for(const [key,title] of Object.entries(pages)){if(key==='overview'||upcoming(key)||!can(permissions[key]))continue; c.append(button('打开'+title,()=>{location.hash=key;}));} $('content').append(c); }
async function users(){ const query=input(state.userQuery||''); query.placeholder='搜索用户 ID 或显示名'; query.setAttribute('aria-label','搜索用户'); const filter=select([['','全部状态'],['false','正常'],['true','禁用']],state.userFilter||''); const search=async()=>{state.userQuery=query.value;state.userFilter=filter.value;state.userOffset=0;await usersReload();}; const bar=actions(query,filter,button('搜索',search)); $('content').replaceChildren(bar); const params=new URLSearchParams({q:state.userQuery||'',limit:25,offset:state.userOffset}); if(state.userFilter)params.set('disabled',state.userFilter); const data=await api('users?'+params); $('content').append(table(['用户 ID','显示名','最后更新','状态','操作'],data.items.map(u=>[u.user_id,u.display_name,u.updated_at,u.disabled?'禁用':'正常',button('查看',()=>userDetail(u.user_id))]))); const prev=button('上一页',async()=>{state.userOffset=Math.max(0,state.userOffset-25);await usersReload();});prev.disabled=state.userOffset===0; const next=button('下一页',async()=>{state.userOffset+=25;await usersReload();});next.disabled=state.userOffset+25>=data.total; $('content').append(actions(prev,el('span',`共 ${data.total} 位用户`),next)); }
async function usersReload(){await users();}
function modelEditor(config, onDone){
  const form=el('form','', 'card');
  const fields=[['provider_name','供应商名称'],['base_url','OpenAI-compatible Base URL'],['model_name','主模型名称'],['api_key_env','API Key 环境变量名'],['credential_ref','凭证引用'],['embedding_model','Embedding 模型（可选）'],['vision_model','视觉模型（可选）'],['timeout','超时（秒）'],['capabilities','能力标签（逗号分隔）'],['notes','备注']];
  form.append(el('h2',config?'编辑模型配置':'新增模型配置'));
  const controls={};
  for(const [key,title] of fields){const control=key==='notes'?el('textarea'):input(config?(key==='capabilities'?(config.capabilities||[]).join(','):config[key]??''):''); control.name=key; if(key==='timeout')control.type='number'; form.append(label(title,control)); controls[key]=control;}
  const enabled=el('input'); enabled.type='checkbox'; enabled.checked=config?config.enabled:true; enabled.name='enabled'; form.append(label('启用',enabled));
  const save=button(config?'保存修改':'创建配置',async()=>{const body={}; for(const [key,control] of Object.entries(controls)){let value=control.value.trim(); if(key==='timeout')value=value?Number(value):undefined; if(key==='capabilities')value=value?value.split(',').map(x=>x.trim()).filter(Boolean):[]; if(value!==undefined)body[key]=value;} body.enabled=enabled.checked; await api(config?`model-configs/${config.id}`:'model-configs',config?'PATCH':'POST',body); await onDone();},'models:write','primary'); form.append(actions(save)); return form;
}
async function models(){
  const data=await api('model-configs');
  const add=button('新增模型配置',async()=>{const d=drawer('新增模型供应商/模型配置');d.append(modelEditor(null,async()=>{d.parentElement.close();await models();}));},'models:write','primary');
  $('content').append(actions(add),el('p','凭证仅使用环境变量名或凭证引用。页面不会展示完整 API Key。'),el('p','状态说明：配置已保存表示设置已持久化；供应商可连接表示网络和凭证探测通过；真实调用成功表示已收到非空模型响应。供应商可连接不等于真实调用成功。','muted'));
  const rows=(data.configs||[]).map(c=>{
    const status=c.enabled?'启用':'停用'; const roles=(c.default_roles||[]).join(', ')||'—';
    const current=state.modelStatus[c.id]||{};
    // The API carries the last probe as metadata-only status. Hydrate the
    // table from it so a page refresh does not make a successful diagnostic
    // look like it was never run. ``current`` is only an optimistic UI
    // overlay while an operator action is in flight.
    const probe=c.status||{};
    const savedStatus=current.saved||((probe.configuration_saved===false)?'未保存':'配置已保存');
    const providerStatus=current.provider||(
      probe.provider_reachable===true?'供应商可连接':
      (probe.provider_reachable===false?'供应商不可连接':
        (probe.mode==='mock'&&probe.credential_configured===false?'未配置凭证（mock）':'尚未测试'))
    );
    const callStatus=current.call||(
      probe.real_call_success===true?'真实调用成功':
      (probe.real_call_checked===true?'真实调用未成功':'尚未测试')
    );
    const ops=actions(button('编辑',async()=>{const d=drawer('编辑模型配置');d.append(modelEditor(c,async()=>{state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),saved:'配置已保存'};d.parentElement.close();await models();}));},'models:write'),button(c.enabled?'停用':'启用',async()=>{await api(`model-configs/${c.id}/${c.enabled?'disable':'enable'}`,'POST');state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),saved:'配置已保存'};await models();},'models:write'),button('设为默认',async()=>{const role=prompt('选择默认角色：main、vision 或 embedding','main');if(role) {await api(`model-configs/${c.id}/set-default`,'POST',{role});state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),saved:'配置已保存'};await models();}},'models:write'),button('探测能力',async()=>{const result=await api(`model-configs/${c.id}/probe-capabilities`,'POST');$('message').textContent=`能力探测：${(result.capabilities||[]).join(', ')||'未识别'}；${result.diagnostic_message||''}`;},'models:test'),button('供应商连接测试',async()=>{const result=await api(`model-configs/${c.id}/test-connection`,'POST');const text=result.diagnostic?.message||result.message||'连接测试完成';const detail=result.diagnostic?.status_code?`${text}（HTTP ${result.diagnostic.status_code}）`:text;state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),provider:result.provider_reachable?'供应商可连接':(result.mode==='mock'?'未配置凭证（mock）':`供应商不可连接：${detail}`),call:result.real_call_success?'真实调用成功':(result.provider_reachable?'尚未测试':'尚未测试')};$('message').textContent=`${c.provider_name}：${detail}。这里只验证供应商连接，不代表真实模型调用成功。`;await models();},'models:test'),button('真实调用测试',async()=>{try{const result=await api(`model-configs/${c.id}/test-call`,'POST');const text=result.diagnostic_message||result.diagnostic?.message||'真实调用未成功';const detail=result.diagnostic?.status_code?`${text}（HTTP ${result.diagnostic.status_code}）`:text;state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),provider:result.provider_reachable?'供应商可连接':(result.mode==='mock'?'未配置凭证（mock）':`供应商不可连接：${detail}`),call:result.real_call_succeeded?'真实调用成功':detail};$('message').textContent=result.real_call_succeeded?'真实模型调用成功':`真实调用未成功：${detail}。已保留 mock 回退。`;}catch(error){state.modelStatus[c.id]={...(state.modelStatus[c.id]||{}),call:'真实调用未成功'};$('message').textContent=`真实调用未成功：${error.message}。已保留 mock 回退。`;}await models();},'models:test'),button('删除',async()=>{if(await confirmAction(`删除 ${c.provider_name} / ${c.model_name}？`)){await api(`model-configs/${c.id}`,'DELETE');delete state.modelStatus[c.id];await models();}},'models:write','danger'));
    return [c.provider_name,c.model_name,c.base_url,savedStatus,providerStatus,callStatus,c.api_key_configured?'已配置':'未配置',roles,status,ops];
  });
  $('content').append(table(['供应商','主模型','Base URL','配置状态','供应商连接','真实调用','凭证状态','默认角色','状态','操作'],rows));
}
function knowledgeForm(onDone){
  const form=el('form','', 'card');
  form.append(el('h2','导入公共知识文档'),el('p','运营后台只管理公共知识。原文仅用于切分和索引，不会出现在列表、审计或引用摘要之外。','muted'));
  const title=input(); title.name='title'; title.required=true; title.placeholder='例如：深蹲动作规范';
  const source=input(); source.name='source_name'; source.required=true; source.placeholder='例如：训练手册.md';
  const base=input('fitness'); base.name='knowledge_base'; base.required=true;
  const type=select([['markdown','Markdown'],['json','JSON'],['text','纯文本']],'markdown'); type.name='source_type';
  const file=el('input'); file.type='file'; file.accept='.md,.markdown,.json,.txt,application/json,text/markdown,text/plain';
  const content=el('textarea'); content.name='content'; content.required=true; content.rows=12; content.placeholder='粘贴文档内容，或选择本地 Markdown/JSON 文件';
  file.addEventListener('change',async()=>{const selected=file.files?.[0]; if(!selected)return; content.value=await selected.text(); if(!source.value)source.value=selected.name; if(selected.name.toLowerCase().endsWith('.json'))type.value='json'; else if(selected.name.toLowerCase().endsWith('.txt'))type.value='text'; else type.value='markdown';});
  form.append(label('文档标题',title),label('来源名称',source),label('知识库',base),label('文档格式',type),label('选择文件（可选）',file),label('内容',content));
  const submit=button('导入并建立索引',async()=>{if(!form.reportValidity())return; submit.disabled=true; try{await api('fitness-knowledge/documents','POST',{title:title.value.trim(),source_name:source.value.trim(),knowledge_base:base.value.trim(),source_type:type.value,content:content.value,visibility:'public',idempotency_key:`admin-kb-${Date.now()}-${Math.random().toString(36).slice(2,8)}`}); $('message').textContent='文档已导入并完成索引。'; form.reset(); base.value='fitness'; type.value='markdown'; await onDone();}finally{submit.disabled=false;}},'models:write','primary'); form.append(actions(submit)); return form;
}
async function knowledge(){
  $('content').replaceChildren();
  const status=await api('fitness-knowledge/index-status');
  const index=status.index||{};
  const c=el('section',undefined,'card'); c.append(el('h2','索引状态'),el('p',`公共文档 ${index.documents||0} 篇 · ${Object.entries(index.by_status||{}).map(([k,v])=>`${k} ${v}`).join(' · ')||'暂无索引'}`));
  const embedding=index.embedding_config||{}; c.append(el('p',`Embedding：${index.embedding||'mock'} · ${embedding.mode==='live'?'已配置':'未配置，使用 mock/关键词回退'}`,'muted'));
  $('content').append(c,knowledgeForm(async()=>{await knowledge();}));
  const data=await api('fitness-knowledge/documents');
  const rows=(data.documents||[]).map(doc=>[doc.title,doc.source_name,doc.knowledge_base,`v${doc.version}`,doc.index_status,doc.chunk_count,doc.updated_at_source||doc.updated_at||'—',actions(button('重建索引',async()=>{const result=await api(`fitness-knowledge/documents/${doc.id}/rebuild`,'POST'); $('message').textContent=`已重建索引：${result.status||'完成'}，${result.chunks||0} 个片段。`; await knowledge();},'models:write'),button('查看摘要',()=>{const d=drawer('知识文档 · '+doc.title); d.append(el('p',`来源：${doc.source_name}`),el('p',`版本：v${doc.version}`),el('p',`索引：${doc.index_status} · ${doc.chunk_count} 个片段`),el('p',`内容哈希：${doc.content_hash}`));},'models:read'))]);
  $('content').append(el('h2','公共文档'),table(['标题','来源','知识库','版本','索引状态','片段数','更新时间','操作'],rows));
}
async function userDetail(id,reveal=false){const u=await api('users/'+encodeURIComponent(id)+(reveal?'?reveal=1':'')); const d=drawer('用户详情 · '+(u.display_name||id));d.append(el('p',id),actions(button(u.disabled?'解禁用户':'禁用用户',async()=>{if(!await confirmAction(`将${u.disabled?'解禁':'禁用'}用户 ${id}，禁用后业务请求将被拒绝。`))return;await api(`users/${encodeURIComponent(id)}/${u.disabled?'enable':'disable'}`,'POST');await userDetail(id);await usersReload();},'users:write','danger'),button('显示记忆原文',async()=>{if(await confirmAction('显示此用户的记忆原文，本次查看将记录审计。'))await userDetail(id,true);}))); for(const [title,value] of [['档案快照（只读）',u.profile],['记忆'+(reveal?'原文':'（已脱敏）'),u.memory_facts],['用量（暂未聚合）',u.usage]])d.append(el('h2',title),el('pre',json(value)));}
async function audit(){const [events,changes]=await Promise.all([api('audit?limit=25&offset='+state.auditOffset),api('changes?limit=25&offset='+state.auditOffset)]);$('content').append(el('h2','访问审计'),table(['时间','管理员','结果','权限','请求'],events.events.map(e=>[e.at,e.principal||'匿名',e.outcome,e.scope,`${e.method} ${e.path}${e.query?'?'+e.query:''}`])),el('h2','变更日志'),table(['时间','管理员','对象','前 / 后哈希'],changes.items.map(c=>[c.at,c.principal,`${c.entity_type} / ${c.entity_id}`,el('pre',`${c.before_hash}\n${c.after_hash}`)])));const prev=button('上一页',async()=>{state.auditOffset=Math.max(0,state.auditOffset-25);await render();});prev.disabled=state.auditOffset===0;const next=button('下一页',async()=>{state.auditOffset+=25;await render();});next.disabled=state.auditOffset+25>=events.total&&changes.items.length<25;$('content').append(actions(prev,next));}
if(sessionStorage.getItem('adminToken'))boot().catch(e=>{logout();$('login-error').textContent=e.message;});else logout();
