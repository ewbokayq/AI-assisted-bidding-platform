<template>
  <el-dialog v-model="visible" :title="projectType === 'comparison' ? '新建 AI 对标项目' : '新建 AI 评标项目'"
    width="min(480px, 92vw)" :show-close="!saving"
    :close-on-press-escape="!saving" :close-on-click-modal="false" @closed="formRef?.resetFields()">
    <el-form ref="formRef" :model="form" label-position="top" @submit.prevent="submit">
      <el-form-item label="项目名称" prop="project_name" :rules="required('项目名称')">
        <el-input v-model="form.project_name" maxlength="255" placeholder="请输入项目名称" />
      </el-form-item>
      <el-form-item label="招标单位" prop="tender_unit" :rules="required('招标单位')">
        <el-input v-model="form.tender_unit" maxlength="255" placeholder="请输入招标单位" />
      </el-form-item>
      <el-form-item label="备注" prop="remark">
        <el-input v-model="form.remark" type="textarea" :rows="3" placeholder="可选" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submit">创建项目</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ElMessage } from 'element-plus'
import { reactive, ref } from 'vue'
import { createProject } from '../api/projects'

const props = defineProps({ projectType: { type: String, required: true } })
const visible = defineModel({ type: Boolean })
const emit = defineEmits(['created'])
const formRef = ref()
const saving = ref(false)
const form = reactive({ project_name: '', tender_unit: '', remark: '' })
const required = (label) => ({ required: true, whitespace: true, message: '请输入' + label, trigger: 'blur' })

async function submit() {
  if (saving.value || !(await formRef.value.validate().catch(() => false))) return
  saving.value = true
  try {
    const { data } = await createProject({ ...form, project_type: props.projectType })
    ElMessage.success('项目创建成功')
    visible.value = false
    emit('created', data?.id)
  } finally {
    saving.value = false
  }
}
</script>
