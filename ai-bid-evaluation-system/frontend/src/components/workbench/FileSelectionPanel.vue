<template>
  <section class="picker-block">
    <div class="picker-head">
      <h3>{{ title }}</h3>
      <small v-if="files.length">已选 {{ selected.length }} / {{ files.length }}</small>
    </div>
    <p v-if="!files.length" class="missing">尚未添加{{ title }}，请前往「评标文件」准备材料。</p>
    <div v-else class="picker-grid">
      <div v-for="file in files" :key="file.id" class="picker-card" :class="{ selected: selected.includes(file.id) }">
        <label>
          <input type="checkbox" :checked="selected.includes(file.id)" :disabled="wb.evaluationStarting"
                 :aria-label="'选择' + file.original_filename" @change="$emit('toggle', file.id)" />
          <span>
            <strong :title="file.original_filename">{{ file.original_filename }}</strong>
            <small>
              <span>{{ wb.formatSize(file.file_size) }}</span>
              <time v-if="file.upload_time" :datetime="file.upload_time">{{ file.upload_time.replace('T', ' ').slice(0,16) }}</time>
              <span v-if="file.parse_status === 'failed'" class="warning">解析失败</span>
              <span v-else-if="file.parse_status === 'success'">已解析</span>
            </small>
          </span>
        </label>
        <a :href="buildFilePreviewPath(file)" :aria-label="'预览' + file.original_filename"
           target="_blank" rel="noopener noreferrer" title="预览文件"><el-icon><View /></el-icon></a>
      </div>
    </div>
  </section>
</template>

<script setup>
import { inject } from 'vue'
import { View } from '@element-plus/icons-vue'
import { buildFilePreviewPath } from '../../utils/filePreviewWindow'

defineProps({ title: String, files: Array, selected: Array })
defineEmits(['toggle'])
const wb = inject('wb')
</script>

<style scoped>
.picker-head, .picker-card, label { display: flex; align-items: center; gap: 10px; }
.picker-head { justify-content: space-between; margin-bottom: 10px; }
h3 { font-size: 14px; margin: 0; }
small, .missing { font-size: 13px; color: var(--wb-muted); }
.missing { line-height: 1.7; background: #f6f9fc; border-radius: 9px; padding: 14px; margin: 0; }
.picker-grid { display: grid; gap: 8px; max-height: 294px; overflow: auto; }
.picker-card { min-width: 0; padding-right: 8px; border: 1px solid var(--wb-border); border-radius: 9px; }
.picker-card:hover, .picker-card:focus-within { border-color: var(--wb-primary); }
.selected { background: #f2f7ff; border-color: #aac6f7; }
label { cursor: pointer; min-width: 0; padding: 12px 0 12px 14px; flex: 1; }
input { flex: none; width: 16px; height: 16px; accent-color: var(--wb-primary); margin: 0; cursor: pointer; }
label > span { min-width: 0; }
strong { display: block; font-size: 14px; font-weight: 500; line-height: 1.45; overflow-wrap: anywhere; }
label small { display: flex; flex-wrap: wrap; gap: 3px 9px; font-size: 12px; margin-top: 4px; }
label small > * { white-space: nowrap; }
.warning { color: #b03b2e; }
a { display: inline-flex; padding: 8px; font-size: 18px; color: #47658b; border-radius: 5px; }
a:hover { color: var(--wb-primary); background: #e4edfb; }
</style>
