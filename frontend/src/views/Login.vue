<template>
  <div class="login-wrap">
    <div class="card login-card">
      <h1>智慧教室 101</h1>
      <p class="sub">环境监控与自动控制平台</p>
      <form @submit.prevent="onLogin">
        <label>用户名
          <input v-model="username" type="text" placeholder="请输入用户名" autocomplete="username" />
        </label>
        <label>密码
          <input v-model="password" type="password" placeholder="请输入密码" autocomplete="current-password" />
        </label>
        <p class="err" v-if="err">{{ err }}</p>
        <button class="btn btn-primary btn-block" type="submit" :disabled="loading">
          {{ loading ? '登录中…' : '登 录' }}
        </button>
      </form>
      <div class="demo">
        <p>演示账号一键填入：</p>
        <div class="demo-btns">
          <button class="btn" @click="fill('admin', 'admin123')">管理员</button>
          <button class="btn" @click="fill('teacher', 'teacher123')">任课教师</button>
          <button class="btn" @click="fill('student', 'student123')">学生</button>
        </div>
        <p class="hint">admin / admin123 · teacher / teacher123 · student / student123</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { post, saveAuth } from '../api.js'

const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const err = ref('')
const loading = ref(false)

function fill(u, p) { username.value = u; password.value = p; err.value = '' }

async function onLogin() {
  err.value = ''
  if (!username.value || !password.value) { err.value = '请输入用户名和密码'; return }
  loading.value = true
  try {
    const data = await post('/api/auth/login', { username: username.value, password: password.value })
    // 后端返回 {token, role, username}
    saveAuth({ token: data.token, role: data.role, username: data.username || username.value })
    router.push(route.query.redirect || '/')
  } catch (e) {
    err.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>
