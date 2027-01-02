<script setup lang="ts">
import { WORKSPACE_TABS } from '../constants'
import type { WorkspaceTab } from '../types'
import WorkbenchIcon from './WorkbenchIcon.vue'

defineProps<{
  workspaceTab: WorkspaceTab
  themeGroupsOpen: boolean
  positionOpen: boolean
  picksOpen: boolean
}>()
const emit = defineEmits<{
  (e: 'select-workspace-tab', tab: WorkspaceTab): void
  (e: 'toggle-groups' | 'toggle-position' | 'toggle-picks' | 'open-status'): void
}>()
</script>

<template>
  <header class="workspace-header">
    <div class="identity">
      <svg width="31" height="31" viewBox="0 0 32 32" fill="none" aria-hidden="true">
        <rect width="32" height="32" rx="8" fill="#3478f6"/>
        <path d="M6 22 13 9l5 10 5-10" stroke="white" stroke-width="3.5" stroke-linejoin="round" />
        <path d="M18 9h6v6" stroke="white" stroke-width="2.5" stroke-linejoin="round"/>
        <path d="M20 24h6" stroke="#a3e5ff" stroke-width="2.5"/>
      </svg>
      量化工作台
    </div>
    <nav aria-label="工作区">
      <button v-for="tab in WORKSPACE_TABS" :key="tab.key"
        :aria-current="workspaceTab === tab.key ? 'page' : undefined"
        @click="emit('select-workspace-tab', tab.key)">
        <WorkbenchIcon :name="tab.key" />{{ tab.label }}
      </button>
    </nav>
    <div v-if="workspaceTab === 'terminal'" class="tools">
      <slot />
      <button class="btn btn-sm" :aria-pressed="themeGroupsOpen" aria-label="主线分组" title="主线分组" @click="emit('toggle-groups')">
        <WorkbenchIcon name="groups" /><span>主线分组</span>
      </button>
      <button class="btn btn-sm" aria-label="数据状态" title="数据状态" @click="emit('open-status')">
        <WorkbenchIcon name="status" /><span>数据状态</span>
      </button>
      <button class="btn btn-sm" :aria-pressed="positionOpen" aria-label="持仓" title="持仓" @click="emit('toggle-position')">
        <WorkbenchIcon name="position" /><span>持仓</span>
      </button>
      <button class="btn btn-sm btn-primary" :aria-pressed="picksOpen" aria-label="一键选强势" title="一键选强势" @click="emit('toggle-picks')">
        <WorkbenchIcon name="picks" /><span>一键选强势</span>
      </button>
    </div>
  </header>
</template>

<style scoped lang="less">
.workspace-header, .identity, nav, nav button, .tools {
  display: flex;
  align-items: center;
  white-space: nowrap;
}
.workspace-header {
  position: relative;
  z-index: 40;
  flex: none;
  padding: 0 20px;
  gap: clamp(18px, 3vw, 60px);
  border-bottom: 1px solid var(--border);
  background: var(--panel);
}
.identity { gap: 10px; font-size: 17px; font-weight: 700; letter-spacing: 1px; }
nav { height: 56px; gap: clamp(14px, 2vw, 36px); }
nav button {
  position: relative;
  gap: 7px;
  height: 100%;
  padding: 0 2px;
  color: var(--muted);
  background: transparent;
  border: 0;
  cursor: pointer;
  &:hover { color: var(--text); }
  &[aria-current] {
    color: var(--accent);
    font-weight: 600;
    &::after {
      content: "";
      position: absolute;
      inset: auto 0 0;
      height: 3px;
      border-radius: 3px 3px 0 0;
      background: var(--accent);
    }
  }
}
.tools {
  flex: 1;
  min-width: 0;
  gap: 8px;
  justify-content: flex-end;
  .btn { height: 32px; }
  .btn:not(.btn-primary) {
    background: transparent;
    color: #c2cfe2;
    border-color: transparent;
    &:hover, &[aria-pressed=true] { background: var(--selected); color: var(--accent); }
  }
  .btn-primary[aria-pressed=true] { background: var(--selected); border-color: var(--accent); }
}
@media (max-width: 1420px) {
  .workspace-header { padding: 0 12px; gap: 18px; }
  nav { gap: 14px; }
  .tools { gap: 4px; }
  .tools .btn { padding: 0 7px; }
  .tools .btn:not(.btn-primary) span { display: none; }
}
@media (max-width: 1080px) {
  .workspace-header { flex-wrap: wrap; gap: 0 18px; }
  nav { height: 46px; margin-left: auto; }
  .tools { flex: 1 0 100%; padding: 5px 0 8px; gap: 6px; }
}
@media (max-width: 720px) {
  .identity { font-size: 14px; gap: 6px; letter-spacing: 0; }
  .identity svg { width: 24px; }
  nav { gap: 10px; font-size: 12px; max-width: 100%; overflow-x: auto; }
  nav svg, .tools .btn span { display: none; }
  .tools { gap: 4px; }
  .workspace-header { gap: 0 8px; }
}
@media (max-width: 460px) {
  .identity { display: none; }
  nav { flex: 1; justify-content: space-between; gap: 6px; }
}
</style>
