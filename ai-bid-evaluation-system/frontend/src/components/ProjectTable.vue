<template>
  <div v-loading="loading" class="project-table">
    <table v-if="projects.length">
      <thead>
        <tr>
          <th>项目名称</th>
          <th>招标单位</th>
          <th v-if="!compact">备注</th>
          <th class="created">创建时间</th>
          <th class="actions">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="p in projects" :key="p.id">
          <td>
            <router-link :to="location(p.id)" class="project-name" :title="p.project_name">
              <el-icon :size="21"><FolderOpened /></el-icon>
              <span>{{ p.project_name }}<small>XM{{ String(p.id).padStart(7, '0') }}</small></span>
            </router-link>
          </td>
          <td>{{ p.tender_unit }}</td>
          <td v-if="!compact" class="remark">
            <el-tooltip v-if="p.remark" :content="p.remark" placement="top" popper-class="project-note">
              <span tabindex="0">{{ p.remark }}</span>
            </el-tooltip>
            <template v-else>—</template>
          </td>
          <td class="created">{{ p.create_time?.replace('T', ' ').slice(0, 16) }}</td>
          <td class="actions">
            <router-link :to="location(p.id)">项目详情</router-link>
            <router-link :to="location(p.id, 'evaluation')">AI 评标</router-link>
            <router-link :to="location(p.id, 'compare')">AI 对标</router-link>
            <slot name="actions" :project="p" />
          </td>
        </tr>
      </tbody>
    </table>
    <el-empty v-else-if="!loading" :description="emptyText" :image-size="72">
      <slot name="empty" />
    </el-empty>
  </div>
</template>

<script setup>
import { FolderOpened } from '@element-plus/icons-vue'
import { buildProjectWorkbenchLocation as location } from '../utils/workbenchNavigation'

defineProps({
  projects: { type: Array, required: true },
  loading: Boolean,
  compact: Boolean,
  emptyText: { type: String, default: '暂无项目' }
})
</script>

<style scoped>
.project-table { min-height: 148px; font-size: 14px; }
table { width: 100%; border-collapse: collapse; table-layout: fixed; }
th, td { padding: 14px 20px; text-align: left; overflow-wrap: anywhere; }
th { background: #f6f8fc; color: var(--wb-muted); font-weight: 500; font-size: 13px; }
td { border-top: 1px solid #e9eef4; color: var(--el-text-color-regular); }
tbody tr:hover { background: #f8fbff; }
a { color: var(--wb-primary); text-decoration: none; }
a:hover { text-decoration: underline; }
.project-name { display: flex; align-items: center; gap: 12px; color: var(--wb-text); font-weight: 600; }
.project-name .el-icon { flex: none; border-radius: 9px; background: var(--wb-primary-soft); color: var(--wb-primary); padding: 9px; }
.project-name small { display: block; font-weight: 400; margin-top: 3px; letter-spacing: .4px; color: var(--wb-muted); }
.created { width: 138px; font-variant-numeric: tabular-nums; color: var(--wb-muted); }
.actions { width: 238px; text-align: right; white-space: nowrap; }
.actions a + a, .actions :slotted(button) { margin-left: 18px; }
.remark span { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
:global(.project-note) { max-width: min(500px, 80vw); white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 980px) {
  table, tbody { display: block; }
  thead { display: none; }
  tr { display: flex; flex-direction: column; gap: 6px; padding: 16px 20px; border-top: 1px solid var(--wb-border); }
  td { padding: 0; border: 0; }
  .created { width: auto; font-size: 13px; }
  .actions { width: auto; text-align: left; margin-top: 8px; }
}
</style>
