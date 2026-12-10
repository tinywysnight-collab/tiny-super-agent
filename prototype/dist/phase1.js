// Generated from src/phase1.ts by node build-phase1.mjs
// Local source simulators, event routing and independently scheduled worker turns.
                                                                                   
                                                  
                    
                                                                          
                                                                             
  
                                                   
                                                                                                                                                                                            
                                                                                                                                                                      ;
                                                                                                                                                                                                                              
(() => {
                                              
                                                 
                                                           
                                       
                              
                                                                                                                          
                                                                      
                                                                                                                                                  
                                                           
                                                                                                                                                                                                               
                                                                                                                                                                                                             
                                                                 
                                                                                                              
                                                                                                                           

  const key = 'agentos.phase1.workspace.v2';
  const legacyKey = 'agentos.phase1.replay.v1';
  const routerId='sources';
  const routerHref='#router/'+routerId;
  const channels = { github: 'GitHub', telegram: 'Telegram', web: '网页', worker: 'Worker' };
  const stages = { running: '执行中', waiting: '等你回复', resuming: '处理中', done: '已回传 · 跟踪中' };
  const sampleTitle = '导出结果支持 CSV';
  const samplePR = '新增 CSV 导出，并保留当前筛选条件。';
  const sampleIM = '整理发布清单：更新帮助文档、确认值班人、上线后检查告警。';
  const uid = () => globalThis.crypto?.randomUUID?.() ?? Date.now().toString(36) + Math.random().toString(36).slice(2);
  const timeFormat = new Intl.DateTimeFormat('zh-CN', {hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  const dom = (id        ) => document.getElementById(id) ;
  const timers = new Map                                  ();
  const drafts = new Map               ();
  const selection                                  = {};
  let store        = {tasks:[],messages:[],events:[],registry:initialRegistry()};
  let memoryOnly = false;
  let formKey = '';
  let replyTask                ;
  let detailSeat          = 'board';

  // The former paired replay already has stable task, origin and worker IDs.
  function migrateOld()        {
    const raw = localStorage.getItem(legacyKey);
    if (!raw) return store;
                                                                                                                                              
    const old      = JSON.parse(raw);
    if (!Array.isArray(old.tasks) || !Array.isArray(old.messages)) return store;
    const tasks = old.tasks.map(t => ({...t, routerSessionId:routerId,agentKey:initialAgentRoutes[t.origin.source], title:t.origin.source === 'github' ? sampleTitle : '整理发布清单'}));
    const messages          = [];
    for (const m of old.messages) {
      const task = tasks.find(t=>t.origin.source===m.source && t.origin.conversation===m.conversation);
      if (!task) continue;
      const kind = m.kind==='request' ? 'request' : m.kind==='question' ? 'question' : m.kind==='result' ? 'result' : 'comment';
      messages.push({id:m.id,taskId:task.id,via:kind==='result'||kind==='question'?'worker':m.source,actor:m.actor,text:m.text,kind,time:m.time,replyTo:m.replyTo});
    }
    return {tasks,messages,events:old.events || [],registry:initialRegistry()};
  }
  function read()        {
    if (memoryOnly) return store;
    try {
      const raw = localStorage.getItem(key);
      if (raw) {
        const state      =JSON.parse(raw);
        state.registry??=initialRegistry();
        upgradePluginEntries(state.registry);
        for(const task of state.tasks){
          task.routerSessionId??=routerId;
          task.agentKey??=initialAgentRoutes[task.origin.source];
          const definition=findAgent(state.registry,task.agentKey);
          if(definition?.kind==='config')task.model??=effectiveModel(definition);
        }
        return state;
      }
      const state = migrateOld();
      localStorage.setItem(key,JSON.stringify(state));
      return state;
    } catch {memoryOnly=true;return store;}
  }
  function commit(apply                     ) {
    const write = () => {
      store = read();
      apply(store);
      if (!memoryOnly) {
        try {localStorage.setItem(key,JSON.stringify(store));} catch {memoryOnly=true;}
      }
      present();
    };
    if (navigator.locks) return navigator.locks.request(key,write);
    write();
  }
  function sourceLabel(t     ) {
    if(t.origin.source==='github')return 'PR #'+t.origin.conversation.split('/').pop();
    return t.origin.source==='web'?'网页 · 跨渠道 Router':'Telegram 私聊';
  }
  function historyOf(s      ,t     ) {return s.messages.filter(m=>m.taskId===t.id);}
  function log(s      ,t     ,text       ) {s.events.push({taskId:t.id,text,time:Date.now()});}
  const prReference=/(?:(?:https?:\/\/)?github\.com\/)?([\w.-]+\/[\w.-]+)(?:\/pull\/|\s*#)([1-9]\d*)|(?:\bPR\s*#?\s*|#)([1-9]\d*)/gi;
  function prTargets(tasks       ,body       ){
    const refs=Array.from(body.matchAll(prReference));
    const matches=new Set      ();
    for(const ref of refs){
      const number=ref[2]||ref[3];
      for(const task of tasks){
        if(task.origin.source!=='github')continue;
        const [repo,pr]=task.origin.conversation.toLowerCase().split('/pull/');
        if(pr===number&&(!ref[1]||repo===ref[1].toLowerCase()))matches.add(task);
      }
    }
    return {explicit:refs.length>0,matches:[...matches]};
  }
  function openOnly(body       ){
    const rest=body.replace(prReference,'').replace(/[\s，,。.!！]/g,'');
    return /^(?:请|帮我)?(?:继续跟踪|继续追踪|继续|跟踪|打开|查看|回到|进入)?(?:这条|这个|原来的?)?(?:PR|thread|子会话|任务)?$/i.test(rest);
  }
  function forwardFromRouter(s      ,turn           ,task     ){
    turn.thread=task.workerSession.id;
    delete turn.candidates;
    if(openOnly(turn.body)){
      turn.reply='已打开 '+sourceLabel(task)+' 的原子会话。';
      return;
    }
    ingest(s,{...task.origin,id:turn.id,event:'thread.reply',actor:'林晓',text:turn.body,threadId:task.workerSession.id,replyTo:task.origin.id});
    turn.reply='已把这条消息交给 '+sourceLabel(task)+' 的原子会话。';
  }
  async function sendFromRouter(body       ){
    let selected               ;
    await commit(s=>{
      const tasks=s.tasks.filter(t=>t.routerSessionId===routerId);
      const {explicit,matches}=prTargets(tasks,body);
      const answer=audienceAnswer(body);
      if(!explicit&&!answer){
        ingest(s,{source:'web',conversation:routerId,id:uid(),event:'web.task',actor:'林晓',text:body});
        return;
      }
      const candidates=explicit?matches:tasks.filter(t=>t.stage==='waiting'&&demoBehavior(findAgent(s.registry,t.agentKey) )==='summary');
      const turn           ={id:uid(),time:Date.now(),body,reply:''};
      (s.routerTurns??=[]).push(turn);
      if(candidates.length===1){
        selected=candidates[0];forwardFromRouter(s,turn,selected);
      }else if(candidates.length){
        turn.reply='这条消息交给哪一项任务？';
        turn.candidates=candidates.map(t=>t.workerSession.id);
      }else{
        turn.reply=explicit?'这个会话还没有跟踪所引用的 PR。请核对仓库和编号，或先在模拟 GitHub 创建 PR。':'当前没有任务在等你确认摘要读者。请进入要继续的子会话。';
      }
    });
    if(selected&&location.hash===routerHref)go('board',selected);
  }
  async function chooseRouterTarget(turnId       ,threadId       ){
    let selected               ;
    await commit(s=>{
      const turn=s.routerTurns?.find(r=>r.id===turnId);
      if(!turn?.candidates?.includes(threadId))return;
      selected=s.tasks.find(t=>t.routerSessionId===routerId&&t.workerSession.id===threadId);
      if(selected)forwardFromRouter(s,turn,selected);
    });
    if(selected&&location.hash===routerHref)go('board',selected);
  }
  function audienceAnswer(text       )                    {
    let answer=text.replace(prReference,'').replace(/^\s*@[\w.-]+/,'').trim();
    answer=answer.replace(/^[\s，,：:的]*(?:(?:这次|这份|这篇|本次)(?:的)?)?(?:摘要)?[\s，,：:]*/,'');
    const match=answer.match(/^(?:(?:请)?(?:写给|发给|给|面向|针对)|(?:目标)?(?:读者|受众)(?:是|为))?\s*(销售|研发)(?:团队|同事|人员)?(?:看|阅读)?(?:就好|即可)?[。！!\s]*$/);
    return match?.[1]                      ;
  }
  function prCommentIntent(text       ,agent                ,via    ,waiting        )              {
    const message=text.trim();
    const handles=['agent','agentos',agent.id.toLowerCase()];
    const mentions=message.matchAll(/(?:^|[^\w@])@([\w-]+(?:\.[\w-]+)*)/g);
    const addressed=Array.from(mentions,m=>m[1].toLowerCase()).some(handle=>handles.includes(handle))||
      message.includes('@'+agent.name)||/^(?:请问\s*)?(?:agent(?:os)?|机器人|助手)[，,：:\s]/i.test(message);
    const request=message.replace(/^(?:@[\w.-]+[，,：:\s]*)+/,'').trim()
      .replace(/^(?:(?:请问|请|麻烦|帮我|帮忙|能否|可以|能不能|再)\s*)+/,'')
      .replace(/^(?:根据|结合|按照).{1,32}?(?=更新|刷新|重写|重新|生成|把)/,'');
    const verbFirst=/^(?:更新|刷新|重写|重新(?:整理|生成|写)|生成)(?:一下|一份|一个|下)?\s*(?:这份|这个|当前|最新的?|本次)?\s*(?:PR\s*的?)?(?:摘要|总结)/i;
    const objectFirst=/^把(?:这份|最新的?)?(?:PR\s*的?)?(?:摘要|总结)(?:再|重新)?(?:更新|整理|生成|写)(?:一下|下)?/i;
    const action=request.match(verbFirst)??request.match(objectFirst);
    if(action&&/^(?:吧|吗|好吗|谢谢|给(?:销售|研发)看)?(?:[，,。！？!?\s]|$)/.test(request.slice(action[0].length)))return 'summarize';
    if(audienceAnswer(message)&&(via==='web'||waiting||addressed))return 'audience';
    if(addressed||via==='web'&&/[?？]/.test(message))return 'ask';
    return 'note';
  }
  function ingest(s      ,e      )                 {
    const now=Date.now();
    const opens=e.event==='pull_request.opened'||e.event==='im.task'||e.event==='web.task';
    const via=e.event==='thread.reply'?'web':e.source;
    const addressed=s.tasks.filter(t=>t.origin.source===e.source&&t.origin.conversation===e.conversation);
    const repeated=addressed.find(t=>(e.event!=='thread.reply'||t.workerSession.id===e.threadId)
      &&s.messages.some(m=>m.taskId===t.id&&m.via===via&&m.id===e.id));
    if(repeated)return repeated;
    let task               ;
    if (opens) {
      if(e.event==='pull_request.opened'&&addressed[0])return addressed[0];
      const definition=findAgent(s.registry,e.agentKey??s.registry.routes[e.source]);
      if(!definition||!canDispatch(definition))return;
      task={id:uid(),routerSessionId:routerId,agentKey:agentKey(definition),model:definition.kind==='config'?effectiveModel(definition):undefined,title:e.title??e.text.slice(0,44),origin:{source:e.source,conversation:e.conversation,id:e.id},
        workerSession:{id:uid()},stage:'running',wakeAt:now+(e.source==='github'?900:2600)};
      s.tasks.unshift(task);
      log(s,task,e.event+' · Router 已委派给 '+definition.name+' · '+task.agentKey);
    } else if(e.event==='thread.reply'){
      task=addressed.find(t=>t.workerSession.id===e.threadId);
    } else if(e.event==='issue_comment.created'){
      task=addressed[0];
    } else {
      task=addressed.find(t=>s.messages.some(m=>m.taskId===t.id&&m.id===e.replyTo&&m.via!=='web'));
    }
    if(!task)return;
    const entry      ={id:e.id,taskId:task.id,via,actor:e.actor,text:e.text,kind:opens?'request':'comment',time:now,replyTo:e.replyTo};
    s.messages.push(entry);
    if(!opens){
      log(s,task,channels[via]+'跟进已投递到原 Worker thread');
      if(task.origin.source==='github'){
        entry.intent=prCommentIntent(e.text,findAgent(s.registry,task.agentKey) ,via,task.stage==='waiting');
        if(via==='github'&&entry.intent==='note')return task;
      }
      const audience=audienceAnswer(e.text);
      if(audience)task.workerSession.audience=audience;
      if(task.stage!=='waiting'||task.workerSession.audience||entry.intent==='ask'||entry.intent==='summarize'){
        task.stage='resuming';task.wakeAt??=now+850;
      }
    }
    return task;
  }
  function createPR(s      ,title       ,body       ) {
    const number=s.tasks.reduce((n,t)=>t.origin.source==='github'?Math.max(n,Number(t.origin.conversation.split('/').pop())||0):n,127)+1;
    return ingest(s,{event:'pull_request.opened',source:'github',conversation:'agentos/workspace/pull/'+number,id:uid(),
      title,actor:'陆宁',text:body||title}) ;
  }
  function sendIM(s      ,text       ) {
    const title=text.split(/[：:\n]/)[0].slice(0,44);
    return ingest(s,{event:'im.task',source:'telegram',conversation:'private/lin-xiao',id:uid(),actor:'林晓',text,title:title||text.slice(0,44)}) ;
  }
  function workerTurn(s      ,id       ) {
    const t=s.tasks.find(item=>item.id===id);
    if(!t||t.wakeAt===null||t.wakeAt>Date.now())return;
    t.wakeAt=null;
    const entries=historyOf(s,t);
    const request=entries.find(m=>m.kind==='request');
    const notes=entries.filter(m=>m.kind==='comment');
    const agent=findAgent(s.registry,t.agentKey) ;
    const behavior=demoBehavior(agent);
    const pending=entries.slice(entries.findLastIndex(m=>m.via==='worker')+1);
    const trigger=pending.findLast(m=>m.intent&&m.intent!=='note');
    const answerQuestion=behavior==='summary'&&trigger?.intent==='ask';
    const question=behavior==='summary'&&!t.workerSession.audience&&!answerQuestion;
    let text       ;
    if(question){
      text='这份摘要要写给研发还是销售？后续补充也会进入这个 thread。';
      t.stage='waiting';
    }else if(behavior==='summary'){
      const audience=t.workerSession.audience;
      const facts=notes.filter(m=>m.intent?m.intent==='note':!audienceAnswer(m.text));
      text=(answerQuestion?'当前 PR 的变更与讨论':audience+'摘要')+' · '+t.title+'\n'+(request?.text??t.title);
      if(facts.length)text+='\n跟进要点：'+facts.map(m=>m.text).join('；');
      if(!audience)text+='\n摘要读者仍待确认。给销售看，还是给研发看？';
      t.stage=audience?'done':'waiting';
    }else if(behavior==='checklist'){
      const body=(request?.text??t.title).replace(/^.{1,18}清单[：:]/,'').replace(/[。；;]+$/,'');
      const items=body.split(/[、；;\n]+/).map(item=>item.trim()).filter(Boolean);
      text='任务清单\n'+items.map(item=>'□ '+item).join('\n');
      if(notes.length)text+='\n后续补充\n'+notes.map(m=>'□ '+m.text).join('\n');
      t.stage='done';
    }else{
      const detail=notes.map(m=>m.text);
      text=[behavior==='plugin'?'插件模拟结果':'任务摘要',request?.text??t.title,...detail].join('\n');
      t.stage='done';
    }
    // Worker output is an outbound entry. It never re-enters intake as a new request.
    const runId=uid();
    s.messages.push({id:runId,taskId:t.id,via:'worker',actor:agent.name,kind:question?'question':'result',
      text,time:Date.now(),replyTo:t.origin.id,calls:demoCalls(runId,agent,t.model,question)});
    log(s,t,(question?'追问':'结果')+'已发回'+sourceLabel(t));
  }
  function syncTimers(){
    for(const [id,old] of timers){
      if(store.tasks.find(t=>t.id===id)?.wakeAt!==old.at){clearTimeout(old.timer);timers.delete(id);}
    }
    for(const t of store.tasks){
      if(t.wakeAt===null||timers.has(t.id))continue;
      const at=t.wakeAt;
      const timer=window.setTimeout(()=>{timers.delete(t.id);void commit(s=>workerTurn(s,t.id));},Math.max(0,at-Date.now()));
      timers.set(t.id,{at,timer});
    }
  }
  function element(tag       ,css       ,text        ){
    const n=document.createElement(tag);n.className=css;if(text!==undefined)n.textContent=text;return n;
  }
  const path=(surface        ,part='')=>'#phase1'+(surface==='board'?(part?'/thread':''):'/'+surface)+(part?'/'+encodeURIComponent(part):'');
  function link(label       ,href       ,css=''){const a=document.createElement('a');a.textContent=label;a.href=href;a.className=css;return a;}
  function stageLabel(t     ){return t.stage==='done'&&t.origin.source!=='github'?'已完成':stages[t.stage];}
  function status(t     ){return element('span','ticket-status '+t.stage,stageLabel(t));}
  function go(surface        ,t     ){location.hash=path(surface,surface==='board'?t.workerSession.id:t.id);}
  function route(){
    const [,area,id]=location.hash.split('/');
    const surface        =area==='github'||area==='telegram'?area:'board';
    return {surface,id:id||'',creating:surface!=='board'&&id==='new'};
  }
  function messageNode(m      ){
    const row=element('article','thread-entry '+m.kind);
    const meta=element('div','message-meta');
    const label=m.via==='worker'?(m.kind==='question'?'追问':'结果'):channels[m.via];
    meta.append(element('strong','',m.actor),element('span','via',label),element('time','',timeFormat.format(m.time)));
    row.append(meta,element('p','',m.text));
    return row;
  }
  function openRouterChat(active      ){
    const tasks=store.tasks.filter(t=>t.routerSessionId===routerId);
    const threads=tasks.map(t=>({
      id:t.workerSession.id,title:t.title,status:t.stage,label:stageLabel(t),source:sourceLabel(t),agent:findAgent(store.registry,t.agentKey) .name,agentKey:t.agentKey,usage:summarizeUsage(historyOf(store,t)),
      glyph:t.origin.source==='github'?'pull':t.origin.source==='telegram'?'send':'chat',
      href:path('board',t.workerSession.id),originHref:t.origin.source==='web'?routerHref:path(t.origin.source,t.id)
    }));
    const byTask=new Map(tasks.map((t,i)=>[t.id,threads[i]]         ));
    const messages              =[];
    for(const m of store.messages){
      const thread=byTask.get(m.taskId);
      if(!thread||(active&&active.id!==m.taskId))continue;
      if(active){
        const user=m.via!=='worker';
        messages.push({at:m.time,body:m.text,user,author:user?m.actor+' · '+channels[m.via]:m.actor,
          receipt:user?undefined:'已回传 · '+thread.source});
      }else if(m.kind==='request'){
        messages.push({at:m.time,body:m.text,user:true,author:m.actor+' · '+thread.source});
        messages.push({at:m.time,body:'已委派给'+thread.agent+'。',author:'Router',task:thread});
      }else if(m.kind==='result'&&thread.originHref===routerHref){
        messages.push({at:m.time,body:m.text,author:thread.agent});
      }
    }
    if(!active){
      const byThread=new Map(threads.map(t=>[t.id,t]));
      for(const turn of store.routerTurns??[]){
        const choices=turn.candidates?.flatMap(id=>{
          const t=byThread.get(id);
          return t?[{turn:turn.id,thread:id,label:t.source+' · '+t.title}]:[];
        });
        messages.push({at:turn.time,body:turn.body,user:true,author:'林晓 · 网页'},
          {at:turn.time,body:turn.reply,author:'Router',task:byThread.get(turn.thread??''),choices});
      }
      messages.sort((a,b)=>a.at-b.at);
    }
    showChannelSession({key:active?.workerSession.id||routerHref,title:'跨渠道 Router',parentHref:routerHref,choose:chooseRouterTarget,
      selected:active?.workerSession.id,tasks:threads,messages,send:body=>{
        if(active){deliverReply(active,'board',body);return;}
        void sendFromRouter(body);
      }});
  }
  // These fixtures stand in for receipt metadata returned by the simulated adapters.
  function demoCalls(runId       ,agent                ,configuredModel                 ,question        )                      {
    const call=(n       ,model       ,inputTokens       ,outputTokens       )=>({id:runId+'/'+n,model,inputTokens,outputTokens});
    if(agent.kind==='config')return [call(1,configuredModel||effectiveModel(agent),96,28)];
    if(agent.entry===prEntry){
      const calls=[call(1,'demo/fast',80,18)];
      if(!question)calls.push(call(2,'demo/review',140,40));
      return calls;
    }
    if(agent.entry===releaseEntry)return [call(1,'demo/checklist',72,24)];
    // An arbitrary local plugin has supplied no usage report in this demo.
  }
  function summarizeUsage(entries        )             {
    const calls=new Map                  ();
    let reported=false,partial=false;
    for(const entry of entries){
      if(entry.via!=='worker')continue;
      if(!entry.calls){partial=true;continue;}
      reported=true;
      for(const call of entry.calls)calls.set(call.id,call);
    }
    if(!reported)return {label:'未上报',lines:[]};
    const models=new Map                                                                                        ();
    let total=0,hasCounts=calls.size===0;
    for(const call of calls.values()){
      const name=call.model||'模型未上报';
      const group=models.get(name)??{input:0,output:0,hasInput:false,hasOutput:false,partial:false};
      for(const [key,amount] of [['input',call.inputTokens],['output',call.outputTokens]]         ){
        if(amount==null||!Number.isSafeInteger(amount)||amount<0){partial=true;group.partial=true;continue;}
        group[key]+=amount;
        if(key==='input')group.hasInput=true;else group.hasOutput=true;
        total+=amount;hasCounts=true;
      }
      models.set(name,group);
    }
    const lines=Array.from(models,([name,g])=>name+' · 输入 '+(g.hasInput?g.input:'未上报')+' / 输出 '+(g.hasOutput?g.output:'未上报')+(g.partial?'（部分上报）':''));
    const label=hasCounts?total.toLocaleString('zh-CN')+' tokens'+(partial?'（部分上报）':''):'用量未上报';
    return {label,lines};
  }
  function drawCatalog(){
    const scoped=location.hash==='#tasks/sources';
    const rows=scoped?[]:contractTaskRows();
    for(const t of store.tasks){
      if(scoped&&t.routerSessionId!==routerId)continue;
      const entries=historyOf(store,t);
      rows.push({id:t.id,title:t.title,source:t.origin.source==='github'?'GitHub · '+sourceLabel(t):sourceLabel(t),
        stage:t.stage,label:stageLabel(t),updated:entries.at(-1)?.time??0,href:path('board',t.workerSession.id),agent:findAgent(store.registry,t.agentKey),
        usage:summarizeUsage(entries)});
    }
    rows.sort((a,b)=>b.updated-a.updated);
    const tr=rows.map(task=>{
      const row=document.createElement('tr');
      row.dataset.taskId=task.id;
      const name=row.insertCell();
      const origin=element('span','task-source',task.source+' · ');
      if(task.agent)origin.append(link(task.agent.name,agentURL(task.agent),'catalog-agent'));
      else origin.append('合同 Agent');
      name.append(link(task.title,task.href,'catalog-name'),origin);
      row.insertCell().append(element('span','ticket-status '+task.stage,task.label));
      const usage=row.insertCell();
      usage.className='catalog-usage';
      usage.append(element('span','',task.usage?.label??'未上报'));
      for(const line of task.usage?.lines??[])usage.append(element('small','usage-model',line));
      const open=link('打开对话',task.href,'open-thread');
      open.setAttribute('aria-label','打开「'+task.title+'」的 Agent 对话');
      row.insertCell().append(open);
      return row;
    });
    dom('taskCount').textContent=String(rows.length);
    dom('taskCount').setAttribute('aria-label','共 '+rows.length+' 个任务');
    dom('emptyCatalog').hidden=rows.length>0;
    dom('taskRows').replaceChildren(...tr);
  }
  function draw(){
    drawAgents();
    if(location.hash.split('/')[0]==='#agents')return;
    if(location.hash.startsWith('#chat'))return;
    if(location.hash.startsWith('#router/')||location.hash.startsWith('#phase1/thread/')){
      if(location.hash===routerHref){openRouterChat();return;}
      const active=store.tasks.find(t=>path('board',t.workerSession.id)===location.hash&&t.routerSessionId===routerId);
      if(active){openRouterChat(active);return;}
      location.replace('#tasks');return;
    }
    const {surface,id,creating}=route();
    const catalog=surface==='board';
    const scoped=catalog&&location.hash==='#tasks/sources';
    dom('workspaceTitle').textContent=catalog?(scoped?'跨渠道 Router 的任务':'任务'):surface==='github'?'模拟 GitHub':'模拟 Telegram';
    dom('backToTasks').hidden=catalog&&!scoped;
    dom('taskCount').hidden=!catalog;
    dom('taskCatalog').hidden=!catalog;
    dom('trackingGrid').hidden=catalog;
    dom('routerActivity').hidden=catalog;
    for(const tab of document.querySelectorAll                   ('[data-surface]')){
      const target=tab.dataset.surface           ;
      tab.href=path(target,target!=='board'&&!store.tasks.some(t=>t.origin.source===target)?'new':'');
      if(tab.dataset.surface===surface)tab.setAttribute('aria-current','page');else tab.removeAttribute('aria-current');
    }
    if(catalog){
      if(formKey)drafts.set(formKey,(dom('replyBody')                       ).value);
      formKey='';replyTask=undefined;
      drawCatalog();
      return;
    }
    dom('indexTitle').textContent=surface==='github'?'Pull requests':'私聊中的任务';
    const create=dom('newOrigin')                     ;
    create.hidden=false;create.href=path(surface,'new');create.textContent=surface==='github'?'新建 PR':'新任务';
    const tasks=store.tasks.filter(t=>t.origin.source===surface);
    const wanted=id||selection[surface];
    const current=creating?undefined:tasks.find(t=>t.id===wanted)??(id?undefined:tasks[0]);
    if(current)selection[surface]=current.id;
    const rows=tasks.map(t=>{
      const a=link('',path(surface,t.id),'ticket-link');
      a.setAttribute('aria-current',String(current?.id===t.id));a.dataset.taskId=t.id;
      const line=element('div','task-list-row');line.append(element('span','task-source',sourceLabel(t)),status(t));
      a.append(line,element('strong','',t.title));return a;
    });
    dom('trackingList').replaceChildren(...(rows.length?rows:[element('p','list-empty','暂无记录')]));
    const isForm=creating||(!tasks.length&&!id);
    const nextKey=surface+'/'+(isForm?'new':current?.id??'empty');
    const switched=nextKey!==formKey;
    const textBox=dom('replyBody')                       ;
    if(switched && formKey)drafts.set(formKey,textBox.value);
    formKey=nextKey;replyTask=current;detailSeat=surface;
    dom('originCreate').hidden=!isForm;dom('threadReply').hidden=!current;
    const head=dom('detailHeader'),msgs=dom('detailMessages');
    const nearEnd=msgs.scrollHeight-msgs.clientHeight-msgs.scrollTop<45;
    if(isForm){
      const pr=surface==='github';
      head.className='tracking-empty';head.replaceChildren(element('h2','',pr?'新建 Pull Request':'给 Super Agent 发任务'));
      msgs.replaceChildren();
      dom('createLabel').hidden=!pr;dom('createLabel').textContent='PR 标题';
      const title=dom('originTitle')                    ;
      title.hidden=!pr;title.required=pr;
      dom('descriptionLabel').textContent=pr?'PR 描述':'任务消息';
      const body=dom('originBody')                       ;body.required=!pr;
      if(switched){title.value=sampleTitle;body.value=pr?samplePR:sampleIM;}
      dom('createSubmit').textContent=pr?'创建 PR':'发送任务';
    }else if(current){
      head.className='detail-head';
      const first=element('div','detail-head-top');
      first.append(element('h2','',current.title),status(current));
      const context=element('p','context-line',sourceLabel(current)+' · '+findAgent(store.registry,current.agentKey) .name+' · ');
      context.append(link('在网页 thread 中继续',path('board',current.workerSession.id)));
      head.replaceChildren(first,context);
      const entries=historyOf(store,current).filter(m=>m.via!=='web');
      msgs.replaceChildren(...entries.map(messageNode));
      if(switched||nearEnd)msgs.scrollTop=msgs.scrollHeight;
      dom('replyChoices').hidden=current.stage!=='waiting';
      dom('replyLabel').textContent=surface==='github'?'在 PR 发表评论':'回复这项任务';
      textBox.placeholder=surface==='github'?'补充 PR 讨论，或用 @agent 提问、请求更新摘要…':'给这条任务消息回复…';
      if(switched)textBox.value=drafts.get(formKey)||'';
      dom('replySubmit').textContent=surface==='github'?'发表评论':'发送回复';
    }else{
      head.className='tracking-empty';
      head.replaceChildren(element('h2','','找不到这条任务对话'),link('返回任务列表','#tasks'));
      msgs.replaceChildren();
    }
    const events=store.events.filter(e=>tasks.some(t=>t.id===e.taskId));
    dom('demoEvents').replaceChildren(...events.slice(-25).reverse().map(ev=>{
      const t=store.tasks.find(item=>item.id===ev.taskId);
      return element('li','',timeFormat.format(ev.time)+' · '+(t?sourceLabel(t)+' · ':'')+ev.text);
    }));
  }
  function present(){syncTimers();draw();}
  dom('originCreate').addEventListener('submit',async e=>{
    e.preventDefault();
    const surface=route().surface;
    if(surface==='board')return;
    const title=(dom('originTitle')                    ).value.trim();
    const body=(dom('originBody')                       ).value.trim();
    if((surface==='github'&&!title)||(surface==='telegram'&&!body))return;
    const button=dom('createSubmit')                     ;
    if(button.disabled)return;
    button.disabled=true;
    let created               ;
    try{
      await commit(s=>{created=surface==='github'?createPR(s,title,body):sendIM(s,body);});
      if(created)go(surface,created);
    }finally{button.disabled=false;}
  });
  function deliverReply(t     ,via        ,text       ){
    const input      ={source:t.origin.source,conversation:t.origin.conversation,id:uid(),actor:via==='github'?'陆宁':'林晓',
      event:via==='board'?'thread.reply':via==='github'?'issue_comment.created':'im.reply',text:text.trim(),threadId:t.workerSession.id,replyTo:t.origin.id};
    void commit(s=>{ingest(s,input);});
  }
  function reply(text       ){
    if(!replyTask||!text.trim())return;
    (dom('replyBody')                       ).value='';
    deliverReply(replyTask,detailSeat,text);
  }
  dom('threadReply').addEventListener('submit',e=>{e.preventDefault();reply((dom('replyBody')                       ).value);});
  dom('replyChoices').addEventListener('click',e=>{
    const value=(e.target               ).closest                   ('[data-audience]')?.dataset.audience;
    if(value)reply('给'+value+'看');
  });
  dom('dispatchPair').addEventListener('click',async ()=>{
    const button=dom('dispatchPair')                     ;
    if(button.disabled)return;button.disabled=true;
    try{
      await commit(s=>{createPR(s,sampleTitle,samplePR);sendIM(s,sampleIM);});
      (dom('demoTools')                      ).open=false;
      if(location.hash!==routerHref)location.hash='tasks';
    }
    finally{button.disabled=false;}
  });
  window.addEventListener('hashchange',()=>{(dom('demoTools')                      ).open=false;draw();});
  window.addEventListener('contract-tasks-changed',()=>{if(!dom('phase1').hidden&&!dom('taskCatalog').hidden)drawCatalog();});
  window.addEventListener('storage',e=>{if(e.key===key){store=read();present();}});
  const drawAgents=setupAgentUI(()=>store.registry,change=>commit(s=>change(s.registry)),async (agentKey,body)=>{
    let task               ;
    await commit(s=>{
      task=ingest(s,{source:'web',conversation:routerId,id:uid(),event:'web.task',actor:'林晓',text:body,agentKey});
      if(!task)throw Error('找不到此版本，请回到 Agent 列表。');
    });
    if(task)go('board',task);
  });
  store=read();present();
})();
