import { createRouter, createWebHistory } from 'vue-router'
import { getToken } from '../api.js'
import Login from '../views/Login.vue'
import Dashboard from '../views/Dashboard.vue'
import Devices from '../views/Devices.vue'
import Rules from '../views/Rules.vue'
import Alarms from '../views/Alarms.vue'
import Attendance from '../views/Attendance.vue'

const routes = [
  { path: '/login', name: 'login', component: Login, meta: { title: '登录' } },
  { path: '/', name: 'dashboard', component: Dashboard, meta: { title: '监控大屏', auth: true } },
  { path: '/devices', name: 'devices', component: Devices, meta: { title: '设备管理', auth: true } },
  { path: '/rules', name: 'rules', component: Rules, meta: { title: '规则配置', auth: true } },
  { path: '/alarms', name: 'alarms', component: Alarms, meta: { title: '告警列表', auth: true } },
  { path: '/attendance', name: 'attendance', component: Attendance, meta: { title: '考勤', auth: true } },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (to.meta.auth && !getToken()) return { path: '/login', query: { redirect: to.fullPath } }
  if (to.path === '/login' && getToken()) return { path: '/' }
  return true
})

export default router
