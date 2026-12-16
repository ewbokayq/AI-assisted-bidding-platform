<template>
  <div class="file-column">
    <div class="column-head">
      <span class="column-title">{{ title }}</span>
      <el-tag :type="tagType" size="small" effect="plain">{{ files.length }} 个</el-tag>
    </div>
    <div v-loading="loading" class="file-scroll">
      <el-empty v-if="!loading && files.length === 0" :description="emptyText" :image-size="64" />
      <div v-for="file in files" :key="file.id" class="file-item">
        <div class="file-name" :title="file.original_filename">{{ file.original_filename }}</div>
        <div class="file-meta">
          <span>{{ wb.formatSize(file.file_size) }}</span>
          <span>{{ file.upload_time || '-' }}</span>
        </div>
        <el-tag size="small" :type="wb.parseStatusType(file.parse_status)">
          {{ wb.parseStatusText(file.parse_status) }}
        </el-tag>
      </div>
    </div>
  </div>
</template>

<script setup>
import { inject } from 'vue'

defineProps({
  title: { type: String, required: true },
  tagType: { type: String, default: 'info' },
  files: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无文件' }
})

const wb = inject('wb')
</script>

<style scoped>
.file-column {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 220px;
}

.column-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.column-title {
  font-weight: 600;
  color: #1d1d1f;
}

.file-scroll {
  flex: 1;
  max-height: 280px;
  overflow-y: auto;
  padding-right: 4px;
}

.file-item {
  padding: 12px 14px;
  border-radius: 12px;
  background: #f5f5f7;
  margin-bottom: 10px;
  border: 1px solid rgba(0, 0, 0, 0.04);
}

.file-name {
  font-size: 14px;
  font-weight: 500;
  color: #1d1d1f;
  margin-bottom: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 8px;
}
</style>
