import { defineStore } from 'pinia'
import { ref } from 'vue'
import { getCurrentResume, previewResumeParse, replaceResume, retryParseResume, saveRawResumeText, saveResume, saveStructuredResume } from '../domain/resume-api'
import type { StructuredResume } from '../domain/resume'

export const useResumeStore = defineStore('resume', () => {
  const resume = ref<StructuredResume | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref('')
  const parseFailed = ref(false)
  const isStale = ref(false)
  const saveStatus = ref<'saved' | 'saving' | 'unsaved'>('saved')
  // 仅在 load()（切换/删除版本等重载）带回不同原文时递增；
  // 供录入页把原文草稿同步到新版本内容，保存/重解析响应不经过这里，不会覆盖正在输入的草稿
  const contentRevision = ref(0)
  let structuredSaveGeneration = 0
  let pendingStructuredSave: Promise<void> | null = null
  let structuredSaveTimer: ReturnType<typeof setTimeout> | undefined
  let queuedSections: StructuredResume['sections'] | null = null
  let saveQueue = Promise.resolve()

  function invalidatePendingStructuredSave() {
    structuredSaveGeneration += 1
    clearTimeout(structuredSaveTimer)
    queuedSections = null
    if (saveStatus.value === 'saving') saveStatus.value = 'saved'
  }

  async function flushStructuredSave() {
    clearTimeout(structuredSaveTimer)
    structuredSaveTimer = undefined
    if (queuedSections) {
      const sections = queuedSections
      queuedSections = null
      const generation = structuredSaveGeneration
      await saveSectionsForGeneration(sections, generation)
    }
    const pending = pendingStructuredSave
    if (pending) await pending
  }

  function queueStructuredSave(sections: StructuredResume['sections']) {
    queuedSections = sections
    saveStatus.value = 'saving'
    clearTimeout(structuredSaveTimer)
    structuredSaveTimer = setTimeout(() => {
      void flushStructuredSave().catch(() => undefined)
    }, 250)
  }

  async function load() {
    const previousRawText = resume.value?.rawText
    loading.value = true
    error.value = ''
    try {
      resume.value = await getCurrentResume()
      parseFailed.value = resume.value?.parseStatus === 'parse_failed'
      if (parseFailed.value) error.value = resume.value?.parseError ?? '解析失败，原始简历文本仍已保存。'
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '读取简历失败。'
    } finally {
      loading.value = false
      if ((resume.value?.rawText ?? '') !== (previousRawText ?? '')) contentRevision.value += 1
    }
  }

  async function save(rawText: string, versionName?: string) {
    if (!rawText.trim()) {
      error.value = '请输入非空的简历内容。'
      throw new Error(error.value)
    }
    saving.value = true
    error.value = ''
    parseFailed.value = false
    try {
      resume.value = await saveResume(rawText, versionName)
      parseFailed.value = resume.value.parseStatus === 'parse_failed'
      isStale.value = resume.value.isStale ?? parseFailed.value
      if (parseFailed.value) error.value = resume.value.parseError ?? '解析失败，原始简历文本仍已保存。'
    } catch (cause) {
      parseFailed.value = true
      error.value = cause instanceof Error ? cause.message : '解析失败，原始简历文本仍已保存。'
      throw cause
    } finally {
      saving.value = false
    }
  }

  async function retry() {
    if (!resume.value) return
    saving.value = true
    error.value = ''
    try {
      resume.value = await retryParseResume()
      parseFailed.value = resume.value.parseStatus === 'parse_failed'
      isStale.value = resume.value.isStale ?? parseFailed.value
      if (parseFailed.value) error.value = resume.value.parseError ?? '重新解析失败。'
    } catch (cause) {
      parseFailed.value = true
      error.value = cause instanceof Error ? cause.message : '重新解析失败。'
      throw cause
    } finally {
      saving.value = false
    }
  }

  async function saveSections(sections: StructuredResume['sections']) {
    if (isStale.value) throw new Error('原始简历文本已修改，过期结构化内容不可编辑。')
    const generation = structuredSaveGeneration
    const targetRawText = resume.value?.rawText
    saveStatus.value = 'saving'
    const task = saveQueue.then(async () => {
      try {
        const next = { ...resume.value!, sections }
        const saved = await saveStructuredResume(next)
        if (generation !== structuredSaveGeneration || resume.value?.rawText !== targetRawText) return
        if (resume.value) {
          resume.value.structureRevision = saved.structureRevision
          resume.value.rawRevision = saved.rawRevision
        }
        saveStatus.value = 'saved'
      } catch (cause) {
        if (generation === structuredSaveGeneration && resume.value?.rawText === targetRawText) {
          saveStatus.value = 'unsaved'
          error.value = cause instanceof Error ? cause.message : '保存失败，草稿仍保留在页面中。'
        }
        throw cause
      }
    })
    pendingStructuredSave = task
    saveQueue = task.catch(() => undefined)
    try {
      await task
    } finally {
      if (pendingStructuredSave === task) pendingStructuredSave = null
    }
  }

  function saveSectionsForGeneration(sections: StructuredResume['sections'], generation: number) {
    if (generation !== structuredSaveGeneration) return Promise.resolve()
    return saveSections(sections)
  }

  async function saveSourceText(rawText: string) {
    if (!rawText.trim()) throw new Error('原始简历文本不能为空。')
    const previous = resume.value
    const saved = await saveRawResumeText(rawText)
    resume.value = { ...saved, sections: previous?.sections ?? saved.sections, structureRevision: previous?.structureRevision ?? saved.structureRevision }
    isStale.value = saved.isStale ?? (previous?.rawText !== rawText)
    draftIsChanged.value = false
  }

  async function previewReparse(rawText: string, stagedImport = false) {
    if (!rawText.trim()) throw new Error('原始简历文本不能为空。')
    if (!stagedImport && resume.value?.rawText !== rawText) await saveSourceText(rawText)
    const current = resume.value
    try {
      return await previewResumeParse(rawText, stagedImport ? 0 : current?.rawRevision ?? 1, stagedImport ? 0 : current?.structureRevision ?? 0)
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : '新简历解析失败，当前简历未更改。'
      error.value = message
      throw cause instanceof Error ? cause : new Error(message)
    }
  }

  async function confirmReparse(rawText: string, stagedImport = false, versionName?: string) {
    saving.value = true
    error.value = ''
    try {
      const current = resume.value
      if (!stagedImport && current && current.rawText !== rawText) {
        const saved = await saveRawResumeText(rawText)
        resume.value = { ...saved, sections: current.sections, structureRevision: current.structureRevision }
      }
      const updated = resume.value
      resume.value = await replaceResume(rawText, updated?.rawRevision ?? 1, updated?.structureRevision ?? 0, versionName)
      isStale.value = false
      parseFailed.value = false
      draftIsChanged.value = false
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '重新解析失败，当前简历未更改。'
      throw cause
    } finally {
      saving.value = false
    }
  }

  function markStale() {
    if (resume.value) isStale.value = draftIsChanged.value
  }

  const draftIsChanged = ref(false)

  return {
    resume, loading, saving, error, parseFailed, isStale, saveStatus, draftIsChanged, contentRevision,
    load, save, retry, saveSections, saveSectionsForGeneration, queueStructuredSave,
    get structuredSaveGeneration() { return structuredSaveGeneration },
    invalidatePendingStructuredSave,
    flushStructuredSave,
    previewReparse, confirmReparse, markStale,
  }
})
