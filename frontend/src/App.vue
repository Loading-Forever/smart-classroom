<template>
  <div class="app">
    <header class="topbar" v-if="user">
      <div class="brand">智慧教室 101 · 环境监控与自动控制平台</div>
      <nav class="nav">
        <router-link to="/">监控大屏</router-link>
        <router-link to="/devices" v-if="role !== 'student'">设备管理</router-link>
        <router-link to="/rules" v-if="role === 'admin'">规则配置</router-link>
        <router-link to="/alarms" v-if="role !== 'student'">告警列表</router-link>
        <router-link to="/attendance" v-if="role !== 'student'">考勤</router-link>
      </nav>
      <div class="top-right">
        <span class="room">教室 101</span>
        <span class="clock">{{ now }}</span>
        <span class="role">{{ roleLabel }} · {{ user.username }}</span>
        <button class="btn btn-ghost" @click="logout">退出</button>
      </div>
    </header>
    <main class="main">
      <router-view />
    </main>
    <footer class="footer">智慧教室 101 原型 · 演示系统，非生产部署</footer>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { getUser, clearAuth } from './api.js'

const router = useRouter()
const route = useRoute()
const user = ref(getUser())
const now = ref('')
let timer = null

const roleLabel = computed(() => {
  const r = user.value && user.value.role
  return r === 'admin' ? '管理员' : r === 'teacher' ? '任课教师' : r === 'student' ? '学生' : (r || '')
})

// 导航按角色分工（实验一角色表；2026-12-07 用户要求学生端只看实时看板）：
// 学生只看监控大屏；教师另看设备管理（只读）/告警/考勤；规则配置只归管理员。
const role = computed(() => (user.value && user.value.role) || '')

function tick() {
  const d = new Date()
  const p = (n) => String(n).padStart(2, '0')
  now.value = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
function logout() {
  clearAuth()
  user.value = null
  router.push('/login')
}

onMounted(() => {
  tick()
  timer = setInterval(tick, 1000)
  // 登录/退出后刷新顶部用户信息
  router.afterEach(() => { user.value = getUser() })
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>
