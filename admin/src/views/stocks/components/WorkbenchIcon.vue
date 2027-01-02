<script setup lang="ts">
const paths = {
  leaders: 'M6 4h12v4a6 6 0 0 1-12 0zM6 6H2a6 6 0 0 0 5 6m11-6h4a6 6 0 0 1-5 6m-5 2v6m-5 0h10',
  terminal: 'M5 3v4m0 8v6M3 7h4v8H3zM12 2v2m0 7v8M10 4h4v7h-4zM19 7v4m0 7v4m-2-11h4v7h-4z',
  cockpit: 'M3 3h7v10H3zM14 3h7v6h-7zM3 17h7v4H3zM14 13h7v8h-7z',
  anomaly: 'M2 13h5l3-9 4 16 3-10 2 3h3M3 5h2m14 0h2',
  lhb: 'M3 20V10h6v10M9 20V4h6v16m0 0v-7h6v7M2 20h20',
  backtest: 'M3 12a9 9 0 1 1 2.6 6.4M3 6v6h6m3-5v5l3 2',
  groups: 'M3 4h18v16H3zM9 4v16M5.8 8h.5m-.5 4h.5',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6',
  status: 'M3 12h4l3-9 4 18 3-9h4',
  position: 'M3 7h18v13H3zM8 7V4h8v3M3 12h18M12 11v3',
  picks: 'M14 2 4 14h7l-1 8 10-12h-7z',
  fold: 'M14 6l-6 6 6 6',
  chart: 'M3 3v17h18M6 14l4-5 4 3 6-7'
}
defineProps<{ name: keyof typeof paths }>()
</script>

<template>
  <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
    <path :d="paths[name]" />
  </svg>
</template>
