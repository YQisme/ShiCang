<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({ load: Function, version: Number })
const data = ref(null)
const error = ref('')
const all = ref(false)
watch(() => props.version, async (_, old, cleanup) => {
  let active = true
  cleanup(() => { active = false })
  try {
    const result = await props.load('statistics')
    if (active) {
      data.value = result
      error.value = ''
    }
  } catch (err) {
    if (active) error.value = err.message
  }
}, { immediate: true })

const months = computed(() => {
  const keys = Object.keys(data.value.months).filter(key => /^\d{4}-(0[1-9]|1[0-2])$/.test(key)).sort()
  if (!keys.length) return []
  const index = key => Number(key.slice(0,4)) * 12 + Number(key.slice(5)) - 1
  const last = index(keys.at(-1))
  const first = all.value ? index(keys[0]) : last - 11
  return Array.from({ length:last-first+1 }, (_, offset) => {
    const n = first + offset
    const key = Math.floor(n/12) + '-' + String(n%12+1).padStart(2,'0')
    return [key, data.value.months[key] || 0]
  })
})
const peak = computed(() => months.value.reduce((max, [,count]) => Math.max(max,count), 1))
const percent = computed(() => data.value.links ? Math.round(100*data.value.read/data.value.links) : 0)
</script>

<template>
  <div class="statistics">
    <h1>收藏统计</h1>
    <p v-if="error">{{error}}</p>
    <p v-else-if="!data">正在加载统计…</p>
    <template v-else>
      <p class="muted mt-1">全部收藏 {{data.total}} 条 · 已加标签 {{data.tagged}} 条</p>
      <div class="charts">
        <section class="trend">
          <header>月度收藏量 <button class="btn secondary" @click="all=!all">{{all?'最近 12 个月':'全部月份'}}</button></header>
          <div v-if="months.length" class="columns">
            <div v-for="[month,count] in months" :key="month" class="column" :title="month+' · '+count+' 条'">
              <span>{{count}}</span>
              <div class="bar" :style="{height:100*count/peak+'%'}"></div>
              <small>{{month}}</small>
            </div>
          </div>
          <p v-else class="muted">暂无收藏日期</p>
        </section>
        <section>
          <header>阅读进度</header>
          <div class="reading">
            <div class="ring" :style="{'--progress':percent+'%'}"><strong>{{data.links?percent+'%':'—'}}</strong></div>
            <div>已读 {{data.read}} 条<br>未读 {{data.links-data.read}} 条<p class="muted">共 {{data.links}} 条带链接收藏</p></div>
          </div>
        </section>
        <section v-for="[title,items,empty] in [
          ['收藏类型',data.kinds,'暂无收藏'],
          ['热门标签',data.tags,'暂无标签']
        ]" :key="title">
          <header>{{title}}</header>
          <p v-if="!items.length" class="muted">{{empty}}</p>
          <div v-for="[label,count] in items" :key="label" class="rank">
            <span class="truncate" :title="label">{{label}}</span>
            <div class="track"><div class="bar" :style="{width:100*count/items[0][1]+'%'}"></div></div>
            <span>{{count}}</span>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.statistics { overflow:auto; flex:1; font-size:13px; font-variant-numeric:tabular-nums; }
.charts { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr)); gap:16px; margin:20px 0; }
section { background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:20px; min-width:0; }
header { display:flex; align-items:center; justify-content:space-between; font-size:16px; font-weight:650; margin-bottom:18px; }
.trend { grid-column:1/-1; }
.columns { display:flex; overflow-x:auto; gap:10px; padding-bottom:8px; }
.column { flex:1 0 58px; height:190px; display:flex; flex-direction:column; align-items:center; justify-content:flex-end; gap:5px; }
.column .bar { width:55%; border-radius:5px 5px 0 0; }
small { color:var(--muted); }
.bar { background:var(--green); }
.reading { display:flex; align-items:center; gap:22px; line-height:2; }
.ring { width:116px; aspect-ratio:1; border-radius:50%; background:conic-gradient(var(--green) var(--progress),var(--line) 0); display:grid; place-items:center; }
.ring strong { display:grid; place-items:center; border-radius:50%; width:78%; height:78%; background:var(--panel); font-size:23px; }
.rank { display:grid; grid-template-columns: minmax(0,1fr) 1.2fr 44px; align-items:center; gap:10px; margin-top:10px; }
.rank span:last-child { text-align:right; }
.track { background:var(--soft); border-radius:6px; overflow:hidden; }
.track .bar { height:8px; border-radius:6px; }
</style>
