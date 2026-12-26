<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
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
const router = useRouter()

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
  <div class="stack narrow-col" data-od-id="page-backup" data-testid="backup-restore-view">
    <header class="page-head">
      <div class="eyebrow">OFFRESUME / BACKUP &amp; RESTORE</div>
      <h1>备份与恢复</h1>
      <p class="page-lead">
        全量备份由备份口令整体加密，不支持选择性排除；API Key
        额外由源实例密码保护，备份口令单独不能恢复模型密钥。恢复先验证再原子替换，失败时当前数据保持不变。
      </p>
    </header>

    <p v-if="error" role="alert" class="status-bar status-err" data-testid="backup-error">
      {{ error }}
    </p>
    <p v-if="status" class="status-bar status-ok" data-testid="backup-status">
      {{ status }}
    </p>

    <!-- AC1：备份前全量内容清单 -->
    <section class="panel" aria-label="备份内容清单" data-od-id="panel-backup-inventory">
      <div class="panel-head">
        <h2>备份内容清单</h2>
        <button
          type="button"
          class="btn btn-sm btn-ghost"
          data-testid="refresh-inventory"
          @click="refreshInventory"
        >
          刷新
        </button>
      </div>
      <div class="panel-body">
        <p class="xs muted mb-3">全量范围，共 <span class="mono">{{ inventory?.total_rows ?? 0 }}</span> 行；不暴露业务正文。</p>
        <div v-if="inventory" class="table-wrap">
          <table class="px-table" data-testid="inventory-list">
            <thead>
              <tr>
                <th>类别</th>
                <th>表</th>
                <th style="text-align: right">行数</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in inventory.scope" :key="item.table">
                <td>{{ item.category }}</td>
                <td class="mono">{{ item.table }}</td>
                <td class="num">{{ item.count }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else-if="!instanceStore.status?.initialized" class="xs muted" data-testid="backup-uninitialized-note">设置实例密码后可查看备份清单并创建备份。</p>
        <p v-else class="xs muted">清单加载中…</p>
      </div>
    </section>

    <!-- 未初始化引导：替换此前永远转圈的加载态（D2） -->
    <section
      v-if="!instanceStore.status?.initialized"
      class="panel"
      aria-label="备份功能需要实例密码"
      data-od-id="panel-backup-uninitialized"
      data-testid="backup-uninitialized-hint"
    >
      <div class="panel-head"><h2>备份与恢复需要先设置实例密码</h2></div>
      <div class="panel-body stack-sm">
        <p class="small dim">
          备份内容由实例密码保护的密钥加密。首次使用前，请先到「实例设置」设置实例密码；设置完成后即可创建全量备份与恢复。
        </p>
        <div class="row">
          <el-button type="primary" data-testid="backup-go-setup" @click="router.push('/settings/instance')">去设置实例密码</el-button>
        </div>
      </div>
    </section>

    <div class="grid-2">
      <!-- AC2/AC3：创建备份 -->
      <section
        v-if="instanceStore.status?.initialized && !instanceStore.status.locked"
        class="panel"
        aria-label="创建备份"
        data-od-id="panel-backup-create"
      >
        <div class="panel-head"><h2>创建备份</h2></div>
        <div class="panel-body stack-sm">
          <form class="stack-sm" @submit.prevent="submitCreate">
            <label class="field field-label">
              备份文件路径（含文件名）
              <input
                v-model="createPath"
                type="text"
                class="input mono"
                required
                placeholder="D:\backups\offresume-2026-12-23.json"
                data-testid="create-path"
              />
            </label>
            <label class="field field-label">
              备份口令（至少 8 位）
              <input
                v-model="createPassphrase"
                type="password"
                class="input"
                required
                minlength="8"
                data-testid="create-passphrase"
              />
            </label>
            <label class="field field-label">
              再次输入备份口令
              <input
                v-model="createConfirm"
                type="password"
                class="input"
                required
                minlength="8"
                data-testid="create-confirm"
              />
            </label>
            <div class="row">
              <button
                type="submit"
                class="btn btn-primary"
                :disabled="createBusy"
                data-testid="create-submit"
              >
                {{ createBusy ? '创建中…' : '创建备份' }}
              </button>
            </div>
          </form>
          <p class="xs muted">口令不写入数据库或备份文件；遗失口令后备份无法恢复。</p>
        </div>
      </section>

      <!-- AC5/AC6：恢复预览 -->
      <section
        v-if="instanceStore.status?.initialized && !instanceStore.status.locked"
        class="panel"
        aria-label="恢复备份"
        data-od-id="panel-backup-restore"
      >
        <div class="panel-head"><h2>恢复备份</h2></div>
        <div class="panel-body stack-sm">
          <p class="xs muted">
            先验证备份口令、完整性、格式与关联，再查看替换范围；恢复会使所有会话失效并要求重新解锁。
          </p>
          <form class="stack-sm" @submit.prevent="submitPreview">
            <label class="field field-label">
              备份文件路径
              <input
                v-model="restorePath"
                type="text"
                class="input mono"
                required
                data-testid="restore-path"
              />
            </label>
            <label class="field field-label">
              备份口令
              <input
                v-model="restorePassphrase"
                type="password"
                class="input"
                required
                data-testid="restore-passphrase"
              />
            </label>
            <label class="field field-label">
              源实例密码（可选，用于恢复 API Key）
              <input
                v-model="sourcePassword"
                type="password"
                class="input"
                data-testid="restore-source-password"
              />
            </label>
            <label class="field field-label">
              替换前备份路径（可选，恢复前先加密备份当前数据）
              <input
                v-model="preReplacePath"
                type="text"
                class="input mono"
                data-testid="restore-pre-replace-path"
              />
            </label>
            <div class="row">
              <button
                type="submit"
                class="btn"
                :disabled="previewBusy"
                data-testid="preview-submit"
              >
                {{ previewBusy ? '验证中…' : '验证并预览' }}
              </button>
              <button
                type="button"
                class="btn btn-danger"
                :disabled="restoreBusy || !preview"
                data-testid="restore-submit"
                @click="submitRestore"
              >
                {{ restoreBusy ? '恢复中…' : '确认恢复' }}
              </button>
            </div>
          </form>

          <!-- 预览：替换范围与备份范围（数量级，不含正文） -->
          <div v-if="preview" class="stack-sm" data-testid="restore-preview">
            <div class="panel-inner">
              <p class="small dim">
                备份：{{ preview.created_at }} · 格式 v{{ preview.format_version }}
                <span v-if="preview.migrated_from !== null">（由 v{{ preview.migrated_from }} 迁移）</span>
                · {{ preview.backup_total_rows }} 行
              </p>
              <ul class="mt-3">
                <li
                  v-for="item in preview.backup_scope"
                  :key="'b-' + item.table"
                  class="row-between xs"
                >
                  <span>{{ item.category }} · <span class="mono">{{ item.table }}</span></span>
                  <span class="mono">{{ item.count }}</span>
                </li>
              </ul>
            </div>
            <div class="status-bar status-warn">
              <div class="grow">
                <p class="small"><strong>将被替换的当前数据：{{ preview.replacement_total_rows }} 行</strong></p>
                <ul class="mt-2">
                  <li
                    v-for="item in preview.replacement_scope"
                    :key="'r-' + item.table"
                    class="row-between xs"
                  >
                    <span>{{ item.category }} · <span class="mono">{{ item.table }}</span></span>
                    <span class="mono">{{ item.count }}</span>
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- 恢复结果（顶层展示：恢复使会话失效，区块随锁定隐藏后结果仍可见） -->
    <div
      v-if="restoreResult"
      class="status-bar"
      :class="restoreResult.cleanup.status === 'ok' ? 'status-ok' : 'status-warn'"
      data-testid="restore-result"
    >
      <div class="grow">
        <p class="small">
          <strong>恢复{{ restoreResult.cleanup.status === 'ok' ? '完成' : '完成（有警告）' }}：</strong>
          API Key 恢复 {{ restoreResult.api_keys_recovered }} 个、需重新配置
          {{ restoreResult.api_keys_reconfigure_required }} 个。
        </p>
        <p
          v-if="restoreResult.cleanup.status !== 'ok'"
          class="xs mt-1"
          style="color: color-mix(in oklab, var(--warn), black 35%)"
        >
          临时材料清理失败，位置：{{ restoreResult.cleanup.location }}；下次启动时重试。
        </p>
        <p class="xs muted mt-1">所有会话已失效，请用实例密码重新解锁。</p>
      </div>
    </div>

    <p
      v-if="instanceStore.status?.locked"
      class="status-bar status-warn"
      data-testid="backup-locked-hint"
    >
      实例已锁定，解锁后可使用备份与恢复。
    </p>
  </div>
</template>
