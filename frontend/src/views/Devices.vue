<template>
  <div>
    <div class="page-head"><h2>设备管理</h2><span class="muted">教室 101 · 传感器与执行器</span></div>
    <p class="err" v-if="err">{{ err }}</p>

    <div class="card" v-if="admin">
      <h3>新增设备</h3>
      <form class="inline-form" @submit.prevent="addDevice">
        <input v-model="form.name" placeholder="设备名称（如 温湿度传感器-01）" required />
        <input v-model="form.code" placeholder="设备代码（如 temp_humidity，执行器用 light/ac/fresh_air/projector/curtain）" required />
        <select v-model="form.category" required>
          <option value="sensor">传感器</option>
          <option value="actuator">执行器</option>
        </select>
        <select v-model="form.kind" required>
          <option value="temp_humidity">温湿度</option>
          <option value="light">光照</option>
          <option value="co2">CO₂</option>
          <option value="pir">人体红外</option>
          <option value="smoke">烟雾</option>
          <option value="ac">空调</option>
          <option value="fresh_air">新风 / 风扇</option>
          <option value="projector">投影</option>
          <option value="curtain">幕布</option>
        </select>
        <button class="btn btn-primary" type="submit" :disabled="adding">新增</button>
      </form>
      <p class="muted small">后端要求 code 与 kind 必填；教室固定为 101。代码只能用小写字母、数字与下划线；执行器代码固定为 light / ac / fresh_air / projector / curtain。</p>
    </div>

    <div class="card">
      <h3>设备列表</h3>
      <p class="muted small" v-if="loading">正在加载设备…</p>
      <p class="muted small" v-else-if="!devices.length">暂无设备</p>
      <table class="table" v-else>
        <thead><tr><th>名称</th><th>代码</th><th>类型</th><th>位置</th><th>状态</th><th>最近上报</th><th v-if="admin">操作</th></tr></thead>
        <tbody>
          <tr v-for="d in devices" :key="d.id">
            <td>{{ d.name }}</td>
            <td>{{ d.code || '—' }}</td>
            <td>{{ typeLabel(d.category ?? d.type) }}</td>
            <td>{{ d.location || (d.room ? '教室 ' + d.room : '—') }}</td>
            <td><span class="badge" :class="statusClass(d)">{{ statusLabel(d) }}</span></td>
            <td>{{ fmtTime(d.last_seen || d.updated_at || d.last_report_at) }}</td>
            <td v-if="admin"><button class="btn btn-sm btn-danger" @click="removeDevice(d)">删除</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { get, post, del, asArray, showError, isAdmin } from '../api.js'

const devices = ref([])
const err = ref('')
const loading = ref(false)
const adding = ref(false)
const form = ref({ name: '', code: '', category: 'sensor', kind: 'temp_humidity' })
// 设备增删改只归管理员（实验一 UC02），教师与学生只读
const admin = isAdmin()

function typeLabel(t) {
  if (!t) return '—'
  const s = String(t).toLowerCase()
  if (s.includes('sensor') || s.includes('传感')) return '传感器'
  if (s.includes('actuator') || s.includes('执行')) return '执行器'
  return t
}
// 后端 status 是在线状态（online/offline），state 才是开关状态（on/off）
function statusLabel(d) {
  const online = d.status === 'online' || d.status === '在线' ? '在线' : d.status === 'offline' || d.status === '离线' ? '离线' : (d.status || '')
  const sw = d.state === 'on' ? '开' : d.state === 'off' ? '关' : ''
  return [online, sw].filter(Boolean).join(' · ') || '—'
}
function statusClass(d) {
  if (d.state === 'on') return 'on'
  if (d.status === 'offline') return 'off'
  return ''
}
function fmtTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  return isNaN(d) ? String(v) : d.toLocaleString('zh-CN')
}

async function load() {
  err.value = ''
  loading.value = true
  try { devices.value = asArray(await get('/api/devices')) }
  catch (e) { err.value = e.message }
  finally { loading.value = false }
}
async function addDevice() {
  const name = form.value.name.trim()
  const code = form.value.code.trim()
  if (!name) { err.value = '请填写设备名称'; return }
  if (!/^[a-z0-9_]+$/.test(code)) { err.value = '设备代码只能用小写字母、数字与下划线，如 temp_humidity'; return }
  adding.value = true
  try {
    // 后端 POST /api/devices 必填 code、kind；type/location 字段后端不接收
    await post('/api/devices', { name, code, category: form.value.category, kind: form.value.kind, room: '101' })
    form.value = { name: '', code: '', category: 'sensor', kind: 'temp_humidity' }
    await load()
  } catch (e) { showError(e) } finally { adding.value = false }
}
async function removeDevice(d) {
  if (!confirm(`确定删除设备「${d.name}」吗？`)) return
  try { await del(`/api/devices/${d.id}`); await load() }
  catch (e) { showError(e) }
}
onMounted(load)
</script>
