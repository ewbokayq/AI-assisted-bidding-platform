<template>
  <div class="diagnosis-panel">
    <!-- A. 失败概况 -->
    <section class="diag-section">
      <h4 class="section-title">失败概况</h4>
      <div class="diag-summary">
        <div v-if="itemName" class="diag-row"><span class="k">评分项</span><span class="v">{{ itemName }}</span></div>
        <div v-if="tenderFilename" class="diag-row"><span class="k">所属招标文件</span><span class="v">{{ tenderFilename }}</span></div>
        <div v-if="stageLabel" class="diag-row"><span class="k">失败阶段</span><span class="v">{{ stageLabel }}</span></div>
        <div v-if="categoryLabel" class="diag-row"><span class="k">失败类别</span><span class="v">{{ categoryLabel }}</span></div>
        <div v-if="message" class="diag-row"><span class="k">失败原因</span><span class="v">{{ message }}</span></div>
        <div v-if="fieldPath" class="diag-row"><span class="k">失败字段</span><span class="v"><code>{{ fieldPath }}</code></span></div>
        <div v-if="ruleName" class="diag-row"><span class="k">校验规则</span><span class="v">{{ ruleName }}</span></div>
        <div v-if="conditionText" class="diag-row"><span class="k">校验条件</span><span class="v">{{ conditionText }}</span></div>
        <div v-if="modelLabel" class="diag-row"><span class="k">使用模型</span><span class="v">{{ modelLabel }}</span></div>
        <div v-if="promptVersion" class="diag-row"><span class="k">提示词版本</span><span class="v">{{ promptVersion }}</span></div>
        <div v-if="failedAt" class="diag-row"><span class="k">失败时间</span><span class="v">{{ formatTime(failedAt) }}</span></div>
        <div v-if="attemptCountText" class="diag-row"><span class="k">重试次数</span><span class="v">{{ attemptCountText }}</span></div>
        <div v-if="requestId" class="diag-row"><span class="k">请求追踪ID</span><span class="v"><code>{{ requestId }}</code></span></div>
      </div>
      <div v-if="hint" class="diag-hint">建议排查方向：{{ hint }}</div>
      <div class="toolbar">
        <el-button size="small" @click="copyFullDiagnosis">复制完整诊断（脱敏）</el-button>
      </div>
    </section>

    <!-- B. 校验失败详情 / action_items 检查 -->
    <section v-if="fieldInspection || expected || actual" class="diag-section">
      <h4 class="section-title">校验失败详情</h4>
      <div class="diag-summary">
        <div v-if="validatorVersion" class="diag-row"><span class="k">校验函数</span><span class="v">{{ validatorVersion }}</span></div>
        <div v-if="ruleId" class="diag-row"><span class="k">规则ID</span><span class="v"><code>{{ ruleId }}</code></span></div>
        <div v-if="expected" class="diag-row"><span class="k">预期</span><span class="v">{{ expected }}</span></div>
        <div v-if="actual" class="diag-row"><span class="k">实际</span><span class="v">{{ actual }}</span></div>
        <div v-if="conditionText" class="diag-row"><span class="k">条件</span><span class="v">{{ conditionText }}</span></div>
      </div>
      <div v-if="fieldInspection" class="inspection-box">
        <div class="sub-title">action_items 字段检查</div>
        <div class="diag-row"><span class="k">原始JSON中是否存在</span><span class="v">{{ yesNo(fieldInspection.key_present_in_raw_json) }}</span></div>
        <div class="diag-row"><span class="k">原始类型</span><span class="v"><code>{{ fieldInspection.raw_type || '—' }}</code></span></div>
        <div class="diag-row"><span class="k">空值形态</span><span class="v"><code>{{ emptinessLabel(fieldInspection.raw_emptiness) }}</code></span></div>
        <div class="diag-row"><span class="k">原始值预览</span><span class="v"><pre class="inline-pre">{{ fieldInspection.raw_value_preview || '—' }}</pre></span></div>
        <div class="diag-row"><span class="k">解析后类型</span><span class="v"><code>{{ fieldInspection.parsed_type || '—' }}</code></span></div>
        <div class="diag-row"><span class="k">解析后数量</span><span class="v">{{ fieldInspection.parsed_count ?? '—' }}</span></div>
        <div class="diag-row"><span class="k">解析后预览</span><span class="v">{{ (fieldInspection.parsed_preview || []).join('；') || '（空）' }}</span></div>
        <div class="diag-row"><span class="k">归因</span><span class="v">{{ causeLabel(fieldInspection.likely_cause) }}</span></div>
      </div>
    </section>

    <div v-if="!hasAttempts" class="diag-missing">
      <template v-if="hasFullDiagnosis">
        已保存诊断摘要，但未留存各次尝试的原始响应 / 解析 JSON（可能是升级前的旧历史）。
      </template>
      <template v-else>该历史记录未保存完整诊断信息，不能编造原始响应。</template>
    </div>

    <!-- C/D/E. 每次尝试：原始响应 + 解析 JSON -->
    <section v-for="attempt in attempts" :key="attempt.attempt_id || attempt.attempt_index" class="diag-section attempt-section">
      <h4 class="section-title">
        第 {{ attempt.attempt_index || '?' }} 次生成尝试
        <el-tag size="small" type="danger" effect="plain">{{ attempt.stage_label || attempt.stage || '失败' }}</el-tag>
      </h4>
      <div class="diag-summary">
        <div class="diag-row"><span class="k">原因</span><span class="v">{{ attempt.message || '—' }}</span></div>
        <div v-if="attempt.rule_name" class="diag-row"><span class="k">规则</span><span class="v">{{ attempt.rule_name }}</span></div>
        <div v-if="attempt.field_path" class="diag-row"><span class="k">字段</span><span class="v"><code>{{ attempt.field_path }}</code></span></div>
        <div v-if="attempt.condition" class="diag-row"><span class="k">条件</span><span class="v">{{ attempt.condition }}</span></div>
        <div v-if="attempt.expected" class="diag-row"><span class="k">预期</span><span class="v">{{ attempt.expected }}</span></div>
        <div v-if="attempt.actual_summary" class="diag-row"><span class="k">实际</span><span class="v">{{ attempt.actual_summary }}</span></div>
        <div v-if="attempt.model_id" class="diag-row"><span class="k">模型</span><span class="v">{{ attempt.model_id }}</span></div>
        <div v-if="attempt.occurred_at" class="diag-row"><span class="k">时间</span><span class="v">{{ formatTime(attempt.occurred_at) }}</span></div>
      </div>

      <div v-if="attempt.field_inspection" class="inspection-box">
        <div class="sub-title">本次数 action_items 检查</div>
        <div class="diag-row"><span class="k">空值形态</span><span class="v"><code>{{ emptinessLabel(attempt.field_inspection.raw_emptiness) }}</code></span></div>
        <div class="diag-row"><span class="k">原始值预览</span><span class="v"><pre class="inline-pre">{{ attempt.field_inspection.raw_value_preview || '—' }}</pre></span></div>
        <div class="diag-row"><span class="k">解析后数量</span><span class="v">{{ attempt.field_inspection.parsed_count ?? '—' }}</span></div>
        <div class="diag-row"><span class="k">归因</span><span class="v">{{ causeLabel(attempt.field_inspection.likely_cause) }}</span></div>
      </div>

      <div v-if="attempt.encoding_anomalies" class="inspection-box">
        <div class="sub-title">编码 / 截断检查</div>
        <div class="diag-row"><span class="k">替换字符</span><span class="v">{{ yesNo(attempt.encoding_anomalies.has_replacement_char) }}</span></div>
        <div class="diag-row"><span class="k">疑似乱码</span><span class="v">{{ yesNo(attempt.encoding_anomalies.has_mojibake_pattern) }}</span></div>
        <div class="diag-row"><span class="k">字面\\u转义</span><span class="v">{{ yesNo(attempt.encoding_anomalies.has_literal_unicode_escape) }}</span></div>
        <div class="diag-row"><span class="k">CJK字符数</span><span class="v">{{ attempt.encoding_anomalies.cjk_char_count ?? '—' }}</span></div>
        <div class="diag-row"><span class="k">可能被截断</span><span class="v">{{ yesNo(attempt.raw_response_possibly_cut_off) }}</span></div>
      </div>

      <div class="sub-block">
        <div class="sub-title">
          模型原始响应
          <span class="badge">{{ attempt.raw_response_retained ? '已留存' : '未留存' }}</span>
          <el-button
            v-if="attempt.raw_response"
            link
            type="primary"
            size="small"
            @click="copyText(attempt.raw_response)"
          >
            复制
          </el-button>
        </div>
        <pre v-if="attempt.raw_response" class="code-box">{{ attempt.raw_response }}</pre>
        <div v-else class="diag-missing">
          {{ attempt.raw_response_note || '该次生成未留存模型原始响应，不能编造。' }}
        </div>
        <div v-if="attempt.raw_response_truncated" class="diag-note">
          原始响应未完整留存：已按诊断上限截断（原文约 {{ attempt.raw_response_chars || '?' }} 字符）。
        </div>
      </div>

      <div class="sub-block">
        <div class="sub-title">
          解析后的 JSON（实际用于校验）
          <el-button
            v-if="attempt.parsed_json"
            link
            type="primary"
            size="small"
            @click="copyText(formatJson(attempt.parsed_json))"
          >
            复制
          </el-button>
        </div>
        <pre v-if="attempt.parsed_json" class="code-box">{{ formatJson(attempt.parsed_json) }}</pre>
        <div v-else class="diag-missing">该次尝试未产生可解析的结构化结果</div>
        <div v-if="attempt.parsed_json?._truncated_note" class="diag-note">
          {{ attempt.parsed_json._truncated_note }}
        </div>
      </div>
    </section>

    <div v-if="metaLine" class="diag-meta-line">{{ metaLine }}</div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

const props = defineProps({
  diagnosis: { type: Object, default: null },
  summary: { type: Object, default: null },
  fallbackMessage: { type: String, default: '' },
  fallbackCategoryLabel: { type: String, default: '' },
  modelLabel: { type: String, default: '' },
  promptVersion: { type: String, default: '' },
  requestId: { type: String, default: '' },
  itemName: { type: String, default: '' },
  tenderFilename: { type: String, default: '' },
  failedAt: { type: String, default: '' },
  defaultExpanded: { type: Boolean, default: true }
})

const summary = computed(() => props.summary || props.diagnosis || {})
const diagnosis = computed(() => props.diagnosis)
const hasFullDiagnosis = computed(() => Boolean(diagnosis.value) || Boolean(summary.value?.has_full_diagnosis))
const attempts = computed(() =>
  Array.isArray(diagnosis.value?.attempts) ? diagnosis.value.attempts : []
)
const hasAttempts = computed(() => attempts.value.length > 0)

const stageLabel = computed(
  () => summary.value?.final_stage_label || summary.value?.failure_stage_label || ''
)
const categoryLabel = computed(
  () =>
    summary.value?.final_error_category_label ||
    props.fallbackCategoryLabel ||
    summary.value?.error_category_label ||
    ''
)
const message = computed(() => summary.value?.final_message || props.fallbackMessage || '')
const ruleName = computed(() => summary.value?.final_rule_name || '')
const ruleId = computed(
  () => summary.value?.final_rule_id || diagnosis.value?.final_rule_id || ''
)
const fieldPath = computed(() => summary.value?.final_field_path || '')
const expected = computed(() => summary.value?.final_expected || '')
const actual = computed(() => summary.value?.final_actual_summary || '')
const conditionText = computed(
  () => summary.value?.final_condition || diagnosis.value?.final_condition || ''
)
const fieldInspection = computed(
  () =>
    summary.value?.final_field_inspection ||
    diagnosis.value?.final_field_inspection ||
    attempts.value[attempts.value.length - 1]?.field_inspection ||
    null
)
const hint = computed(() => summary.value?.investigation_hint || '')
const promptVersion = computed(
  () => props.promptVersion || summary.value?.prompt_version || diagnosis.value?.prompt_version || ''
)
const modelLabel = computed(() => props.modelLabel || summary.value?.model_id || '')
const failedAt = computed(
  () => props.failedAt || diagnosis.value?.failed_at || summary.value?.failed_at || ''
)
const validatorVersion = computed(
  () => diagnosis.value?.validator_version || summary.value?.validator_version || ''
)
const attemptCountText = computed(() => {
  const count = Number(summary.value?.attempt_count || attempts.value.length || 0)
  if (!count) return ''
  return `${count} 次（含内部自动重试）`
})
const metaLine = computed(() => {
  const parts = [
    diagnosis.value?.diagnosis_version || summary.value?.diagnosis_version,
    diagnosis.value?.schema_version || summary.value?.schema_version,
    diagnosis.value?.prompt_template_name || summary.value?.prompt_template_name
  ].filter(Boolean)
  return parts.length ? `诊断元数据：${parts.join(' · ')}` : ''
})

function emptinessLabel(code) {
  const map = {
    field_missing: '字段不存在',
    field_null: '字段为 null',
    field_empty_array: '字段为 []',
    field_empty_string: '字段为空字符串',
    field_present_list: '字段为非空列表（原始）',
    field_string: '字段为字符串',
    field_object_wrong_type: '字段为对象（类型错误）',
    field_wrong_type: '字段类型错误',
    field_present_but_normalized_empty: '原始有内容但规范化后为空'
  }
  return map[code] || code || '—'
}

function causeLabel(code) {
  const map = {
    model_omitted_field: '模型未输出该字段 → 优先检查提示词',
    model_returned_null: '模型输出 null → 优先检查提示词',
    model_returned_empty_array: '模型输出空数组 [] → 优先检查提示词与证据输入',
    model_returned_empty_string: '模型输出空字符串 → 优先检查提示词',
    parse_or_normalize_filtered_all_items: '原始有值但解析/规范化后变空 → 优先检查解析与字段映射',
    wrong_json_type: 'JSON 类型不符合 Schema → 优先检查解析与输出格式',
    quality_validation_rejected_nonempty: '解析后非空但仍未通过质量校验 → 优先检查校验规则',
    model_returned_empty_after_parse: '解析后为空 → 结合原始响应判断模型或解析问题'
  }
  return map[code] || code || '—'
}

function yesNo(value) {
  return value ? '是' : '否'
}

function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value || '')
  }
}

function formatTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString()
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(String(text || ''))
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败')
  }
}

async function copyFullDiagnosis() {
  const payload = {
    item_name: props.itemName || null,
    tender_filename: props.tenderFilename || null,
    summary: summary.value || null,
    diagnosis: diagnosis.value || null,
    request_id: props.requestId || null
  }
  await copyText(JSON.stringify(payload, null, 2))
}
</script>

<style scoped>
.diagnosis-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.diag-section {
  border: 1px solid #e8e8ed;
  border-radius: 10px;
  padding: 12px 14px;
  background: #fff;
}

.attempt-section {
  background: #fafafa;
}

.section-title {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 650;
  display: flex;
  align-items: center;
  gap: 8px;
}

.diag-summary {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.diag-row {
  display: grid;
  grid-template-columns: 140px 1fr;
  gap: 8px;
  font-size: 13px;
  line-height: 1.45;
}

.diag-row .k {
  color: #667085;
}

.diag-row .v {
  color: #1d1d1f;
  word-break: break-word;
  white-space: pre-wrap;
}

.diag-hint {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff8eb;
  border: 1px solid #f0d9a8;
  color: #7a4d00;
  font-size: 13px;
  line-height: 1.45;
}

.toolbar {
  margin-top: 10px;
}

.diag-missing {
  color: #86868b;
  font-size: 13px;
  padding: 6px 0;
}

.diag-meta-line {
  font-size: 12px;
  color: #667085;
}

.inspection-box {
  margin-top: 10px;
  padding: 10px;
  border-radius: 8px;
  background: #f4f6fb;
  border: 1px solid #e4e7ec;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sub-block {
  margin-top: 12px;
}

.sub-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 6px;
}

.badge {
  font-size: 12px;
  font-weight: 500;
  color: #475467;
  background: #eef2ff;
  border-radius: 999px;
  padding: 1px 8px;
}

.code-box {
  margin: 0;
  max-height: 320px;
  overflow: auto;
  padding: 10px;
  border-radius: 8px;
  background: #111827;
  color: #e5e7eb;
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}

.inline-pre {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
}

.diag-note {
  margin-top: 4px;
  font-size: 12px;
  color: #98a2b3;
}

code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
}
</style>
