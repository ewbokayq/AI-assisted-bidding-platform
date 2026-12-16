<template>
  <div class="eval-file-picker">
    <div class="picker-block">
      <div class="picker-head">
        <span class="picker-title">{{ tenderTitle }}</span>
        <span class="picker-count">已选择招标文件：{{ selectedTenderFileIds.length }} 个</span>
      </div>
      <el-empty v-if="!tenderFiles.length" :description="tenderEmptyText" :image-size="48" />
      <div v-else class="picker-grid">
        <div
          v-for="file in tenderFiles"
          :key="file.id"
          class="picker-card"
          :class="{ selected: isTenderSelected(file.id) }"
          @click="toggleTender(file.id)"
        >
          <el-checkbox
            :model-value="isTenderSelected(file.id)"
            class="picker-checkbox"
            @click.stop
            @change="toggleTender(file.id)"
          />
          <span v-if="isTenderSelected(file.id)" class="picker-check-badge">✓</span>
          <div class="picker-card-body">
            <div class="picker-filename" :title="file.original_filename">{{ file.original_filename }}</div>
            <div class="picker-meta">
              <span>{{ formatSize(file.file_size) }}</span>
              <span>{{ file.upload_time || '-' }}</span>
            </div>
            <div class="picker-tags">
              <el-tag size="small" type="warning" effect="plain">招标文件</el-tag>
              <el-tag size="small" :type="parseStatusType(file.parse_status)">
                {{ parseStatusText(file.parse_status) }}
              </el-tag>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="picker-block">
      <div class="picker-head">
        <span class="picker-title">{{ bidTitle }}</span>
        <span class="picker-count">已选择投标文件：{{ selectedBidFileIds.length }} 个</span>
      </div>
      <el-empty v-if="!bidFiles.length" :description="bidEmptyText" :image-size="48" />
      <div v-else class="picker-grid">
        <div
          v-for="file in bidFiles"
          :key="file.id"
          class="picker-card"
          :class="{ selected: isBidSelected(file.id) }"
          @click="toggleBid(file.id)"
        >
          <el-checkbox
            :model-value="isBidSelected(file.id)"
            class="picker-checkbox"
            @click.stop
            @change="toggleBid(file.id)"
          />
          <span v-if="isBidSelected(file.id)" class="picker-check-badge">✓</span>
          <div class="picker-card-body">
            <div class="picker-filename" :title="file.original_filename">{{ file.original_filename }}</div>
            <div class="picker-meta">
              <span>{{ formatSize(file.file_size) }}</span>
              <span>{{ file.upload_time || '-' }}</span>
            </div>
            <div class="picker-tags">
              <el-tag size="small" type="success" effect="plain">投标文件</el-tag>
              <el-tag size="small" :type="parseStatusType(file.parse_status)">
                {{ parseStatusText(file.parse_status) }}
              </el-tag>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
const props = defineProps({
  tenderFiles: { type: Array, default: () => [] },
  bidFiles: { type: Array, default: () => [] },
  selectedTenderFileIds: { type: Array, default: () => [] },
  selectedBidFileIds: { type: Array, default: () => [] },
  tenderTitle: { type: String, default: '选择招标文件' },
  bidTitle: { type: String, default: '选择投标文件' },
  tenderEmptyText: { type: String, default: '暂无招标文件，请先在项目信息页上传' },
  bidEmptyText: { type: String, default: '暂无投标文件，请先在项目信息页上传' },
  formatSize: { type: Function, required: true },
  parseStatusType: { type: Function, required: true },
  parseStatusText: { type: Function, required: true }
})

const emit = defineEmits(['update:selected-tender-file-ids', 'update:selected-bid-file-ids'])

function isTenderSelected(fileId) {
  return props.selectedTenderFileIds.includes(fileId)
}

function isBidSelected(fileId) {
  return props.selectedBidFileIds.includes(fileId)
}

function toggleTender(fileId) {
  const next = isTenderSelected(fileId)
    ? props.selectedTenderFileIds.filter((id) => id !== fileId)
    : [...props.selectedTenderFileIds, fileId]
  emit('update:selected-tender-file-ids', next)
}

function toggleBid(fileId) {
  const next = isBidSelected(fileId)
    ? props.selectedBidFileIds.filter((id) => id !== fileId)
    : [...props.selectedBidFileIds, fileId]
  emit('update:selected-bid-file-ids', next)
}
</script>

<style scoped>
.eval-file-picker {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.picker-block {
  padding-bottom: 4px;
}

.picker-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}

.picker-title {
  font-size: 15px;
  font-weight: 600;
  color: #1d1d1f;
}

.picker-count {
  font-size: 13px;
  color: #6e6e73;
}

.picker-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}

.picker-card {
  position: relative;
  display: flex;
  gap: 10px;
  padding: 14px 14px 14px 12px;
  border-radius: 12px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  background: #f5f5f7;
  cursor: pointer;
  transition: border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
}

.picker-card:hover {
  border-color: rgba(0, 113, 227, 0.35);
}

.picker-card.selected {
  border-color: #0071e3;
  background: rgba(0, 113, 227, 0.08);
  box-shadow: 0 0 0 1px rgba(0, 113, 227, 0.15);
}

.picker-checkbox {
  flex-shrink: 0;
  margin-top: 2px;
}

.picker-check-badge {
  position: absolute;
  top: 8px;
  right: 10px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #0071e3;
  color: #fff;
  font-size: 12px;
  line-height: 20px;
  text-align: center;
  font-weight: 700;
}

.picker-card-body {
  flex: 1;
  min-width: 0;
}

.picker-filename {
  font-size: 14px;
  font-weight: 500;
  color: #1d1d1f;
  margin-bottom: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.picker-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 8px;
}

.picker-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
