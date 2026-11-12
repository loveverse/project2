import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/stocks' },
  {
    path: '/stocks',
    name: 'stocks',
    component: () => import('./views/stocks/index.vue'),
    meta: {
      title: '一体化工作台',
      sub: '主线分组 · 行情终端 · 驾驶舱 · 回测 · 知识库',
      fullscreen: true
    }
  },
  { path: '/workbench', redirect: '/stocks' },
  { path: '/cockpit', redirect: { path: '/stocks', query: { view: 'cockpit' } } },
  { path: '/backtest', redirect: { path: '/stocks', query: { view: 'backtest' } } },
  { path: '/learn', redirect: { path: '/stocks', query: { view: 'backtest' } } },
  { path: '/knowledge', redirect: { path: '/stocks', query: { view: 'knowledge' } } },
  { path: '/review', redirect: { path: '/stocks', query: { view: 'cockpit' } } },
  { path: '/portfolio', redirect: { path: '/stocks', query: { panel: 'position' } } }
]

export default createRouter({
  history: createWebHashHistory(),
  routes
})
