<script setup lang="ts">
import { ref, watch } from 'vue'
import { useHistoryStore } from '../stores/resumeHistory'

const props = defineProps<{
  modelValue: boolean
  /** 恢复被阻止时（过期/未保存草稿）为 true，列表仍可查看 */
  restoreDisabled: boolean
  restoreHint: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()

const historyStore = useHistoryStore()
const confirmingRestore = ref(false)

watch(
  () => props.modelValue,
  async (open) => {
    if (open) {
      confirmingRestore.value = false
      historyStore.clearMessages()
      await historyStore.load()
    }
  },
)

function close() {
  emit('update:modelValue', false)
}

function formatTime(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString('zh-CN', { hour12: false })
}

async function confirmRestore() {
  if (!historyStore.detail) return
  try {
    await historyStore.restore(historyStore.detail.id)
    confirmingRestore.value = false
  } catch {
    /* 错误信息由 historyStore.error 展示 */
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="修改历史"
    width="min(760px, 94vw)"
    :close-on-click-modal="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <p class="mb-3 text-sm text-slate-600">
      每次结构化简历实际写入（手动编辑、确认重解析、恢复）都会保存完整状态、时间和变更摘要；仅修改原始文本或版本元数据不会新增。恢复只替换结构化内容，不修改原始简历文本。
    </p>
    <p v-if="historyStore.error" role="alert" class="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
      {{ historyStore.error }}
    </p>
    <p v-if="historyStore.success" role="status" class="mb-3 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
      {{ historyStore.success }}
    </p>

    <!-- 完整状态查看 -->
    <div v-if="historyStore.detail" data-testid="history-detail">
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <p class="font-semibold text-slate-900">{{ historyStore.detail.summary }}</p>
          <p class="mt-0.5 text-xs text-slate-500">
            保存时间：{{ formatTime(historyStore.detail.created_at) }} · 结构版本 {{ historyStore.detail.structure_revision }}
          </p>
        </div>
        <el-button size="small" data-testid="history-back" @click="historyStore.backToList()">返回列表</el-button>
      </div>
      <div class="max-h-[46vh] space-y-4 overflow-y-auto rounded-xl bg-slate-50 p-4">
        <section v-for="section in historyStore.detail.state.sections" :key="`${section.order}-${section.type}`">
          <h3 class="font-semibold text-slate-900">{{ section.title }}</h3>
          <p v-for="(entry, index) in section.entries" :key="index" class="mt-1 whitespace-pre-wrap text-sm text-slate-700">
            {{ entry }}
          </p>
          <p v-if="!section.entries.length" class="mt-1 text-sm text-slate-400">暂无条目</p>
        </section>
        <section v-for="(segment, index) in historyStore.detail.state.unrecognizedSegments" :key="`unrecognized-${index}`">
          <h3 class="font-semibold text-amber-950">未识别内容</h3>
          <p class="mt-1 whitespace-pre-wrap text-sm text-amber-950">{{ segment }}</p>
        </section>
      </div>
      <div v-if="confirmingRestore" class="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
        恢复会用此历史状态整体替换当前结构化简历（模块、条目与未识别内容），不修改原始简历文本；恢复本身会新增一条修改历史。
        <div class="mt-2 flex gap-2">
          <el-button size="small" @click="confirmingRestore = false">取消</el-button>
          <el-button
            size="small"
            type="primary"
            data-testid="confirm-restore-history"
            :loading="historyStore.restoring"
            @click="confirmRestore"
          >
            确认恢复
          </el-button>
        </div>
      </div>
      <p v-else-if="restoreDisabled" role="status" class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
        {{ restoreHint || '当前不满足恢复条件。' }}
      </p>
    </div>

    <!-- 历史列表 -->
    <div v-else-if="historyStore.loading" class="py-8 text-center text-sm text-slate-500">正在读取修改历史…</div>
    <ul v-else-if="historyStore.entries.length" class="space-y-3" aria-label="修改历史列表" data-testid="history-list">
      <li
        v-for="entry in historyStore.entries"
        :key="entry.id"
        class="rounded-xl border border-slate-200 p-3"
        :data-testid="`history-item-${entry.id}`"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="min-w-0">
            <p class="text-sm font-medium text-slate-900">{{ entry.summary }}</p>
            <p class="mt-0.5 text-xs text-slate-500">
              保存时间：{{ formatTime(entry.created_at) }} · 结构版本 {{ entry.structure_revision }}
            </p>
          </div>
          <el-button
            size="small"
            :aria-label="`查看历史状态 ${entry.id}`"
            :data-testid="`history-inspect-${entry.id}`"
            @click="historyStore.inspect(entry.id)"
          >
            查看完整状态
          </el-button>
        </div>
      </li>
    </ul>
    <p v-else class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
      暂无修改历史。手动编辑结构化简历、确认重解析或恢复历史后会出现。
    </p>

    <template #footer>
      <template v-if="historyStore.detail">
        <el-button @click="close">关闭</el-button>
        <el-button
          v-if="!confirmingRestore"
          type="primary"
          data-testid="restore-history"
          :disabled="restoreDisabled"
          @click="confirmingRestore = true"
        >
          恢复此状态
        </el-button>
      </template>
      <el-button v-else @click="close">关闭</el-button>
    </template>
  </el-dialog>
</template>
