<template>
  <el-dialog
    v-model="wb.filePreviewVisible"
    :title="previewTitle"
    width="860px"
    destroy-on-close
    class="file-preview-dialog"
  >
    <div v-loading="wb.filePreviewLoading">
      <el-descriptions v-if="wb.filePreviewData" :column="2" border size="small" class="preview-desc">
        <el-descriptions-item label="文件名">{{ wb.filePreviewData.original_filename }}</el-descriptions-item>
        <el-descriptions-item label="类型">{{ wb.filePreviewData.file_type === 'tender' ? '招标文件' : '投标文件' }}</el-descriptions-item>
        <el-descriptions-item label="大小">{{ wb.formatSize(wb.filePreviewData.file_size) }}</el-descriptions-item>
        <el-descriptions-item label="解析状态">
          <el-tag size="small" :type="wb.parseStatusType(wb.filePreviewData.parse_status)">
            {{ wb.parseStatusText(wb.filePreviewData.parse_status) }}
          </el-tag>
        </el-descriptions-item>
      </el-descriptions>

      <div v-if="isPdf && pdfUrl" class="preview-frame-wrap">
        <iframe :src="pdfUrl" class="preview-frame" title="PDF 预览" />
      </div>

      <div v-else-if="isTxt && txtUrl" class="preview-frame-wrap">
        <iframe :src="txtUrl" class="preview-frame preview-frame--short" title="文本预览" />
      </div>

      <div v-if="parsedPreview" class="preview-block">
        <h4 class="preview-block-title">解析结果预览</h4>
        <el-input :model-value="parsedPreview" type="textarea" :rows="14" readonly />
      </div>

      <el-alert
        v-if="!isPdf && !parsedPreview && wb.filePreviewData"
        title="浏览器无法直接预览该格式，请查看解析结果或下载原文件。"
        type="info"
        show-icon
        :closable="false"
        class="preview-alert"
      />

      <div class="preview-footer">
        <el-button type="primary" @click="wb.downloadOriginalFile">下载原文件</el-button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup>
import { computed, inject } from 'vue'

import request from '../../api/request'

const wb = inject('wb')

const previewTitle = computed(() => {
  const name = wb.filePreviewData?.original_filename || ''
  return name ? `文件预览 - ${name}` : '文件预览'
})

const ext = computed(() => (wb.filePreviewData?.file_ext || '').toLowerCase())

const isPdf = computed(() => ext.value === '.pdf')
const isTxt = computed(() => ext.value === '.txt')

const downloadBase = request.defaults.baseURL

const pdfUrl = computed(() => {
  const id = wb.filePreviewData?.file_id
  return id ? `${downloadBase}/api/files/${id}/download` : ''
})

const txtUrl = pdfUrl

const parsedPreview = computed(() => wb.filePreviewData?.parsed_preview || '')
</script>

<style scoped>
.preview-desc {
  margin-bottom: 16px;
}

.preview-frame-wrap {
  margin: 16px 0;
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.06);
  background: #fff;
}

.preview-frame {
  width: 100%;
  height: 520px;
  border: none;
}

.preview-frame--short {
  height: 360px;
}

.preview-block {
  margin-top: 16px;
}

.preview-block-title {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
}

.preview-alert {
  margin-top: 16px;
}

.preview-footer {
  display: flex;
  justify-content: flex-end;
  margin-top: 20px;
}
</style>
