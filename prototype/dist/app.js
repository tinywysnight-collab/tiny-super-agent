'use strict';

const iconPaths = {
  pull:'M6 5v14 M18 19v-7a5 5 0 0 0-5-5h-2 M14 4l-3 3 3 3 M6 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M6 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M18 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4',
  plus:'M12 5v14M5 12h14', layout:'M3 5h18v14H3z M9 5v14', menu:'M3 6h18M3 12h18M3 18h18',
  chat:'M4 4h16v12H9l-5 4z', close:'m6 6 12 12M18 6 6 18', threads:'M5 3v12a3 3 0 0 0 3 3h6M5 7h9 M15 4h6v6h-6z M15 15h6v6h-6z',
  agent:'M12 2.5 21 8v9l-9 5-9-5V8z M3 8l9 5 9-5 M12 13v9 M7.5 5.5l9 5',
  contract:'M5 3h9l5 5v13H5z M14 3v6h5 M8.5 13h7M8.5 16.5h5',
  fileplus:'M5 3h9l5 5v13H5z M14 3v6h5 M8.5 14h7M12 10.5v7', send:'m3 4 18 8-18 8 3-7 9-1-9-1z',
  file:'M5 3h9l5 5v13H5z M14 3v6h5 M8 13h8M8 16h6', chevron:'m9 5 7 7-7 7',
  back:'m14 5-7 7 7 7', mail:'M3 5h18v14H3z M3 6l9 7 9-7', bubble:'M4 4h16v13h-9l-6 4v-4H4z'
};
const icon = name => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+iconPaths[name]+'"/></svg>';
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
const el = id => document.getElementById(id);
const safe = value => String(value).replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const uid = () => globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+Math.random().toString(36).slice(2);
const clock = stamp => new Date(stamp).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
const day = stamp => new Date(stamp).toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric'});
const question = '合同写明付款期为 30 天。请确认，这 30 天从签约日还是验收日开始计算？';
const storageKey = 'agentos.workspace.prototype.v1';
const $feed = el('feed'), input = el('input');
const labels = {reviewing:'审查中',waiting:'待确认',drafting:'整理中',done:'已完成'};
const statusHint = {reviewing:'合同 Agent 正在查阅条款',waiting:'等待你确认付款起算日',drafting:'正在整理回复草稿',done:'回复草稿已送回主会话'};
const badge = (status,label=labels[status]) => '<span class="badge '+(status==='waiting'?'waiting':status==='done'?'done':'working')+'"><i></i>'+safe(label)+'</span>';
function newSession(title){return {id:uid(),title,messages:[],tasks:[]};}
function createTask(title,stamp){return {id:uid(),title,created:stamp,status:'reviewing',due:stamp+1150,replies:[],answer:'',completed:null};}
function message(session,kind,body,at,taskId){session.messages.push({kind,body,at,taskId});}
function seed(){
  const now=Date.now(), home=newSession('合同审查工作台'), second=newSession('续约跟进');
  const first=createTask('青屿设计 · 服务合同',now-50*60000);
  Object.assign(first,{status:'done',due:null,answer:'从验收日起算',completed:now-46*60000,replies:[{body:'从验收日起算',at:now-47*60000}]});
  home.tasks.push(first);
  message(home,'user','帮我审查青屿设计的服务合同。',first.created,first.id);
  message(home,'draft','青屿设计的合同审查已完成，回复草稿已准备好。',first.completed,first.id);
  const task=createTask('远山科技 · 续约合同',now-4*60000);
  Object.assign(task,{status:'waiting',due:null}); home.tasks.push(task);
  message(home,'user','帮我审查远山科技的续约合同，并准备一封回复草稿。',task.created,task.id);
  message(home,'delegated','已委派给合同 Agent。它在付款条款中发现一项需要确认的信息，你可以进入子会话直接回复。',task.created+1000,task.id);
  return {version:1,sessionId:home.id,sessions:[home,second]};
}
function restore(){try{const raw=JSON.parse(localStorage.getItem(storageKey));if(raw?.version===1&&raw.sessions?.some(s=>s.id===raw.sessionId))return raw;}catch{}return seed();}
let data=restore(), threadId=null, filter='all', drawer=null;
let channelSession=null;
const drafts=new Map();
const expandedHistory=new Set();
const current=()=>data.sessions.find(s=>s.id===data.sessionId);
const thread=()=>current().tasks.find(t=>t.id===threadId);
const viewKey=()=>channelSession?.key||threadId||data.sessionId;
const activeTask=()=>channelSession?channelSession.tasks.find(t=>t.id===channelSession.selected):thread();
function save(){
  try{localStorage.setItem(storageKey,JSON.stringify(data));}catch{/* The current tab remains usable when storage is unavailable. */}
  window.dispatchEvent(new Event('contract-tasks-changed'));
}
function announce(text){el('notice').textContent=text;}
function draftText(task){
  return '您好，\n关于《'+task.title+'》的付款条款，我们已确认付款期为 30 天。双方确认的起算约定为：“'+task.answer+'”。请核对并将此约定写入最终合同。\n谢谢！';
}
function contractTaskRows(){
  return data.sessions.flatMap(session=>session.tasks.map(task=>{
    return {id:task.id,title:task.title,source:'网页 · '+session.title,
      stage:{reviewing:'running',waiting:'waiting',drafting:'resuming',done:'done'}[task.status],label:labels[task.status],
      updated:task.completed||task.replies.at(-1)?.at||task.created,
      href:'#chat/'+session.id+'/'+task.id};
  }));
}
const clarification='这次演示可以确认签约日或验收日。请在下方选一个起算日，回复会保存在这份合同的子会话里。';
function settle(){
  let changed=false;
  for(const session of data.sessions){
    for(const task of session.tasks){
      if(!task.due||task.due>Date.now())continue;
      if(task.status==='reviewing'){
        task.status='waiting'; announce(task.title+' 需要确认付款起算日');
      }else if(task.status==='drafting'){
        task.status='done'; task.completed=Date.now();
        message(session,'draft','合同审查已完成，以下是《'+task.title+'》的回复草稿。',task.completed,task.id);
        announce(task.title+' 的草稿已送回主会话');
      }else continue;
      task.due=null;changed=true;
    }
  }
  if(changed)save();
  return changed;
}
function art(){
  const ctx=el('art').getContext('2d');if(!ctx)return;
  ctx.clearRect(0,0,520,240);
  const project=(x,y,z)=>[290+(x-y)*30,160+(x+y)*14-z*32];
  function polygon(points,fill,stroke){ctx.beginPath();points.forEach(([x,y,z],i)=>ctx[i?'lineTo':'moveTo'](...project(x,y,z)));ctx.closePath();ctx.fillStyle=fill;ctx.fill();ctx.strokeStyle=stroke;ctx.lineWidth=1.55;ctx.stroke();}
  function block(x,y,z,w,h){
    const a=x+w,b=y+w,t=z+h;
    polygon([[x,b,z],[a,b,z],[a,b,t],[x,b,t]],'#c1daba','#77a083');
    polygon([[a,y,z],[a,b,z],[a,b,t],[a,y,t]],'#9cbda0','#77a083');
    polygon([[x,y,t],[a,y,t],[a,b,t],[x,b,t]],'#ecf6dc','#77a083');
    for(let v=.45;v<w;v+=.45){ctx.lineWidth=.8;ctx.strokeStyle='#94b192';for(const p of [[[x+v,y,t],[x+v,b,t]],[[x,y+v,t],[a,y+v,t]]]){ctx.beginPath();ctx.moveTo(...project(...p[0]));ctx.lineTo(...project(...p[1]));ctx.stroke();}}
  }
  block(-2.4,-1.3,0,2.3,.55);block(-2.15,-1.05,.55,1.8,1.45);block(-1.95,-.85,2,1.4,1.05);
  block(.25,-1.4,0,1.9,.55);block(.47,-1.18,.55,1.45,1.1);
  block(-2.3,1.5,0,1.7,.55);block(-2.08,1.72,.55,1.25,.65);
}
function renderNav(){
  const chatVisible=!el('chatWorkspace').hidden;
  const inRouter=chatVisible&&!!channelSession;
  el('routerNav').classList.toggle('active',inRouter);
  if(inRouter)el('routerNav').setAttribute('aria-current','page');else el('routerNav').removeAttribute('aria-current');
  el('sessions').innerHTML=data.sessions.map(s=>{
    const active=chatVisible&&!inRouter&&s.id===data.sessionId;
    return '<button class="session '+(active?'active':'')+'" data-action="session" data-id="'+safe(s.id)+'" '+(active?'aria-current="page"':'')+'>'+icon('chat')+'<span>'+safe(s.title)+'</span></button>';
  }).join('');
}
function selectWorkspace(demo){
  const managing=demo&&location.hash.split('/')[0]==='#agents';
  el('phase1').hidden=!demo||managing;el('agentWorkspace').hidden=!managing;el('chatWorkspace').hidden=demo;
  for(const [nav,active] of [[el('demoNav'),demo&&!managing],[el('agentNav'),managing]]){
    nav.classList.toggle('active',active);
    if(active)nav.setAttribute('aria-current','page');else nav.removeAttribute('aria-current');
  }
  document.querySelector('.task-toggle').hidden=demo;
  document.querySelector('.crumb b').textContent=managing?'Agent':demo?'任务':'会话工作台';
  showDrawer(null);renderNav();
}
function renderHero(){
  const t=activeTask();
  const name=t?(t.agent||'合同 Agent'):(channelSession?'Router':'Super Agent');
  const parent=channelSession?'<a class="hero-back" href="'+safe(channelSession.parentHref)+'">'+icon('back')+'Router 主会话</a>':'<button class="hero-back" data-action="main">'+icon('back')+'主会话</button>';
  const origin=t?.originHref&&t.originHref!==channelSession?.parentHref?' · <a class="chat-origin" href="'+safe(t.originHref)+'">打开原对话</a>':'';
  const definition=t?.agentKey?' · <a class="chat-origin" href="#agents/view/'+encodeURIComponent(t.agentKey)+'">'+safe(t.agentKey)+'</a>':'';
  const usage=t?'<p class="hero-sub usage-summary">模型用量（模拟） · '+safe(t.usage?.label??'未上报')+
    (t.usage?.lines??[]).map(line=>'<span class="usage-model">'+safe(line)+'</span>').join('')+'</p>':'';
  const routing=channelSession&&!t?' · <a class="chat-origin" href="#tasks/sources">本会话任务</a> · <a class="chat-origin" href="#agents/routes">派单规则</a>':'';
  el('heroText').innerHTML=(t?parent:'')+'<div class="hero-identity"><span class="hero-glyph">'+icon(t?(t.glyph||'contract'):'agent')+'</span><div><h1>'+safe(name)+'</h1><p class="hero-sub">'+(t?'子会话 · '+safe(t.title):'主会话 · '+safe(channelSession?.title||current().title))+origin+definition+routing+'</p>'+usage+'</div></div>';
}
function threadLink(t,css,content){
  return t.href?'<a class="'+css+'" href="'+safe(t.href)+'">'+content+'</a>':'<button class="'+css+'" data-action="thread" data-id="'+safe(t.id)+'">'+content+'</button>';
}
function renderPanel(){
  const tasks=channelSession?.tasks||[...current().tasks].reverse();el('panelCount').innerHTML='<span class="count">'+tasks.length+'</span>';
  el('tasksFilter').innerHTML='<div class="filters" role="group" aria-label="筛选线程">'+[['all','全部'],['waiting','待确认'],['done','已完成']].map(([k,v])=>'<button class="filter '+(k===filter?'selected':'')+'" data-action="filter" data-id="'+k+'" aria-pressed="'+(k===filter)+'">'+v+'</button>').join('')+'</div>';
  el('threadList').innerHTML=tasks.filter(t=>filter==='all'||t.status===filter).map(t=>threadLink(t,'thread-item '+(t.id===activeTask()?.id?'selected':''),'<span class="row-title"><span class="file-glyph">'+icon(t.glyph||'file')+'</span><b>'+safe(t.title)+'</b></span><span class="status-line">'+badge(t.status,t.label)+'<small>'+safe(t.agent||'合同 Agent')+'</small></span><span class="task-description">'+safe(t.source||statusHint[t.status])+'</span>')).join('')||'<p class="none">暂无匹配的任务</p>';
  const root=channelSession?'<a class="tree-btn root" href="'+safe(channelSession.parentHref)+'">'+icon('agent')+'Router</a>':'<button class="tree-btn root" data-action="main">'+icon('agent')+'Super Agent</button>';
  el('tree').innerHTML=root+'<div class="branch">'+tasks.map(t=>'<div class="twig">'+threadLink(t,'tree-btn',icon('chat')+safe(t.title))+'</div>').join('')+'</div>';
}
function userMsg(body,at,author='林晓'){return '<article class="message user-msg"><div class="user-head"><time class="time">'+clock(at)+'</time>'+safe(author)+'</div><div class="user-bubble">'+safe(body)+'</div></article>';}
function agentMsg(body,at,extra='',special=false,author=special?'合同 Agent':'Super Agent',glyph=special?'contract':'agent'){return '<article class="message agent-msg"><span class="avatar '+(special?'specialist':'bot')+'">'+icon(glyph)+'</span><div><div class="who"><strong>'+safe(author)+'</strong><time class="time">'+clock(at)+'</time></div><p class="agent-text">'+safe(body)+'</p>'+extra+'</div></article>';}
function inlineTask(t){
  const heading='<span class="inline-top"><span class="row-title"><span class="file-glyph">'+icon(t.glyph||'contract')+'</span><b>'+safe(t.title)+'</b></span>'+badge(t.status,t.label)+'</span>';
  const questionHint=t.status==='waiting'&&!t.href?'<span class="inline-question">付款期应从哪一天开始计算？</span>':'';
  const detail='<span class="inline-bottom"><span>'+icon('threads')+safe(t.source||'合同 Agent')+'</span><span>进入子会话 '+icon('chevron')+'</span></span>';
  return threadLink(t,'thread-inline',heading+questionHint+detail);
}
function renderFeed(mode){
  const t=thread(),s=current(),prev=$feed.scrollTop,follow=$feed.scrollHeight-$feed.clientHeight-prev<70;
  let html='',lastDay='';
  function append(at,fragment){const d=day(at);if(d!==lastDay){html+='<div class="date-line">'+safe(d)+'</div>';lastDay=d;}html+=fragment;}
  if(channelSession){
    const active=activeTask();
    for(const m of channelSession.messages){
      const card=m.task?inlineTask(m.task):'';
      const choices=m.choices?.length?'<div class="choices">'+m.choices.map(c=>'<button type="button" class="quick" data-action="router-target" data-turn="'+safe(c.turn)+'" data-id="'+safe(c.thread)+'">'+safe(c.label)+'</button>').join('')+'</div>':'';
      const receipt=m.receipt?'<a class="return-btn" href="'+safe(active.originHref)+'">'+safe(m.receipt)+'</a>':'';
      append(m.at,m.user?userMsg(m.body,m.at,m.author):agentMsg(m.body,m.at,card+choices+receipt,!!active,m.author,active?.glyph||'agent'));
    }
    if(!html)html='<div class="empty"><h2>交给 Router 第一项任务</h2><p>可以在下方输入任务，或模拟 GitHub 和 Telegram 同时发来委托。</p><button class="quick" data-action="router-example">运行双来源示例</button></div>';
  }else if(t){
    append(t.created,agentMsg('已接到《'+t.title+'》的审查任务。',t.created,'',true));
    if(t.status!=='reviewing')append(t.created,agentMsg(question,t.created,'',true));
    for(const reply of t.replies){
      append(reply.at,userMsg(reply.body,reply.at));
      if(reply.needsClarification)append(reply.at,agentMsg(clarification,reply.at,'',true));
    }
    if(t.status==='drafting')append(t.replies.at(-1).at,agentMsg('收到，正在依照你的确认整理草稿。',t.replies.at(-1).at,'',true));
    if(t.status==='done')append(t.completed,agentMsg('已将确认的条款和回复草稿交给 Super Agent。',t.completed,'<button class="return-btn" data-action="result" data-id="'+safe(t.id)+'">查看主会话中的草稿</button>',true));
  }else{
    const archivedCount=s.messages.findIndex(m=>m.kind==='user'&&s.tasks.find(t=>t.id===m.taskId)?.status!=='done');
    const collapse=archivedCount>0;
    if(collapse)html+='<button class="history-toggle" data-action="history" aria-expanded="'+expandedHistory.has(s.id)+'">'+icon('chat')+(expandedHistory.has(s.id)?'收起较早记录':'查看较早记录')+' · '+archivedCount+' 条消息</button>';
    const messages=collapse&&!expandedHistory.has(s.id)?s.messages.slice(archivedCount):s.messages;
    for(const m of messages){
      const task=s.tasks.find(item=>item.id===m.taskId);
      if(m.kind==='user')append(m.at,userMsg(m.body,m.at));
      else if(m.kind==='draft'&&task)append(m.at,'<div id="result-'+safe(task.id)+'">'+agentMsg(m.body,m.at,'<div class="draft-card"><b>'+icon('mail')+'回复草稿</b><p>'+safe(draftText(task))+'</p></div>')+'</div>');
      else append(m.at,agentMsg(m.body,m.at,m.kind==='delegated'&&task?inlineTask(task):''));
    }
  }
  $feed.innerHTML='<div class="feed-inner">'+(html||'<div class="empty"><h2>开始一个会话</h2><p>告诉 Super Agent 要审查哪份合同，或使用下方的示例任务。</p></div>')+'</div>';
  if(mode==='end'||(mode==='follow'&&follow))$feed.scrollTop=$feed.scrollHeight;else $feed.scrollTop=prev;
}
function renderComposer(){
  const t=activeTask();el('sample').hidden=!!t||!!channelSession;
  input.disabled=!channelSession&&!!t&&t.status!=='waiting';
  input.placeholder=channelSession?(t?'回复'+t.agent+'…':'交办新任务，或输入 PR 编号继续原对话…'):t?(t.status==='waiting'?'回复合同 Agent，确认付款起算日…':statusHint[t.status]):'向 Super Agent 交办一份合同审查任务…';
  const draft=drafts.get(viewKey())||'';if(input.value!==draft)input.value=draft;el('send').disabled=input.disabled||!input.value.trim();
  const choices=t?.status==='waiting'?(channelSession?['给销售看','给研发看']:['从签约日起算','从验收日起算']):[];
  el('choices').innerHTML=choices.length?'<div class="choices">'+choices.map(v=>'<button class="quick" data-action="answer" data-id="'+v+'">'+v+'</button>').join('')+'</div>':'';
}
function render(mode='end'){renderNav();renderHero();renderPanel();renderFeed(mode);renderComposer();}
function showDrawer(which){
  drawer=which;el('rail').classList.toggle('open',which==='menu');el('inspector').classList.toggle('open',which==='tasks');el('backdrop').hidden=!which;
  if(which)document.querySelector(which==='tasks'?'.close-panel':'.new-chat')?.focus();
}
function setSession(id){channelSession=null;data.sessionId=id;threadId=null;filter='all';location.hash='chat';selectWorkspace(false);save();render();}
function showChannelSession(session){
  const changed=channelSession?.key!==session.key;
  channelSession=session;
  if(changed){filter='all';selectWorkspace(false);}
  render(changed?'end':'follow');
}
function submit(value){
  const body=value.trim();if(!body)return;const t=thread(),s=current(),now=Date.now();
  if(channelSession){drafts.delete(viewKey());renderComposer();channelSession.send(body);return;}
  if(t){
    if(t.status!=='waiting')return;
    const mentionsSigning=/签约|签署|签订/.test(body),mentionsAcceptance=/验收/.test(body);
    const clear=mentionsSigning!==mentionsAcceptance&&!/[?？]|尚未|暂未|不确定|待定|还没|再确认/.test(body);
    t.replies.push({body,at:now,needsClarification:!clear});
    if(clear){
      t.answer=mentionsSigning?'从签约日起算':'从验收日起算';
      t.status='drafting';t.due=now+950;
    }
  }else{
    if(!/合同|协议|续约|审查|审核|《/.test(body)||/进度|进展|状态/.test(body)){
      message(s,'user',body,now);
      const summary=s.tasks.map(item=>item.title+'：'+labels[item.status]).join('。');
      const reply=/进度|进展|状态/.test(body)?(summary||'当前会话还没有委派任务。'):'这个原型可以演示合同审查。你可以输入“审查《甲客户续约合同》”，或点下方的“示例任务”。';
      message(s,'info',reply,now);drafts.delete(viewKey());save();render();return;
    }
    const match=body.match(/《([^》]+)》/);
    const title=match?.[1]||body.replace(/^(请|麻烦|帮我|请帮我|帮忙|审查|审核|审一下|看看|一下|把)+/g,'').split(/[，。！？\n]/)[0].trim()||'合同审查';
    const task=createTask(title.slice(0,55),now);s.tasks.push(task);
    if(s.title==='新会话')s.title=title.slice(0,20);
    message(s,'user',body,now,task.id);
    message(s,'delegated','已把这份合同交给合同 Agent。审查进展会显示在下方的任务线程中。',now,task.id);
  }
  drafts.delete(viewKey());save();render();announce(t?(t.status==='waiting'?'需要进一步确认':'已提交确认'):'已派发审查任务');
}
el('form').addEventListener('submit',e=>{e.preventDefault();submit(input.value);});
input.addEventListener('input',()=>{drafts.set(viewKey(),input.value);el('send').disabled=input.disabled||!input.value.trim();});
input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();submit(input.value);}});
document.addEventListener('click',e=>{
  const link=e.target.closest('#routerNav, #agentNav, #inspector a');
  if(drawer&&link?.hash===location.hash)showDrawer(null);
  const b=e.target.closest('[data-action]');if(!b)return;const {action,id}=b.dataset;
  if(action==='demo'){location.hash='tasks';selectWorkspace(true);return;}
  if(action==='menu'||action==='tasks')return showDrawer(action);
  if(action==='close')return showDrawer(null);
  if(action==='new'){const s=newSession('新会话');data.sessions.unshift(s);setSession(s.id);input.focus();return;}
  if(action==='session')return setSession(id);
  if(action==='history'){const id=current().id;if(expandedHistory.has(id))expandedHistory.delete(id);else expandedHistory.add(id);renderFeed('keep');$feed.scrollTop=0;return;}
  if(action==='filter'){filter=id;renderPanel();return;}
  if(action==='sample'){input.value='请审查《星原科技 · 年度服务合同》，并准备一封回复草稿。';input.dispatchEvent(new Event('input'));input.focus();return;}
  if(action==='router-example'){el('dispatchPair').click();return;}
  if(action==='router-target'){channelSession?.choose(b.dataset.turn,id);return;}
  if(action==='answer')return submit(id);
  if(action==='thread'||action==='main'||action==='result'){
    threadId=action==='thread'?id:null;if(action==='result')expandedHistory.add(current().id);showDrawer(null);render();
    if(location.hash.startsWith('#chat/'))history.replaceState(null,'',threadId?'#chat/'+current().id+'/'+threadId:'#chat');
    if(action==='result')el('result-'+id)?.scrollIntoView({block:'center'});
    announce(threadId?'已进入合同子会话':'已返回主会话');
  }
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer){const prev=drawer;showDrawer(null);document.querySelector(prev==='tasks'?'.task-toggle':'.mobile-menu')?.focus();}});
window.addEventListener('resize',()=>{if((drawer==='tasks'&&innerWidth>920)||(drawer==='menu'&&innerWidth>650))showDrawer(null);});
function openLocation(){
  const [area,sessionId,taskId]=location.hash.split('/');
  if(area==='#router'||(area==='#phase1'&&sessionId==='thread'))return;
  const leftRouter=!!channelSession;
  channelSession=null;
  if(area==='#chat'&&sessionId){
    const session=data.sessions.find(s=>s.id===sessionId);
    if(!session?.tasks.some(t=>t.id===taskId)){location.replace('#tasks');return;}
    data.sessionId=session.id;threadId=taskId;filter='all';
    render();
  }else if(area==='#chat'&&leftRouter){threadId=null;render();}
  selectWorkspace(area!=='#chat');
}
window.addEventListener('hashchange',openLocation);
window.addEventListener('storage',e=>{
  if(e.key!==storageKey||!e.newValue)return;
  const updated=restore();
  if(updated.sessions.some(s=>s.id===data.sessionId))updated.sessionId=data.sessionId;
  data=updated;render('keep');window.dispatchEvent(new Event('contract-tasks-changed'));
});
settle();save();openLocation();render();art();
window.setInterval(()=>{if(settle())render('follow');},350);
