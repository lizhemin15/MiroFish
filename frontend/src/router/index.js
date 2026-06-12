import { createRouter, createWebHistory } from 'vue-router'
import Home from '../views/Home.vue'
import Login from '../views/Login.vue'
import Process from '../views/MainView.vue'
import SimulationView from '../views/SimulationView.vue'
import SimulationRunView from '../views/SimulationRunView.vue'
import ReportView from '../views/ReportView.vue'
import InteractionView from '../views/InteractionView.vue'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: Login,
    meta: { noAuth: true }
  },
  {
    path: '/',
    name: 'Home',
    component: Home
  },
  {
    path: '/process/:projectId',
    name: 'Process',
    component: Process,
    props: true
  },
  {
    path: '/simulation/:simulationId',
    name: 'Simulation',
    component: SimulationView,
    props: true
  },
  {
    path: '/simulation/:simulationId/start',
    name: 'SimulationRun',
    component: SimulationRunView,
    props: true
  },
  {
    path: '/report/:reportId',
    name: 'Report',
    component: ReportView,
    props: true
  },
  {
    path: '/interaction/:reportId',
    name: 'Interaction',
    component: InteractionView,
    props: true
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// 路由守卫：未登录跳转到登录页
router.beforeEach(async (to, from, next) => {
  // 登录页不需要认证
  if (to.meta.noAuth) {
    next()
    return
  }

  const token = localStorage.getItem('mirofish_token')
  if (!token) {
    next({ name: 'Login', query: { redirect: to.fullPath } })
    return
  }

  // 验证 token 有效性
  try {
    const axios = (await import('axios')).default
    const res = await axios.post('/api/auth/verify', { token })
    if (res.data?.data?.valid) {
      next()
    } else {
      localStorage.removeItem('mirofish_token')
      next({ name: 'Login', query: { redirect: to.fullPath } })
    }
  } catch (e) {
    // 网络错误时允许通过（避免后端挂了前端也进不去）
    // 但如果是 401 则跳转登录
    if (e.response?.status === 401) {
      localStorage.removeItem('mirofish_token')
      next({ name: 'Login', query: { redirect: to.fullPath } })
    } else {
      next()
    }
  }
})

export default router
