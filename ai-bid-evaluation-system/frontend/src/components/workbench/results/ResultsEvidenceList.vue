<template>
  <div class="evidence-block">
    <div class="block-title">匹配证据</div>

    <div v-if="!evidences.length" class="empty-evidence">
      未检索到匹配证据，请人工核对投标文件。
    </div>

    <div v-else class="evidence-list">
      <article
        v-for="(evidence, index) in evidences"
        :key="evidence.id || index"
        :ref="(el) => setCardRef(index, el)"
        class="evidence-card"
        :class="[
          confidenceClass(evidence),
          { expanded: !!expanded[index], focused: focusedIndex === index }
        ]"
      >
        <div class="evidence-head">
          <strong class="evidence-no">证据{{ index + 1 }}</strong>
          <span class="confidence-tag" :class="confidenceClass(evidence)">
            {{ confidenceLabel(evidence) }}
          </span>
        </div>

        <div class="evidence-source">
          <span class="source-file">{{ evidence.bid_filename || evidence.bid_file_name || '—' }}</span>
          <span v-if="locationText(evidence)" class="source-loc">{{ locationText(evidence) }}</span>
        </div>

        <div class="evidence-text-wrap">
          <pre class="evidence-text">{{ fullText(evidence) || '—' }}</pre>
        </div>

        <div class="evidence-actions">
          <el-button
            v-if="canExpand(evidence)"
            link
            type="primary"
            @click="toggleExpand(index)"
          >
            {{ expanded[index] ? '收起证据' : '展开完整证据' }}
          </el-button>
          <el-button
            v-if="canOpenSource(evidence)"
            link
            type="primary"
            @click="$emit('open-source', evidence)"
          >
            查看原文
          </el-button>
          <span v-if="relevanceHint(evidence)" class="score-hint">{{ relevanceHint(evidence) }}</span>
        </div>
      </article>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'

defineProps({
  evidences: { type: Array, default: () => [] }
})

defineEmits(['open-source'])

const expanded = reactive({})
const cardRefs = reactive({})
const focusedIndex = ref(-1)
const COLLAPSED_LINES = 10
// Approx. wrapped characters for detecting "more than 10 visual lines".
const COLLAPSED_CHAR_BUDGET = 420

function setCardRef(index, el) {
  if (el) cardRefs[index] = el
  else delete cardRefs[index]
}

function focusByRef(refToken) {
  const text = String(refToken || '').trim().toUpperCase()
  const match = text.match(/E?(\d+)/)
  if (!match) return false
  const index = Number(match[1]) - 1
  if (!Number.isFinite(index) || index < 0) return false
  expanded[index] = true
  focusedIndex.value = index
  const el = cardRefs[index]
  if (el?.scrollIntoView) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
  window.setTimeout(() => {
    if (focusedIndex.value === index) focusedIndex.value = -1
  }, 1800)
  return true
}

defineExpose({ focusByRef })

function normalizeConfidence(evidence) {
  const raw = String(
    evidence?.confidence_level || evidence?.confidence_label || evidence?.relevance_level || ''
  ).toLowerCase()
  if (['strong', 'high', '强相关'].includes(raw) || raw.includes('强')) return 'strong'
  if (['medium', 'mid', '疑似相关', '中相关'].includes(raw) || raw.includes('中') || raw.includes('疑似')) {
    return 'medium'
  }
  if (['low', 'weak', '低相关', '弱相关'].includes(raw) || raw.includes('低') || raw.includes('弱')) {
    return 'low'
  }
  return ''
}

function confidenceClass(evidence) {
  const level = normalizeConfidence(evidence)
  return level ? `level-${level}` : 'level-unknown'
}

function confidenceLabel(evidence) {
  const level = normalizeConfidence(evidence)
  if (level === 'strong') return '强相关'
  if (level === 'medium') return '中相关'
  if (level === 'low') return '弱相关'
  if (evidence?.confidence_label) return evidence.confidence_label
  return '未评级'
}

function relevanceHint(evidence) {
  if (evidence?.rerank_score != null && evidence.rerank_score !== '') {
    return `精排 ${Number(evidence.rerank_score).toFixed(4)}`
  }
  if (evidence?.vector_score != null && evidence.vector_score !== '') {
    return `向量 ${Number(evidence.vector_score).toFixed(4)}`
  }
  return ''
}

function fullText(evidence) {
  return evidence?.evidence_text || evidence?.content || evidence?.content_preview || ''
}

function canExpand(evidence) {
  const text = fullText(evidence)
  if (!text) return false
  const hardLines = text.split(/\n/).length
  return hardLines > COLLAPSED_LINES || text.length > COLLAPSED_CHAR_BUDGET
}

function toggleExpand(index) {
  expanded[index] = !expanded[index]
}

function locationText(evidence) {
  const parts = []
  const path = evidence.chunk_title_path || evidence.title_path
  if (path) parts.push(path)
  const pageStart = evidence.page_start
  const pageEnd = evidence.page_end
  if (pageStart || pageEnd) {
    if (pageStart && pageEnd && pageStart !== pageEnd) {
      parts.push(`页码 ${pageStart}-${pageEnd}`)
    } else if (pageStart || pageEnd) {
      parts.push(`页码 ${pageStart || pageEnd}`)
    }
  }
  return parts.join(' · ')
}

function canOpenSource(evidence) {
  return Boolean(evidence?.raw_url || evidence?.download_url || evidence?.chunk_id || fullText(evidence))
}
</script>

<style scoped>
.evidence-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.block-title {
  font-size: 15px;
  font-weight: 650;
  color: #1d1d1f;
}

.empty-evidence {
  padding: 12px;
  border-radius: 8px;
  border: 1px dashed #e5c79a;
  background: #fffaf3;
  color: #8a4b12;
  line-height: 1.55;
  font-size: 13px;
}

.evidence-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.evidence-card {
  display: flex;
  flex-direction: column;
  border: 1px solid #d9dee5;
  border-radius: 8px;
  padding: 10px 12px;
  min-height: 0;
  transition: box-shadow 0.2s ease;
}

.evidence-card.focused {
  box-shadow: 0 0 0 2px rgba(0, 113, 227, 0.35);
}

.evidence-card.level-strong {
  background: #eaf6ee;
  border-color: #a8d5b5;
}

.evidence-card.level-medium {
  background: #fff3e4;
  border-color: #e8c38d;
}

.evidence-card.level-low {
  background: #edf2f7;
  border-color: #b9c8d8;
}

.evidence-card.level-unknown {
  background: #f6f7f9;
  border-color: #d9dee5;
}

.evidence-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
  flex-shrink: 0;
}

.evidence-no {
  font-size: 13px;
  color: #1d1d1f;
}

.confidence-tag {
  font-size: 12px;
  border-radius: 999px;
  padding: 1px 8px;
  line-height: 1.5;
}

.confidence-tag.level-strong {
  color: #1f7a3a;
  background: rgba(52, 199, 89, 0.16);
}

.confidence-tag.level-medium {
  color: #9a5b00;
  background: rgba(255, 149, 0, 0.16);
}

.confidence-tag.level-low {
  color: #4a5d73;
  background: rgba(120, 144, 168, 0.16);
}

.confidence-tag.level-unknown {
  color: #6e6e73;
  background: rgba(142, 142, 147, 0.14);
}

.evidence-source {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin-bottom: 6px;
  font-size: 12px;
  color: #4d4d4f;
  flex-shrink: 0;
}

.source-file {
  color: #1d1d1f;
  font-weight: 500;
}

.evidence-text-wrap {
  flex: 0 0 auto;
  height: auto;
  overflow: hidden;
}

.evidence-card.expanded .evidence-text-wrap {
  overflow: visible;
}

.evidence-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.65;
  color: #1d1d1f;
  background: rgba(255, 255, 255, 0.45);
  border-radius: 6px;
  padding: 8px 10px;
  box-sizing: border-box;
  height: auto;
}

/* 10 lines is a max clamp, not a fixed reserved height. */
.evidence-card:not(.expanded) .evidence-text {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 10;
  line-clamp: 10;
  overflow: hidden;
  max-height: calc(13px * 1.65 * 10 + 16px);
}

.evidence-card.expanded .evidence-text {
  display: block;
  -webkit-line-clamp: unset;
  line-clamp: unset;
  max-height: none;
  overflow: visible;
}

.evidence-actions {
  margin-top: 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  flex-shrink: 0;
}

.score-hint {
  font-size: 12px;
  color: #5c5c62;
}

</style>
