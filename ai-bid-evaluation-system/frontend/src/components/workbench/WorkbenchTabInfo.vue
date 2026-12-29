<template>
  <div class="tab-info">
    <el-card shadow="never" class="workbench-card">
      <template #header>
        <div class="card-header-row">
          <span>评标文件</span>
          <div>
            <el-button link type="primary" @click="wb.fetchFiles">刷新</el-button>
            <el-button type="primary" size="small" @click="wb.activeTab = 'evaluation'">去评标</el-button>
          </div>
        </div>
      </template>
      <div class="file-management-stack">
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
          type="button"
          class="type-btn"
          :disabled="wb.uploading"
          :class="{ active: wb.uploadFileType === 'tender' }"
          @click="wb.uploadFileType = 'tender'"
        >
          上传招标文件
        </button>
        <button
          type="button"
          class="type-btn"
          :disabled="wb.uploading"
          :class="{ active: wb.uploadFileType === 'bid' }"
          @click="wb.uploadFileType = 'bid'"
        >
          上传投标文件
        </button>
      </div>
      <p class="upload-hint">
        当前上传类型：<strong>{{ wb.uploadFileType === 'tender' ? '招标文件' : '投标文件' }}</strong>
        <br />
        {{ uploadHintForType(wb.uploadFileType) }}
      </p>
      <el-upload
        drag
        class="upload-zone"
        :disabled="wb.uploading"
        :auto-upload="false"
        multiple
        :accept="uploadAcceptForType(wb.uploadFileType)"
        v-model:file-list="wb.uploadFileList"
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
          :disabled="!(wb.uploadFileList?.length)"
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
import { inject, watch } from 'vue'

import { uploadAcceptForType, uploadHintForType } from '../../utils/fileUploadPolicy'
import FileListSection from './FileListSection.vue'

const wb = inject('wb')

watch(
  () => wb.uploadFileType,
  () => {
    wb.uploadFileList = []
  }
)
</script>

<style scoped>
.card-header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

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
