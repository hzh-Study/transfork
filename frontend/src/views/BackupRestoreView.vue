<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import {
  BackupApiError,
  createBackup,
  getBackupInventory,
  previewBackup,
  restoreBackup,
  type BackupInventory,
  type BackupPreview,
  type BackupRestoreResult,
} from '../domain/backup-api'
import { useInstanceStore } from '../stores/instance'

/** 加密全量备份与原子恢复（工单 12）：清单 → 创建；预览验证 → 恢复。 */
const instanceStore = useInstanceStore()

const inventory = ref<BackupInventory | null>(null)
const preview = ref<BackupPreview | null>(null)
const restoreResult = ref<BackupRestoreResult | null>(null)

// 创建备份表单
const createPath = ref('')
const createPassphrase = ref('')
const createConfirm = ref('')
const createBusy = ref(false)

// 恢复表单
const restorePath = ref('')
const restorePassphrase = ref('')
const sourcePassword = ref('')
const preReplacePath = ref('')
const previewBusy = ref(false)
const restoreBusy = ref(false)

const error = ref('')
const status = ref('')

function messageOf(cause: unknown): string {
  if (cause instanceof BackupApiError) return cause.message
  return cause instanceof Error ? cause.message : '操作失败。'
}

async function refreshInventory() {
  try {
    inventory.value = await getBackupInventory()
  } catch (cause) {
    error.value = messageOf(cause)
  }
}

onMounted(async () => {
  await instanceStore.refresh()
  if (instanceStore.status?.initialized && !instanceStore.status.locked) {
    await refreshInventory()
  }
})

// 实例状态由 App 层轮询更新：每次转入「已初始化且已解锁」时拉取清单
// （首次进入、恢复后重新解锁都会刷新计数；稳态轮询不重复请求）
watch(
  () => [instanceStore.status?.initialized, instanceStore.status?.locked] as const,
  ([initialized, locked], previous) => {
    const wasUnlocked = Boolean(previous?.[0] && !previous?.[1])
    if (initialized && !locked && !wasUnlocked) {
      void refreshInventory()
    }
  },
)

async function submitCreate() {
  error.value = ''
  status.value = ''
  createBusy.value = true
  try {
    const result = await createBackup(createPath.value.trim(), createPassphrase.value, createConfirm.value)
    createPassphrase.value = ''
    createConfirm.value = ''
    status.value = `备份已创建：${result.path}（${result.total_rows} 行，格式 v${result.format_version}）。`
    await refreshInventory()
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    createBusy.value = false
  }
}

async function submitPreview() {
  error.value = ''
  status.value = ''
  restoreResult.value = null
  previewBusy.value = true
  try {
    preview.value = await previewBackup(restorePath.value.trim(), restorePassphrase.value)
    status.value = '备份验证通过，可查看恢复预览。'
  } catch (cause) {
    preview.value = null
    error.value = messageOf(cause)
  } finally {
    previewBusy.value = false
  }
}

async function submitRestore() {
  error.value = ''
  status.value = ''
  restoreBusy.value = true
  try {
    const result = await restoreBackup(restorePath.value.trim(), restorePassphrase.value, {
      sourceInstancePassword: sourcePassword.value || null,
      preReplaceBackupPath: preReplacePath.value.trim() || null,
    })
    restoreResult.value = result
    sourcePassword.value = ''
    restorePassphrase.value = ''
    preview.value = null
    const cleanupNote =
      result.cleanup.status === 'ok'
        ? '临时材料已清理。'
        : `临时材料清理失败，位置：${result.cleanup.location}（将在下次启动时重试）。`
    status.value = `恢复完成，所有会话已失效，请用实例密码重新解锁。API Key 恢复 ${result.api_keys_recovered} 个、需重新配置 ${result.api_keys_reconfigure_required} 个。${cleanupNote}`
    await instanceStore.refresh()
  } catch (cause) {
    error.value = messageOf(cause)
  } finally {
    restoreBusy.value = false
  }
}
</script>

<template>
  <main class="mx-auto max-w-2xl px-4 py-6" data-testid="backup-restore-view">
    <h1 class="text-xl font-semibold text-slate-800">备份与恢复</h1>
    <p class="mt-2 text-sm text-slate-500">
      全量备份由备份口令整体加密，不支持选择性排除；API Key
      额外由源实例密码保护，备份口令单独不能恢复模型密钥。恢复先验证再原子替换，失败时当前数据保持不变。
    </p>

    <p
      v-if="error"
      role="alert"
      class="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700"
      data-testid="backup-error"
    >
      {{ error }}
    </p>
    <p
      v-if="status"
      class="mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-700"
      data-testid="backup-status"
    >
      {{ status }}
    </p>

    <!-- AC1：备份前全量内容清单 -->
    <section class="mt-6 rounded-lg border border-slate-200 p-4" aria-label="备份内容清单">
      <div class="flex items-center justify-between">
        <h2 class="font-medium text-slate-800">备份内容清单</h2>
        <button
          type="button"
          class="rounded-lg border border-slate-300 px-3 py-1 text-sm text-slate-600 hover:bg-slate-50"
          data-testid="refresh-inventory"
          @click="refreshInventory"
        >
          刷新
        </button>
      </div>
      <p class="mt-1 text-sm text-slate-500">全量范围，共 {{ inventory?.total_rows ?? 0 }} 行；不暴露业务正文。</p>
      <ul v-if="inventory" class="mt-3 space-y-1" data-testid="inventory-list">
        <li
          v-for="item in inventory.scope"
          :key="item.table"
          class="flex items-center justify-between text-sm text-slate-700"
        >
          <span>{{ item.category }} · {{ item.table }}</span>
          <span class="tabular-nums text-slate-500">{{ item.count }}</span>
        </li>
      </ul>
      <p v-else class="mt-3 text-sm text-slate-400">清单加载中…</p>
    </section>

    <!-- AC2/AC3：创建备份 -->
    <section
      v-if="instanceStore.status?.initialized && !instanceStore.status.locked"
      class="mt-6 rounded-lg border border-slate-200 p-4"
      aria-label="创建备份"
    >
      <h2 class="font-medium text-slate-800">创建备份</h2>
      <form class="mt-3 space-y-3" @submit.prevent="submitCreate">
        <label class="block text-sm text-slate-700">
          备份文件路径（含文件名）
          <input
            v-model="createPath"
            type="text"
            required
            placeholder="D:\backups\offresume-2026-12-23.json"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="create-path"
          />
        </label>
        <label class="block text-sm text-slate-700">
          备份口令（至少 8 位）
          <input
            v-model="createPassphrase"
            type="password"
            required
            minlength="8"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="create-passphrase"
          />
        </label>
        <label class="block text-sm text-slate-700">
          再次输入备份口令
          <input
            v-model="createConfirm"
            type="password"
            required
            minlength="8"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="create-confirm"
          />
        </label>
        <button
          type="submit"
          :disabled="createBusy"
          class="rounded-lg bg-slate-800 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          data-testid="create-submit"
        >
          {{ createBusy ? '创建中…' : '创建备份' }}
        </button>
      </form>
      <p class="mt-2 text-xs text-slate-400">口令不写入数据库或备份文件；遗失口令后备份无法恢复。</p>
    </section>

    <!-- AC5/AC6：恢复预览 -->
    <section
      v-if="instanceStore.status?.initialized && !instanceStore.status.locked"
      class="mt-6 rounded-lg border border-slate-200 p-4"
      aria-label="恢复备份"
    >
      <h2 class="font-medium text-slate-800">恢复备份</h2>
      <p class="mt-1 text-sm text-slate-500">
        先验证备份口令、完整性、格式与关联，再查看替换范围；恢复会使所有会话失效并要求重新解锁。
      </p>
      <form class="mt-3 space-y-3" @submit.prevent="submitPreview">
        <label class="block text-sm text-slate-700">
          备份文件路径
          <input
            v-model="restorePath"
            type="text"
            required
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="restore-path"
          />
        </label>
        <label class="block text-sm text-slate-700">
          备份口令
          <input
            v-model="restorePassphrase"
            type="password"
            required
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="restore-passphrase"
          />
        </label>
        <label class="block text-sm text-slate-700">
          源实例密码（可选，用于恢复 API Key）
          <input
            v-model="sourcePassword"
            type="password"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="restore-source-password"
          />
        </label>
        <label class="block text-sm text-slate-700">
          替换前备份路径（可选，恢复前先加密备份当前数据）
          <input
            v-model="preReplacePath"
            type="text"
            class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            data-testid="restore-pre-replace-path"
          />
        </label>
        <div class="flex gap-3">
          <button
            type="submit"
            :disabled="previewBusy"
            class="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            data-testid="preview-submit"
          >
            {{ previewBusy ? '验证中…' : '验证并预览' }}
          </button>
          <button
            type="button"
            :disabled="restoreBusy || !preview"
            class="rounded-lg bg-red-700 px-4 py-2 text-sm font-medium text-white hover:bg-red-600 disabled:opacity-50"
            data-testid="restore-submit"
            @click="submitRestore"
          >
            {{ restoreBusy ? '恢复中…' : '确认恢复' }}
          </button>
        </div>
      </form>

      <!-- 预览：替换范围与备份范围（数量级，不含正文） -->
      <div v-if="preview" class="mt-4 space-y-3" data-testid="restore-preview">
        <div class="rounded-lg bg-slate-50 p-3">
          <p class="text-sm font-medium text-slate-700">
            备份：{{ preview.created_at }} · 格式 v{{ preview.format_version }}
            <span v-if="preview.migrated_from !== null">（由 v{{ preview.migrated_from }} 迁移）</span>
            · {{ preview.backup_total_rows }} 行
          </p>
          <ul class="mt-2 space-y-1">
            <li
              v-for="item in preview.backup_scope"
              :key="'b-' + item.table"
              class="flex justify-between text-sm text-slate-600"
            >
              <span>{{ item.category }} · {{ item.table }}</span>
              <span class="tabular-nums">{{ item.count }}</span>
            </li>
          </ul>
        </div>
        <div class="rounded-lg bg-amber-50 p-3">
          <p class="text-sm font-medium text-amber-800">
            将被替换的当前数据：{{ preview.replacement_total_rows }} 行
          </p>
          <ul class="mt-2 space-y-1">
            <li
              v-for="item in preview.replacement_scope"
              :key="'r-' + item.table"
              class="flex justify-between text-sm text-amber-700"
            >
              <span>{{ item.category }} · {{ item.table }}</span>
              <span class="tabular-nums">{{ item.count }}</span>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <!-- 恢复结果（顶层展示：恢复使会话失效，区块随锁定隐藏后结果仍可见） -->
    <div
      v-if="restoreResult"
      class="mt-4 rounded-lg p-3"
      :class="restoreResult.cleanup.status === 'ok' ? 'bg-emerald-50' : 'bg-amber-50'"
      data-testid="restore-result"
    >
      <p class="text-sm font-medium" :class="restoreResult.cleanup.status === 'ok' ? 'text-emerald-800' : 'text-amber-800'">
        恢复{{ restoreResult.cleanup.status === 'ok' ? '完成' : '完成（有警告）' }}：
        API Key 恢复 {{ restoreResult.api_keys_recovered }} 个、需重新配置
        {{ restoreResult.api_keys_reconfigure_required }} 个。
      </p>
      <p v-if="restoreResult.cleanup.status !== 'ok'" class="mt-1 text-sm text-amber-700">
        临时材料清理失败，位置：{{ restoreResult.cleanup.location }}；下次启动时重试。
      </p>
      <p class="mt-1 text-sm text-slate-600">所有会话已失效，请用实例密码重新解锁。</p>
    </div>

    <p
      v-if="instanceStore.status?.locked"
      class="mt-6 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800"
      data-testid="backup-locked-hint"
    >
      实例已锁定，解锁后可使用备份与恢复。
    </p>
  </main>
</template>
