import { createRouter, createWebHistory } from 'vue-router'
import ResumeIntakeView from './views/ResumeIntakeView.vue'
import ModelConfigsView from './views/ModelConfigsView.vue'
import DiagnosisView from './views/DiagnosisView.vue'
import ResultsView from './views/ResultsView.vue'
import MatchingView from './views/MatchingView.vue'
import AtsCheckView from './views/AtsCheckView.vue'
import RiskCheckView from './views/RiskCheckView.vue'
import TargetedOptimizationView from './views/TargetedOptimizationView.vue'
import InstanceSettingsView from './views/InstanceSettingsView.vue'
import BackupRestoreView from './views/BackupRestoreView.vue'
import CareerProfileView from './views/CareerProfileView.vue'
import IdentityView from './views/IdentityView.vue'
import TemplatesView from './views/TemplatesView.vue'
import InterviewPreparationView from './views/InterviewPreparationView.vue'
import JobDocumentsView from './views/JobDocumentsView.vue'

export default createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'resume-intake', component: ResumeIntakeView },
    { path: '/career-profile', name: 'career-profile', component: CareerProfileView },
    { path: '/identity', name: 'identity-fields', component: IdentityView },
    { path: '/diagnosis', name: 'diagnosis', component: DiagnosisView },
    { path: '/matching', name: 'matching', component: MatchingView },
    { path: '/targeted-optimization', name: 'targeted-optimization', component: TargetedOptimizationView },
    { path: '/interview', name: 'interview-preparation', component: InterviewPreparationView },
    { path: '/job-documents', name: 'job-documents', component: JobDocumentsView },
    { path: '/ats', name: 'ats-check', component: AtsCheckView },
    { path: '/risk', name: 'risk-check', component: RiskCheckView },
    { path: '/settings/models', name: 'model-configs', component: ModelConfigsView },
    { path: '/settings/templates', name: 'templates', component: TemplatesView },
    { path: '/settings/instance', name: 'instance-settings', component: InstanceSettingsView },
    { path: '/settings/backup', name: 'backup-restore', component: BackupRestoreView },
    { path: '/results', name: 'results', component: ResultsView },
  ],
})
