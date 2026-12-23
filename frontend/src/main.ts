import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
// 样式加载顺序：Element Plus 基础 → Tailwind → Apple 设计系统（覆盖 preflight）→ EP 主题覆盖
import 'element-plus/dist/index.css'
import './style.css'
import './styles/tokens.css'
import './styles/components.css'
import './styles/overlays.css'
import './styles/element-plus-apple.css'
import App from './App.vue'
import router from './router'

createApp(App).use(createPinia()).use(router).use(ElementPlus).mount('#app')
