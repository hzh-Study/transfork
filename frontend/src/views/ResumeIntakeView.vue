<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useResumeStore } from '../stores/resume'

const store = useResumeStore()
const draft = ref('')
const markdownInput = ref<HTMLInputElement>()
const hasResume = computed(() => Boolean(store.resume))

onMounted(async () => {
  await store.load()
  draft.value = store.resume?.rawText ?? ''
})

async function submit() {
  if (!draft.value.trim()) return
  try {
    await store.save(draft.value)
  } catch {
    // Error is presented from the store while keeping the original text in the editor.
  }
}

function openMarkdownImport() {
  markdownInput.value?.click()
}

async function importMarkdown(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  draft.value = await file.text()
  input.value = ''
}

async function retry() {
  try {
    await store.retry()
  } catch {
    // Error is presented from the store while keeping the original text in the editor.
  }
}
</script>

<template>
  <main class="mx-auto min-h-screen max-w-6xl px-5 py-12 sm:px-8">
    <header class="mb-10 flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 pb-6">
      <div>
        <p class="mb-2 text-sm font-semibold uppercase tracking-[0.18em] text-teal-700">OffResume</p>
        <h1 class="text-3xl font-semibold tracking-tight text-slate-900">OffResume 简历录入</h1>
        <p class="mt-2 max-w-2xl text-slate-600">简历保存在此实例的本地数据库。首次解析由本地规则完成，不会调用模型服务。</p>
      </div>
      <span class="rounded-full bg-teal-50 px-4 py-2 text-sm font-medium text-teal-800">本地存储 · 无模型请求</span>
    </header>

    <section class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(320px,0.8fr)]">
      <el-card shadow="never" class="!rounded-2xl !border-slate-200">
        <template #header>
          <div>
            <h2 class="text-lg font-semibold text-slate-900">录入原始简历文本</h2>
            <p class="mt-1 text-sm text-slate-500">支持粘贴纯文本，也可以导入 Markdown 文件。</p>
          </div>
        </template>
        <form @submit.prevent="submit">
          <label for="resume-text" class="mb-2 block text-sm font-medium text-slate-700">原始简历文本</label>
          <el-input
            id="resume-text"
            v-model="draft"
            type="textarea"
            :rows="18"
            resize="vertical"
            maxlength="100000"
            show-word-limit
            placeholder="粘贴简历内容，例如：\n\n## 工作经历\n2021-2023 星河科技｜工程师\n- 负责服务开发"
            aria-label="原始简历文本"
          />
          <input ref="markdownInput" class="hidden" type="file" accept=".md,.markdown,text/markdown,text/plain" aria-label="选择 Markdown 文件" @change="importMarkdown" />
          <div class="mt-5 flex flex-wrap gap-3">
            <el-button type="primary" native-type="submit" :loading="store.saving" :disabled="!draft.trim()">
              {{ hasResume ? '保存并重新解析' : '保存并解析' }}
            </el-button>
            <el-button @click="openMarkdownImport">导入 Markdown</el-button>
          </div>
          <p v-if="store.error" role="alert" class="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            {{ store.error }}
          </p>
          <div v-if="store.parseFailed && hasResume" class="mt-4">
            <el-button type="warning" plain :loading="store.saving" @click="retry">重试解析</el-button>
          </div>
        </form>
      </el-card>

      <section aria-labelledby="structured-resume-heading">
        <el-card shadow="never" class="min-h-full !rounded-2xl !border-slate-200">
          <template #header>
            <div>
              <h2 id="structured-resume-heading" class="text-lg font-semibold text-slate-900">结构化简历</h2>
              <p class="mt-1 text-sm text-slate-500">模块按原始简历中的出现顺序展示。</p>
            </div>
          </template>
          <div v-if="store.loading" class="py-12 text-center text-slate-500">正在读取本地简历…</div>
          <div v-else-if="!store.resume" class="rounded-xl border border-dashed border-slate-300 bg-slate-50 px-5 py-12 text-center text-slate-500">
            尚未保存简历。录入非空内容后即可查看解析结果。
          </div>
          <div v-else class="space-y-6">
            <section v-for="section in store.resume.sections" :key="`${section.order}-${section.type}`" class="border-l-2 border-teal-500 pl-4">
              <h3 class="font-semibold text-slate-900">{{ section.title }}</h3>
              <ol v-if="section.type === 'work_experience' || section.type === 'project_experience'" class="mt-3 list-decimal space-y-3 pl-5 text-sm leading-6 text-slate-700">
                <li v-for="(entry, index) in section.entries" :key="index" class="whitespace-pre-wrap">{{ entry }}</li>
              </ol>
              <div v-else-if="section.entries.length" class="mt-3 space-y-2 text-sm leading-6 text-slate-700">
                <p v-for="(entry, index) in section.entries" :key="index" class="whitespace-pre-wrap">{{ entry }}</p>
              </div>
              <p v-else class="mt-3 text-sm text-slate-400">暂无条目</p>
            </section>
            <section class="rounded-xl border border-amber-200 bg-amber-50 p-4" aria-labelledby="unrecognized-heading">
              <h3 id="unrecognized-heading" class="font-semibold text-amber-950">未识别内容</h3>
              <p class="mt-1 text-xs text-amber-800">此内容保留自原始简历；如需归类，请修改原文后重新解析。</p>
              <div v-if="store.resume.unrecognizedSegments.length" class="mt-3 space-y-3 text-sm leading-6 text-amber-950">
                <p v-for="(segment, index) in store.resume.unrecognizedSegments" :key="index" class="whitespace-pre-wrap">{{ segment }}</p>
              </div>
              <p v-else class="mt-3 text-sm text-amber-800">没有未识别内容</p>
            </section>
          </div>
        </el-card>
      </section>
    </section>
  </main>
</template>
