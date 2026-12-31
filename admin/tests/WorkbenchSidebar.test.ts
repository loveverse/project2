// @vitest-environment happy-dom
import { cleanup, render, screen } from '@testing-library/vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import WorkbenchSidebar from '@/views/stocks/components/WorkbenchSidebar.vue'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('首次同步前提示查看数据状态，避免用默认风格代替空数据', async () => {
  const load = vi.spyOn(api, 'get').mockResolvedValue({
    date: '', style: { available: false }, theme_tree: { nodes: [] }
  })
  render(WorkbenchSidebar, { props: { open: true } })

  expect(screen.queryByText(/首次同步进度/)).toBeNull()
  expect(screen.getByText('主线分组加载中…')).toBeTruthy()
  expect(await screen.findByText('暂无市场风格数据')).toBeTruthy()
  expect(screen.getByText(/首次同步进度可在「数据状态」中查看/)).toBeTruthy()
  expect(screen.queryByText('混沌')).toBeNull()
  expect(load).toHaveBeenCalledExactlyOnceWith('/api/workbench/groups')
})

it('切换已收盘交易日后用新风格替换原来的数据说明', async () => {
  const load = vi.spyOn(api, 'get')
    .mockResolvedValueOnce({
      date: '2026-10-29', style: { available: false, data_note: '样本不足' }
    })
    .mockResolvedValueOnce({
      date: '2026-10-30', style: { available: true, style: '科技主升', confidence: 'high' }
    })
  const { rerender } = render(WorkbenchSidebar, { props: { open: true } })
  expect(await screen.findByText('样本不足')).toBeTruthy()
  expect(screen.queryByText(/首次同步进度/)).toBeNull()

  await rerender({ dataDate: '2026-10-30' })
  expect(await screen.findByText('科技主升')).toBeTruthy()
  expect(load).toHaveBeenLastCalledWith('/api/workbench/groups?date=2026-10-30')
  expect(screen.queryByText('样本不足')).toBeNull()
  expect(screen.queryByText('暂无市场风格数据')).toBeNull()
})

it('请求失败时显示错误，避免误报首次同步或题材为空', async () => {
  vi.spyOn(api, 'get').mockRejectedValue(new Error('工作台接口不可用'))
  render(WorkbenchSidebar, { props: { open: true } })

  expect(await screen.findByText('工作台接口不可用')).toBeTruthy()
  expect(screen.queryByText(/首次同步进度/)).toBeNull()
  expect(screen.queryByText('今日无题材数据')).toBeNull()
})
