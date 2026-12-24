<template>
  <AppNavigation>
    <RouterView />
  </AppNavigation>
  <InstanceLockOverlay v-if="instanceStore.status?.locked" />
</template>

<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { RouterView } from 'vue-router'
import AppNavigation from './components/AppNavigation.vue'
import InstanceLockOverlay from './components/InstanceLockOverlay.vue'
import { useInstanceStore } from './stores/instance'

/**
 * 实例状态轮询：锁定遮罩靠它拉起（另一会话手动锁定、闲置到期、重启后）。
 * 状态端点是公开端点且不重置闲置计时，轮询不会阻止自动锁定。
 */
const instanceStore = useInstanceStore()
let pollTimer: number | undefined

onMounted(() => {
  void instanceStore.refresh()
  pollTimer = window.setInterval(() => void instanceStore.refresh(), 5000)
})

onUnmounted(() => {
  if (pollTimer !== undefined) window.clearInterval(pollTimer)
})
</script>
