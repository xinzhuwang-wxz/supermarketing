'use strict'
const $=id=>document.getElementById(id)
const skillNames={
  "ai-image-gen": "AI 生图",
  "ai-music": "BGM / 音乐生成",
  "ai-video-gen": "AI 视频生成",
  "asset-manager": "产物管理",
  "audio-denoise": "降噪",
  "audio-editing": "音频剪辑",
  "audio-mix": "混音（BGM闪避）",
  "audio-visualizer": "音频可视化",
  "auto-short-video": "一句话出片",
  "auto-subtitle": "自动字幕",
  "batch-process": "批量处理",
  "beat-sync-video": "卡点视频",
  "card-design": "卡片视觉系统",
  "card-quote": "金句卡 / 数据卡",
  "card-xiaohongshu": "小红书卡组",
  "chart-visualization": "图表（25+类）",
  "clipify": "长片切片",
  "comparison-card": "对比图 / 一图流",
  "copywriting": "营销 / 带货文案",
  "data-report": "数据报告页",
  "doc-convert": "文稿转 PDF / 长图",
  "green-screen": "绿幕合成",
  "image-editing": "图像处理",
  "image-enhance": "图像增强",
  "infographic": "信息图（含GIF）",
  "meme-generator": "表情包",
  "mindmap": "思维导图",
  "multi-voice-dubbing": "多角色配音",
  "novel-writer": "小说连载",
  "paper-explainer": "论文解读",
  "post-formatter": "社媒帖子成稿",
  "remove-bg": "抠图换背景",
  "roi-calculator": "ROI 计算",
  "short-drama": "AI 微短剧",
  "skill-account-diagnosis": "账号诊断",
  "skill-algorithm-updates": "算法规则追踪",
  "skill-article-outline": "长文大纲",
  "skill-bilibili-upload": "B站",
  "skill-brand-onboarding": "品牌入驻访谈",
  "skill-campaign-planner": "活动策划",
  "skill-carousel-planner": "轮播规划",
  "skill-channels-upload": "微信视频号",
  "skill-collab-proposal": "品牌合作",
  "skill-comment-insights": "评论洞察",
  "skill-community-ops": "评论运营",
  "skill-competitor-analysis": "竞品分析",
  "skill-content-calendar-log": "内容日历底座",
  "skill-content-gap-analysis": "内容空白分析",
  "skill-content-matrix": "选题矩阵",
  "skill-content-postmortem": "爆款复盘",
  "skill-content-repurposing": "多平台改编",
  "skill-content-strategy": "内容策略",
  "skill-cross-platform-diff": "跨平台差异",
  "skill-cross-platform-publish": "跨平台一键",
  "skill-data-tracker": "数据追踪",
  "skill-douyin-upload": "抖音",
  "skill-event-calendar": "节日 / 节点",
  "skill-hook-generator": "开头钩子",
  "skill-kuaishou-upload": "快手",
  "skill-livestream": "直播方案",
  "skill-my-account": "账号查询",
  "skill-news-intelligence": "行业情报",
  "skill-persona-check": "人设一致性",
  "skill-positioning-analysis": "差异化定位",
  "skill-post-scorer": "互动潜力评分",
  "skill-profile-builder": "画像构建",
  "skill-profile-manager": "画像管理",
  "skill-publish-analytics": "发布归因",
  "skill-publish-checklist": "发布前检查",
  "skill-publish-log": "发布记录",
  "skill-publish-notify": "发布通知",
  "skill-publish-scheduler": "批量排期",
  "skill-quality-gate": "质量关",
  "skill-risk-scanner": "版权 / 原创风险",
  "skill-rss-aggregator": "RSS 订阅",
  "skill-seo-quality": "搜索流量优化",
  "skill-short-link": "短链 / UTM",
  "skill-social-performance-review": "月度复盘",
  "skill-strategy-advisor": "策略迭代",
  "skill-topic-evaluator": "选题评估",
  "skill-trend-rider": "蹭热点方案",
  "skill-trending-topics": "热榜选题",
  "skill-ugc-discovery": "粉丝 UGC",
  "skill-voice-builder": "声音画像",
  "skill-wechat-publisher": "公众号",
  "skill-xhs-analyzer": "小红书分析",
  "skill-xhs-comment-reply": "小红书评论",
  "skill-xhs-publisher": "小红书",
  "skill-toutiao-publisher": "今日头条",
  "skill-zhihu-answer": "知乎回答",
  "skill-zhihu-publisher": "知乎专栏",
  "slideshow-video": "相册视频",
  "social-content": "通用社媒文案",
  "style-transfer": "文案风格迁移",
  "subtitle-translate": "字幕翻译",
  "text-condenser": "摘要 / 金句提取",
  "text-polisher": "润色 / 去AI味",
  "tts-voiceover": "配音（带字幕）",
  "video-chapters": "章节 / 时间戳",
  "video-editing": "自然语言剪辑",
  "video-highlights": "高光切片",
  "video-intro-outro": "片头 / 片尾",
  "video-reframe": "画幅转换",
  "video-script": "视频脚本",
  "video-strategy": "视频策略选型",
  "video-to-article": "视频转图文",
  "voice-clone": "声音克隆",
  "xhs-note-creator": "小红书图文总入口"
}
const titles={chat:'创作对话',skills:'技能中心',outputs:'内容库',profile:'画像'}
function node(tag,text,cls){
  const el=document.createElement(tag)
  el.textContent=text
  if(cls)el.className=cls
  return el
}
function action(text,fn){
  const button=node('button',text)
  button.type='button'
  button.onclick=fn
  return button
}
async function get(path,options={}){
  const res=await fetch(new URL('api/'+path,root),{cache:'no-store',...options})
  if(!res.ok)throw Error()
  return res.json()
}
const post=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
let scope,storageKey,session,requesting=false,working=false,ready=false,canRun=false,skills=[],files=[]
let fileEpoch=0,profileEpoch=0,treeEpoch=0,setupEpoch=0
const memory=new Map()
async function owner(){
  const data=await get('operating-accounts')
  if(!data.active)return {key:'local',name:'本地工作区'}
  const row=data.accounts.find(a=>a.accountId===data.active)
  if(!row||!Number.isSafeInteger(row.bindingGeneration))throw Error()
  return {key:JSON.stringify([row.accountId,row.bindingGeneration]),name:row.displayName}
}
async function verify(){
  if((await owner()).key!==scope){location.reload();throw Error()}
}
function sessions(){
  if(!storageKey)return []
  try{
    const saved=JSON.parse(localStorage.getItem(storageKey)||'[]')
    if(Array.isArray(saved)&&!memory.has(storageKey))
      return saved.filter(r=>typeof r?.id==='string' && typeof r.title==='string' && Array.isArray(r.messages))
  }catch{ /* Unavailable storage is reported when saving. */ }
  return memory.get(storageKey)||[]
}
function store(rows){
  if(!storageKey)return
  try{
    localStorage.setItem(storageKey,JSON.stringify(rows))
    memory.delete(storageKey)
  }catch{
    memory.set(storageKey,rows)
    $('storage').textContent='浏览器暂时无法保存记录，关闭页面前请复制需要保留的内容。'
  }
}
function save(){
  if(session)store([session,...sessions().filter(s=>s.id!==session.id)])
}
function controls(){
  $('chatSend').disabled=!ready||requesting||working||!!session?.pending||!$('chatInput').value.trim()
  $('newChatBtn').disabled=requesting
  $('pastBtn').disabled=requesting||!scope
  $('recover').hidden=!session?.pending
  $('recover').disabled=requesting
  $('skillRun').disabled=requesting||working||!canRun||!$('skillInput').value.trim()||!$('skillSelect').value||
    $('skillSelect').selectedOptions[0]?.disabled
  $('skillSelect').disabled=working||!skills.length
  $('persona').disabled=$('profileChoice').disabled=working||requesting||$('persona').options.length<2
}
function message(role,text){
  const bubble=node('div',text,'msg '+(role==='user'?'user':'assistant'))
  $('welcome').hidden=true
  $('messages').append(bubble)
  $('messages').scrollTop=$('messages').scrollHeight
  return bubble
}
function openSession(row){
  if(requesting)return
  if($('chatInput').value.trim()&&!confirm('切换后会放弃尚未发送的文字，继续吗？'))return
  session=row
  $('chatInput').value=''
  $('history').close()
  $('messages').querySelectorAll('.msg').forEach(el=>el.remove())
  $('welcome').hidden=false
  $('chatError').textContent=row?.pending?'上次回答尚未确认，请查回原回答。':''
  if(row){
    for(const m of row.messages)message(m.role,m.content)
    $('persona').value=row.persona||''
    if($('persona').selectedIndex<0)$('persona').value=''
    $('profileChoice').value=$('persona').value
  }
  controls()
  $('chatInput').focus()
}
function past(){
  const rows=sessions()
  $('historyList').replaceChildren()
  if(!rows.length)$('historyList').append(node('p','还没有保存的对话。'))
  rows.forEach(r=>{
    const line=node('div','','past')
    const item=action(r.title,()=>openSession(r))
    item.append(node('small',' · '+(r.pending?'待查回':r.messages.length+' 条消息')))
    line.append(item,action('移除',()=>{
      if(!confirm('从本机历史中移除这条对话？这不会取消已提交的任务。'))return
      store(sessions().filter(s=>s.id!==r.id))
      if(session?.id===r.id){
        session=undefined
        controls()
        $('messages').querySelectorAll('.msg').forEach(el=>el.remove())
        $('welcome').hidden=false
        $('chatError').textContent=''
      }
      past()
    }))
    $('historyList').append(line)
  })
  if(!$('history').open)$('history').showModal()
}
async function stream(response,bubble){
  if(!response.ok||!response.body)throw Error()
  const reader=response.body.getReader()
  const decoder=new TextDecoder()
  let text='',buffer='',last=0
  try{
    while(true){
      const chunk=await reader.read()
      buffer+=decoder.decode(chunk.value,{stream:!chunk.done})
      const frames=buffer.split(/\r?\n\r?\n/)
      buffer=frames.pop()||''
      if(chunk.done&&buffer)frames.push(buffer)
      for(const frame of frames){
        const lines=frame.split(/\r?\n/)
        const field=k=>lines.filter(s=>s.startsWith(k+':')).map(s=>s.slice(k.length+1).replace(/^ /,'')).join('\n')
        const event=field('event'),id=Number(field('id'))
        if(id&&id<=last)continue
        if(id)last=id
        if(event==='done')return {text}
        if(event==='error')return {text,error:true}
        if(event!=='token'&&event!=='replace')continue
        const raw=field('data')
        let token
        try{token=JSON.parse(raw)}catch{token=raw}
        if(typeof token!=='string')continue
        text=event==='replace'?token:text+token
        bubble.textContent=text
        $('messages').scrollTop=$('messages').scrollHeight
      }
      if(chunk.done)throw Error()
    }
  }finally{reader.releaseLock()}
}
async function chat(resume=false){
  const input=$('chatInput')
  const text=input.value.trim()
  if(requesting||!scope||(resume?!session?.pending:(!ready||!text||session?.pending)))return
  requesting=true
  controls()
  $('chatError').textContent=''
  let bubble
  try{
    await verify()
    if(!resume){
      const persona=$('persona').value||null
      if(!session)session={id:crypto.randomUUID(),title:text.slice(0,40),created:Date.now(),messages:[]}
      session.persona=persona
      session.pending=crypto.randomUUID()
      session.messages.push({role:'user',content:text,time:Date.now()})
      save()
      message('user',text)
      input.value=''
    }
    const turnId=session.pending,sessionId=session.id
    const query='?sessionId='+encodeURIComponent(sessionId)
    bubble=message('ai',resume?'正在查回回答…':'正在整理回答…')
    const path=resume?'chat/jobs/'+encodeURIComponent(turnId)+'/stream'+query:'chat/stream'
    const opts=resume?{cache:'no-store'}:post({message:text,persona:session.persona,sessionId,turnId})
    let answer
    try{
      answer=await stream(await fetch(new URL('api/'+path,root),opts),bubble)
    }catch{
      const saved=await get('chat/last/'+encodeURIComponent(sessionId)+'?turn_id='+encodeURIComponent(turnId))
      if(saved.status!=='done'||typeof saved.text!=='string')throw Error()
      answer={text:saved.text}
    }
    await verify()
    const result=answer.text||''
    bubble.textContent=result
    if(!result)bubble.remove()
    if(answer.error||!result)$('chatError').textContent='本轮未能完成，请核对模型连接和已有结果。'
    if(result)session.messages.push({role:'ai',content:result,time:Date.now()})
    delete session.pending
    save()
  }catch{
    if(bubble)bubble.remove()
    $('chatError').textContent=session?.pending?'结果尚未确认。请稍后查回原回答，避免重复提交。':'无法确认当前工作区，请刷新后重试。'
  }finally{requesting=false;controls()}
}
$('chatForm').onsubmit=e=>{e.preventDefault();void chat()}
$('chatInput').oninput=controls
$('chatInput').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(pointer:fine)').matches){e.preventDefault();void chat()}
}
$('recover').onclick=()=>chat(true)
$('newChatBtn').onclick=()=>openSession()
$('pastBtn').onclick=past
$('closeHistory').onclick=()=>$('history').close()
$('history').onclick=e=>{if(e.target===$('history'))$('history').close()}
document.querySelectorAll('[data-example]').forEach(el=>el.onclick=()=>{
  const input=$('chatInput')
  input.value+=(input.value?'\n':'')+el.dataset.example
  input.focus()
  controls()
})
const fileRoute=path=>path.split('/').map(encodeURIComponent).join('/')
async function preview(file,button){
  const epoch=++fileEpoch
  const panel=$('fileBody')
  $('fileList').querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b===button)))
  panel.replaceChildren(node('strong',file.name),node('p','正在读取…'))
  try{
    await verify()
    const data=await get('output/'+fileRoute(file.path))
    if(epoch!==fileEpoch)return
    panel.lastChild.remove()
    const url=new URL('api/media/'+fileRoute(file.path),root)
    if(!data.isBinary)panel.append(node('div',data.content||'文件为空','reading'))
    else if(['image','video','audio'].includes(data.kind)){
      const media=node(data.kind==='image'?'img':data.kind,'')
      media.controls=true
      media.alt=file.name
      media.onerror=()=>media.replaceWith(node('p','无法预览，请尝试下载原件。'))
      media.src=url
      panel.append(media)
    }
    const download=node('a','下载原件 ↓')
    download.href=url
    download.download=file.name
    panel.append(download)
  }catch{
    if(epoch===fileEpoch)panel.replaceChildren(node('p','暂时无法读取此文件，请刷新文件列表并核对账号。'))
  }
}
function list(){
  ++fileEpoch
  const matches=files.filter(file=>file.path.toLowerCase().includes($('search').value.trim().toLowerCase()))
  const panel=$('fileList')
  panel.replaceChildren()
  $('fileBody').replaceChildren()
  $('outputStatus').textContent=matches.length?matches.length+' 个文件':files.length?'未找到匹配的文件，请换个关键词。':'这里还没有文件。'
  for(const file of matches){
    const btn=action(file.name,()=>preview(file,btn))
    if(file.folder)btn.append(node('small',file.folder))
    panel.append(btn)
  }
  if(matches.length)panel.firstChild.click()
}
async function outputs(){
  const ticket=++treeEpoch
  ++fileEpoch
  files=[]
  $('search').disabled=true
  $('fileList').replaceChildren()
  $('fileBody').replaceChildren()
  $('outputStatus').textContent='正在读取项目…'
  try{
    const rows=await get('outputs')
    if(ticket!==treeEpoch)return
    function collect(nodes,folder=''){
      for(const row of nodes){
        if(row.type==='dir'){
          const name=row.meta?.title||(/^(发布素材|续作|分集)-[a-f0-9]{24,32}$/.test(row.name)?'项目文件':row.name)
          collect(row.children||row.files||[],[folder,name].filter(Boolean).join(' / '))
        }else if(row.path)files.push({...row,folder})
      }
    }
    collect(rows)
    $('search').disabled=false
    list()
  }catch{if(ticket===treeEpoch)$('outputStatus').textContent='暂时无法加载，请点击刷新文件。'}
}
$('outputsRefresh').onclick=outputs
$('search').oninput=list
async function profile(){
  const ticket=++profileEpoch
  const selected=$('persona').value
  if(!selected){$('profileBody').textContent='使用通用风格。可在完整版的画像页面添加创作要求。';return}
  $('profileBody').textContent='正在查找画像…'
  try{
    const data=await get('persona/'+encodeURIComponent(selected))
    if(ticket===profileEpoch)$('profileBody').textContent=data.content||'当前画像没有内容。'
  }catch{if(ticket===profileEpoch)$('profileBody').textContent='画像暂时无法读取，请重新选择。'}
}
$('persona').onchange=()=>$('profileChoice').value=$('persona').value
$('profileChoice').onchange=()=>{$('persona').value=$('profileChoice').value;void profile()}
function skill(){
  const entry=skills.find(item=>item.name===$('skillSelect').value)
  $('skillInfo').textContent=!entry?(skills.length?'现有技能均待配置。请在完整版技能中心检查设置。':'暂无可用技能。'):
    !canRun?'技能需要已连接且可使用本机工具的模型。请先检查模型设置。':
      entry.apiConfigured===false?'此技能需要额外配置，可先选择其他技能。':'将使用本机已安装的技能。请只提供获准使用的材料。'
  controls()
}
$('skillSelect').onchange=skill
$('skillInput').oninput=controls
$('skillForm').onsubmit=async e=>{
  e.preventDefault()
  if($('skillRun').disabled)return
  working=true
  controls()
  $('skillResult').textContent=''
  $('skillStatus').textContent='正在处理，请保留当前页面…'
  try{
    await verify()
    const data=await get('skill',post({skill:$('skillSelect').value,input:$('skillInput').value,persona:$('persona').value||null}))
    await verify()
    $('skillResult').textContent=data.response||''
    $('skillStatus').textContent=data.response?'处理结果':'没有收到内容，请核对任务和内容库。'
  }catch{$('skillStatus').textContent='结果待核对，请先查看内容库，避免重复提交。'}
  finally{working=false;controls()}
}
function visit(){
  const page=location.hash.split('/')[1]
  const selected=Object.hasOwn(titles,page)?page:page==='skill'?'skills':'chat'
  for(const link of document.querySelectorAll('nav a')){
    const current=link.hash==='#/'+selected
    $(link.hash.slice(2)).hidden=!current
    if(current)link.setAttribute('aria-current','page')
    else link.removeAttribute('aria-current')
  }
  $('pageTitle').textContent=titles[selected]
  if(selected==='outputs')void outputs()
  if(selected==='profile')void profile()
}
async function setup(){
  const ticket=++setupEpoch
  const info=$('connection')
  info.textContent='正在检查连接…'
  try{
    const user=await owner()
    if(ticket!==setupEpoch)return
    if(scope&&scope!==user.key){location.reload();return}
    scope=user.key
    storageKey=scope==='local'?'easel-sessions':'sm:basic:'+scope
    $('account').textContent=user.name
    visit()
    controls()
    const data=await get('status',{signal:AbortSignal.timeout(12000)})
    if(ticket!==setupEpoch)return
    ready=!!data.gateway
    canRun=ready&&data.transport!=='api'
    info.textContent=ready?'已连接':'模型未连接'
    for(const id of ['persona','profileChoice']){
      const select=$(id),prior=select.value
      select.length=1
      for(const p of data.personas||[])select.add(new Option(p.name,p.name))
      if([...select.options].some(o=>o.value===prior))select.value=prior
    }
    skills=data.skills||[]
    const picker=$('skillSelect')
    picker.replaceChildren()
    for(const entry of skills){
      const label=Object.hasOwn(skillNames,entry.name)?skillNames[entry.name]:entry.description?.split(/[。\n]/)[0]?.slice(0,44)||entry.name
      const option=new Option(label+(entry.apiConfigured===false?' · 待配置':''),entry.name)
      option.disabled=entry.apiConfigured===false
      picker.add(option)
    }
    if(skills.length)picker.selectedIndex=skills.findIndex(s=>s.apiConfigured!==false)
    skill()
    if(!ready && !session?.pending)$('chatError').textContent='请先连接模型。也可以打开内容库查看已有文件。'
    else if(!session?.pending)$('chatError').textContent=''
    if(!$('profile').hidden)void profile()
  }catch{
    if(ticket!==setupEpoch)return
    ready=canRun=false
    info.textContent='连接暂不可用'
    $('chatError').textContent='请检查本机服务后重新连接。'
    skill()
  }
  info.append(action('重新检查',setup))
}
window.onhashchange=()=>{
  visit()
  $('pageTitle').focus({preventScroll:true})
}
window.addEventListener('focus',()=>{if(scope)verify().catch(()=>{})})
window.addEventListener('beforeunload',e=>{if(working){e.preventDefault();e.returnValue=true}})
setup()
