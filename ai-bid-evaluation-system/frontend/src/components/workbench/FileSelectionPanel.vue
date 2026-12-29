<template>
  <div class="eval-file-picker">
    <div class="picker-block">
      <div class="picker-head">
        <span class="picker-title">{{ tenderTitle }}</span>
        <span class="picker-count">已选 {{ selectedTenderFileIds.length }} / {{ tenderFiles.length }}</span>
      </div>
      <label v-if="!tenderFiles.length" class="choose-file" :class="{ disabled: uploading }">
        <el-icon :size="18"><Upload /></el-icon>上传招标文件
        <input type="file" multiple aria-label="上传招标文件" :accept="uploadAcceptForType('tender')"
               :disabled="uploading" @change="pick('tender', $event.target)" />
      </label>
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
        <span class="picker-count">已选 {{ selectedBidFileIds.length }} / {{ bidFiles.length }}</span>
      </div>
      <label v-if="!bidFiles.length" class="choose-file" :class="{ disabled: uploading }">
        <el-icon :size="18"><Upload /></el-icon>上传投标文件
        <input type="file" multiple aria-label="上传投标文件" :accept="uploadAcceptForType('bid')"
               :disabled="uploading" @change="pick('bid', $event.target)" />
      </label>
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
import { Upload } from '@element-plus/icons-vue'
import { uploadAcceptForType } from '../../utils/fileUploadPolicy'

const props = defineProps({
  tenderFiles: { type: Array, default: () => [] },
  bidFiles: { type: Array, default: () => [] },
  selectedTenderFileIds: { type: Array, default: () => [] },
  selectedBidFileIds: { type: Array, default: () => [] },
  tenderTitle: { type: String, default: '选择招标文件' },
  bidTitle: { type: String, default: '选择投标文件' },
  uploading: Boolean,
  formatSize: { type: Function, required: true },
  parseStatusType: { type: Function, required: true },
  parseStatusText: { type: Function, required: true }
})

const emit = defineEmits(['update:selected-tender-file-ids', 'update:selected-bid-file-ids', 'upload'])

function pick(type, input) {
  const batch = Array.from(input.files, raw => ({ raw, name: raw.name }))
  input.value = ''
  if (batch.length) emit('upload', type, batch)
}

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
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 22px;
}
@media (max-width: 760px) {
  .eval-file-picker { grid-template-columns: minmax(0, 1fr); }
}
.choose-file {
  position: relative; display: flex; align-items: center; justify-content: center;
  gap: 8px; height: 76px; font-size: 14px; font-weight: 500;
  background: #f7faff; color: var(--wb-primary); border: 1px dashed #a8c2e8;
  border-radius: 8px;
}
.choose-file:focus-within, .choose-file:hover { border-color: var(--wb-primary); background: var(--wb-primary-soft); }
.choose-file input { cursor: pointer; opacity: 0; position: absolute; inset: 0; width: 100%; height: 100%; }
.choose-file.disabled { opacity: .6; }
.picker-block {
  min-width: 0;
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
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr));
  gap: 12px;
}

.picker-card {
  position: relative;
  display: flex;
  gap: 10px;
  padding: 14px 14px 14px 12px;
  border-radius: 8px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  background: #f7faff;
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
