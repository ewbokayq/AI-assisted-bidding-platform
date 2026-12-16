<template>
  <section class="home-page">
    <!-- Hero -->
    <div class="hero-section">
      <div class="hero-left">
        <p class="hero-badge">智能评标平台</p>
        <h1>AI辅助评标系统</h1>
        <p class="hero-subtitle">
          基于文档解析、向量检索、Reranker精排与大模型评分的智能评标辅助平台
        </p>
        <div class="hero-actions">
          <el-button type="primary" size="large" @click="$router.push({ name: 'projects' })">
            进入项目管理
          </el-button>
          <el-button size="large" class="hero-btn-outline" @click="openCreateDialog">
            新建评标项目
          </el-button>
        </div>
      </div>
      <div class="hero-right">
        <div class="hero-panel">
          <div class="panel-header">
            <span class="panel-dot panel-dot--blue" />
            <span class="panel-dot panel-dot--cyan" />
            <span class="panel-dot panel-dot--green" />
            <span class="panel-title">评标流程引擎</span>
          </div>
          <div class="panel-flow">
            <div v-for="(step, idx) in panelSteps" :key="step" class="panel-step">
              <div class="panel-step-icon">{{ idx + 1 }}</div>
              <span>{{ step }}</span>
            </div>
          </div>
          <div class="panel-stats">
            <div class="panel-stat">
              <span class="panel-stat-value">{{ stats.project_count }}</span>
              <span class="panel-stat-label">项目</span>
            </div>
            <div class="panel-stat">
              <span class="panel-stat-value">{{ stats.uploaded_files_count }}</span>
              <span class="panel-stat-label">文件</span>
            </div>
            <div class="panel-stat">
              <span class="panel-stat-value">{{ stats.completed_evaluations }}</span>
              <span class="panel-stat-label">已完成</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Stats -->
    <div class="stats-row">
      <div v-for="item in statCards" :key="item.label" class="stat-card">
        <div class="stat-icon" :style="{ background: item.bg }">
          <component :is="item.icon" />
        </div>
        <div class="stat-info">
          <span class="stat-value">{{ item.value }}</span>
          <span class="stat-label">{{ item.label }}</span>
        </div>
      </div>
    </div>

    <!-- Capabilities -->
    <div class="section-header">
      <h2>核心能力</h2>
      <p>覆盖评标全流程的智能化能力矩阵</p>
    </div>
    <div class="capability-grid">
      <div v-for="cap in capabilities" :key="cap.title" class="capability-card">
        <div class="capability-icon" :style="{ background: cap.bg }">
          <component :is="cap.icon" />
        </div>
        <h3>{{ cap.title }}</h3>
        <p>{{ cap.desc }}</p>
      </div>
    </div>

    <!-- Process -->
    <div class="section-header">
      <h2>评标流程</h2>
      <p>从文件上传到报告导出的一站式智能评标链路</p>
    </div>
    <div class="process-track">
      <template v-for="(step, idx) in processSteps" :key="step">
        <div class="process-step">
          <div class="process-num">{{ idx + 1 }}</div>
          <span class="process-label">{{ step }}</span>
        </div>
        <div v-if="idx < processSteps.length - 1" class="process-arrow">→</div>
      </template>
    </div>

    <!-- CTA -->
    <div class="cta-section">
      <div class="cta-content">
        <h2>开始您的智能评标之旅</h2>
        <p>创建评标项目，上传招投标文件，体验 AI 辅助评标全流程</p>
      </div>
      <div class="cta-actions">
        <el-button type="primary" size="large" @click="$router.push({ name: 'projects' })">
          进入项目管理
        </el-button>
        <el-button size="large" @click="openCreateDialog">新建评标项目</el-button>
      </div>
    </div>

    <!-- Create dialog -->
    <el-dialog v-model="dialogVisible" title="新建评标项目" width="520px">
      <el-form ref="formRef" :model="form" :rules="rules" label-width="92px">
        <el-form-item label="项目名称" prop="project_name">
          <el-input v-model="form.project_name" placeholder="请输入项目名称" />
        </el-form-item>
        <el-form-item label="招标单位" prop="tender_unit">
          <el-input v-model="form.tender_unit" placeholder="请输入招标单位" />
        </el-form-item>
        <el-form-item label="备注" prop="remark">
          <el-input v-model="form.remark" type="textarea" :rows="3" placeholder="可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitProject">保存</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { ElMessage } from 'element-plus'
import {
  DataAnalysis,
  Document,
  Files,
  Finished,
  List,
  Search,
  Setting
} from '@element-plus/icons-vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import { createProject, getProjectStats } from '../api/projects'
import { buildProjectWorkbenchLocation, rememberLastProjectId } from '../utils/workbenchNavigation'

const router = useRouter()
const dialogVisible = ref(false)
const submitting = ref(false)
const formRef = ref()

const stats = ref({
  project_count: 0,
  uploaded_files_count: 0,
  completed_evaluations: 0,
  pending_tasks: 0
})

const form = reactive({
  project_name: '',
  tender_unit: '',
  remark: ''
})

const rules = {
  project_name: [{ required: true, message: '请输入项目名称', trigger: 'blur' }],
  tender_unit: [{ required: true, message: '请输入招标单位', trigger: 'blur' }]
}

const panelSteps = ['文档解析', '大纲确认', '证据检索', 'AI评分']

const capabilities = [
  {
    title: '招投标文件解析',
    desc: '支持 PDF、Word 等格式，自动提取正文、表格与章节结构',
    icon: Document,
    bg: 'linear-gradient(135deg, #3b82f6, #1d4ed8)'
  },
  {
    title: '评分规则提取',
    desc: '从招标文件中智能提取评分项与评分标准，构建规则树',
    icon: List,
    bg: 'linear-gradient(135deg, #06b6d4, #0891b2)'
  },
  {
    title: '智能证据检索',
    desc: '向量检索 + Reranker 精排，精准定位投标文件中的评分证据',
    icon: Search,
    bg: 'linear-gradient(135deg, #8b5cf6, #6d28d9)'
  },
  {
    title: 'AI辅助评分与报告生成',
    desc: '大模型智能评分，自动生成 Excel 评分表与 Word 评标报告',
    icon: DataAnalysis,
    bg: 'linear-gradient(135deg, #10b981, #059669)'
  }
]

const processSteps = [
  '上传文件',
  '文档解析',
  '大纲确认',
  '生成切片',
  '证据检索',
  'AI评分',
  '报告导出'
]

const statCards = computed(() => [
  {
    label: '项目数量',
    value: stats.value.project_count,
    icon: Files,
    bg: 'linear-gradient(135deg, #dbeafe, #bfdbfe)'
  },
  {
    label: '已上传文件',
    value: stats.value.uploaded_files_count,
    icon: Document,
    bg: 'linear-gradient(135deg, #cffafe, #a5f3fc)'
  },
  {
    label: '已完成评标',
    value: stats.value.completed_evaluations,
    icon: Finished,
    bg: 'linear-gradient(135deg, #d1fae5, #a7f3d0)'
  },
  {
    label: '待处理任务',
    value: stats.value.pending_tasks,
    icon: Setting,
    bg: 'linear-gradient(135deg, #fef3c7, #fde68a)'
  }
])

const fetchStats = async () => {
  try {
    const result = await getProjectStats()
    if (result.data) {
      stats.value = result.data
    }
  } catch {
    /* stats are optional on homepage */
  }
}

const openCreateDialog = () => {
  dialogVisible.value = true
}

const resetForm = () => {
  form.project_name = ''
  form.tender_unit = ''
  form.remark = ''
  formRef.value?.clearValidate()
}

const submitProject = async () => {
  await formRef.value.validate()
  submitting.value = true
  try {
    const result = await createProject({ ...form })
    ElMessage.success('项目创建成功')
    dialogVisible.value = false
    resetForm()
    await fetchStats()
    const projectId = result.data?.id
    if (projectId) {
      rememberLastProjectId(projectId)
      router.push(buildProjectWorkbenchLocation(projectId, 'info'))
    } else {
      router.push({ name: 'projects' })
    }
  } finally {
    submitting.value = false
  }
}

onMounted(fetchStats)
</script>

<style scoped>
.home-page {
  display: flex;
  flex-direction: column;
  gap: 40px;
  padding-bottom: 20px;
}

/* Hero */
.hero-section {
  display: grid;
  grid-template-columns: 1fr 380px;
  gap: 32px;
  align-items: center;
  padding: 48px 44px;
  border-radius: 20px;
  background: linear-gradient(135deg, #0f172a 0%, #1e3a5f 50%, #0c4a6e 100%);
  color: #ffffff;
  box-shadow: 0 8px 32px rgba(15, 23, 42, 0.18);
  position: relative;
  overflow: hidden;
}

.hero-section::before {
  content: '';
  position: absolute;
  top: -60%;
  right: -10%;
  width: 500px;
  height: 500px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(59, 130, 246, 0.15) 0%, transparent 70%);
  pointer-events: none;
}

.hero-badge {
  display: inline-block;
  margin: 0 0 16px;
  padding: 4px 14px;
  border-radius: 20px;
  background: rgba(59, 130, 246, 0.2);
  border: 1px solid rgba(96, 165, 250, 0.3);
  font-size: 13px;
  color: #93c5fd;
  letter-spacing: 0.5px;
}

.hero-left h1 {
  margin: 0 0 16px;
  font-size: 40px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.5px;
}

.hero-subtitle {
  margin: 0 0 32px;
  max-width: 520px;
  font-size: 16px;
  line-height: 1.8;
  color: #94a3b8;
}

.hero-actions {
  display: flex;
  gap: 12px;
}

.hero-btn-outline {
  background: transparent !important;
  border-color: rgba(148, 163, 184, 0.5) !important;
  color: #e2e8f0 !important;
}

.hero-btn-outline:hover {
  border-color: #60a5fa !important;
  color: #ffffff !important;
}

/* Hero panel */
.hero-panel {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 16px;
  padding: 24px;
  backdrop-filter: blur(12px);
}

.panel-header {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 20px;
}

.panel-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.panel-dot--blue { background: #3b82f6; }
.panel-dot--cyan { background: #06b6d4; }
.panel-dot--green { background: #10b981; }

.panel-title {
  margin-left: 8px;
  font-size: 13px;
  color: #94a3b8;
}

.panel-flow {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 24px;
}

.panel-step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  font-size: 14px;
  color: #cbd5e1;
}

.panel-step-icon {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
}

.panel-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}

.panel-stat {
  text-align: center;
  padding: 12px 8px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
}

.panel-stat-value {
  display: block;
  font-size: 22px;
  font-weight: 700;
  color: #ffffff;
}

.panel-stat-label {
  font-size: 12px;
  color: #64748b;
}

/* Stats row */
.stats-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 20px;
}

.stat-card {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 22px 24px;
  border-radius: 16px;
  background: #ffffff;
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.06);
  border: 1px solid #f1f5f9;
}

.stat-icon {
  width: 48px;
  height: 48px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  color: #1e40af;
}

.stat-value {
  display: block;
  font-size: 28px;
  font-weight: 700;
  color: #0f172a;
  line-height: 1.2;
}

.stat-label {
  font-size: 13px;
  color: #64748b;
}

/* Section headers */
.section-header {
  text-align: center;
}

.section-header h2 {
  margin: 0 0 8px;
  font-size: 24px;
  font-weight: 700;
  color: #0f172a;
}

.section-header p {
  margin: 0;
  font-size: 15px;
  color: #64748b;
}

/* Capabilities */
.capability-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 20px;
}

.capability-card {
  padding: 28px 24px;
  border-radius: 16px;
  background: #ffffff;
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.06);
  border: 1px solid #f1f5f9;
  transition: transform 0.2s, box-shadow 0.2s;
}

.capability-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.1);
}

.capability-icon {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  color: #ffffff;
  margin-bottom: 16px;
}

.capability-card h3 {
  margin: 0 0 10px;
  font-size: 16px;
  font-weight: 600;
  color: #0f172a;
}

.capability-card p {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: #64748b;
}

/* Process */
.process-track {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0;
  padding: 32px 24px;
  border-radius: 16px;
  background: #ffffff;
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.06);
  border: 1px solid #f1f5f9;
  flex-wrap: wrap;
}

.process-step {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  min-width: 80px;
}

.process-num {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: linear-gradient(135deg, #3b82f6, #2563eb);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  font-weight: 700;
}

.process-label {
  font-size: 13px;
  color: #334155;
  font-weight: 500;
  white-space: nowrap;
}

.process-arrow {
  color: #cbd5e1;
  font-size: 18px;
  padding: 0 6px;
  margin-bottom: 22px;
}

/* CTA */
.cta-section {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 36px 44px;
  border-radius: 16px;
  background: linear-gradient(135deg, #eff6ff, #f0f9ff);
  border: 1px solid #dbeafe;
}

.cta-content h2 {
  margin: 0 0 8px;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.cta-content p {
  margin: 0;
  font-size: 14px;
  color: #64748b;
}

.cta-actions {
  display: flex;
  gap: 12px;
  flex-shrink: 0;
}

@media (max-width: 1100px) {
  .hero-section {
    grid-template-columns: 1fr;
  }

  .stats-row,
  .capability-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 640px) {
  .stats-row,
  .capability-grid {
    grid-template-columns: 1fr;
  }

  .cta-section {
    flex-direction: column;
    gap: 20px;
    text-align: center;
  }

  .hero-actions,
  .cta-actions {
    flex-direction: column;
    width: 100%;
  }
}
</style>
