import { createRouter, createWebHistory } from 'vue-router'
import ResumeIntakeView from './views/ResumeIntakeView.vue'
import ModelConfigsView from './views/ModelConfigsView.vue'
import DiagnosisView from './views/DiagnosisView.vue'
import ResultsView from './views/ResultsView.vue'
import MatchingView from './views/MatchingView.vue'
import AtsCheckView from './views/AtsCheckView.vue'
import TargetedOptimizationView from './views/TargetedOptimizationView.vue'
import InstanceSettingsView from './views/InstanceSettingsView.vue'
import BackupRestoreView from './views/BackupRestoreView.vue'

export default createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'resume-intake', component: ResumeIntakeView },
    { path: '/diagnosis', name: 'diagnosis', component: DiagnosisView },
    { path: '/matching', name: 'matching', component: MatchingView },
    { path: '/targeted-optimization', name: 'targeted-optimization', component: TargetedOptimizationView },
    { path: '/ats', name: 'ats-check', component: AtsCheckView },
    { path: '/settings/models', name: 'model-configs', component: ModelConfigsView },
    { path: '/settings/instance', name: 'instance-settings', component: InstanceSettingsView },
    { path: '/settings/backup', name: 'backup-restore', component: BackupRestoreView },
    { path: '/results', name: 'results', component: ResultsView },
  ],
})
