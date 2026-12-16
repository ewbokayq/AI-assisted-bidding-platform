<template>
  <section>
    <div class="page-header">
      <div>
        <el-button link @click="goWorkbench">返回项目详情</el-button>
        <h2>{{ title }}</h2>
        <p>请选择文件上传到当前项目，后续阶段将接入文档解析、Embedding 和评标分析。</p>
      </div>
    </div>

    <el-card shadow="never" class="upload-card">
      <el-upload
        drag
        :auto-upload="false"
        :limit="1"
        :accept="fileType === 'tender' ? '.xlsx,.xls' : undefined"
        :on-change="handleChange"
        :on-remove="handleRemove"
      >
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div class="el-upload__text">拖拽文件到此处，或 <em>点击选择文件</em></div>
        <template #tip>
          <div class="el-upload__tip">
            {{
              fileType === 'tender'
                ? '仅支持 Excel 文件（.xlsx、.xls）'
                : '投标文件继续支持系统原有格式；当前阶段仅保存原始文件。'
            }}
          </div>
        </template>
      </el-upload>

      <div class="footer-actions">
        <el-button @click="goWorkbench">取消</el-button>
        <el-button type="primary" :loading="uploading" :disabled="!selectedFile" @click="submitUpload">
          开始上传
        </el-button>
      </div>
    </el-card>
  </section>
</template>

<script setup>
import { UploadFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { uploadProjectFile } from '../api/files'
import { validateUploadFile } from '../utils/fileUploadPolicy'
import { buildProjectWorkbenchLocation, rememberLastProjectId } from '../utils/workbenchNavigation'

const route = useRoute()
const router = useRouter()
const projectId = route.params.id
const fileType = route.params.fileType

const selectedFile = ref(null)
const uploading = ref(false)

const title = computed(() => (fileType === 'tender' ? '上传招标文件' : '上传投标文件'))

const goWorkbench = () => {
  rememberLastProjectId(projectId)
  router.push(buildProjectWorkbenchLocation(projectId, 'info'))
}

const handleChange = (uploadFile) => {
  const raw = uploadFile.raw
  const error = validateUploadFile(fileType, uploadFile.name || raw?.name)
  if (error) {
    ElMessage.error(error)
    selectedFile.value = null
    return
  }
  selectedFile.value = raw
}

const handleRemove = () => {
  selectedFile.value = null
}

const submitUpload = async () => {
  if (!selectedFile.value) {
    ElMessage.warning('请先选择文件')
    return
  }
  const error = validateUploadFile(fileType, selectedFile.value.name)
  if (error) {
    ElMessage.error(error)
    return
  }

  uploading.value = true
  try {
    await uploadProjectFile({
      projectId,
      fileType,
      file: selectedFile.value
    })
    ElMessage.success('文件上传成功')
    goWorkbench()
  } finally {
    uploading.value = false
  }
}
</script>

<style scoped>
.page-header {
  margin-bottom: 20px;
}

.page-header h2 {
  margin: 8px 0;
  color: #111827;
}

.page-header p {
  margin: 0;
  color: #6b7280;
}

.upload-card {
  max-width: 760px;
}

.footer-actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 28px;
}
</style>
