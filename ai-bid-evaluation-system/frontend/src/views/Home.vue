<template>
  <header class="overview">
    <div>
      <h1>项目总览</h1>
      <p>按创建时间展示每类最新的 5 个项目。</p>
    </div>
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
    <el-button size="large" @click="router.push({ name: 'projects' })">
      项目管理 <el-icon class="el-icon--right"><ArrowRight /></el-icon>
    </el-button>
  </header>

  <section v-for="group in groups" :key="group.type" class="project-panel recent" :class="group.type">
    <header class="project-toolbar">
      <h2>
        <el-icon><component :is="group.type === 'evaluation' ? Finished : Switch" /></el-icon>
        {{ group.title }}
        <small v-if="stats[group.type + '_projects'] != null">共 {{ stats[group.type + '_projects'] }} 个</small>
      </h2>
      <span v-if="group.type === 'comparison'" class="note">投标文件包含我方和中标方标书</span>
    </header>
    <ProjectTable compact :projects="group.projects" :loading="group.loading"
      :empty-text="group.failed ? '暂时无法加载项目' : '暂无' + group.label + '项目，请前往项目管理创建'">
      <template #empty>
        <el-button v-if="group.failed" @click="loadProjects(group)">重新加载</el-button>
      </template>
    </ProjectTable>
  </section>
</template>

<script setup>
import { ArrowRight, Finished, Switch } from '@element-plus/icons-vue'
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { getProjects, getProjectStats } from '../api/projects'
import ProjectTable from '../components/ProjectTable.vue'

const router = useRouter()
const stats = ref({})
const groups = reactive([
  { type: 'evaluation', title: '最新评标项目', label: '评标', projects: [], loading: true },
  { type: 'comparison', title: '最新对标项目', label: '对标', projects: [], loading: true }
])

async function loadProjects(group) {
  group.loading = true
  group.failed = false
  try {
    const { data } = await getProjects({
      project_type: group.type, limit: 5, include_legacy: false, include_file_counts: true
    })
    group.projects = data
  } catch {
    group.failed = true
  } finally {
    group.loading = false
  }
}

onMounted(async () => {
  groups.forEach(loadProjects)
  try {
    stats.value = (await getProjectStats()).data || {}
  } catch {
    // Keep the lists usable even if totals are unavailable.
  }
})
</script>

<style scoped>
.overview {
  position: relative; isolation: isolate; display: flex; align-items: center; justify-content: space-between;
  overflow: hidden; padding: 26px 32px; border-radius: var(--wb-radius); color: white;
  background: linear-gradient(112deg, #132d52, #1a498e 61%, #0d657c);
}
.overview::before {
  content: ''; position: absolute; inset: 0; pointer-events: none;
  background-image: linear-gradient(#ffffff0f 1px, transparent 1px), linear-gradient(to right, #ffffff0f 1px, transparent 1px);
  background-size: 28px 28px; mask-image: linear-gradient(90deg, transparent 20%, black);
}
h1 { margin: 0; font-size: 25px; letter-spacing: .04em; }
p { margin: 7px 0 0; color: #d2e3fa; font-size: 14px; }
.documents { position: absolute; z-index: -1; right: 20%; width: 26%; height: 95%; }
.overview .el-button { font-weight: 600; color: #163e85; border: none; }
.recent { margin-top: 20px; }
.comparison { --wb-primary: #08766f; --wb-primary-soft: #e5f7f1; }
h2 { display: flex; align-items: center; gap: 9px; }
h2 .el-icon { color: var(--wb-primary); font-size: 21px; }
small { font-size: 13px; font-weight: 500; margin-left: 2px; }
small, .note { color: var(--wb-muted); }
.note { font-size: 13px; }
@media (max-width: 700px) {
  .overview { padding: 20px 16px; }
  h1 { font-size: 21px; }
  p, .documents { display: none; }
  .project-toolbar { padding: 15px; gap: 6px; }
  .note { flex-basis: 100%; }
}
</style>
