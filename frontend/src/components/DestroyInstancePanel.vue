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
  <section class="rounded-lg border border-red-200 bg-red-50 p-4" aria-label="销毁并重置">
    <template v-if="!expanded">
      <p class="text-sm text-red-800">
        忘记实例密码时没有找回或绕过方式；唯一出路是销毁全部数据并重置。
      </p>
      <button
        type="button"
        class="mt-2 rounded-lg border border-red-300 px-3 py-1.5 text-sm text-red-700 hover:bg-red-100"
        @click="expanded = true"
      >
        忘记密码？销毁并重置…
      </button>
    </template>
    <template v-else>
      <h3 class="text-sm font-semibold text-red-800">销毁并重置（不可恢复）</h3>
      <p class="mt-1 text-sm text-red-700">
        将删除实例内全部简历、记录、配置与实例密码，旧数据不可恢复。没有备份时此操作无法撤销。
      </p>
      <label class="mt-3 block text-sm text-red-900">
        逐字输入 <code class="font-mono font-semibold">{{ CONFIRM_PHRASE }}</code> 以确认
        <input
          v-model="phrase"
          type="text"
          class="mt-1 w-full rounded-lg border border-red-300 px-3 py-2 text-sm"
          autocomplete="off"
          data-testid="destroy-confirmation-input"
        />
      </label>
      <p v-if="error" role="alert" class="mt-2 text-sm text-red-700" data-testid="destroy-error">{{ error }}</p>
      <p v-if="status" class="mt-2 text-sm text-red-900" data-testid="destroy-status">{{ status }}</p>
      <div class="mt-3 flex gap-2">
        <button
          type="button"
          class="rounded-lg bg-red-600 px-3 py-1.5 text-sm text-white hover:bg-red-700 disabled:opacity-50"
          :disabled="busy || phrase !== CONFIRM_PHRASE"
          data-testid="destroy-confirm-button"
          @click="confirmDestroy"
        >
          {{ busy ? '销毁中…' : '确认销毁并重置' }}
        </button>
        <button
          type="button"
          class="rounded-lg border border-red-300 px-3 py-1.5 text-sm text-red-700 hover:bg-red-100"
          @click="expanded = false; phrase = ''; error = ''"
        >
          取消
        </button>
      </div>
    </template>
  </section>
</template>
