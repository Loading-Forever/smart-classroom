<template>
  <div>
    <div class="page-head"><h2>考勤</h2><span class="muted">教室 101</span></div>
    <p class="note">原型模拟考勤，真实部署需自愿提供的样本照片。识别失败时由教师手动补签。</p>
    <p class="err" v-if="err">{{ err }}</p>

    <div class="card" v-if="canSign">
      <h3>教师手动补签</h3>
      <form class="inline-form" @submit.prevent="manualSign">
        <input v-model="label" placeholder="学生标签（如 演示样本-01）" required />
        <button class="btn btn-primary" type="submit" :disabled="signing">补签</button>
      </form>
    </div>

    <div class="card">
      <h3>考勤记录</h3>
      <div class="filter-row">
        <label>日期：<input type="date" v-model="date" @change="load" /></label>
        <button class="btn" @click="load">刷新</button>
      </div>
      <p class="muted small" v-if="loading">正在加载考勤记录…</p>
      <p class="muted small" v-else-if="!records.length">该日期暂无考勤记录</p>
      <table class="table" v-else>
        <thead><tr><th>时间</th><th>学生标签</th><th>结果</th><th>置信度</th></tr></thead>
        <tbody>
          <tr v-for="(r, i) in records" :key="r.id || i">
            <td>{{ fmtTime(r.ts || r.time || r.created_at) }}</td>
            <td>{{ r.student_label || r.student || '—' }}</td>
            <td>{{ r.result === 'matched' ? '识别成功' : (r.result || '—') }}</td>
            <td>{{ r.confidence !== undefined && r.confidence !== null ? (Math.round(r.confidence * 100) + '%') : '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { get, post, asArray, showError, canOperate } from '../api.js'

function today() {
  const d = new Date()
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}
const date = ref(today())
const records = ref([])
const err = ref('')
const loading = ref(false)
const label = ref('')
const signing = ref(false)
// 手动补签是教师操作（实验一 UC08：任课教师确认/补签），学生只读，不显示补签表单
const canSign = canOperate()

function fmtTime(v) {
  if (!v) return '—'
  const d = new Date(v)
  return isNaN(d) ? String(v) : d.toLocaleString('zh-CN')
}
async function load() {
  err.value = ''
  loading.value = true
  try { records.value = asArray(await get('/api/attendance', { date: date.value })) }
  catch (e) { err.value = e.message }
  finally { loading.value = false }
}
async function manualSign() {
  signing.value = true
  try {
    await post('/api/attendance/manual', { student_label: label.value })
    label.value = ''
    await load()
  } catch (e) { showError(e) } finally { signing.value = false }
}
onMounted(load)
</script>
