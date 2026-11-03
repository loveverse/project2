import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/cockpit' },
  { path: '/cockpit', name: 'cockpit', component: () => import('./views/Cockpit.vue'), meta: { title: '今日驾驶舱' } },
  { path: '/auction', name: 'auction', component: () => import('./views/Auction.vue'), meta: { title: '竞价页' } },
  { path: '/portfolio', name: 'portfolio', component: () => import('./views/Portfolio.vue'), meta: { title: '持仓页' } },
  { path: '/learn', name: 'learn', component: () => import('./views/Learn.vue'), meta: { title: '学习页' } },
  { path: '/backtest', name: 'backtest', component: () => import('./views/Backtest.vue'), meta: { title: '回测页' } },
  { path: '/review', name: 'review', component: () => import('./views/Review.vue'), meta: { title: '复盘页' } },
  {
    path: '/stocks',
    name: 'stocks',
    component: () => import('./views/Stocks.vue'),
    meta: {
      title: '股票库',
      sub: '全屏行情终端 · 缠论波段 · 数据状态',
      fullscreen: true
    }
  }
]

export default createRouter({
  history: createWebHashHistory(),
  routes
})
