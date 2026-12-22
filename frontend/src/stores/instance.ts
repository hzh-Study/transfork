import { defineStore } from 'pinia'
import { getInstanceStatus } from '../domain/instance-api'
import type { InstanceStatus } from '../domain/instance-api'

/**
 * 共享实例的锁定状态（ADR 0001：单可信使用者边界，锁对整个实例生效）。
 * App 层定期 refresh；锁定遮罩与实例设置页都读这里。
 */
export const useInstanceStore = defineStore('instance', {
  state: () => ({
    status: null as InstanceStatus | null,
    /** 最近一次状态刷新错误；仅影响状态徽标，不阻断界面。 */
    refreshError: '',
  }),
  actions: {
    async refresh() {
      try {
        this.status = await getInstanceStatus()
        this.refreshError = ''
      } catch (cause) {
        this.refreshError = cause instanceof Error ? cause.message : '读取实例状态失败。'
      }
    },
  },
})
