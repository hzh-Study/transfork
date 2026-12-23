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
    <p class="small dim mb-3">
      每次结构化简历实际写入（手动编辑、确认重解析、恢复）都会保存完整状态、时间和变更摘要；仅修改原始文本或版本元数据不会新增。恢复只替换结构化内容，不修改原始简历文本。
    </p>
    <p v-if="historyStore.error" role="alert" class="status-bar status-err mb-3">
      {{ historyStore.error }}
    </p>
    <p v-if="historyStore.success" role="status" class="status-bar status-ok mb-3">
      {{ historyStore.success }}
    </p>

    <!-- 完整状态查看 -->
    <div v-if="historyStore.detail" data-testid="history-detail">
      <div class="row-between mb-3">
        <div class="grow">
          <p class="small font-semibold">{{ historyStore.detail.summary }}</p>
          <p class="xs muted mt-1">
            保存时间：{{ formatTime(historyStore.detail.created_at) }} · 结构版本 {{ historyStore.detail.structure_revision }}
          </p>
        </div>
        <el-button size="small" data-testid="history-back" @click="historyStore.backToList()">返回列表</el-button>
      </div>
      <div class="panel-inner max-h-[46vh] overflow-y-auto">
        <div class="stack-sm">
          <section v-for="section in historyStore.detail.state.sections" :key="`${section.order}-${section.type}`">
            <h3 class="small font-semibold">{{ section.title }}</h3>
            <p v-for="(entry, index) in section.entries" :key="index" class="mt-1 small whitespace-pre-wrap">
              {{ entry }}
            </p>
            <p v-if="!section.entries.length" class="mt-1 xs muted">暂无条目</p>
          </section>
          <section v-for="(segment, index) in historyStore.detail.state.unrecognizedSegments" :key="`unrecognized-${index}`">
            <h3 class="small font-semibold">未识别内容</h3>
            <p class="mt-1 small whitespace-pre-wrap">{{ segment }}</p>
          </section>
        </div>
      </div>
      <div v-if="confirmingRestore" class="status-bar status-warn mt-3">
        <div class="grow">
          恢复会用此历史状态整体替换当前结构化简历（模块、条目与未识别内容），不修改原始简历文本；恢复本身会新增一条修改历史。
          <div class="row mt-2">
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
      </div>
      <p v-else-if="restoreDisabled" role="status" class="status-bar status-warn mt-3">
        {{ restoreHint || '当前不满足恢复条件。' }}
      </p>
    </div>

    <!-- 历史列表 -->
    <div v-else-if="historyStore.loading" class="py-8 text-center xs muted">正在读取修改历史…</div>
    <ul v-else-if="historyStore.entries.length" class="stack-sm" aria-label="修改历史列表" data-testid="history-list">
      <li
        v-for="entry in historyStore.entries"
        :key="entry.id"
        class="list-row"
        :data-testid="`history-item-${entry.id}`"
      >
        <div class="grow">
          <p class="small font-semibold">{{ entry.summary }}</p>
          <p class="xs muted mt-1">
            保存时间：{{ formatTime(entry.created_at) }} · 结构版本 {{ entry.structure_revision }}
          </p>
        </div>
        <el-button
          size="small"
          :data-testid="`history-inspect-${entry.id}`"
          @click="historyStore.inspect(entry.id)"
        >
          查看完整状态
        </el-button>
      </li>
    </ul>
    <p v-else class="empty">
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
