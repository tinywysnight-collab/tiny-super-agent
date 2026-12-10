// Generated from src/agents.ts by node build-phase1.mjs
// Browser-local Agent definitions and the management views for the Phase 1 prototype.
                                             
                        
                                                                 
                                                                                                   
  
                                                                                       
                                           
                                         

const agentSourceLabels                           ={github:'GitHub PR',telegram:'Telegram 私聊',web:'Router 网页会话'};
const agentSources=Object.keys(agentSourceLabels)                 ;
const initialAgentRoutes={github:'pr-tracker@1.0.0',telegram:'im-worker@1.0.0',web:'task-worker@1.0.0'};
const demoDefaultModel='demo/standard';
const demoModelOptions=['demo/fast','demo/reasoning'];
const effectiveModel=(agent                 )=>agent?.model||demoDefaultModel;
const agentKey=(agent                )=>agent.id+'@'+agent.version;
const agentKind=(agent                )=>agent.kind==='plugin'?'本地插件':'通用 Agent';
const agentURL=(agent                )=>'#agents/view/'+encodeURIComponent(agentKey(agent));
const prEntry='pr_tracker.agent:run';
const releaseEntry='release_check.agent:run';
const pythonEntry=/^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*$/;
const canDispatch=(agent                )=>agent.kind==='config'||agent.runtime==='python';

function upgradePluginEntries(registry              ){
  for(const agent of registry.definitions){
    if(agent.kind!=='plugin'||agent.runtime)continue;
    if(agent.entry==='plugins/pr-tracker.mjs#run')agent.entry=prEntry;
    if(agent.entry==='plugins/release-check.mjs#run')agent.entry=releaseEntry;
    agent.runtime=pythonEntry.test(agent.entry)?'python':'legacy-demo';
  }
  // Keep old threads bound to their original definition. Use the demo defaults
  // for new dispatches if an earlier custom module has no Python entry point.
  for(const source of agentSources){
    const bound=findAgent(registry,registry.routes[source]);
    if(bound&&!canDispatch(bound))registry.routes[source]=initialAgentRoutes[source];
  }
}

function initialRegistry()              {
  return {routes:{...initialAgentRoutes},definitions:[
    {id:'pr-tracker',version:'1.0.0',name:'PR 跟踪 Worker',kind:'plugin',runtime:'python',instructions:'跟踪 PR 评论，确认读者后生成变更摘要。',entry:prEntry,skills:[],mcp:[]},
    {id:'im-worker',version:'1.0.0',name:'IM 任务 Worker',kind:'config',instructions:'把聊天里的委托整理成清单，并将后续补充合并到原任务。',skills:['checklist'],mcp:[],entry:''},
    {id:'task-worker',version:'1.0.0',name:'任务 Worker',kind:'config',instructions:'接收网页委托，整理任务清单并回传结果。',skills:['checklist'],mcp:[],entry:''}
  ]};
}
function findAgent(registry              ,key       ){return registry.definitions.find(a=>agentKey(a)===key);}
function demoBehavior(agent                ){
  if(agent.kind==='plugin'){
    if(agent.entry===prEntry)return 'summary';
    if(agent.entry===releaseEntry)return 'checklist';
    return 'plugin';
  }
  if(agent.skills.includes('pr-summary'))return 'summary';
  return agent.skills.includes('checklist')?'checklist':'generic';
}

function setupAgentUI(read                  , write                                                               , tryTask                                        ){
  const page=document.getElementById('agentPage') ;
  const sourceOf=(registry              ,key       )=>agentSources.filter(s=>registry.routes[s]===key);
  const button=(text       ,href       ,primary=false)=>'<a class="ag-button'+(primary?' primary':'')+'" href="'+safe(href)+'">'+text+'</a>';
  const typeMark=(a                )=>'<span class="ag-mark '+a.kind+'">'+icon(a.kind==='plugin'?'file':'agent')+'</span>';
  const tags=(values         )=>values.length?values.map(v=>'<code class="ag-tag">'+safe(v)+'</code>').join(' '):'未配置';
  const tabs=(routes        )=>'<nav class="ag-tabs" aria-label="Agent 管理导航"><a href="#agents" '+(!routes?'aria-current="page"':'')+'>全部 Agent</a><a href="#agents/routes" '+(routes?'aria-current="page"':'')+'>Router 派单规则</a></nav>';
  const heading=(name       ,actions='',back=false)=>(back?'<a class="ag-back" href="#agents">← 全部 Agent</a>':'')+'<header class="ag-heading"><h1>'+name+'</h1><div class="ag-actions">'+actions+'</div></header>';
  const field=(label       ,name       ,control       )=>'<div class="ag-field"><label for="ag-'+name+'">'+label+'</label>'+control+'</div>';
  const input=(name       ,value='',attrs='')=>'<input id="ag-'+name+'" name="'+name+'" value="'+safe(value)+'" '+attrs+'>';
  const message='<p class="ag-message" role="status"></p>';
  const showMessage=(text       )=>{const target=page.querySelector('.ag-message');if(target)target.textContent=text;};

  function catalog(registry              ){
    const actions=button('登记本地插件','#agents/plugin')+button('+ 创建 Agent','#agents/new',true);
    const latest=new Map                        ();
    for(const a of registry.definitions){
      const other=latest.get(a.id);
      if(!other||a.version.localeCompare(other.version,'en',{numeric:true})>0)latest.set(a.id,a);
    }
    const cards=[...latest.values()].map(a=>{
      const bindings=sourceOf(registry,agentKey(a)).map(s=>agentSourceLabels[s]).join(' / ');
      return '<a class="ag-card" href="'+agentURL(a)+'"><div class="ag-card-top">'+typeMark(a)+'<span>'+agentKind(a)+'</span></div>'+
        '<h2>'+safe(a.name)+'</h2><code>'+safe(agentKey(a))+'</code><p>'+safe(a.instructions)+'</p>'+
        '<div class="ag-card-bottom"><span>'+safe(bindings||'尚未绑定来源')+'</span>'+icon('chevron')+'</div></a>';
    }).join('');
    return heading('Agent',actions)+tabs(false)+'<div class="ag-cards">'+cards+'</div>';
  }
  function details(a                ){
    const attrs=a.kind==='plugin'?[['插件运行时',canDispatch(a)?'Python':'历史演示入口 · 登记 Python 新版本后可派单'],['插件入口','<code>'+safe(a.entry)+'</code>']]:[['Skills',tags(a.skills)],['MCP 工具',tags(a.mcp)]];
    const model=a.kind==='plugin'?'由插件开发者选择，用量见任务中的调用记录':'<code>'+safe(effectiveModel(a))+'</code>'+(a.model?'':'（工作区默认）');
    const items=[['运行方式',agentKind(a)],['Agent ID / 版本','<code>'+safe(agentKey(a))+'</code>'],['模型',model],...attrs];
    const sources=sourceOf(read(),agentKey(a)).map(s=>agentSourceLabels[s]).join('、')||'尚未绑定来源';
    const versions=read().definitions.filter(other=>other.id===a.id);
    if(versions.length>1){
      const links=versions.map(other=>agentKey(a)===agentKey(other)?'<strong>'+safe(other.version)+'</strong>':'<a href="'+agentURL(other)+'">'+safe(other.version)+'</a>');
      items.push(['切换版本',links.join(' · ')]);
    }
    return heading(safe(a.name),button('创建新版本','#agents/edit/'+encodeURIComponent(agentKey(a))),true)+
      '<div class="ag-detail"><section class="ag-panel"><h2>Agent 定义</h2><p class="ag-description">'+safe(a.instructions)+'</p><dl>'+
      items.map(([k,v])=>'<div><dt>'+k+'</dt><dd>'+v+'</dd></div>').join('')+'<div><dt>派单来源</dt><dd>'+safe(sources)+' · <a href="#agents/routes">配置规则</a></dd></div></dl></section>'+
      (canDispatch(a)?'<form class="ag-panel ag-form" data-ag-form="trial"><h2>试派任务</h2><p class="ag-hint">在跨渠道 Router 中创建一条 thread，用此版本模拟执行。</p>'+
      field('任务内容','trial','<textarea id="ag-trial" name="body" rows="3" required maxlength="1800" placeholder="输入要交给这个 Agent 的任务"></textarea>')+message+
      '<button class="ag-button primary">派发并打开子会话</button></form>':'')+'</div>';
  }
  function modelFields(model=''){
    const custom=!!model&&!demoModelOptions.includes(model);
    const options=[['','使用工作区默认模型（'+demoDefaultModel+'）'],...demoModelOptions.map(id=>[id,id]),['custom','自定义模型…']];
    const selected=custom?'custom':model;
    const select='<select id="ag-model" name="model">'+options.map(([value,label])=>
      '<option value="'+value+'"'+(value===selected?' selected':'')+'>'+label+'</option>').join('')+'</select>';
    return field('模型','model',select)+'<div id="ag-custom-model"'+(custom?'':' hidden')+'>'+
      field('模型标识','modelId',input('modelId',custom?model:'','maxlength="160" placeholder="供应商/模型 ID 或部署名称" required '+(custom?'':'disabled')))+'</div>';
  }
  function editor(plugin        ,prior                 ){
    const next=prior?.version.split('.').map(Number);
    if(next)next[2]++;
    const ident=input('id',prior?.id,'required maxlength="64" pattern="[a-z][a-z0-9\\-]{0,63}" placeholder="例如 release-assistant" '+(prior?'readonly':''));
    const common=field('名称','name',input('name',prior?.name,'required maxlength="80" placeholder="例如 发布助手"'))+
      '<div class="ag-two">'+field('Agent ID','id',ident)+field('版本','version',input('version',next?.join('.')||'1.0.0','required maxlength="30" pattern="[0-9]+[.][0-9]+[.][0-9]+"'))+'</div>'+
      field(plugin?'插件职责':'职责指令','instructions','<textarea id="ag-instructions" name="instructions" required maxlength="2000" rows="3" placeholder="描述任务目标和交付物">'+safe(prior?.instructions||'')+'</textarea>');
    const config=field('Skills','skills',input('skills',prior?.skills.join(', '),'placeholder="pr-summary, checklist" maxlength="500"'))+
      field('MCP 工具','mcp',input('mcp',prior?.mcp.join(', '),'placeholder="github, docs" maxlength="500"'))+'<p class="ag-hint">多个名称用逗号分隔。原型可模拟 pr-summary 和 checklist 两种 skill。</p>';
    const manifest=field('Python 插件入口','entry',input('entry',prior?.runtime==='python'?prior.entry:'','required maxlength="220" placeholder="release_check.agent:run"'))+
      '<p class="ag-hint">插件自行选择模型。适配器可随运行上报模型和 token 用量。本地演示使用模拟调用记录。</p>';
    const title=prior?'创建 Agent 新版本':plugin?'登记本地插件':'创建通用 Agent';
    return heading(title,'',true)+'<form class="ag-panel ag-form ag-editor" data-ag-form="'+(plugin?'plugin':'config')+'">'+
      (plugin&&!prior?'<button type="button" class="ag-text-action" data-ag-example>填入发布检查插件示例</button>':'')+common+(plugin?manifest:modelFields(prior?.model)+config)+message+
      '<div class="ag-actions"><a href="#agents" class="ag-button">取消</a><button class="ag-button primary">'+(plugin?'登记插件':'保存 Agent')+'</button></div></form>';
  }
  function routing(registry              ){
    const controls=agentSources.map(source=>field(agentSourceLabels[source],source,'<select name="'+source+'" id="ag-'+source+'">'+
      registry.definitions.filter(canDispatch).map(a=>'<option value="'+safe(agentKey(a))+'" '+(registry.routes[source]===agentKey(a)?'selected':'')+'>'+safe(a.name+' · '+agentKey(a))+'</option>').join('')+'</select>')).join('');
    return heading('Agent')+tabs(true)+'<form class="ag-panel ag-form ag-editor" data-ag-form="routes"><h2>跨渠道 Router</h2>'+
      '<p class="ag-hint">按来源选择 Agent 版本。规则用于新任务，已有 thread 继续使用派单时的版本。</p>'+controls+message+
      '<div class="ag-actions">'+button('打开 Router 会话','#router/sources')+'<button class="ag-button primary">保存规则</button></div></form>';
  }
  let previousPath='', renderedRegistry='';
  function draw(){
    const hash=location.hash;
    if(hash.split('/')[0]!=='#agents'){previousPath='';return;}
    const [,view,param]=hash.split('/');
    let key='';
    try{key=decodeURIComponent(param||'');}catch{/* The missing-definition view handles invalid links. */}
    const registry=read();
    const signature=JSON.stringify(registry);
    if(previousPath===hash&&(signature===renderedRegistry||['new','edit','plugin'].includes(view)))return;
    const draft=previousPath===hash?page.querySelector                     ('#ag-trial')?.value:undefined;
    previousPath=hash;renderedRegistry=signature;
    const a=findAgent(registry,key);
    if(view==='new'||view==='plugin')page.innerHTML=editor(view==='plugin');
    else if(view==='routes')page.innerHTML=routing(registry);
    else if(view==='view'&&a)page.innerHTML=details(a);
    else if(view==='edit'&&a)page.innerHTML=editor(a.kind==='plugin',a);
    else if(!view)page.innerHTML=catalog(registry);
    else page.innerHTML=heading('找不到这个 Agent 版本','',true);
    if(draft!==undefined){const box=page.querySelector                     ('#ag-trial');if(box)box.value=draft;}
  }
  page.addEventListener('change',e=>{
    const select=e.target                     ;
    if(select.id!=='ag-model')return;
    const custom=select.value==='custom';
    page.querySelector             ('#ag-custom-model') .hidden=!custom;
    const modelId=page.querySelector                  ('#ag-modelId') ;
    modelId.disabled=!custom;
    if(custom)modelId.focus();
  });
  page.addEventListener('click',e=>{
    if(!(e.target               ).closest('[data-ag-example]'))return;
    const form=page.querySelector('form') ;
    const values={name:'发布检查助手',id:'release-check',version:'1.0.0',entry:releaseEntry,instructions:'把发布事项整理为检查清单，并记录后续补充。'};
    for(const [name,value] of Object.entries(values))(form.elements.namedItem(name)                    ).value=value;
  });
  page.addEventListener('submit',async e=>{
    e.preventDefault();
    const form=e.target                   ;
    const data=new FormData(form);
    const value=(name       )=>String(data.get(name)||'').trim();
    const list=(name       )=>[...new Set(value(name).split(/[,，\n]/).map(s=>s.trim()).filter(Boolean))];
    const submit=form.querySelector                   ('button:not([type="button"])') ;
    if(submit.disabled)return;
    const from=location.hash;
    submit.disabled=true;
    try{
      if(form.dataset.agForm==='routes'){
        await write(r=>{for(const s of agentSources){if(!findAgent(r,value(s)))throw Error('所选版本已不可用。');}for(const s of agentSources)r.routes[s]=value(s);});
        if(location.hash===from)showMessage('已保存，新任务将使用这些版本。');
      }else if(form.dataset.agForm==='trial'){
        if(!value('body'))throw Error('请输入任务内容。');
        await tryTask(decodeURIComponent(from.split('/')[2]),value('body'));
      }else{
        const plugin=form.dataset.agForm==='plugin';
        const model=value('model')==='custom'?value('modelId'):value('model');
        if(value('model')==='custom'&&!model)throw Error('请输入模型标识。');
        const a                ={id:value('id'),version:value('version'),name:value('name'),instructions:value('instructions'),
          kind:plugin?'plugin':'config',runtime:plugin?'python':undefined,skills:list('skills'),mcp:list('mcp'),entry:value('entry'),model:plugin?undefined:model||undefined};
        if(!a.name||!a.instructions||(plugin&&!a.entry))throw Error('请补全 Agent 定义。');
        if(plugin&&!pythonEntry.test(a.entry))throw Error('请输入 Python 模块名和函数，例如 release_check.agent:run。');
        await write(r=>{
          if(findAgent(r,agentKey(a)))throw Error('这个 Agent ID 和版本已经登记，请更换版本或 ID。');
          if(r.definitions.some(other=>other.id===a.id&&other.kind!==a.kind))throw Error('这个 ID 已用于另一种 Agent，请更换 ID。');
          r.definitions.push(a);
        });
        if(location.hash===from)location.hash=agentURL(a);
      }
    }catch(error){if(location.hash===from)showMessage(error instanceof Error?error.message:'保存失败，请重试。');}
    finally{submit.disabled=false;}
  });
  return draw;
}
