<template>
  <div class="file-section">
    <div class="section-head">
      <span class="section-title">{{ title }}</span>
      <el-tag :type="tagType" size="small" effect="plain">{{ files.length }} 个</el-tag>
    </div>
    <div v-loading="loading" class="file-list">
      <el-empty v-if="!loading && files.length === 0" :description="emptyText" :image-size="56" />
      <div
        v-for="file in files"
        :key="file.id"
        class="file-row"
        role="button"
        tabindex="0"
        @click.prevent="wb.openFilePreviewPage(file)"
        @keydown.enter.prevent="wb.openFilePreviewPage(file)"
      >
        <div class="file-row-main">
          <a
            class="file-name-btn"
            :href="previewHref(file)"
            :title="file.original_filename"
            target="_blank"
            rel="noopener noreferrer"
            @click.stop
          >
            {{ file.original_filename }}
          </a>
          <div class="file-meta">
            <span>{{ wb.formatSize(file.file_size) }}</span>
            <span>{{ file.upload_time || '-' }}</span>
          </div>
          <div class="file-tags">
            <el-tag size="small" :type="fileTypeTag">{{ fileTypeLabel }}</el-tag>
            <el-tag size="small" :type="wb.parseStatusType(file.parse_status)">
              {{ wb.parseStatusText(file.parse_status) }}
            </el-tag>
          </div>
        </div>
        <div class="file-row-actions" @click.stop>
          <el-button type="danger" link @click="wb.handleDeleteFile(file)">删除</el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, inject } from 'vue'

import { buildFilePreviewPath } from '../../utils/filePreviewWindow'

const props = defineProps({
  title: { type: String, required: true },
  fileType: { type: String, required: true },
  tagType: { type: String, default: 'info' },
  files: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无文件' }
})

const wb = inject('wb')

const fileTypeLabel = computed(() => (props.fileType === 'tender' ? '招标文件' : '投标文件'))
const fileTypeTag = computed(() => (props.fileType === 'tender' ? 'warning' : 'success'))

const previewHref = (file) => buildFilePreviewPath(file) || '#'
</script>

<style scoped>
.file-section {
  margin-bottom: 28px;
}

.file-section:last-child {
  margin-bottom: 0;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}

.section-title {
  font-size: 15px;
  font-weight: 600;
  color: #1d1d1f;
}

.file-list {
  min-height: 80px;
}

.file-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  margin-bottom: 10px;
  border-radius: 12px;
  background: #f5f5f7;
  border: 1px solid rgba(0, 0, 0, 0.04);
  cursor: pointer;
  transition: background 0.2s ease, box-shadow 0.2s ease;
}

.file-row:hover {
  background: #eef6ff;
  box-shadow: 0 2px 12px rgba(0, 113, 227, 0.08);
}

.file-row-main {
  flex: 1;
  min-width: 0;
}

.file-name-btn {
  display: block;
  width: 100%;
  padding: 0;
  margin: 0 0 6px;
  border: none;
  background: none;
  text-align: left;
  font-size: 14px;
  font-weight: 500;
  color: #0071e3;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-decoration: none;
}

.file-name-btn:hover {
  text-decoration: underline;
}

.file-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 8px;
}

.file-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.file-row-actions {
  flex-shrink: 0;
  padding-top: 2px;
}
</style>
