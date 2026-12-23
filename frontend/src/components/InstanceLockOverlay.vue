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
    class="lock-overlay"
    role="dialog"
    aria-modal="true"
    aria-labelledby="instance-lock-title"
    data-testid="instance-lock-overlay"
  >
    <div class="dialog narrow" data-od-id="lock-overlay">
      <div class="dialog-titlebar">
        <h3 id="instance-lock-title" data-testid="instance-lock-title">实例已锁定</h3>
      </div>
      <div class="dialog-body">
        <p class="small dim">
          输入实例密码重新解锁。手动锁定、闲置超时和服务重启后，所有会话都需要重新解锁。
        </p>
        <form id="instance-unlock-form" class="stack-sm" @submit.prevent="submitUnlock">
          <label class="field field-label">
            实例密码
            <input
              v-model="password"
              type="password"
              class="input"
              autocomplete="current-password"
              data-testid="unlock-password-input"
              required
            />
          </label>
          <p
            v-if="error"
            role="alert"
            class="status-bar status-err"
            data-testid="unlock-error"
          >
            {{ error }}
          </p>
        </form>
        <DestroyInstancePanel @destroyed="password = ''; error = ''" />
      </div>
      <div class="dialog-foot">
        <button
          type="submit"
          form="instance-unlock-form"
          class="btn btn-primary btn-block"
          :disabled="busy || !password"
          data-testid="unlock-button"
        >
          {{ busy ? '解锁中…' : '解锁' }}
        </button>
      </div>
    </div>
  </div>
</template>
