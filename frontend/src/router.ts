import { createRouter, createWebHistory } from 'vue-router'
import ResumeIntakeView from './views/ResumeIntakeView.vue'

export default createRouter({
  history: createWebHistory(),
  routes: [{ path: '/', name: 'resume-intake', component: ResumeIntakeView }],
})
