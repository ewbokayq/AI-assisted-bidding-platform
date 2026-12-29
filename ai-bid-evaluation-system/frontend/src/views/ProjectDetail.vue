<template>
  <section class="workbench">
    <div v-if="loadError" class="workbench-error">
      <el-result icon="warning" :title="loadError" sub-title="请返回项目管理重新选择项目">
        <template #extra>
          <el-button type="primary" @click="goProjectManagement">返回项目管理</el-button>
        </template>
      </el-result>
    </div>

    <template v-else>
      <div class="workbench-top">
        <el-tabs v-model="wb.activeTab" class="workbench-tabs" @tab-change="onTabChange">
          <el-tab-pane label="项目信息" name="info">
            <WorkbenchTabInfo />
          </el-tab-pane>
          <el-tab-pane label="一键AI评标" name="evaluation">
            <WorkbenchTabEvaluation />
          </el-tab-pane>
          <el-tab-pane label="评分结果预览" name="results">
            <WorkbenchTabResults />
          </el-tab-pane>
          <el-tab-pane label="AI 对标" name="compare" lazy>
            <WorkbenchComparison />
          </el-tab-pane>
          <el-tab-pane label="评标报告" name="report">
            <WorkbenchTabReport />
          </el-tab-pane>
        </el-tabs>
      </div>

      <WorkbenchDialogs />
    </template>
  </section>
</template>

<script setup>
import { nextTick, onMounted, provide, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import WorkbenchComparison from '../components/workbench/WorkbenchComparison.vue'
import WorkbenchDialogs from '../components/workbench/WorkbenchDialogs.vue'
import WorkbenchTabEvaluation from '../components/workbench/WorkbenchTabEvaluation.vue'
import WorkbenchTabInfo from '../components/workbench/WorkbenchTabInfo.vue'
import WorkbenchTabReport from '../components/workbench/WorkbenchTabReport.vue'
import WorkbenchTabResults from '../components/workbench/WorkbenchTabResults.vue'
import { useProjectWorkbench } from '../composables/useProjectWorkbench'
import {
  HISTORY_RUN_QUERY_KEY,
  normalizeWorkbenchTab,
  readHistoryRunIdFromQuery,
  rememberLastProjectId
} from '../utils/workbenchNavigation'

import '../styles/workbench.css'

const route = useRoute()
const router = useRouter()
const loadError = ref('')
let syncingTabFromRoute = false

const initialTab = normalizeWorkbenchTab(route.query.tab)
const wb = reactive(
  useProjectWorkbench(route.params.id, {
    initialTab,
    onProjectLoadError: (message) => {
      loadError.value = message || '项目不存在或无权访问'
    }
  })
)

const goProjectManagement = () => {
  router.push({ name: 'projects' })
}

const syncTabToRoute = (tab) => {
  const normalized = normalizeWorkbenchTab(tab)
  const historyRunId = Number(wb.viewHistoryRunId || 0) || null
  const currentRun = readHistoryRunIdFromQuery(route.query)
  const tabSame = String(route.query.tab || '') === normalized
  const runSame = (currentRun || null) === (historyRunId || null)
  if (tabSame && runSame) return
  const query = { ...route.query, tab: normalized }
  if (historyRunId) query[HISTORY_RUN_QUERY_KEY] = String(historyRunId)
  else delete query[HISTORY_RUN_QUERY_KEY]
  router.replace({
    name: 'project-detail',
    params: { id: route.params.id },
    query
  })
}

const onTabChange = (tabName) => {
  const normalized = normalizeWorkbenchTab(tabName)
  if (wb.activeTab !== normalized) {
    wb.activeTab = normalized
  }
  syncTabToRoute(normalized)
}

watch(
  () => wb.activeTab,
  (tab) => {
    if (syncingTabFromRoute) return
    const normalized = normalizeWorkbenchTab(tab)
    if (normalized !== tab) {
      wb.activeTab = normalized
      return
    }
    syncTabToRoute(normalized)
  }
)

watch(
  () => wb.viewHistoryRunId,
  () => {
    if (syncingTabFromRoute) return
    syncTabToRoute(wb.activeTab)
  }
)

watch(
  () => route.query.tab,
  async (tab) => {
    const normalized = normalizeWorkbenchTab(tab)
    if (wb.activeTab === normalized) return
    syncingTabFromRoute = true
    wb.activeTab = normalized
    await nextTick()
    syncingTabFromRoute = false
  }
)

watch(
  () => route.query[HISTORY_RUN_QUERY_KEY],
  async (value) => {
    const runId = readHistoryRunIdFromQuery({ [HISTORY_RUN_QUERY_KEY]: value })
    if (!runId) return
    if (Number(wb.viewHistoryRunId || 0) === Number(runId)) return
    if (typeof wb.selectHistoryRun === 'function') {
      await wb.selectHistoryRun(runId, { force: true, skipConfigSync: false, reason: 'url_history_run' })
    }
  }
)

onMounted(async () => {
  rememberLastProjectId(route.params.id)
  const normalized = normalizeWorkbenchTab(route.query.tab)
  if (wb.activeTab !== normalized) {
    wb.activeTab = normalized
  }
  syncTabToRoute(normalized)
  const runId = readHistoryRunIdFromQuery(route.query)
  if (runId && typeof wb.selectHistoryRun === 'function') {
    await wb.selectHistoryRun(runId, { force: true, reason: 'url_history_run' })
  }
})

provide('wb', wb)
</script>

<style scoped>
.workbench-error {
  min-height: 60vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #fff;
}
</style>
