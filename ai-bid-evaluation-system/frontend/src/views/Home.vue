<template>
  <section class="overview">
    <header class="intro">
      <h1>评审工作台</h1>
      <p>按招标规则逐项评审，对照我方与中标方的原文，查看差距与改进建议。</p>
      <el-button size="large" :icon="Plus" @click="creating = true">新建项目</el-button>
      <el-button size="large" class="browse" @click="router.push({ name: 'projects' })">
        项目管理 <el-icon class="el-icon--right"><ArrowRight /></el-icon>
      </el-button>
      <svg aria-hidden="true" viewBox="0 0 410 210" fill="none" class="documents">
        <defs>
          <linearGradient id="paper" x2=".85" y2="1">
            <stop stop-color="#effaff" stop-opacity=".3" />
            <stop offset="1" stop-color="#84d8ff" stop-opacity=".08" />
          </linearGradient>
          <g id="document" stroke-linejoin="round">
            <path d="M0 10Q0 0 10 0H86L116 30V146Q116 156 106 156H10Q0 156 0 146Z" fill="url(#paper)" stroke="#bceaff"/>
            <path d="M86 0V23Q86 30 93 30H116" fill="#d0efff" fill-opacity=".5" stroke="#bceaff"/>
            <path d="M18 29H55M18 46H76M18 61H95M18 76H82M18 113H96M18 128H64" stroke="#d8f3ff" stroke-width="4" stroke-linecap="round" opacity=".74"/>
            <rect x="14" y="87" width="88" height="15" rx="3" fill="#80ffe7" fill-opacity=".6"/>
          </g>
        </defs>
        <use href="#document" x="30" y="36"/>
        <use href="#document" x="264" y="17"/>
        <path d="M132 131H168Q180 131 180 119V71Q180 59 192 59H264M278 112H242Q230 112 230 124V150Q230 162 218 162H146" stroke="#88ffec" stroke-dasharray="5 5" stroke-width="2"/>
        <circle cx="205" cy="105" r="33" fill="#0c467a" stroke="#7be9e2" stroke-width="2"/>
        <path d="M189 105L200 116L222 94" stroke="#8ef4e4" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </header>
    <dl class="metrics">
      <div v-for="[key, label, icon] in metrics" :key="key">
        <el-icon :size="23"><component :is="icon" /></el-icon>
        <dt>{{ label }}</dt>
        <dd>{{ stats[key]?.toLocaleString() ?? '—' }}</dd>
      </div>
    </dl>
  </section>

  <section class="project-panel">
    <header class="project-toolbar">
      <h2>最新项目</h2>
      <el-button link type="primary" :icon="ArrowRight" @click="router.push({ name: 'projects' })">查看全部</el-button>
    </header>
    <ProjectTable compact :projects="projects" :loading="loading" :empty-text="failed ? '暂时无法加载项目' : '新建项目后即可上传招标文件和投标文件'">
      <template #empty>
        <el-button v-if="failed" @click="loadProjects">重新加载</el-button>
        <el-button v-else type="primary" @click="creating = true">新建项目</el-button>
      </template>
    </ProjectTable>
  </section>

  <ProjectCreateDialog v-model="creating" @created="openProject" />
</template>

<script setup>
import { ArrowRight, Clock, Document, Files, Finished, Plus } from '@element-plus/icons-vue'
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getProjects, getProjectStats } from '../api/projects'
import ProjectCreateDialog from '../components/ProjectCreateDialog.vue'
import ProjectTable from '../components/ProjectTable.vue'
import { buildProjectWorkbenchLocation } from '../utils/workbenchNavigation'

const router = useRouter()
const creating = ref(false)
const stats = ref({})
const projects = ref([])
const loading = ref(true)
const failed = ref(false)
const metrics = [
  ['project_count', '评标项目', Files],
  ['uploaded_files_count', '已上传文件', Document],
  ['completed_evaluations', '已完成评标', Finished],
  ['pending_tasks', '待处理任务', Clock]
]

function openProject(id) {
  router.push(id ? buildProjectWorkbenchLocation(id) : { name: 'projects' })
}

async function loadProjects() {
  loading.value = true
  failed.value = false
  try {
    projects.value = (await getProjects({ limit: 5 })).data.slice(0, 5)
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  loadProjects()
  try {
    stats.value = (await getProjectStats()).data || {}
  } catch {
    // Leave missing counts blank. The HTTP client already displays the error.
  }
})
</script>

<style scoped>
.overview { margin-bottom: 24px; box-shadow: var(--wb-shadow); border-radius: var(--wb-radius); overflow: hidden; }
.intro { position: relative; padding: 32px 36px; background: linear-gradient(108deg, #122b51, #214f9a 64%, #0d6c83); color: white; }
.intro::before {
  content: ''; position: absolute; inset: 0; pointer-events: none;
  background-image: linear-gradient(#ffffff12 1px, transparent 1px), linear-gradient(to right, #ffffff12 1px, transparent 1px);
  background-size: 32px 32px; mask-image: linear-gradient(90deg, transparent 40%, black);
}
.intro h1 { margin: 0; font-size: 30px; letter-spacing: 1px; }
.intro p { max-width: 58%; font-size: 15px; color: #dbeaff; line-height: 1.75; margin: 8px 0 22px; }
.intro .el-button { font-weight: 600; color: #163e85; border-color: transparent; }
.intro .browse { color: white; background: transparent; border-color: #ffffff70; }
.intro .browse:hover { background: #ffffff1c; }
.documents { position: absolute; top: 4%; right: 4%; width: 34%; height: 92%; }
.metrics { margin: 0; background: white; display: grid; grid-template-columns: repeat(4, 1fr); padding: 22px 0; }
.metrics div { display: grid; grid-template-columns: auto 1fr; align-items: center; column-gap: 16px; padding-left: 12%; }
.metrics div + div { border-left: 1px solid var(--wb-border); }
.metrics .el-icon { grid-row: span 2; padding: 12px; color: var(--wb-primary); background: var(--wb-primary-soft); border-radius: 12px; }
.metrics div:nth-child(3) .el-icon { color: #087f78; background: #e5f7f1; }
.metrics div:last-child .el-icon { color: #af6310; background: #fff4e2; }
.metrics dt { font-size: 13px; color: var(--wb-muted); }
.metrics dd { font-size: 26px; font-weight: 600; margin: 3px 0 0; }
@media (max-width: 800px) {
  .metrics { grid-template-columns: repeat(2, 1fr); row-gap: 18px; }
  .metrics div { column-gap: 10px; padding-left: 18px; }
  .metrics .el-icon { padding: 7px; }
  .metrics dd { font-size: 22px; }
}
@media (max-width: 640px) {
  .intro { padding: 22px 18px; }
  .intro h1 { font-size: 24px; }
  .intro p { max-width: none; font-size: 14px; }
  .intro .el-button { padding: 0 12px; }
  .documents { display: none; }
}
</style>
