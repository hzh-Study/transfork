import { defineStore } from 'pinia'
import { ref } from 'vue'
import { getCurrentResume, retryParseResume, saveResume } from '../domain/resume-api'
import type { StructuredResume } from '../domain/resume'

export const useResumeStore = defineStore('resume', () => {
  const resume = ref<StructuredResume | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref('')
  const parseFailed = ref(false)

  async function load() {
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
    }
  }

  async function save(rawText: string) {
    if (!rawText.trim()) {
      error.value = '请输入非空的简历内容。'
      throw new Error(error.value)
    }
    saving.value = true
    error.value = ''
    parseFailed.value = false
    try {
      resume.value = await saveResume(rawText)
      parseFailed.value = resume.value.parseStatus === 'parse_failed'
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
      if (parseFailed.value) error.value = resume.value.parseError ?? '重新解析失败。'
    } catch (cause) {
      parseFailed.value = true
      error.value = cause instanceof Error ? cause.message : '重新解析失败。'
      throw cause
    } finally {
      saving.value = false
    }
  }

  return { resume, loading, saving, error, parseFailed, load, save, retry }
})
