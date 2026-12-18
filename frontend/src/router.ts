import { createRouter, createWebHistory } from 'vue-router'
import ResumeIntakeView from './views/ResumeIntakeView.vue'
import ModelConfigsView from './views/ModelConfigsView.vue'

export default createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'resume-intake', component: ResumeIntakeView },
    { path: '/settings/models', name: 'model-configs', component: ModelConfigsView },
  ],
})
