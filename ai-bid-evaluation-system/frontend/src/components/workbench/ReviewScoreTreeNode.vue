<template>
  <div class="tree-node-wrap">
    <div
      v-if="isLeaf"
      class="tree-leaf"
      :class="leafClass"
      @click="emit('select', node)"
    >
      <div class="leaf-title">{{ node.title || node.item_name }}</div>
      <div class="leaf-meta">
        <span v-if="node.min_score != null && node.max_score != null">最低{{ node.min_score }}，最高{{ node.max_score }}</span>
        <span v-else-if="node.max_score != null">{{ node.max_score }}分</span>
        <span v-if="aiResult">AI {{ aiResult.suggested_score }}</span>
        <span v-if="aiResult?.final_score != null">确认 {{ aiResult.final_score }}</span>
        <el-tag v-if="hasRisk" size="small" type="danger">风险</el-tag>
        <el-tag v-else-if="reviewStatus === 'confirmed'" size="small" type="success">已确认</el-tag>
        <el-tag v-else-if="reviewStatus === 'adjusted'" size="small" type="warning">已调整</el-tag>
      </div>
    </div>

    <div v-else class="tree-category">
      <div class="category-title">{{ node.title || node.category }}</div>
      <div v-if="node.max_score != null" class="category-score">
        <template v-if="node.min_score != null">最低 {{ node.min_score }}，最高 {{ node.max_score }}</template>
        <template v-else>满分 {{ node.max_score }} 分</template>
        <template v-if="node.suggested_score != null"> · AI建议 {{ node.suggested_score }} 分</template>
      </div>
      <ReviewScoreTreeNode
        v-for="child in node.children || []"
        :key="child.id"
        :node="child"
        :active-id="activeId"
        @select="emit('select', $event)"
      />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import ReviewScoreTreeNode from './ReviewScoreTreeNode.vue'

const props = defineProps({
  node: { type: Object, required: true },
  activeId: { type: Number, default: null }
})

const emit = defineEmits(['select'])

const isLeaf = computed(() => {
  const children = props.node.children || []
  return children.length === 0 && (props.node.score_item_id || props.node.item_name)
})

const aiResult = computed(() => props.node.ai_score_result)
const reviewStatus = computed(() => props.node.review_status || aiResult.value?.review_status)
const hasRisk = computed(() => Boolean(aiResult.value?.risk_warning))

const leafClass = computed(() => {
  const classes = []
  if (props.node.score_item_id === props.activeId) classes.push('is-active')
  if (reviewStatus.value === 'confirmed') classes.push('status-confirmed')
  else if (reviewStatus.value === 'adjusted' || reviewStatus.value === 'risk' || hasRisk.value) classes.push('status-risk')
  else classes.push('status-pending')
  return classes
})
</script>

<style scoped>
.tree-category {
  margin-bottom: 8px;
}

.category-title {
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
  margin: 8px 0 4px;
}

.category-score {
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 4px;
}

.tree-leaf {
  border: 1px solid #e8e8ed;
  border-radius: 8px;
  padding: 10px 12px;
  margin: 6px 0 6px 12px;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}

.tree-leaf:hover {
  border-color: #0071e3;
}

.tree-leaf.is-active {
  border-color: #0071e3;
  background: #f0f7ff;
}

.tree-leaf.status-confirmed {
  border-left: 4px solid #34c759;
}

.tree-leaf.status-risk {
  border-left: 4px solid #ff9500;
}

.tree-leaf.status-pending {
  border-left: 4px solid #86868b;
}

.leaf-title {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
}

.leaf-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
  font-size: 12px;
  color: #6e6e73;
  align-items: center;
}
</style>
