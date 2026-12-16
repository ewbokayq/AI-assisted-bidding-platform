<template>
  <div class="tab-info">
    <el-card v-loading="wb.projectLoading" shadow="never" class="workbench-card">
      <template #header>项目基本信息</template>
      <el-row :gutter="24">
        <el-col :xs="24" :sm="12" :md="6">
          <div class="info-item">
            <span class="info-label">项目名称</span>
            <span class="info-value">{{ wb.project?.project_name || '-' }}</span>
          </div>
        </el-col>
        <el-col :xs="24" :sm="12" :md="6">
          <div class="info-item">
            <span class="info-label">项目编号</span>
            <span class="info-value">{{ wb.projectCode }}</span>
          </div>
        </el-col>
        <el-col :xs="24" :sm="12" :md="6">
          <div class="info-item">
            <span class="info-label">创建时间</span>
            <span class="info-value">{{ wb.project?.create_time || '-' }}</span>
          </div>
        </el-col>
        <el-col :xs="24" :sm="12" :md="6">
          <div class="info-item">
            <span class="info-label">状态</span>
            <el-tag :type="wb.projectStatusType" effect="light">{{ wb.projectStatusText }}</el-tag>
          </div>
        </el-col>
      </el-row>
    </el-card>

    <el-card shadow="never" class="workbench-card">
      <template #header>
        <div class="card-header-row">
          <span>文件管理</span>
          <el-button link type="primary" @click="wb.fetchFiles">刷新</el-button>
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
          :class="{ active: wb.uploadFileType === 'tender' }"
          @click="wb.uploadFileType = 'tender'"
        >
          上传招标文件
        </button>
        <button
          type="button"
          class="type-btn"
          :class="{ active: wb.uploadFileType === 'bid' }"
          @click="wb.uploadFileType = 'bid'"
        >
          上传投标文件
        </button>
      </div>
      <p class="upload-hint">
        当前上传类型：<strong>{{ wb.uploadFileType === 'tender' ? '招标文件 (tender)' : '投标文件 (bid)' }}</strong>
        <br />
        {{ wb.uploadFileType === 'tender' ? '仅支持 Excel 文件（.xlsx、.xls）' : '投标文件继续支持系统原有格式（如 PDF、Word、Excel 等）' }}
      </p>
      <el-upload
        drag
        class="upload-zone"
        :auto-upload="false"
        multiple
        :accept="wb.uploadFileType === 'tender' ? '.xlsx,.xls' : undefined"
        v-model:file-list="wb.uploadFileList"
      >
        <el-icon class="upload-icon"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽文件到此处，或 <em>点击选择</em></div>
        <template #tip>
          <div class="el-upload__tip">
            {{ wb.uploadFileType === 'tender' ? '仅支持 Excel 文件（.xlsx、.xls），可一次上传多个' : '可一次上传多个投标文件' }}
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
.info-item {
  padding: 8px 0 16px;
}

.info-label {
  display: block;
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 6px;
}

.info-value {
  font-size: 15px;
  font-weight: 500;
  color: #1d1d1f;
}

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
