<template>
  <div>
    <div class="page-head"><h2>告警列表</h2></div>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="card">
      <div class="filter-row">
        <label>按等级筛选：
          <select v-model="level" @change="load">
            <option value="">全部</option>
            <option value="info">提示</option>
            <option value="warning">警告</option>
            <option value="critical">严重</option>
          </select>
        </label>
        <label class="check"><input type="checkbox" v-model="onlyUnacked" @change="load" /> 仅看未确认</label>
        <button class="btn" @click="load">刷新</button>
      </div>
      <p class="muted small" v-if="loading">正在加载告警…</p>
      <p class="muted small" v-else-if="!alarms.length">暂无告警</p>
      <table class="table" v-else>
        <thead><tr><th>时间</th><th>等级</th><th>类型</th><th>内容</th><th>状态</th><th v-if="canAck">操作</th></tr></thead>
        <tbody>
          <tr v-for="a in alarms" :key="a.id" :class="'lv-' + (a.level || 'info')">
            <td>{{ fmtTime(a.ts || a.created_at || a.time) }}</td>
            <td><span class="badge" :class="'lv-' + (a.level || 'info')">{{ levelLabel(a.level) }}</span></td>
            <td>{{ a.type || '—' }}</td>
            <td>{{ a.message || a.content || '—' }}</td>
            <td>{{ isAcked(a) ? '已确认' : '未确认' }}</td>
            <td v-if="canAck"><button v-if="!isAcked(a)" class="btn btn-sm btn-primary" @click="ack(a)">确认</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { get, patch, asArray, showError, canOperate } from '../api.js'

const alarms = ref([])
const err = ref('')
const loading = ref(false)
const level = ref('')
const onlyUnacked = ref(false)
// 告警确认是课堂操作（实验一 UC06：管理员、教师），学生只读，不显示确认按钮
const canAck = canOperate()

function levelLabel(l) { return l === 'critical' ? '严重' : l === 'warning' ? '警告' : '提示' }
function isAcked(a) { return a.ack === true || a.acked === true || a.acknowledged === true || a.status === 'acked' || a.status === '已确认' }
function fmtTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  return isNaN(d) ? String(v) : d.toLocaleString('zh-CN')
}
async function load() {
  err.value = ''
  loading.value = true
  try {
    const params = {}
    if (level.value) params.level = level.value
    if (onlyUnacked.value) params.unacked = true
    alarms.value = asArray(await get('/api/alarms', params))
  } catch (e) { err.value = e.message }
  finally { loading.value = false }
}
async function ack(a) {
  try { await patch(`/api/alarms/${a.id}/ack`); await load() }
  catch (e) { showError(e) }
}
onMounted(load)
</script>
