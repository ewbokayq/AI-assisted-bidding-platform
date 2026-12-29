<template>
  <WorkbenchTabInfo v-show="wb.activeTab === 'info'" />
  <WorkbenchTabEvaluation v-show="wb.activeTab === 'evaluation'" />
  <WorkbenchTabResults v-show="wb.activeTab === 'results'" />
  <WorkbenchTabReport v-show="wb.activeTab === 'report'" />
  <WorkbenchDialogs />
</template>

<script setup>
import { provide, reactive, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import WorkbenchDialogs from '../components/workbench/WorkbenchDialogs.vue'
import WorkbenchTabEvaluation from '../components/workbench/WorkbenchTabEvaluation.vue'
import WorkbenchTabInfo from '../components/workbench/WorkbenchTabInfo.vue'
import WorkbenchTabReport from '../components/workbench/WorkbenchTabReport.vue'
import WorkbenchTabResults from '../components/workbench/WorkbenchTabResults.vue'
import { useProjectWorkbench } from '../composables/useProjectWorkbench'
import { HISTORY_RUN_QUERY_KEY, readHistoryRunIdFromQuery } from '../utils/workbenchNavigation'

const props = defineProps({ projectId: { type: Number, required: true } })
const route = useRoute()
const router = useRouter()
const wb = reactive(useProjectWorkbench(props.projectId, { initialTab: route.query.tab }))
provide('wb', wb)

watch(() => route.query.tab, tab => {
  if (route.name === 'project-detail' && Number(route.params.id) === props.projectId) wb.activeTab = tab
})
watch(() => route.query[HISTORY_RUN_QUERY_KEY], async () => {
  const id = readHistoryRunIdFromQuery(route.query)
  if (id && Number(wb.viewHistoryRunId) !== id) {
    await wb.selectHistoryRun(id, { force: true, reason: 'url_history_run' })
  }
}, { immediate: true })

// Keep links to a specific evaluation shareable, including changes from dialogs.
watch([() => wb.activeTab, () => wb.viewHistoryRunId], ([tab, id]) => {
  if (route.name !== 'project-detail' || Number(route.params.id) !== props.projectId) return
  if (tab === route.query.tab && (Number(id) || null) === readHistoryRunIdFromQuery(route.query)) return
  const query = { ...route.query, tab, [HISTORY_RUN_QUERY_KEY]: id ? String(id) : undefined }
  router.replace({ query })
})
</script>
