<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">考古发掘资料管理系统</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "遗址登记", path: "/site_register" }, { label: "探方布设", path: "/trench_layout" }, { label: "地层记录", path: "/stratum_record" }, { label: "遗物登记", path: "/artifact_register" }, { label: "遗迹记录", path: "/feature_record" }, { label: "摄影记录", path: "/photography_log" }, { label: "绘图档案", path: "/drawing_archive" }, { label: "土样采集", path: "/soil_sample_tag" }, { label: "测年鉴定", path: "/dating_test" }, { label: "文物修复", path: "/restoration_record" }, { label: "保存环境", path: "/conservation_env" }, { label: "陶器类型学", path: "/ceramic_typology" }, { label: "发掘日志", path: "/daily_journal" }, { label: "测绘记录", path: "/survey_mapping" }, { label: "田野报告", path: "/field_report" }, { label: "学术论文", path: "/academic_paper" }, { label: "合作团队", path: "/cooperation_team" }, { label: "公众传播", path: "/public_outreach" }, { label: "样包关系迁移", path: "/sample_package_migration" }]
</script>
