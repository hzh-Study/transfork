<script setup lang="ts">
import { ref } from 'vue'
import { destroyInstance, InstanceApiError } from '../domain/instance-api'
import { useInstanceStore } from '../stores/instance'

/** 破坏性确认短语，与后端 DESTROY_CONFIRMATION_PHRASE 逐字一致。 */
const CONFIRM_PHRASE = '销毁并重置'

const emit = defineEmits<{ destroyed: [] }>()

const instanceStore = useInstanceStore()
const expanded = ref(false)
const phrase = ref('')
const busy = ref(false)
const error = ref('')
const status = ref('')

async function confirmDestroy() {
  error.value = ''
  status.value = ''
  if (phrase.value !== CONFIRM_PHRASE) {
    error.value = `请逐字输入“${CONFIRM_PHRASE}”以确认。`
    return
  }
  busy.value = true
  try {
    await destroyInstance(phrase.value)
    phrase.value = ''
    status.value = '实例已销毁并重置，可以重新设置密码。'
    await instanceStore.refresh()
    emit('destroyed')
  } catch (cause) {
    error.value =
      cause instanceof InstanceApiError
        ? cause.message
        : cause instanceof Error
          ? cause.message
          : '销毁并重置失败。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section
    class="panel"
    style="border-color: var(--danger)"
    aria-label="销毁并重置"
    data-od-id="panel-destroy-instance"
  >
    <template v-if="!expanded">
      <div class="panel-head panel-head-danger"><h2>销毁并重置</h2></div>
      <div class="panel-body stack-sm">
        <p class="small dim">
          忘记实例密码时没有找回或绕过方式；唯一出路是销毁全部数据并重置。
        </p>
        <div class="row">
          <button type="button" class="btn btn-ghost-danger" @click="expanded = true">
            忘记密码？销毁并重置…
          </button>
        </div>
      </div>
    </template>
    <template v-else>
      <div class="panel-head panel-head-danger"><h2>销毁并重置（不可恢复）</h2></div>
      <div class="panel-body stack-sm">
        <p class="small dim">
          将删除实例内全部简历、记录、配置与实例密码，旧数据不可恢复。没有备份时此操作无法撤销。
        </p>
        <label class="field field-label" style="max-width: 420px">
          逐字输入 <span class="mono" style="color: var(--danger)">{{ CONFIRM_PHRASE }}</span> 以确认
          <input
            v-model="phrase"
            type="text"
            class="input"
            autocomplete="off"
            data-testid="destroy-confirmation-input"
          />
        </label>
        <p v-if="error" role="alert" class="status-bar status-err" data-testid="destroy-error">{{ error }}</p>
        <p v-if="status" class="status-bar status-ok" data-testid="destroy-status">{{ status }}</p>
        <div class="row">
          <button
            type="button"
            class="btn btn-danger"
            :disabled="busy || phrase !== CONFIRM_PHRASE"
            data-testid="destroy-confirm-button"
            @click="confirmDestroy"
          >
            {{ busy ? '销毁中…' : '确认销毁并重置' }}
          </button>
          <button
            type="button"
            class="btn btn-ghost-danger"
            @click="expanded = false; phrase = ''; error = ''"
          >
            取消
          </button>
        </div>
      </div>
    </template>
  </section>
</template>
