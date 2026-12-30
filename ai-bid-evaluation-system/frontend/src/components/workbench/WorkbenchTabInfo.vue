<template>
  <div class="tab-info" :class="{ 'upload-first': !wb.hasEvaluationFiles }">
    <el-card shadow="never" class="workbench-card">
      <template #header>
        <div class="card-header-row">
          <span>项目文件</span>
          <div>
            <el-button link type="primary" :loading="wb.filesLoading" :disabled="wb.uploading" @click="wb.refreshFiles">刷新</el-button>
            <el-button type="primary" size="small" :disabled="!wb.hasEvaluationFiles || wb.uploading || wb.filesLoading || !!wb.filesError"
                       @click="wb.activeTab = 'evaluation'">去 AI 评标</el-button>
          </div>
        </div>
      </template>
      <p v-if="wb.filesError" class="file-guide" role="alert">文件列表加载失败，请点击刷新。</p>
      <p v-else class="file-guide" role="status">
        {{ wb.hasEvaluationFiles ? '文件已齐备，可前往 AI 评标选择本次使用的文件。' :
          wb.tenderFiles.length ? '还需添加投标文件。' : wb.bidFiles.length ? '还需添加招标文件。' :
          '请分别上传招标文件和投标文件，每类至少一份。' }}
      </p>
      <div v-if="!wb.filesError" class="file-management-stack">
        <FileListSection
          title="招标文件"
          file-type="tender"
          tag-type="warning"
          :files="wb.tenderFiles"
          :loading="wb.filesLoading"
          empty-text="暂无招标文件"
        />
        <FileListSection
          title="投标文件"
          file-type="bid"
          tag-type="success"
          :files="wb.bidFiles"
          :loading="wb.filesLoading"
          empty-text="暂无投标文件"
        />
      </div>
    </el-card>

    <el-card shadow="never" class="workbench-card">
      <template #header>上传文件</template>
      <div class="upload-type-switch">
        <button
          v-for="(label, type) in { tender: '上传招标文件', bid: '上传投标文件' }" :key="type"
          type="button"
          class="type-btn"
          :disabled="wb.uploading"
          :aria-pressed="wb.uploadFileType === type"
          :class="{ active: wb.uploadFileType === type }"
          @click="wb.uploadFileType = type"
        >
          {{ label }}<span v-if="wb.uploadQueues[type].length"> ({{ wb.uploadQueues[type].length }})</span>
        </button>
      </div>
      <p class="upload-hint">
        {{ uploadHintForType(wb.uploadFileType) }}
      </p>
      <el-upload
        :key="wb.uploadFileType"
        drag
        class="upload-zone"
        :disabled="wb.uploading"
        :auto-upload="false"
        multiple
        :accept="uploadAcceptForType(wb.uploadFileType)"
        v-model:file-list="wb.uploadQueues[wb.uploadFileType]"
      >
        <el-icon class="upload-icon"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽文件到此处，或 <em>点击选择</em></div>
        <template #tip>
          <div class="el-upload__tip">
            支持同时上传多份文件
          </div>
        </template>
      </el-upload>
      <div class="upload-actions">
        <el-button
          type="primary"
          :loading="wb.uploading"
          :disabled="!wb.uploadQueues[wb.uploadFileType].length"
          @click="wb.submitUpload"
        >
          开始上传
        </el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { UploadFilled } from '@element-plus/icons-vue'
import { inject } from 'vue'
import { useRoute } from 'vue-router'

import { uploadAcceptForType, uploadHintForType } from '../../utils/fileUploadPolicy'
import FileListSection from './FileListSection.vue'

const wb = inject('wb')
const route = useRoute()
if (!wb.uploadQueues[wb.uploadFileType].length && !wb.uploading) {
  wb.uploadFileType = ['bid', 'tender'].includes(route.query.uploadType)
    ? route.query.uploadType
    : wb.tenderFiles.length && !wb.bidFiles.length ? 'bid' : 'tender'
}

</script>

<style scoped>
@media (max-width: 1099px) {
  .upload-first { display: flex; flex-direction: column-reverse; }
}
.file-guide[role="alert"] { color: #a23030; }
.card-header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.file-guide { margin: 0 0 20px; font-size: 14px; line-height: 1.5; color: var(--wb-muted); }
.file-management-stack {
  padding: 4px 0;
}

.upload-type-switch {
  display: flex;
  gap: 12px;
  margin-bottom: 12px;
}

.type-btn {
  flex: 1;
  padding: 12px 16px;
  border-radius: 12px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  background: #f5f5f7;
  color: #6e6e73;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s ease;
}

.type-btn.active {
  background: rgba(0, 113, 227, 0.08);
  border-color: #0071e3;
  color: #0071e3;
}

.upload-hint {
  margin: 0 0 16px;
  font-size: 13px;
  color: #6e6e73;
}

.upload-zone {
  width: 100%;
}

.upload-zone :deep(.el-upload-dragger) {
  border-radius: 14px;
  border-color: rgba(0, 0, 0, 0.08);
  background: #fafafa;
}

.upload-icon {
  font-size: 40px;
  color: #0071e3;
  margin-bottom: 8px;
}

.upload-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
