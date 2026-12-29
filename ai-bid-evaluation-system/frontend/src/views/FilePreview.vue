<template>
  <div class="file-preview-page">
    <header class="preview-toolbar">
      <div class="toolbar-left">
        <span class="preview-brand">附件预览</span>
        <h1 class="preview-title" :title="info?.original_filename">
          {{ info?.original_filename || '加载中…' }}
        </h1>
      </div>
      <div class="toolbar-right">
        <el-button :disabled="!info" type="primary" @click="downloadFile">下载原文件</el-button>
      </div>
    </header>

    <div v-if="previewKind === 'excel' && sheets.length" class="sheet-tabs">
      <button
        v-for="sheet in sheets"
        :key="sheet.index"
        type="button"
        class="sheet-tab"
        :class="{ 'is-active': sheet.index === activeSheetIndex }"
        @click="selectSheet(sheet.index)"
      >
        {{ sheet.name }}
      </button>
      <span v-if="hiddenSheetCount > 0" class="sheet-hidden-hint">另有 {{ hiddenSheetCount }} 个隐藏工作表未展示</span>
    </div>

    <p v-if="limitations.length" class="preview-limitations">
      {{ limitations.join(' ') }}
    </p>

    <main class="preview-main" v-loading="loading" :element-loading-text="loadingText">
      <iframe
        v-if="previewKind === 'pdf' && pdfUrl"
        :src="pdfUrl + pageFragment"
        class="preview-frame"
        title="附件 PDF 预览"
      />
      <iframe
        v-else-if="previewKind === 'excel' && excelHtmlUrl"
        :src="excelHtmlUrl"
        class="preview-frame preview-frame--excel"
        title="Excel 工作表预览"
        sandbox="allow-same-origin"
        referrerpolicy="no-referrer"
      />
      <el-result
        v-else-if="previewKind === 'unsupported' && !loading"
        icon="info"
        title="暂不支持在线预览"
        :sub-title="info?.message || '请下载原文件查看'"
      >
        <template #extra>
          <el-button type="primary" :disabled="!info" @click="downloadFile">下载原文件</el-button>
        </template>
      </el-result>
      <el-result v-else-if="error" icon="error" title="预览失败" :sub-title="error">
        <template #extra>
          <el-button @click="loadPreview">重试</el-button>
          <el-button type="primary" :disabled="!info" @click="downloadFile">下载原文件</el-button>
        </template>
      </el-result>
    </main>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import request, { formatApiErrorMessage } from '../api/request'
import { getFileDownloadUrl } from '../api/files'
import '../styles/file-preview.css'

const route = useRoute()
const info = ref(null)
const loading = ref(false)
const error = ref('')
const pdfUrl = ref('')
const pageFragment = computed(() => /^\d+$/.test(route.query.page) ? '#page=' + route.query.page : '')
const excelHtmlUrl = ref('')
const previewKind = ref('')
const sheets = ref([])
const activeSheetIndex = ref(0)
const hiddenSheetCount = ref(0)
const limitations = ref([])

const loadingText = computed(() => {
  if (previewKind.value === 'excel') return '正在准备 Excel 工作表预览…'
  if (previewKind.value === 'pdf') return '正在准备 PDF 预览…'
  return '正在准备附件预览…'
})

const revokeExcelUrl = () => {
  if (excelHtmlUrl.value) {
    URL.revokeObjectURL(excelHtmlUrl.value)
    excelHtmlUrl.value = ''
  }
}

const revokePdfUrl = () => {
  if (pdfUrl.value) {
    URL.revokeObjectURL(pdfUrl.value)
    pdfUrl.value = ''
  }
}

const loadExcelSheet = async (sheetIndex) => {
  const params = { project_id: route.query.projectId, sheet_index: sheetIndex }
  const html = await request.get(`/api/files/${route.params.fileId}/excel-preview`, {
    params,
    responseType: 'text',
    timeout: 180000,
    silent: true,
    // Bypass JSON envelope handling for raw HTML documents.
    transformResponse: [(data) => data]
  })
  const text = typeof html === 'string' ? html : String(html ?? '')
  if (!text.includes('<table') && !text.includes('<html')) {
    throw new Error('服务器没有返回有效的 Excel HTML 预览')
  }
  revokeExcelUrl()
  excelHtmlUrl.value = URL.createObjectURL(new Blob([text], { type: 'text/html;charset=utf-8' }))
  activeSheetIndex.value = sheetIndex
}

const selectSheet = async (sheetIndex) => {
  if (sheetIndex === activeSheetIndex.value && excelHtmlUrl.value) return
  loading.value = true
  error.value = ''
  try {
    await loadExcelSheet(sheetIndex)
  } catch (exc) {
    error.value = formatApiErrorMessage(exc) || exc.message || '无法加载工作表'
    revokeExcelUrl()
  } finally {
    loading.value = false
  }
}

const loadPreview = async () => {
  loading.value = true
  error.value = ''
  previewKind.value = ''
  sheets.value = []
  limitations.value = []
  hiddenSheetCount.value = 0
  revokePdfUrl()
  revokeExcelUrl()
  try {
    const params = { project_id: route.query.projectId }
    if (!params.project_id) throw new Error('缺少项目 ID，无法验证附件归属')
    const response = await request.get(`/api/files/${route.params.fileId}/attachment-preview-info`, {
      params,
      silent: true
    })
    info.value = response.data
    previewKind.value = info.value.preview_kind || 'unsupported'
    document.title = `附件预览 - ${info.value.original_filename}`

    if (previewKind.value === 'pdf') {
      const pdf = await request.get(info.value.pdf_url, {
        responseType: 'blob',
        timeout: 180000,
        silent: true
      })
      if (pdf.type !== 'application/pdf') throw new Error('服务器没有返回 PDF 文件')
      pdfUrl.value = URL.createObjectURL(pdf)
      return
    }

    if (previewKind.value === 'excel') {
      sheets.value = info.value.sheets || []
      hiddenSheetCount.value = info.value.hidden_sheet_count || 0
      limitations.value = info.value.limitations || []
      const first = sheets.value[0]?.index ?? 0
      await loadExcelSheet(first)
      return
    }
  } catch (exc) {
    if (exc.response?.data instanceof Blob) {
      try {
        const payload = JSON.parse(await exc.response.data.text())
        error.value = payload.message || '无法预览附件'
      } catch {
        error.value = '服务器未能生成附件预览'
      }
    } else {
      error.value = formatApiErrorMessage(exc) || exc.message || '无法预览附件'
    }
  } finally {
    loading.value = false
  }
}

const downloadFile = () => {
  if (!info.value) return
  const url = `${getFileDownloadUrl(info.value.file_id)}?project_id=${info.value.project_id}`
  window.open(url, '_blank')
}

onMounted(loadPreview)
onBeforeUnmount(() => {
  revokePdfUrl()
  revokeExcelUrl()
})
</script>
