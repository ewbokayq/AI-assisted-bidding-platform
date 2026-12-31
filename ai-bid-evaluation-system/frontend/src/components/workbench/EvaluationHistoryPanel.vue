<template>
  <el-card shadow="never" class="workbench-card history-panel" v-loading="!!wb?.evaluationHistoryLoading">
    <template #header>
      <div class="history-header">
        <span>历史评标组合</span>
        <div class="header-actions">
          <el-tag
            v-if="(wb?.activeRunningRunIds || []).length"
            size="small"
            type="warning"
            effect="plain"
          >
            {{ (wb.activeRunningRunIds || []).length }} 个后台任务
          </el-tag>
          <el-checkbox v-model="wb.showAllHistory" @change="refresh">显示全部执行</el-checkbox>
          <el-button link type="primary" :loading="!!wb?.evaluationHistoryLoading" @click="refresh">
            刷新
          </el-button>
        </div>
      </div>
    </template>

    <el-alert
      v-if="wb?.evaluationHistoryError"
      :title="wb.evaluationHistoryError"
      type="warning"
      show-icon
      :closable="false"
      class="history-alert"
    />

    <el-empty
      v-if="!groups.length && !wb?.evaluationHistoryLoading"
      description="暂无评标执行记录。接受任务后将立即出现在此。"
    />

    <div v-else class="history-groups">
      <div
        v-for="group in groups"
        :key="group.file_combo_key || group.file_combo_no"
        class="history-group"
        :class="{ 'has-selected': isGroupSelected(group) }"
      >
        <button type="button" class="group-header" @click="toggleGroup(group)">
          <span class="group-chevron">{{ isExpanded(group) ? '▼' : '▶' }}</span>
          <div class="group-main">
            <div class="group-title-row">
              <span class="group-title">
                {{ group.title || `历史评标组合 #${String(group.file_combo_no).padStart(3, '0')}` }}
              </span>
              <span class="group-config-count">
                {{ group.model_config_count ?? (group.runs || []).length }}种模型配置
              </span>
            </div>

            <div class="file-line">
              <span class="file-tag tender-tag">招标</span>
              <span class="file-names" :title="fullNamesTitle(group.tender_filenames)">
                {{ compactFileLine(group.tender_filenames) }}
              </span>
              <button
                v-if="(group.tender_filenames || []).length > COMPACT_FILE_LIMIT"
                type="button"
                class="more-files-btn"
                @click.stop="toggleFilePopover(groupKey(group), 'tender')"
              >
                {{ isFilePopoverOpen(groupKey(group), 'tender') ? '收起' : `全部${(group.tender_filenames || []).length}个` }}
              </button>
            </div>
            <div
              v-if="isFilePopoverOpen(groupKey(group), 'tender')"
              class="file-popover"
              @click.stop
            >
              <div
                v-for="(name, index) in group.tender_filenames || []"
                :key="`t-full-${index}`"
                class="file-popover-item"
                :title="name"
              >
                {{ name }}
              </div>
            </div>

            <div class="file-line">
              <span class="file-tag bid-tag">投标</span>
              <span class="file-names" :title="fullNamesTitle(group.bid_filenames)">
                {{ compactFileLine(group.bid_filenames) }}
              </span>
              <button
                v-if="(group.bid_filenames || []).length > COMPACT_FILE_LIMIT"
                type="button"
                class="more-files-btn"
                @click.stop="toggleFilePopover(groupKey(group), 'bid')"
              >
                {{ isFilePopoverOpen(groupKey(group), 'bid') ? '收起' : `全部${(group.bid_filenames || []).length}个` }}
              </button>
            </div>
            <div
              v-if="isFilePopoverOpen(groupKey(group), 'bid')"
              class="file-popover"
              @click.stop
            >
              <div
                v-for="(name, index) in group.bid_filenames || []"
                :key="`b-full-${index}`"
                class="file-popover-item"
                :title="name"
              >
                {{ name }}
              </div>
            </div>
          </div>
        </button>

        <div v-if="isExpanded(group)" class="group-body">
          <div class="run-list">
            <div
              v-for="run in group.runs || []"
              :key="run.history_run_id"
              class="history-run-block"
            >
              <button
                type="button"
                class="history-run-card"
                :class="{
                  'is-selected': isRunSelected(run),
                  'is-active': !!run.is_active
                }"
                @click="select(run.history_run_id)"
              >
              <div class="card-top">
                <div class="card-title">
                  <span class="check" aria-hidden="true">
                    {{ isRunSelected(run) ? '☑' : '☐' }}
                  </span>
                  {{ run.title || displayModel(run.models?.llm) }}
                </div>
                  <el-tag size="small" :type="statusTagType(run.status)">
                    {{ statusText(run) }}
                  </el-tag>
                </div>
                <div v-if="run.phase_message || run.current_step_name" class="card-meta phase">
                  {{ run.phase_message || run.current_step_name }}
                  <template v-if="run.progress_percent != null">
                    · {{ Number(run.progress_percent) || 0 }}%
                  </template>
                </div>
                <div class="card-meta">
                  提交时间 {{ formatTime(run.started_at) }}
                  <template v-if="run.finished_at"> · 结束：{{ formatTime(run.finished_at) }}</template>
                  <template v-else-if="run.status === 'queued'"> · 排队中</template>
                  <template v-else-if="run.is_active"> · 进行中</template>
                </div>
                <div v-if="run.error_message" class="card-meta error">
                  失败：{{ run.error_step_key ? `${run.error_step_key} · ` : '' }}{{ run.error_message }}
                </div>
                <div class="card-meta">
                  执行编号：{{ run.execution_title || `执行#${String(run.display_no).padStart(3, '0')}` }}
                  <template v-if="run.same_config_execution_count > 1">
                    · 同一模型配置已执行 {{ run.same_config_execution_count }} 次
                  </template>
                </div>
                <div class="card-meta">
                  模型：LLM {{ displayModel(run.models?.llm) }}
                  ｜解析 {{ displayModel(run.models?.document_parse) }}
                  ｜Embedding {{ displayModel(run.models?.embedding) }}
                  ｜Reranker {{ displayModel(run.models?.reranker) }}
                </div>
                <div class="card-scores">
                  <span
                    v-for="score in run.aspect_scores || []"
                    :key="score.tender_file_id"
                    class="score-chip"
                  >
                    {{ score.name }}：
                    <template v-if="score.status === 'ready'">
                      {{ formatScore(score.suggested_score) }}
                      <template v-if="score.max_score != null">
                        / {{ formatScore(score.max_score) }}分
                      </template>
                    </template>
                    <template v-else>未完成</template>
                  </span>
                </div>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </el-card>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'

import { normalizeModelDisplayName } from '../../utils/modelDisplay'

const COMPACT_FILE_LIMIT = 2

const wb = inject('wb', null)
const expandedKeys = ref(new Set())
const filePopoverKeys = ref(new Set())
const userCollapsedKeys = ref(new Set())

const groups = computed(() => wb?.evaluationHistoryGroups || [])
const selectedId = computed(() => {
  const raw = wb?.selectedHistoryRunId
  if (raw == null || raw === '') return null
  const num = Number(raw)
  return Number.isFinite(num) ? num : null
})

function isRunSelected(run) {
  const id = selectedId.value
  if (id == null || !run) return false
  return Number(run.history_run_id) === id
}

function groupKey(group) {
  return String(group?.file_combo_key || group?.file_combo_no || '')
}

function filePopoverKey(groupKeyValue, section) {
  return `${groupKeyValue}:${section}`
}

function isExpanded(group) {
  return expandedKeys.value.has(groupKey(group))
}

function isFilePopoverOpen(groupKeyValue, section) {
  return filePopoverKeys.value.has(filePopoverKey(groupKeyValue, section))
}

function isGroupSelected(group) {
  const id = selectedId.value
  if (id == null) return false
  return (group.runs || []).some((run) => Number(run.history_run_id) === id)
}

function compactFileLine(names) {
  const list = (names || []).filter(Boolean)
  if (!list.length) return '—'
  if (list.length <= COMPACT_FILE_LIMIT) return list.join('；')
  return `${list.slice(0, COMPACT_FILE_LIMIT).join('；')} 等${list.length}个`
}

function fullNamesTitle(names) {
  const list = (names || []).filter(Boolean)
  return list.length ? list.join('\n') : ''
}

function ensureSelectedGroupExpanded() {
  const id = selectedId.value
  if (!id) return
  const group = groups.value.find((item) =>
    (item.runs || []).some((run) => Number(run.history_run_id) === Number(id))
  )
  if (!group) return
  const key = groupKey(group)
  if (userCollapsedKeys.value.has(key)) return
  const next = new Set(expandedKeys.value)
  next.add(key)
  expandedKeys.value = next
}

watch(
  [groups, selectedId],
  () => {
    ensureSelectedGroupExpanded()
    if (!expandedKeys.value.size && groups.value.length && !selectedId.value) {
      expandedKeys.value = new Set([groupKey(groups.value[0])])
    }
  },
  { immediate: true, deep: true }
)

function displayModel(name) {
  return normalizeModelDisplayName(name) || '—'
}

function refresh() {
  wb?.loadEvaluationHistory?.({ silent: false })
}

function select(historyRunId) {
  wb?.selectHistoryRun?.(historyRunId)
}

function toggleGroup(group) {
  const key = groupKey(group)
  const next = new Set(expandedKeys.value)
  if (next.has(key)) {
    next.delete(key)
    userCollapsedKeys.value = new Set([...userCollapsedKeys.value, key])
  } else {
    next.add(key)
    const collapsed = new Set(userCollapsedKeys.value)
    collapsed.delete(key)
    userCollapsedKeys.value = collapsed
  }
  expandedKeys.value = next
}

function toggleFilePopover(groupKeyValue, section) {
  const key = filePopoverKey(groupKeyValue, section)
  const next = new Set(filePopoverKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  filePopoverKeys.value = next
}

function formatTime(value) {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 19)
}

function formatScore(value) {
  if (value == null || value === '') return '—'
  const num = Number(value)
  if (Number.isNaN(num)) return String(value)
  return Number.isInteger(num) ? String(num) : num.toFixed(2).replace(/\.?0+$/, '')
}

function statusText(run) {
  if (run?.status_label) return run.status_label
  const status = run?.status || run
  if (status === 'queued') return '等待执行'
  if (status === 'running') return '正在执行'
  if (status === 'awaiting_confirmation') return '等待确认'
  if (status === 'interrupted') return '已中断'
  if (status === 'partial_failed') return '部分失败'
  if (status === 'failed') return '执行失败'
  if (status === 'cancelled') return '已取消'
  if (status === 'completed') return '已完成'
  return status || '已完成'
}

function statusTagType(status) {
  if (status === 'running' || status === 'queued') return 'warning'
  if (status === 'awaiting_confirmation') return 'warning'
  if (status === 'completed') return 'success'
  if (status === 'partial_failed') return 'warning'
  if (status === 'failed' || status === 'interrupted' || status === 'cancelled') return 'danger'
  return 'info'
}
</script>

<style scoped>
.history-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.history-alert {
  margin-bottom: 10px;
}

.history-groups {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.history-group {
  border: 1px solid #e5e5ea;
  border-radius: 10px;
  background: #fff;
  overflow: hidden;
}

.history-group.has-selected {
  border-color: #9ec1ff;
}

.group-header {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  text-align: left;
  border: 0;
  background: #fafafa;
  padding: 8px 10px;
  cursor: pointer;
}

.group-chevron {
  color: #86868b;
  margin-top: 3px;
  font-size: 10px;
  width: 10px;
  flex: 0 0 auto;
  line-height: 1.2;
}

.group-main {
  flex: 1;
  min-width: 0;
}

.group-title-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.group-title {
  font-weight: 700;
  color: #1d1d1f;
  font-size: 13px;
  line-height: 1.25;
}

.group-config-count {
  flex: 0 0 auto;
  font-size: 11px;
  color: #86868b;
  line-height: 1.25;
  white-space: nowrap;
}

.file-line {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  min-width: 0;
  line-height: 1.35;
}

.file-line + .file-line {
  margin-top: 3px;
}

.file-tag {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 32px;
  height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  margin-top: 1px;
}

.tender-tag {
  color: #0b5fff;
  background: #e8f0ff;
}

.bid-tag {
  color: #0f7b3a;
  background: #e8f7ee;
}

.file-names {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  font-weight: 650;
  color: #1d1d1f;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  word-break: break-all;
}

.more-files-btn {
  flex: 0 0 auto;
  border: 0;
  background: transparent;
  color: #0071e3;
  font-size: 11px;
  padding: 0;
  cursor: pointer;
  line-height: 1.35;
  white-space: nowrap;
}

.file-popover {
  margin: 4px 0 2px 38px;
  padding: 4px 6px;
  background: #fff;
  border: 1px solid #e5e5ea;
  border-radius: 6px;
}

.file-popover-item {
  font-size: 12px;
  color: #1d1d1f;
  font-weight: 600;
  line-height: 1.4;
  word-break: break-all;
}

.file-popover-item + .file-popover-item {
  margin-top: 2px;
}

.group-body {
  padding: 0 10px 8px;
  border-top: 1px solid #efeff4;
}

.run-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}

.history-run-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.history-run-card {
  text-align: left;
  border: 1px solid #e5e5ea;
  background: #fff;
  border-radius: 8px;
  padding: 8px 10px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease;
}

.history-run-card:hover {
  border-color: #9ec1ff;
}

.history-run-card.is-selected {
  border-color: #0071e3;
  background: #f2f7ff;
  box-shadow: 0 0 0 1px rgba(0, 113, 227, 0.15);
}

.history-run-card.is-active {
  border-color: #f0a020;
}

.peer-card {
  margin-left: 10px;
  background: #fafafa;
}

.expand-executions-btn {
  align-self: flex-start;
  border: 0;
  background: transparent;
  color: #0071e3;
  font-size: 12px;
  padding: 0 2px;
  cursor: pointer;
}

.same-config-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 2px;
}

.card-title {
  font-weight: 600;
  color: #1d1d1f;
  font-size: 13px;
}

.latest-mark {
  margin-left: 6px;
  font-size: 11px;
  color: #0071e3;
  font-weight: 500;
}

.check {
  margin-right: 6px;
  color: #0071e3;
}

.card-meta {
  font-size: 12px;
  color: #515154;
  line-height: 1.4;
}

.card-meta.phase {
  color: #a15c00;
  font-weight: 600;
}

.card-meta.error {
  color: #c0392b;
}

.card-scores {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.score-chip {
  font-size: 12px;
  background: #f5f5f7;
  border-radius: 999px;
  padding: 2px 8px;
  color: #1d1d1f;
}

.history-run-card.is-selected .score-chip {
  background: #e8f1ff;
}
</style>
