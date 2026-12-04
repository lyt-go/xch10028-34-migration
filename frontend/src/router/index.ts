import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import SamplePackageMigration from '@/views/SamplePackageMigration.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 固定路径需排在动态模块路由之前，避免被 :moduleKey 抢先匹配。
    { path: '/sample_package_migration', name: 'sample-package-migration', component: SamplePackageMigration },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
