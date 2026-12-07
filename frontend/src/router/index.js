import { createRouter, createWebHistory } from 'vue-router'
import { getToken, getUser } from '../api.js'
import Login from '../views/Login.vue'
import Dashboard from '../views/Dashboard.vue'
import Devices from '../views/Devices.vue'
import Rules from '../views/Rules.vue'
import Alarms from '../views/Alarms.vue'
import Attendance from '../views/Attendance.vue'

// meta.roles：能进该页的角色（实验一角色表；2026-12-07 用户要求学生只看大屏）。
// 学生：只看大屏；教师：另加设备管理（只读）/告警/考勤；管理员：5 页全有。
const routes = [
  { path: '/login', name: 'login', component: Login, meta: { title: '登录' } },
  { path: '/', name: 'dashboard', component: Dashboard, meta: { title: '监控大屏', auth: true, roles: ['admin', 'teacher', 'student'] } },
  { path: '/devices', name: 'devices', component: Devices, meta: { title: '设备管理', auth: true, roles: ['admin', 'teacher'] } },
  { path: '/rules', name: 'rules', component: Rules, meta: { title: '规则配置', auth: true, roles: ['admin'] } },
  { path: '/alarms', name: 'alarms', component: Alarms, meta: { title: '告警列表', auth: true, roles: ['admin', 'teacher'] } },
  { path: '/attendance', name: 'attendance', component: Attendance, meta: { title: '考勤', auth: true, roles: ['admin', 'teacher'] } },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (to.meta.auth && !getToken()) return { path: '/login', query: { redirect: to.fullPath } }
  if (to.path === '/login' && getToken()) return { path: '/' }
  // 角色守卫：只藏导航不够，直接输地址也要拦回大屏
  if (to.meta.roles) {
    const u = getUser()
    if (!u || !to.meta.roles.includes(u.role)) return { path: '/' }
  }
  return true
})

export default router
