<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  InstanceApiError,
  changeInstancePassword,
  getInstanceSettings,
  lockInstance,
  setupInstancePassword,
  updateInstanceSettings,
} from '../domain/instance-api'
import { useInstanceStore } from '../stores/instance'
import DestroyInstancePanel from '../components/DestroyInstancePanel.vue'

/** 实例设置：密码初始化/更换、闲置时长、立即锁定与销毁并重置入口。 */
const instanceStore = useInstanceStore()

const setupPassword = ref('')
const setupConfirm = ref('')
const changeCurrent = ref('')
const changeNew = ref('')
const changeConfirm = ref('')
const idleMinutes = ref(15)
const busy = ref(false)
const error = ref('')
const status = ref('')

const initialized = computed(() => instanceStore.status?.initialized ?? false)
const locked = computed(() => instanceStore.status?.locked ?? false)

function messageOf(cause: unknown): string {
  if (cause instanceof InstanceApiError) {
    return cause.code === 'password_attempts_restricted' && cause.retryAfterSeconds
      ? `错误次数过多，请 ${cause.retryAfterSeconds} 秒后再试。`
      : cause.message
  }
  return cause instanceof Error ? cause.message : '操作失败。'
}

async function refreshSettings() {
  try {
    const settings = await getInstanceSettings()
    idleMinutes.value = settings.idle_timeout_minutes
  } catch {
    // 未初始化或锁定时读不到设置；保持当前输入即可
  }
}

onMounted(async () => {
  await instanceStore.refresh()
  if (initialized.value && !locked.value) await refreshSettings()
})

async function submitSetup() {
  error.value = ''
  status.value = ''
  busy.value = true
  try {
    await setupInstancePassword(setupPassword.value, setupConfirm.value)
    setupPassword.value = ''
    setupConfirm.value = ''
    status.value = '实例密码已设置，实例已解锁。'
    await instanceStore.refresh()
    await refreshSettings()
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    busy.value = false
  }
}

async function submitChange() {
  error.value = ''
  status.value = ''
  busy.value = true
  try {
    await changeInstancePassword(changeCurrent.value, changeNew.value, changeConfirm.value)
    changeCurrent.value = ''
    changeNew.value = ''
    changeConfirm.value = ''
    status.value = '实例密码已更换。'
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    busy.value = false
  }
}

async function saveIdleTimeout() {
  error.value = ''
  status.value = ''
  busy.value = true
  try {
    await updateInstanceSettings(idleMinutes.value)
    status.value = `闲置时长已设为 ${idleMinutes.value} 分钟。`
    await instanceStore.refresh()
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    busy.value = false
  }
}

async function lockNow() {
  error.value = ''
  status.value = ''
  busy.value = true
  try {
    await lockInstance()
    await instanceStore.refresh()
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="mx-auto max-w-2xl px-4 py-6" data-testid="instance-settings-view">
    <div class="flex items-center justify-between">
      <h1 class="text-xl font-semibold text-slate-800">实例设置</h1>
      <span
        class="rounded-full px-3 py-1 text-xs font-medium"
        :class="
          !initialized
            ? 'bg-slate-100 text-slate-600'
            : locked
              ? 'bg-amber-100 text-amber-800'
              : 'bg-emerald-100 text-emerald-800'
        "
        data-testid="instance-status-badge"
      >
        {{ !initialized ? '未设置密码' : locked ? '已锁定' : '已解锁' }}
      </span>
    </div>

    <p class="mt-2 text-sm text-slate-500">
      实例密码保护本实例的应用数据，不替代数据库凭据、网络访问控制和主机安全。同一实例的可信使用者共享数据与锁定状态。
    </p>

    <p v-if="error" role="alert" class="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700" data-testid="instance-settings-error">
      {{ error }}
    </p>
    <p
      v-if="status"
      class="mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700"
      data-testid="instance-settings-status"
    >
      {{ status }}
    </p>

    <section v-if="!initialized" class="mt-6 rounded-lg border border-slate-200 p-4" aria-label="设置实例密码">
      <h2 class="font-medium text-slate-800">首次初始化：设置实例密码</h2>
      <p class="mt-1 text-sm text-slate-500">密码至少 8 个字符，需要输入两次确认；忘记密码没有找回方式。</p>
      <form class="mt-3 space-y-3" @submit.prevent="submitSetup">
        <label class="block text-sm text-slate-700">
          实例密码
          <input
            v-model="setupPassword"
            type="password"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            autocomplete="new-password"
            data-testid="setup-password-input"
            required
          />
        </label>
        <label class="block text-sm text-slate-700">
          确认实例密码
          <input
            v-model="setupConfirm"
            type="password"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            autocomplete="new-password"
            data-testid="setup-confirm-input"
            required
          />
        </label>
        <button
          type="submit"
          class="rounded-lg bg-slate-800 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          :disabled="busy || !setupPassword || !setupConfirm"
          data-testid="setup-password-button"
        >
          {{ busy ? '设置中…' : '设置实例密码' }}
        </button>
      </form>
    </section>

    <div v-else class="mt-6 space-y-6">
      <section v-if="!locked" class="rounded-lg border border-slate-200 p-4" aria-label="更换实例密码">
        <h2 class="font-medium text-slate-800">更换实例密码</h2>
        <p class="mt-1 text-sm text-slate-500">更换前需处于解锁状态，并输入当前密码与两次新密码。</p>
        <form class="mt-3 space-y-3" @submit.prevent="submitChange">
          <label class="block text-sm text-slate-700">
            当前密码
            <input
              v-model="changeCurrent"
              type="password"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              autocomplete="current-password"
              data-testid="change-current-input"
              required
            />
          </label>
          <label class="block text-sm text-slate-700">
            新密码
            <input
              v-model="changeNew"
              type="password"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              autocomplete="new-password"
              data-testid="change-new-input"
              required
            />
          </label>
          <label class="block text-sm text-slate-700">
            确认新密码
            <input
              v-model="changeConfirm"
              type="password"
              class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              autocomplete="new-password"
              data-testid="change-confirm-input"
              required
            />
          </label>
          <button
            type="submit"
            class="rounded-lg bg-slate-800 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
            :disabled="busy || !changeCurrent || !changeNew || !changeConfirm"
            data-testid="change-password-button"
          >
            更换密码
          </button>
        </form>
      </section>

      <section v-if="!locked" class="rounded-lg border border-slate-200 p-4" aria-label="闲置锁定">
        <h2 class="font-medium text-slate-800">闲置自动锁定</h2>
        <p class="mt-1 text-sm text-slate-500">
          无任何受保护操作达到该时长后自动锁定；后台任务不会延长解锁时间，任一使用者的活动都会重置计时。
        </p>
        <div class="mt-3 flex items-end gap-3">
          <label class="block text-sm text-slate-700">
            闲置时长（分钟）
            <input
              v-model.number="idleMinutes"
              type="number"
              min="1"
              max="1440"
              class="mt-1 w-32 rounded-lg border border-slate-300 px-3 py-2 text-sm"
              data-testid="idle-timeout-input"
            />
          </label>
          <button
            type="button"
            class="rounded-lg bg-slate-800 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
            :disabled="busy"
            data-testid="idle-timeout-save"
            @click="saveIdleTimeout"
          >
            保存
          </button>
        </div>
      </section>

      <section v-if="!locked" class="rounded-lg border border-slate-200 p-4" aria-label="手动锁定">
        <h2 class="font-medium text-slate-800">手动锁定</h2>
        <p class="mt-1 text-sm text-slate-500">立即锁定整个实例：所有会话需要重新解锁，进行中的任务按安全取消规则结束。</p>
        <button
          type="button"
          class="mt-3 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
          :disabled="busy"
          data-testid="lock-now-button"
          @click="lockNow"
        >
          立即锁定
        </button>
      </section>

      <p v-if="locked" class="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800" data-testid="settings-locked-notice">
        实例已锁定：请在解锁窗口输入密码后管理设置。
      </p>

      <DestroyInstancePanel />
    </div>
  </main>
</template>
