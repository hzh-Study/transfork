<script setup lang="ts">
import { ref } from 'vue'
import { InstanceApiError, unlockInstance } from '../domain/instance-api'
import { useInstanceStore } from '../stores/instance'
import DestroyInstancePanel from './DestroyInstancePanel.vue'

/**
 * 共享实例锁定遮罩：锁定状态、错误状态与重新解锁入口都固定可见。
 * 手动锁定、闲置锁定、重启后由 App 轮询状态拉起本遮罩。
 */
const instanceStore = useInstanceStore()
const password = ref('')
const busy = ref(false)
const error = ref('')

async function submitUnlock() {
  error.value = ''
  busy.value = true
  try {
    await unlockInstance(password.value)
    password.value = ''
    await instanceStore.refresh()
  } catch (cause) {
    if (cause instanceof InstanceApiError) {
      error.value =
        cause.code === 'password_attempts_restricted' && cause.retryAfterSeconds
          ? `错误次数过多，请 ${cause.retryAfterSeconds} 秒后再试。`
          : cause.message
    } else {
      error.value = cause instanceof Error ? cause.message : '解锁失败。'
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div
    class="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4"
    role="dialog"
    aria-modal="true"
    aria-labelledby="instance-lock-title"
    data-testid="instance-lock-overlay"
  >
    <div class="w-full max-w-md rounded-xl bg-white p-6 shadow-xl">
      <h2 id="instance-lock-title" class="text-lg font-semibold text-slate-800" data-testid="instance-lock-title">
        实例已锁定
      </h2>
      <p class="mt-1 text-sm text-slate-500">
        输入实例密码重新解锁。手动锁定、闲置超时和服务重启后，所有会话都需要重新解锁。
      </p>
      <form class="mt-4" @submit.prevent="submitUnlock">
        <label class="block text-sm text-slate-700">
          实例密码
          <input
            v-model="password"
            type="password"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            autocomplete="current-password"
            data-testid="unlock-password-input"
            required
          />
        </label>
        <p
          v-if="error"
          role="alert"
          class="mt-2 text-sm text-red-600"
          data-testid="unlock-error"
        >
          {{ error }}
        </p>
        <button
          type="submit"
          class="mt-3 w-full rounded-lg bg-slate-800 px-3 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          :disabled="busy || !password"
          data-testid="unlock-button"
        >
          {{ busy ? '解锁中…' : '解锁' }}
        </button>
      </form>
      <div class="mt-4 border-t border-slate-100 pt-3">
        <DestroyInstancePanel @destroyed="password = ''; error = ''" />
      </div>
    </div>
  </div>
</template>
