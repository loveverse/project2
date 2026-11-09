import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/stocks' },
  { path: '/stocks', name: 'stocks', component: () => import('./views/stocks/index.vue'), meta: { title: '股票库 · 主工作台', sub: '全屏行情终端 · 缠论波段 · 数据状态', fullscreen: true } },
  { path: '/cockpit', name: 'cockpit', component: () => import('./views/cockpit/index.vue'), meta: { title: '今日驾驶舱' } },
  { path: '/portfolio', name: 'portfolio', component: () => import('./views/portfolio/index.vue'), meta: { title: '持仓页' } },
  { path: '/learn', name: 'learn', component: () => import('./views/learn/index.vue'), meta: { title: '学习页' } },
  { path: '/knowledge', name: 'knowledge', component: () => import('./views/knowledge/index.vue'), meta: { title: '短线知识库' } },
  { path: '/backtest', name: 'backtest', component: () => import('./views/backtest/index.vue'), meta: { title: '回测页' } },
  { path: '/review', redirect: '/cockpit' }
]

export default createRouter({
  history: createWebHashHistory(),
  routes
})
