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
  <div class="stack narrow-col" data-od-id="page-instance-settings" data-testid="instance-settings-view">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / INSTANCE</div>
      <div class="row-between">
        <h1>实例设置</h1>
        <div class="row">
          <span
            class="tag"
            :class="!initialized ? 'tag-info' : locked ? 'tag-warn' : 'tag-ok'"
            data-testid="instance-status-badge"
          >
            {{ !initialized ? '未设置密码' : locked ? '已锁定' : '已解锁' }}
          </span>
        </div>
      </div>
      <p class="page-lead">
        实例密码保护本实例的应用数据，不替代数据库凭据、网络访问控制和主机安全。同一实例的可信使用者共享数据与锁定状态。
      </p>
    </header>

    <p v-if="error" role="alert" class="status-bar status-err" data-testid="instance-settings-error">
      {{ error }}
    </p>
    <p v-if="status" class="status-bar status-ok" data-testid="instance-settings-status">
      {{ status }}
    </p>

    <section v-if="!initialized" class="panel" aria-label="设置实例密码" data-od-id="panel-setup-password">
      <div class="panel-head"><h2>首次初始化：设置实例密码</h2></div>
      <div class="panel-body stack-sm">
        <p class="small dim">密码至少 8 个字符，需要输入两次确认；忘记密码没有找回方式。</p>
        <form class="stack-sm" style="max-width: 420px" @submit.prevent="submitSetup">
          <label class="field field-label">
            实例密码
            <input
              v-model="setupPassword"
              type="password"
              class="input"
              autocomplete="new-password"
              data-testid="setup-password-input"
              required
            />
          </label>
          <label class="field field-label">
            确认实例密码
            <input
              v-model="setupConfirm"
              type="password"
              class="input"
              autocomplete="new-password"
              data-testid="setup-confirm-input"
              required
            />
          </label>
          <div class="row">
            <button
              type="submit"
              class="btn btn-primary"
              :disabled="busy || !setupPassword || !setupConfirm"
              data-testid="setup-password-button"
            >
              {{ busy ? '设置中…' : '设置实例密码' }}
            </button>
          </div>
        </form>
      </div>
    </section>

    <div v-else class="stack">
      <section v-if="!locked" class="panel" aria-label="更换实例密码" data-od-id="panel-change-password">
        <div class="panel-head"><h2>更换实例密码</h2></div>
        <div class="panel-body stack-sm">
          <p class="small dim">更换前需处于解锁状态，并输入当前密码与两次新密码。</p>
          <form class="stack-sm" @submit.prevent="submitChange">
            <div class="grid-3">
              <label class="field field-label">
                当前密码
                <input
                  v-model="changeCurrent"
                  type="password"
                  class="input"
                  autocomplete="current-password"
                  data-testid="change-current-input"
                  required
                />
              </label>
              <label class="field field-label">
                新密码
                <input
                  v-model="changeNew"
                  type="password"
                  class="input"
                  autocomplete="new-password"
                  data-testid="change-new-input"
                  required
                />
              </label>
              <label class="field field-label">
                确认新密码
                <input
                  v-model="changeConfirm"
                  type="password"
                  class="input"
                  autocomplete="new-password"
                  data-testid="change-confirm-input"
                  required
                />
              </label>
            </div>
            <div class="row">
              <button
                type="submit"
                class="btn btn-primary"
                :disabled="busy || !changeCurrent || !changeNew || !changeConfirm"
                data-testid="change-password-button"
              >
                更换密码
              </button>
            </div>
          </form>
        </div>
      </section>

      <section v-if="!locked" class="panel" aria-label="闲置锁定" data-od-id="panel-idle-lock">
        <div class="panel-head"><h2>闲置自动锁定</h2></div>
        <div class="panel-body stack-sm">
          <p class="small dim">
            无任何受保护操作达到该时长后自动锁定；后台任务不会延长解锁时间，任一使用者的活动都会重置计时。
          </p>
          <div class="row">
            <label class="field field-label">
              闲置时长（分钟）
              <input
                v-model.number="idleMinutes"
                type="number"
                min="1"
                max="1440"
                class="input"
                style="width: 120px"
                data-testid="idle-timeout-input"
              />
            </label>
            <button
              type="button"
              class="btn"
              style="align-self: flex-end"
              :disabled="busy"
              data-testid="idle-timeout-save"
              @click="saveIdleTimeout"
            >
              保存
            </button>
          </div>
        </div>
      </section>

      <section v-if="!locked" class="panel" aria-label="手动锁定" data-od-id="panel-manual-lock">
        <div class="panel-head"><h2>手动锁定</h2></div>
        <div class="panel-body stack-sm">
          <p class="small dim">立即锁定整个实例：所有会话需要重新解锁，进行中的任务按安全取消规则结束。</p>
          <div class="row">
            <button
              type="button"
              class="btn btn-warn"
              :disabled="busy"
              data-testid="lock-now-button"
              @click="lockNow"
            >
              立即锁定
            </button>
          </div>
        </div>
      </section>

      <p v-if="locked" class="status-bar status-warn" data-testid="settings-locked-notice">
        实例已锁定：请在解锁窗口输入密码后管理设置。
      </p>

      <DestroyInstancePanel />
    </div>
  </div>
</template>
