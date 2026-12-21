<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useSuggestionsStore } from '../stores/suggestions'
import { useResumeStore } from '../stores/resume'
import { diffLines } from '../domain/suggestion-diff'
import type { PendingSuggestion } from '../domain/suggestions-api'

/** 工单 04：逐条确认 AI 优化建议（原文/建议/差异、接受/拒绝/编辑、同条目合并、批量预览确认）。 */
const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()

const suggestionsStore = useSuggestionsStore()
const resumeStore = useResumeStore()

const confirmingReject = ref(false)
const showBatchPreview = ref(false)
const editingKey = ref('')
const editText = ref('')
const mergeOpen = ref(false)
const mergeText = ref('')
const selectedKeys = ref<Set<string>>(new Set())

function keyOf(s: PendingSuggestion) {
  return `${s.record_id}:${s.id}`
}

const pending = computed(() => suggestionsStore.suggestions.filter((s) => s.state === 'pending'))
/** 写入被冲突阻止的建议（结构/版本/条目变化），只能拒绝或刷新后重新处理。 */
const blockedPending = computed(() => pending.value.filter((s) => s.conflict.blocked))
const writeBlocked = computed(() => blockedPending.value.length > 0)
/** 同一条目上多条待处理建议且文本不同 → 必须先合并，不能批量直接接受。 */
const needsMerge = computed(() => {
  const byUnit = new Map<string, Set<string>>()
  for (const s of pending.value) {
    const unit = `${s.section_type}#${s.entry_index}`
    if (!byUnit.has(unit)) byUnit.set(unit, new Set())
    byUnit.get(unit)!.add(s.proposed_text)
  }
  return [...byUnit.values()].some((texts) => texts.size > 1)
})
const batchAcceptDisabled = computed(() => writeBlocked.value || needsMerge.value || !pending.value.length)
const batchHint = computed(() => {
  if (!pending.value.length) return '当前没有待处理的建议。'
  if (writeBlocked.value) return '存在冲突建议（条目/结构已变化或版本不匹配），请先逐条拒绝或刷新后重新处理，再全部接受。'
  if (needsMerge.value) return '存在同一条目多条不同建议，请先合并为一次最终编辑或逐条处理，再全部接受。'
  return ''
})

/** 未保存草稿（保存失败/保存中）时阻止任何写入，保留草稿与未完成状态。 */
const draftBlocked = computed(() => resumeStore.saveStatus !== 'saved')
const staleBlocked = computed(() => resumeStore.isStale)

const selectedSuggestions = computed(() =>
  pending.value.filter((s) => selectedKeys.value.has(keyOf(s))),
)
const mergeable = computed(() => {
  const list = selectedSuggestions.value
  if (list.length < 2) return false
  return list.every((s) => s.section_type === list[0].section_type && s.entry_index === list[0].entry_index)
})

const unitGroups = computed(() => {
  const groups = new Map<string, { title: string; sectionType: string; entryIndex: number; items: PendingSuggestion[] }>()
  for (const s of suggestionsStore.suggestions) {
    const unit = `${s.section_type}#${s.entry_index}`
    if (!groups.has(unit)) {
      groups.set(unit, {
        title: s.section_title,
        sectionType: s.section_type,
        entryIndex: s.entry_index,
        items: [],
      })
    }
    groups.get(unit)!.items.push(s)
  }
  return [...groups.values()]
})

const stateLabels: Record<string, string> = {
  pending: '待处理',
  accepted: '已接受',
  rejected: '已拒绝',
  edited: '已编辑',
}

watch(
  () => props.modelValue,
  async (open) => {
    if (open) {
      confirmingReject.value = false
      showBatchPreview.value = false
      editingKey.value = ''
      mergeOpen.value = false
      selectedKeys.value = new Set()
      suggestionsStore.clearMessages()
      await Promise.all([
        suggestionsStore.load(),
        resumeStore.load().catch(() => undefined),
      ])
    }
  },
)

function close() {
  emit('update:modelValue', false)
}

function toggleSelect(s: PendingSuggestion) {
  const next = new Set(selectedKeys.value)
  const key = keyOf(s)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  selectedKeys.value = next
}

function beginEdit(s: PendingSuggestion) {
  editingKey.value = keyOf(s)
  editText.value = s.proposed_text
}

async function confirmEdit(s: PendingSuggestion) {
  await suggestionsStore.apply([
    { record_id: s.record_id, suggestion_id: s.id, action: 'edit', text: editText.value },
  ]).then(() => {
    editingKey.value = ''
  }).catch(() => undefined)
}

async function acceptOne(s: PendingSuggestion) {
  await suggestionsStore.apply([{ record_id: s.record_id, suggestion_id: s.id, action: 'accept' }]).catch(() => undefined)
}

async function rejectOne(s: PendingSuggestion) {
  await suggestionsStore.apply([{ record_id: s.record_id, suggestion_id: s.id, action: 'reject' }]).catch(() => undefined)
}

function beginMerge() {
  mergeText.value = selectedSuggestions.value[0]?.proposed_text ?? ''
  mergeOpen.value = true
}

async function confirmMerge() {
  const list = selectedSuggestions.value
  if (!list.length || !mergeText.value.trim()) return
  await suggestionsStore
    .apply(list.map((s) => ({ record_id: s.record_id, suggestion_id: s.id, action: 'accept' as const, text: mergeText.value })))
    .then(() => {
      mergeOpen.value = false
      selectedKeys.value = new Set()
    })
    .catch(() => undefined)
}

async function confirmRejectAll() {
  const list = pending.value
  if (!list.length) return
  await suggestionsStore
    .apply(list.map((s) => ({ record_id: s.record_id, suggestion_id: s.id, action: 'reject' as const })))
    .then(() => {
      confirmingReject.value = false
      selectedKeys.value = new Set()
    })
    .catch(() => undefined)
}

async function confirmAcceptAll() {
  const list = pending.value
  if (!list.length || batchAcceptDisabled.value) return
  await suggestionsStore
    .apply(list.map((s) => ({ record_id: s.record_id, suggestion_id: s.id, action: 'accept' as const })))
    .then(() => {
      showBatchPreview.value = false
      selectedKeys.value = new Set()
    })
    .catch(() => undefined)
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="确认 AI 优化建议"
    width="min(880px, 94vw)"
    :close-on-click-modal="false"
    data-testid="suggestion-review-dialog"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <p class="mb-2 text-sm text-slate-600">
      逐条查看原始文本、建议文本与差异后接受、拒绝或编辑；同一条目的多条建议可合并为一次最终编辑。
      只有接受或编辑后确认的内容才会写入当前简历版本并生成一条修改历史；拒绝只记录处理状态。
      当前选中版本：<strong data-testid="suggestion-version-name">{{ suggestionsStore.versionName || '无' }}</strong>
    </p>
    <p class="mb-3 text-xs text-slate-500" data-testid="suggestion-counts">
      待处理 {{ suggestionsStore.counts.pending }} · 已接受 {{ suggestionsStore.counts.accepted }} ·
      已拒绝 {{ suggestionsStore.counts.rejected }} · 已编辑 {{ suggestionsStore.counts.edited }}
    </p>

    <p
      v-if="draftBlocked || staleBlocked"
      role="status"
      class="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"
      data-testid="suggestion-draft-blocked"
    >
      {{ staleBlocked ? '原始简历文本已修改，结构化内容已过期；请先重新解析后再处理建议。' : '存在未保存的结构化编辑草稿；请先保存草稿后再处理建议，以免覆盖新内容。' }}
    </p>
    <p
      v-if="suggestionsStore.error"
      role="alert"
      class="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700"
      data-testid="suggestion-error"
    >
      {{ suggestionsStore.error }}
    </p>
    <p
      v-if="suggestionsStore.success"
      role="status"
      class="mb-3 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700"
      data-testid="suggestion-success"
    >
      {{ suggestionsStore.success }}
    </p>

    <div v-if="suggestionsStore.loading" class="py-8 text-center text-sm text-slate-500">正在读取建议…</div>
    <div v-else-if="!suggestionsStore.suggestions.length" class="rounded-xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500" data-testid="suggestion-empty">
      当前版本的优化记录没有可确认的建议。
    </div>

    <div v-else class="max-h-[52vh] space-y-4 overflow-y-auto pr-1">
      <section
        v-for="group in unitGroups"
        :key="`${group.sectionType}-${group.entryIndex}`"
        class="rounded-xl border border-slate-200 p-3"
        :data-testid="`suggestion-unit-${group.sectionType}-${group.entryIndex}`"
      >
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 class="font-semibold text-slate-900">〈{{ group.title }}〉条目 {{ group.entryIndex + 1 }}</h3>
          <span v-if="group.items.filter((s) => s.state === 'pending').length > 1" class="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-800">
            同条目 {{ group.items.filter((s) => s.state === 'pending').length }} 条待处理建议，可合并
          </span>
        </div>

        <article
          v-for="s in group.items"
          :key="keyOf(s)"
          class="mb-3 rounded-xl bg-slate-50 p-3 last:mb-0"
          :data-testid="`suggestion-item-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
        >
          <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
            <p class="text-xs text-slate-500">
              来源：{{ s.record_title }} · 结构版本 {{ s.structure_revision }}
            </p>
            <span
              class="rounded-full px-2 py-0.5 text-xs"
              :class="s.state === 'pending' ? 'bg-slate-200 text-slate-700' : s.state === 'rejected' ? 'bg-rose-100 text-rose-700' : 'bg-emerald-100 text-emerald-700'"
              :data-testid="`suggestion-state-${s.state}`"
            >
              {{ stateLabels[s.state] }}
            </span>
          </div>

          <p v-if="s.state === 'pending' && s.conflict.blocked" class="mb-2 rounded-lg bg-amber-50 px-2 py-1 text-xs text-amber-800" data-testid="suggestion-conflict">
            {{ s.conflict.reason }}
          </p>

          <div class="grid gap-2 sm:grid-cols-2">
            <div>
              <p class="mb-1 text-xs font-semibold text-slate-500">原始文本</p>
              <pre class="max-h-32 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 text-xs text-slate-700">{{ s.original_text }}</pre>
            </div>
            <div>
              <p class="mb-1 text-xs font-semibold text-slate-500">建议文本</p>
              <pre class="max-h-32 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 text-xs text-slate-700">{{ s.proposed_text }}</pre>
            </div>
          </div>

          <div class="mt-2">
            <p class="mb-1 text-xs font-semibold text-slate-500">差异</p>
            <pre class="max-h-28 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-2 text-xs" :data-testid="`suggestion-diff-${group.sectionType}-${group.entryIndex}-${s.record_id}`"><span
              v-for="(line, index) in diffLines(s.original_text, s.proposed_text)"
              :key="index"
              :class="line.kind === 'added' ? 'text-emerald-700' : line.kind === 'removed' ? 'text-rose-700' : 'text-slate-600'"
            >{{ line.kind === 'added' ? '+ ' : line.kind === 'removed' ? '- ' : '  ' }}{{ line.text }}
</span></pre>
          </div>

          <div v-if="s.state === 'pending'" class="mt-2 flex flex-wrap items-center gap-2">
            <input
              v-if="!s.conflict.blocked"
              type="checkbox"
              :checked="selectedKeys.has(keyOf(s))"
              :aria-label="`选择建议 ${s.record_title}`"
              :data-testid="`suggestion-select-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
              @change="toggleSelect(s)"
            />
            <el-button
              size="small"
              type="primary"
              :disabled="draftBlocked || staleBlocked || s.conflict.blocked || suggestionsStore.applying"
              :data-testid="`suggestion-accept-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
              @click="acceptOne(s)"
            >
              接受
            </el-button>
            <el-button
              size="small"
              :disabled="suggestionsStore.applying"
              :data-testid="`suggestion-reject-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
              @click="rejectOne(s)"
            >
              拒绝
            </el-button>
            <el-button
              size="small"
              :disabled="draftBlocked || staleBlocked || s.conflict.blocked || suggestionsStore.applying"
              :data-testid="`suggestion-edit-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
              @click="beginEdit(s)"
            >
              编辑
            </el-button>
          </div>

          <div v-if="editingKey === keyOf(s)" class="mt-2 rounded-lg border border-slate-200 bg-white p-2">
            <label class="mb-1 block text-xs font-semibold text-slate-500" :for="`edit-${keyOf(s)}`">编辑后的确认内容（只有确认后的内容会写入）</label>
            <textarea
              :id="`edit-${keyOf(s)}`"
              v-model="editText"
              rows="4"
              class="w-full rounded-lg border border-slate-300 p-2 text-sm"
              :data-testid="`suggestion-edit-text-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
            ></textarea>
            <div class="mt-2 flex gap-2">
              <el-button size="small" @click="editingKey = ''">取消</el-button>
              <el-button
                size="small"
                type="primary"
                :loading="suggestionsStore.applying"
                :disabled="!editText.trim()"
                :data-testid="`suggestion-edit-confirm-${group.sectionType}-${group.entryIndex}-${s.record_id}`"
                @click="confirmEdit(s)"
              >
                确认编辑并写入
              </el-button>
            </div>
          </div>
        </article>
      </section>
    </div>

    <!-- 同条目合并为一次最终编辑 -->
    <div v-if="mergeOpen" class="mt-3 rounded-xl border border-teal-200 bg-teal-50 p-3" data-testid="merge-panel">
      <p class="text-sm font-semibold text-teal-900">合并 {{ selectedSuggestions.length }} 条建议为一次最终编辑</p>
      <p class="mt-1 text-xs text-teal-800">仅限同一条目；确认后一次写入生成一条修改历史，参与合并的建议各自记录处理状态。</p>
      <textarea
        v-model="mergeText"
        rows="4"
        class="mt-2 w-full rounded-lg border border-slate-300 p-2 text-sm"
        aria-label="合并后的最终文本"
        data-testid="merge-text"
      ></textarea>
      <div class="mt-2 flex gap-2">
        <el-button size="small" @click="mergeOpen = false">取消</el-button>
        <el-button size="small" type="primary" :loading="suggestionsStore.applying" :disabled="!mergeText.trim()" data-testid="merge-confirm" @click="confirmMerge">
          确认合并并写入
        </el-button>
      </div>
    </div>

    <template #footer>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap gap-2">
          <el-button
            size="small"
            :disabled="!mergeable || suggestionsStore.applying"
            data-testid="merge-selected"
            @click="beginMerge"
          >
            合并所选（{{ selectedSuggestions.length }}）
          </el-button>
          <el-button
            size="small"
            type="danger"
            plain
            :disabled="!pending.length || suggestionsStore.applying"
            data-testid="reject-all"
            @click="confirmingReject = true"
          >
            全部拒绝
          </el-button>
        </div>
        <div class="flex gap-2">
          <el-button @click="close">关闭</el-button>
          <el-button
            type="primary"
            :disabled="batchAcceptDisabled || draftBlocked || staleBlocked"
            data-testid="accept-all"
            @click="showBatchPreview = true"
          >
            全部接受
          </el-button>
        </div>
      </div>
      <p v-if="batchHint && pending.length" class="mt-2 text-left text-xs text-amber-700" data-testid="batch-hint">{{ batchHint }}</p>
    </template>

    <!-- 全部拒绝：二次确认（只翻状态，不写简历/历史） -->
    <el-dialog
      :model-value="confirmingReject"
      title="全部拒绝"
      width="min(480px, 92vw)"
      :close-on-click-modal="false"
      append-to-body
      data-testid="reject-all-confirm"
      @update:model-value="confirmingReject = $event"
    >
      <p class="leading-6 text-slate-700">
        将 {{ pending.length }} 条待处理建议标记为已拒绝。不会修改当前简历，也不会生成修改历史；原始建议与结果保持不变。
      </p>
      <template #footer>
        <el-button @click="confirmingReject = false">取消</el-button>
        <el-button type="danger" :loading="suggestionsStore.applying" data-testid="reject-all-confirm-button" @click="confirmRejectAll">
          确认全部拒绝
        </el-button>
      </template>
    </el-dialog>

    <!-- 全部接受：先展示全部差异再二次确认 -->
    <el-dialog
      :model-value="showBatchPreview"
      title="全部接受 · 预览全部差异"
      width="min(720px, 94vw)"
      :close-on-click-modal="false"
      append-to-body
      data-testid="batch-preview"
      @update:model-value="showBatchPreview = $event"
    >
      <p class="mb-2 text-sm text-slate-600">
        以下差异确认后将一次写入当前简历版本，并只生成一条修改历史。
      </p>
      <p v-if="batchHint" class="mb-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800" data-testid="batch-preview-hint">
        {{ batchHint }}
      </p>
      <div class="max-h-[46vh] space-y-3 overflow-y-auto">
        <section
          v-for="group in unitGroups.filter((g) => g.items.some((s) => s.state === 'pending'))"
          :key="`preview-${group.sectionType}-${group.entryIndex}`"
          class="rounded-xl border border-slate-200 p-3"
          :data-testid="`batch-unit-${group.sectionType}-${group.entryIndex}`"
        >
          <h3 class="mb-1 text-sm font-semibold text-slate-900">〈{{ group.title }}〉条目 {{ group.entryIndex + 1 }}</h3>
          <template v-for="s in group.items.filter((item) => item.state === 'pending')" :key="`preview-${keyOf(s)}`">
            <p class="text-xs text-slate-500">{{ s.record_title }}</p>
            <p v-if="s.conflict.blocked" class="text-xs text-amber-700">{{ s.conflict.reason }}</p>
            <pre class="mt-1 max-h-24 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-50 p-2 text-xs"><span
              v-for="(line, index) in diffLines(s.original_text, s.proposed_text)"
              :key="index"
              :class="line.kind === 'added' ? 'text-emerald-700' : line.kind === 'removed' ? 'text-rose-700' : 'text-slate-600'"
            >{{ line.kind === 'added' ? '+ ' : line.kind === 'removed' ? '- ' : '  ' }}{{ line.text }}
</span></pre>
          </template>
        </section>
      </div>
      <template #footer>
        <el-button @click="showBatchPreview = false">取消</el-button>
        <el-button
          type="primary"
          :disabled="batchAcceptDisabled || draftBlocked || staleBlocked"
          :loading="suggestionsStore.applying"
          data-testid="batch-confirm"
          @click="confirmAcceptAll"
        >
          确认全部接受（{{ pending.length }} 条）
        </el-button>
      </template>
    </el-dialog>
  </el-dialog>
</template>
