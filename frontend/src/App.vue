<script setup>
import { computed, onMounted, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ArrowDownUp, BookOpen, CalendarDays, ChevronDown, ChevronRight, Copy, Database, ExternalLink, FileText, FolderHeart, Layers3, Link2, ListFilter, Moon, Plus, RefreshCw, Search, Sun, Tags, Trash2, X, Image, Video, Music, File, CheckSquare, Square, LoaderCircle, PanelRightClose, PanelRightOpen } from 'lucide-vue-next'
import Statistics from './Statistics.vue'
import { ChartColumn, Eye } from 'lucide-vue-next'
import logo from '../../assets/logo-48.png'

const api = () => window.pywebview?.api
const statistics = ref(false)
const scope = ref('全部收藏'), search = ref(''), start = ref(''), end = ref(''), ascending = ref(false), groupBy = ref('全部')
const sortColumn = ref('date'), typeAscending = ref(true), readStatuses = ref([]), readingRevision = ref(null)
const rows = ref([]), labels = ref([]), counts = ref({'全部收藏':0,'回收站':0})
const picked = ref(new Set()), current = ref(null), detail = ref(null), draft = reactive({tags:'',note:''})
const status = ref('正在连接本地收藏库…'), running = ref(false), ready = ref(false), revision = ref(0)
const wechatDeletedOnly = ref(false), showFilters = ref(false), dark = ref(localStorage.getItem('shicang-theme') === 'dark'), showDetail = ref(true)
const showAlternatives = ref(false), alternativesMenu = ref(null)
const openingReader = ref(false)
const detailWidth = ref(38), contentGrid = ref(null)
const groupStates = reactive({}), limits = reactive({}), dialog = ref(null), lastSelected = ref(null), flatLimit = ref(160)
const form = reactive({title:'',url:'',kind:'链接',date:new Date().toLocaleDateString('sv-SE'),body:''})
let pollTimer, searchTimer, queryVersion = 0, detailVersion = 0
let sortSave = Promise.resolve(), connecting = false
const nav = [{name:'全部收藏',icon:FolderHeart},{name:'回收站',icon:Trash2}]
const kindIcons = {'链接':Link2,'文字':FileText,'笔记':BookOpen,'图片':Image,'视频':Video,'音乐':Music,'文件':File}
const dirty = computed(() => detail.value && (draft.tags !== (detail.value.tags || '') || draft.note !== (detail.value.note || '')))
const exclude = ref(false)
const openedOnly = ref(false)
const filterCounts = ref({opened:0,read:0, unread:0, noLink:0, wechatDeleted:0})
const allSelected = computed(() => rows.value.length > 0 && picked.value.size === rows.value.length)
const flatRows = computed(() => {
  if(sortColumn.value === 'date') return rows.value
  const direction = typeAscending.value ? 1 : -1
  return [...rows.value].sort((a,b) => direction * (a.kind || '').localeCompare(b.kind || '', 'zh-CN'))
})
const canDeleteWechat = computed(() => rows.value.some(r => picked.value.has(r.id) && r.can_delete_wechat))
const filtered = computed(() => Boolean(search.value || (scope.value==='全部收藏' && (readStatuses.value.length || openedOnly.value)) || (groupBy.value==='收藏日期' && (start.value || end.value)) || (scope.value==='回收站' && wechatDeletedOnly.value)))
const groups = computed(() => {
  if(groupBy.value === '全部') return []
  const result = new Map()
  const add = (label,row) => { if(!result.has(label)) result.set(label,[]); if(row) result.get(label).push(row) }
  if(groupBy.value === '标签') labels.value.forEach(label => add(label))
  for(const row of rows.value) {
    const categories = groupBy.value === '收藏日期' ? [row.saved?.slice(0,7) || '未知日期'] : groupBy.value === '类型' ? [row.kind || '其他'] : row.labels.length ? row.labels : ['无标签']
    categories.forEach(label => add(label,row))
  }
  let items = [...result.entries()].map(([label,items]) => ({label,items,key:`${groupBy.value}:${label}`}))
  if(groupBy.value !== '收藏日期') items.sort((a,b) => (a.label === '无标签') - (b.label === '无标签') || a.label.localeCompare(b.label,'zh-CN'))
  return items
})
const yearGroups = computed(() => {
  if(groupBy.value !== '收藏日期') return []
  const years = new Map()
  for(const month of groups.value) {
    if(month.label === '未知日期') continue
    const year = month.label.slice(0,4)
    if(!years.has(year)) years.set(year,{key:`收藏日期:year:${year}`,label:`${year} 年`,count:0,yearHeader:true,months:[]})
    const group = years.get(year)
    group.months.push({...month,displayLabel:`${Number(month.label.slice(5))} 月`,monthGroup:true})
    group.count += month.items.length
  }
  return [...years.values()]
})
const isOpen = group => groupStates[group.key] ?? (groupBy.value === '标签' && group.label !== '无标签' && group.items.length > 0)
const visibleGroups = computed(() => {
  if(groupBy.value !== '收藏日期') return groups.value
  const result = []
  for(const year of yearGroups.value) {
    result.push(year)
    if(isOpen(year)) result.push(...year.months)
  }
  return [...result,...groups.value.filter(group=>group.label==='未知日期')]
})
const toggleGroup = group => { groupStates[group.key] = !isOpen(group) }
const setGroups = open => [...groups.value,...yearGroups.value].forEach(g => { groupStates[g.key] = open })
const rowDate = row => row.saved?.slice(0,10) || '未知日期'
const error = err => { status.value = String(err?.message || err).replace(/^Error: /,'') }
async function invoke(method,...args) { if(!api()) throw Error('桌面服务尚未连接'); return api()[method](...args) }
async function reload() {
  const version = ++queryVersion
  try {
    const data = await invoke('list_items',scope.value,search.value,'',groupBy.value==='收藏日期' ? start.value : '',groupBy.value==='收藏日期' ? end.value : '',ascending.value,scope.value==='回收站' && wechatDeletedOnly.value,scope.value==='全部收藏' ? readStatuses.value : [],scope.value==='全部收藏' && openedOnly.value,exclude.value)
    if(version !== queryVersion) return
    filterCounts.value = data.filter_counts
    rows.value = data.items; labels.value = data.labels; counts.value = data.counts
    const ids = new Set(rows.value.map(r=>r.id)); picked.value = new Set([...picked.value].filter(id=>ids.has(id)))
    if(current.value && !ids.has(current.value)) { current.value = null; detail.value = null }
    else if(current.value && !dirty.value) await showItem(current.value)
    flatLimit.value = 160
  } catch(err) { error(err) }
}
async function showItem(id) {
  const version = ++detailVersion; current.value = id
  try { const result = await invoke('get_item',id); if(version !== detailVersion) return; detail.value = result; draft.tags = result?.tags || ''; draft.note = result?.note || '' } catch(err) { error(err) }
}
function selectRow(row,event,forceMulti=false) {
  const next = new Set(picked.value)
  if(event?.shiftKey && lastSelected.value) {
    const ordered = groupBy.value === '全部' ? flatRows.value : rows.value
    const a = ordered.findIndex(r=>r.id===lastSelected.value), b = ordered.findIndex(r=>r.id===row.id)
    if(a >= 0 && b >= 0) ordered.slice(Math.min(a,b),Math.max(a,b)+1).forEach(r=>next.add(r.id))
  } else if(forceMulti || event?.ctrlKey || event?.metaKey) { if(next.has(row.id)) next.delete(row.id); else next.add(row.id) }
  else { next.clear();next.add(row.id) }
  picked.value = next; lastSelected.value = row.id
  if(current.value !== row.id) showItem(row.id)
}
function openCollection(row,event) {
  if(event.ctrlKey || event.metaKey || event.shiftKey) return
  openReader(row)
}
async function openReader(row) {
  if(openingReader.value) return
  if(!row.url) { status.value='此收藏没有可打开的原文链接';return }
  openingReader.value=true
  try {
    await invoke('open_article',row.url,false,row.id)
    status.value='已打开内置阅读器'
  } catch(err) { error(err) }
  finally { openingReader.value=false }
}
function toggleAll() { picked.value = allSelected.value ? new Set() : new Set(rows.value.map(r=>r.id)) }
function sortDate() {
  if(sortColumn.value === 'date' || groupBy.value !== '全部') ascending.value = !ascending.value
  sortColumn.value = 'date'
  flatLimit.value = 160
  saveSort()
}
function sortType() {
  if(sortColumn.value === 'type') typeAscending.value = !typeAscending.value
  sortColumn.value = 'type'
  flatLimit.value = 160
  saveSort()
}
function saveSort() {
  const preferences = [sortColumn.value, ascending.value, typeAscending.value]
  sortSave = sortSave.then(() => invoke('save_sort_preferences',...preferences)).catch(error)
}
function switchScope(name) { statistics.value=false; scope.value = name; picked.value = new Set();current.value=null;detail.value=null;lastSelected.value=null;reload() }
function filterWechatDeleted() { picked.value = new Set();current.value=null;detail.value=null;lastSelected.value=null;reload() }
function clearDateFilters() { start.value='';end.value='';reload() }
function clearFilters() { search.value='';readStatuses.value=[];openedOnly.value=false;exclude.value=false;start.value='';end.value='';wechatDeletedOnly.value=false;reload() }
async function action(method,args,message,refresh=true) { try { await invoke(method,...args);status.value=message;if(refresh) await reload() }catch(err){error(err)} }
function confirmAction(title,text,method,args,message) { dialog.value={type:'confirm',title,text,run:()=>action(method,args,message)} }
async function acceptDialog() { const run=dialog.value?.run;dialog.value=null;if(run) await run() }
function openManual() { Object.assign(form,{title:'',url:'',kind:'链接',date:new Date().toLocaleDateString('sv-SE'),body:''});dialog.value={type:'manual',title:'手动添加收藏'} }
function closeAlternatives(event) { if(!alternativesMenu.value?.contains(event.target)) showAlternatives.value=false }
async function prepareDatabaseSync() {
  let showGuide
  try {
    showGuide = await invoke('show_sync_guide')
  } catch (err) {
    error(err)
    return
  }
  if (showGuide) {
    dialog.value = { type: 'syncGuide', title: '数据库同步前的准备', hide: false }
  } else {
    sync('sync_database')
  }
}
function syncForeground() { showAlternatives.value=false;sync('sync_window',[true,true]) }
function addAlternative() { showAlternatives.value=false;openManual() }
async function saveManual() { try {const id=await invoke('add_manual',form.title,form.url,form.kind,form.date,form.body);dialog.value=null;scope.value='全部收藏';clearFilters();await reload();picked.value=new Set([id]);await showItem(id);status.value='已添加收藏'}catch(err){error(err)} }
async function saveDetail() { if(!detail.value)return;try{await invoke('save',detail.value.id,draft.tags,draft.note);detail.value={...detail.value,tags:draft.tags,note:draft.note};status.value='已保存标签与备注';await reload()}catch(err){error(err)} }
async function sync(method,args=[]) { if(running.value)return;try{running.value=true;await invoke(method,...args);await poll()}catch(err){running.value=false;error(err)} }
const updates = ref(null)
const autoSync = ref(false), canWatch = ref(false)
async function toggleAutoSync() {
  try {
    autoSync.value = await invoke('set_auto_sync', !autoSync.value)
    status.value = autoSync.value ? '已开启自动同步' : '已关闭自动同步'
  } catch (err) { error(err) }
}
async function poll() { if(!api())return;try{const job=await invoke('job_status');updates.value=job.updates;autoSync.value=job.auto_sync;canWatch.value=job.can_watch;running.value=job.running;if(job.running||job.revision!==revision.value)status.value=job.message;const changed=job.revision!==revision.value || job.reading_revision!==readingRevision.value;if(changed){revision.value=job.revision;readingRevision.value=job.reading_revision;await reload()}}catch(err){error(err)} }
function toggleTheme(){dark.value=!dark.value;localStorage.setItem('shicang-theme',dark.value?'dark':'light')}
function resizePanel(event){const handle=event.currentTarget;handle.setPointerCapture(event.pointerId);const move=e=>{const rect=contentGrid.value.getBoundingClientRect();detailWidth.value=Math.max(28,Math.min(55,(rect.right-e.clientX)/rect.width*100))};const end=()=>{handle.removeEventListener('pointermove',move);handle.removeEventListener('pointerup',end);handle.removeEventListener('pointercancel',end)};handle.addEventListener('pointermove',move);handle.addEventListener('pointerup',end);handle.addEventListener('pointercancel',end)}
function keyboard(event){ if(openingReader.value)return;if(event.target.matches('input,textarea,select'))return;if(event.key==='Escape'){if(dialog.value)dialog.value=null;else if(showAlternatives.value){showAlternatives.value=false;alternativesMenu.value?.querySelector('button')?.focus()}else picked.value=new Set()}if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='a'){event.preventDefault();toggleAll()}if(event.key==='Delete'&&picked.value.size)deleteSelected() }
function deleteSelected(){if(scope.value==='回收站')action('set_deleted',[[...picked.value],false],'已恢复收藏');else confirmAction('移入回收站',`将选中的 ${picked.value.size} 条收藏移入本地回收站？`,'set_deleted',[[...picked.value],true],'已移入回收站')}
function startWechatDelete(){
  const targets=rows.value.filter(row=>picked.value.has(row.id)&&row.can_delete_wechat)
  const accounts=[...new Set(targets.map(row=>row.delete_account).filter(Boolean))]
  if(accounts.length>1){status.value='请一次只选择同一个微信数据库账号的收藏。';return}
  const ids=targets.map(row=>row.id)
  const instructions=`请先在电脑版微信中手动打开「收藏 → 全部收藏」。\n如果已经停留在收藏页面，无需重新点击。\n\n确认后，拾藏将自动搜索标题并同步删除微信中的 ${targets.length} 条符合条件的原始收藏。此操作会永久删除微信收藏，请在同步期间保持微信收藏页面打开，避免操作鼠标和键盘。`
  const showInstructions=(message='')=>{
    dialog.value={type:'confirm',title:'同步删除微信收藏',text:message?`${instructions}\n\n${message}`:instructions,run:async()=>{
      try {
        const currentAccount=await invoke('current_wechat_account')
        if(accounts.length){
          dialog.value={type:'confirm',title:'确认微信账号',text:`数据库来源：${accounts[0]}\n当前微信账号：${currentAccount}\n请确认两者属于同一个账号，并永久删除 ${ids.length} 条符合条件的微信收藏。`,run:()=>sync('sync_delete',[ids,currentAccount])}
        }else{
          await sync('sync_delete',[ids,null])
        }
      }catch(err){error(err);showInstructions(status.value)}
    }}
  }
  showInstructions()
}
async function connect(){
  if(ready.value||connecting||!api())return
  connecting=true
  status.value='本地收藏库已就绪'
  try {
    const preferences=await invoke('get_sort_preferences')
    sortColumn.value=preferences.column
    ascending.value=preferences.ascending
    typeAscending.value=preferences.type_ascending
  } catch(err) { error(err) }
  ready.value=true
  connecting=false
  await reload();await poll();pollTimer=setInterval(poll,600)
}
watch([search,ascending,readStatuses,openedOnly,exclude],()=>{clearTimeout(searchTimer);searchTimer=setTimeout(reload,180)})
watch(groupBy,mode=>{flatLimit.value=160;if(mode!=='收藏日期'){showFilters.value=false;if(start.value||end.value)clearDateFilters()}})
onMounted(()=>{window.addEventListener('pywebviewready',connect);window.addEventListener('keydown',keyboard);window.addEventListener('click',closeAlternatives);connect()})
onBeforeUnmount(()=>{clearInterval(pollTimer);clearTimeout(searchTimer);window.removeEventListener('keydown',keyboard);window.removeEventListener('click',closeAlternatives)})
</script>

<template>
  <div class="desktop" :class="{ dark }">
    <aside class="sidebar flex flex-col">
      <div class="brand"><div class="brand-icon"><img :src="logo" alt="" class="w-full h-full rounded-xl"/></div><div><strong>拾藏</strong><small>微信收藏管理</small></div></div>
      <div class="side-label">我的收藏</div>
      <button v-for="item in nav" :key="item.name" class="nav-item" :class="{active:!statistics && scope===item.name}" @click="switchScope(item.name)"><component :is="item.icon" :size="19"/><span>{{item.name}}</span><span class="nav-count">{{counts[item.name]}}</span></button>
      <button class="nav-item" :class="{active:statistics}" @click="statistics=true"><ChartColumn :size="19"/>统计</button>
      <template v-if="!statistics">
      <div class="side-label mt-7">浏览方式</div>
      <button v-for="entry in [{name:'全部',icon:Layers3},{name:'收藏日期',icon:CalendarDays},{name:'类型',icon:ListFilter},{name:'标签',icon:Tags}]" :key="entry.name" class="nav-item small" :class="{chosen:groupBy===entry.name}" @click="groupBy=entry.name"><component :is="entry.icon" :size="17"/><span>{{entry.name}}</span><span v-if="entry.name==='全部'" class="nav-count">{{rows.length}}</span></button>
      </template>
      <div class="sidebar-bottom mt-auto">
        <template v-if="updates">
          <label class="check-line">
            <input type="checkbox" :checked="updates.enabled" @change="invoke('toggle_updates',$event.target.checked).catch(error)">
            {{updates.installed?'自动升级':'检查新版'}} · {{updates.version}}
          </label>
          <button v-if="updates.enabled" class="theme-btn" :disabled="updates.checking" @click="invoke('check_updates').catch(error)">{{updates.message || '检查更新'}}</button>
        </template>
        <button class="theme-btn" @click="toggleTheme"><component :is="dark?Sun:Moon" :size="18"/>{{dark?'浅色模式':'深色模式'}}</button>
      </div>
    </aside>
    <main class="workspace flex flex-col min-w-0">
      <Statistics v-if="statistics" :load="invoke" :version="revision+readingRevision"/>
      <template v-else>
      <header class="topbar">
        <div><h1>{{scope}}</h1><div class="muted mt-1">{{rows.length}} 条收藏<span v-if="filtered"> / {{counts[scope]}} 条</span></div></div>
        <div class="flex items-center gap-2">
          <label class="check-line" :title="canWatch ? '监测最近成功同步的数据库' : '请先成功执行一次数据库同步'"><input type="checkbox" :checked="autoSync" :disabled="!canWatch||running" @change="toggleAutoSync">自动同步</label>
          <span title="后台读取微信本地收藏数据库，无需占用微信前台窗口。"><button class="btn primary" :disabled="running||!ready" @click="prepareDatabaseSync"><component :is="running?LoaderCircle:Database" :class="{'animate-spin':running}" :size="18"/>数据库同步</button></span>
          <div ref="alternativesMenu" class="alternatives">
            <button class="btn secondary" :aria-expanded="showAlternatives" aria-controls="alternatives-panel" title="展开其他收藏录入方式：前台同步和手动添加。" @click="showAlternatives=!showAlternatives">备选<ChevronDown :size="16"/></button>
            <div v-if="showAlternatives" id="alternatives-panel" class="alternatives-panel">
              <span title="通过微信收藏窗口自动翻页并获取文章链接，同步时会使用前台窗口及鼠标、键盘和剪贴板。"><button class="btn secondary" :disabled="running||!ready" @click="syncForeground"><RefreshCw :size="16"/>前台同步</button></span>
              <button class="btn secondary" title="手动录入一条本地收藏，无需登录微信。" @click="addAlternative"><Plus :size="16"/>手动添加</button>
            </div>
          </div>
        </div>
      </header>
      <div class="toolbar"><div class="searchbox"><Search :size="19"/><input v-model="search" placeholder="搜索标题、内容、标签…"/><button v-if="search" class="icon-btn" @click="search=''"><X :size="15"/></button></div><button v-if="groupBy==='收藏日期'" class="btn secondary" :class="{selected:showFilters}" @click="showFilters=!showFilters"><ListFilter :size="17"/>日期筛选</button><button class="icon-btn detail-toggle" title="显示或隐藏详情" @click="showDetail=!showDetail"><component :is="showDetail?PanelRightClose:PanelRightOpen" :size="20"/></button></div>
      <div v-if="groupBy==='收藏日期'&&showFilters" class="datebar"><label>开始日期<input type="date" v-model="start"></label><label>结束日期<input type="date" v-model="end"></label><button class="btn primary" @click="reload">筛选</button><button class="btn secondary" @click="clearDateFilters">清除</button></div>
      <div class="actionbar"><div class="flex items-center gap-3 min-w-0"><button class="btn text-button" @click="toggleAll"><component :is="allSelected?CheckSquare:Square" :size="17"/>{{allSelected?'取消全选':'全选'}}（{{rows.length}}）</button><button class="btn secondary" :aria-pressed="exclude" title="切换包含或排除勾选项" @click="exclude=!exclude">{{exclude?'排除':'包含'}}</button><template v-if="scope==='全部收藏'"><label class="check-line"><input type="checkbox" v-model="readStatuses" value="已看">已读（{{filterCounts.read}}）</label><label class="check-line"><input type="checkbox" v-model="readStatuses" value="待看">未读（{{filterCounts.unread}}）</label><label class="check-line"><input type="checkbox" v-model="readStatuses" value="非链接">非链接（{{filterCounts.noLink}}）</label><label class="check-line" title="只看已打开的文章"><input type="checkbox" v-model="openedOnly" aria-label="只看已打开的文章"><Eye :size="16"/>（{{filterCounts.opened}}）</label></template><label v-if="scope==='回收站'" class="check-line"><input type="checkbox" v-model="wechatDeletedOnly" @change="filterWechatDeleted">微信已删除（{{filterCounts.wechatDeleted}}）</label><span class="muted text-xs">已选 {{picked.size}} 条</span></div><div class="flex items-center gap-1.5"><template v-if="scope==='回收站'"><button class="btn danger" :disabled="!picked.size" @click="confirmAction('清除所选',`永久删除 ${picked.size} 条本地收藏？`,'purge',[[...picked]],'已清除所选收藏')">清除所选</button><button class="btn danger" :disabled="!canDeleteWechat||running" @click="startWechatDelete">同步删除微信收藏</button></template><button class="btn secondary" :disabled="!picked.size" @click="deleteSelected"><Trash2 :size="15"/>{{scope==='回收站'?'恢复收藏':'删除所选'}}</button></div></div>
      <div ref="contentGrid" class="content-grid" :class="{'no-detail':!showDetail}" :style="{'--detail-width':detailWidth+'%'}">
        <section class="list-panel flex min-h-0 flex-col"><div class="list-top"><div class="flex items-center gap-2"><Layers3 :size="18"/><select v-model="groupBy" aria-label="分组展示"><option>全部</option><option>收藏日期</option><option>类型</option><option>标签</option></select></div><div v-if="groupBy!=='全部'" class="flex items-center gap-2"><button class="btn text-button" @click="setGroups(true)">展开全部</button><button class="btn text-button" @click="setGroups(false)">折叠全部</button></div></div>
          <div class="list-scroll"><div class="table-head"><span>收藏标题</span>
              <button class="column-sort" :class="{active:sortColumn==='date'||groupBy!=='全部'}" :title="(sortColumn==='date'||groupBy!=='全部') ? (ascending?'当前从旧到新，点击从新到旧':'当前从新到旧，点击从旧到新') : '按日期排序'" @click="sortDate">日期<component :is="sortColumn==='date'||groupBy!=='全部'?ChevronDown:ArrowDownUp" :class="{'sort-up':(sortColumn==='date'||groupBy!=='全部')&&!ascending}" :size="13"/></button>
              <button v-if="groupBy==='全部'" class="column-sort" :class="{active:sortColumn==='type'}" :title="sortColumn==='type' ? (typeAscending?'当前类型升序，点击降序':'当前类型降序，点击升序') : '按类型排序'" @click="sortType">类型<component :is="sortColumn==='type'?ChevronDown:ArrowDownUp" :class="{'sort-up':sortColumn==='type'&&!typeAscending}" :size="13"/></button>
            <span v-else>类型</span></div>
            <div v-if="rows.length===0 && !groups.length" class="empty"><FolderHeart :size="40" :stroke-width="1.2"/><strong>{{ready?'暂无匹配收藏':'正在加载收藏'}}</strong><span>{{filtered?'调整搜索条件或清除筛选':'可同步微信收藏或手动添加'}}</span></div>
            <template v-if="groupBy==='全部'"><div v-for="row in flatRows.slice(0,flatLimit)" :key="row.id" class="collection-row" :class="{'row-selected':picked.has(row.id),'row-current':current===row.id}" @click="selectRow(row,$event)" @dblclick="openCollection(row,$event)"><div class="row-title"><component :is="picked.has(row.id)?CheckSquare:Square" class="row-check" :size="16" @click.stop="selectRow(row,$event,true)" @dblclick.stop/><span class="kind-icon" :class="`kind-${row.kind}`"><component :is="kindIcons[row.kind]||File" :size="19" :stroke-width="1.65"/></span><div class="min-w-0"><div class="title-text">{{row.title}}</div><div v-if="row.url||row.labels.length||row.wechat_deleted" class="row-labels"><span v-if="row.opened && row.url" title="已打开"><Eye :size="15" class="text-[var(--green)]"/></span><span v-if="row.url" class="tag reading-tag" :class="{'read-done':row.read_status==='已看'}">{{row.read_status}}</span><span v-for="tag in row.labels.slice(0,3)" :key="tag" class="tag">{{tag}}</span><span v-if="row.labels.length>3" class="tag">+{{row.labels.length-3}}</span><span v-if="row.wechat_deleted" class="tag">微信已删除</span></div></div></div><span class="row-date">{{rowDate(row)}}</span><span class="type-chip">{{row.kind}}</span></div><button v-if="flatLimit<rows.length" class="load-more" @click="flatLimit+=160">显示更多收藏（{{rows.length-flatLimit}}）</button></template>
            <template v-else><div v-for="group in visibleGroups" :key="group.key" :class="{'month-section':group.monthGroup}"><button class="group-row" :class="{'year-row':group.yearHeader,'month-row':group.monthGroup}" @click="toggleGroup(group)"><component :is="isOpen(group)?ChevronDown:ChevronRight" :size="17"/>{{group.displayLabel || group.label}} <span>{{group.yearHeader?group.count:group.items.length}}</span></button><template v-if="!group.yearHeader && isOpen(group)"><div v-for="row in group.items.slice(0,limits[group.key]||160)" :key="group.key+row.id" class="collection-row" :class="{'row-selected':picked.has(row.id),'row-current':current===row.id}" @click="selectRow(row,$event)" @dblclick="openCollection(row,$event)"><div class="row-title"><component :is="picked.has(row.id)?CheckSquare:Square" class="row-check" :size="16" @click.stop="selectRow(row,$event,true)" @dblclick.stop/><span class="kind-icon"><component :is="kindIcons[row.kind]||File" :size="19" :stroke-width="1.65"/></span><div class="min-w-0"><div class="title-text">{{row.title}}</div><div class="row-labels"><span v-if="row.opened && row.url" title="已打开"><Eye :size="15" class="text-[var(--green)]"/></span><span v-if="row.url" class="tag reading-tag" :class="{'read-done':row.read_status==='已看'}">{{row.read_status}}</span><span v-for="tag in row.labels.slice(0,3)" :key="tag" class="tag">{{tag}}</span><span v-if="row.wechat_deleted" class="tag">微信已删除</span></div></div></div><span class="row-date">{{rowDate(row)}}</span><span class="type-chip">{{row.kind}}</span></div><button v-if="(limits[group.key]||160)<group.items.length" class="load-more" @click="limits[group.key]=(limits[group.key]||160)+160">显示更多收藏</button></template></div></template>
          </div>
        </section>
        <div v-if="showDetail" class="resize-handle" role="separator" aria-label="拖动调整详情宽度" @pointerdown="resizePanel"></div>
        <aside v-if="showDetail" class="detail-panel"><div class="detail-head"><BookOpen :size="18"/><span>收藏详情</span></div><div v-if="!detail" class="empty detail-empty"><BookOpen :size="44" :stroke-width="1.2"/><strong>选择一条收藏</strong><span>在左侧列表查看原文、标签与备注</span></div><template v-else><div class="detail-scroll"><div class="detail-type"><component :is="kindIcons[detail.kind]||File" :size="16"/>{{detail.kind}}</div><h2>{{detail.title}}</h2><p class="muted text-xs">{{detail.saved||'未知日期'}}</p><div v-if="detail.url" class="link-card"><div class="section-label">原文链接</div><div class="url-line"><Link2 :size="16"/><span>{{detail.url}}</span><button class="icon-btn" title="复制链接" @click="action('copy_link',[detail.url],'已复制链接',false)"><Copy :size="16"/></button></div><div class="flex gap-2 mt-3"><button class="btn primary flex-1 justify-center" @click="openReader(detail)" :disabled="openingReader"><BookOpen :size="16"/>内置打开</button><button class="btn secondary flex-1 justify-center" @click="action('open_article',[detail.url,true],'已打开浏览器',false)"><ExternalLink :size="16"/>浏览器打开</button></div></div><div class="section-label mt-5">收藏内容</div><p class="body-text">{{detail.body||'此收藏暂无可预览内容。'}}</p><div class="editor"><div class="section-label">微信标签</div><p class="muted text-sm mt-1">{{detail.wechat_tags||'无标签'}}</p><label>我的标签<input v-model="draft.tags" placeholder="用逗号分隔标签"/></label><label>我的备注<textarea v-model="draft.note" rows="4" placeholder="记录你的想法"></textarea></label></div></div><div class="detail-footer"><span class="muted text-xs">{{dirty?'有未保存的修改':'修改会保存在本地'}}</span><button class="btn primary" @click="saveDetail">保存标签与备注</button></div></template></aside>
      </div>
      </template>
      <footer class="statusbar"><span class="status-dot" :class="{busy:running}"></span><span>{{status}}</span></footer>
    </main>
    <Transition name="reader-transition">
      <div v-if="openingReader" class="reader-opening-backdrop" role="status" aria-live="polite">
        <div class="reader-opening-card"><LoaderCircle class="reader-opening-spinner" :size="30"/><span>正在打开文章…</span></div>
      </div>
    </Transition>
    <div v-if="dialog" class="modal-backdrop" @click.self="dialog=null"><section class="modal"><div class="modal-title"><h2>{{dialog.title}}</h2><button class="icon-btn" @click="dialog=null"><X :size="21"/></button></div><template v-if="dialog.type==='syncGuide'">
      <p>1. 请确保已安装 64 位 <a href="https://sqlitebrowser.org/" target="_blank" class="underline">DB Browser for SQLite / SQLCipher</a>（含 sqlcipher.dll）。</p>
      <p class="muted leading-relaxed">拾藏会自动查找常见安装位置。若未找到，请从安装目录选择 sqlcipher.dll。</p>
      <p>尚未安装？请手动安装，并确认安装目录中有 sqlcipher.dll。</p>
      <div class="flex flex-wrap gap-3">
        <a class="underline" href="https://gh-proxy.com/https://github.com/YQisme/assets/releases/download/db-browser-v3.13.1/DB.Browser.for.SQLite-v3.13.1-win64.msi" target="_blank">下载 1</a>
        <a class="underline" href="https://gh-proxy.com/https://github.com/YQisme/assets/releases/download/db-browser-v3.13.1/DB.Browser.for.SQLite-v3.13.1-win64.msi" target="_blank">下载 2</a>
        <a class="underline" href="https://sqlitebrowser.org/dl/" target="_blank">官方下载</a>
      </div>
      <p>2. 选择当前微信账号的收藏数据库</p>
      <code class="break-all">xwechat_files/&lt;账号&gt;/db_storage/favorite/favorite.db</code>
      <p class="muted leading-relaxed">使用多个账号时，请核对所选目录是否对应当前登录的账号。</p>
      <div class="modal-actions">
        <label class="check-line mr-auto"><input type="checkbox" v-model="dialog.hide">下次不再提示</label>
        <button class="btn secondary" @click="dialog=null">取消</button>
        <button class="btn primary" @click="sync('sync_database', [dialog.hide]); dialog=null">继续</button>
      </div>
    </template><template v-else-if="dialog.type==='manual'"><label>标题<input v-model="form.title"/></label><label>原文链接<input v-model="form.url" placeholder="https://"/></label><div class="grid grid-cols-2 gap-3"><label>收藏类型<select v-model="form.kind"><option>链接</option><option>文字</option><option>笔记</option><option>图片</option><option>其他</option></select></label><label>收藏日期<input type="date" v-model="form.date"/></label></div><label>收藏内容<textarea v-model="form.body" rows="4"/></label><div class="modal-actions"><button class="btn secondary" @click="dialog=null">取消</button><button class="btn primary" @click="saveManual">添加收藏</button></div></template><template v-else><p class="muted leading-relaxed">{{dialog.text}}</p><div class="modal-actions"><button class="btn secondary" @click="dialog=null">取消</button><button class="btn danger-solid" @click="acceptDialog">确认</button></div></template></section></div>
  </div>
</template>
