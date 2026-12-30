<template>
  <div v-loading="loading" class="project-table" :class="{ compact }">
    <table v-if="projects.length">
      <thead>
        <tr>
          <th>项目名称</th>
          <template v-if="compact">
            <th class="count">招标文件</th>
            <th class="count">投标文件</th>
          </template>
          <template v-else>
            <th>招标单位</th>
            <th>备注</th>
          </template>
          <th class="created">创建时间</th>
          <th class="links" :aria-label="compact ? '进入项目' : '进入或删除项目'"></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="p in projects" :key="p.id" :class="{ comparison: p.project_type === 'comparison' || p.legacy_comparison }">
          <td>
            <div class="project-name">
              <el-icon :size="compact ? 18 : 21"><FolderOpened /></el-icon>
              <div>
                {{ p.project_name }}
                <small>XM{{ String(p.id).padStart(7, '0') }}</small>
                <span v-if="p.legacy_comparison" class="archive">历史对标 · 只读</span>
              </div>
            </div>
          </td>
          <template v-if="compact">
            <td class="count"><span>招标文件</span>{{ p.tender_file_count ?? '—' }}</td>
            <td class="count"><span>投标文件</span>{{ p.bid_file_count ?? '—' }}</td>
          </template>
          <template v-else>
            <td>{{ p.tender_unit }}</td>
            <td class="remark">
              <el-tooltip v-if="p.remark" :content="p.remark" placement="top" popper-class="project-note">
                <span tabindex="0">{{ p.remark }}</span>
              </el-tooltip>
              <template v-else>—</template>
            </td>
          </template>
          <td class="created">{{ p.create_time?.replace('T', ' ').slice(0, 16) }}</td>
          <td class="links">
            <router-link :to="projectLocation(p)" :aria-label="'进入' + p.project_name">
              进入 <el-icon><ArrowRight /></el-icon>
            </router-link>
            <slot v-if="!p.legacy_comparison" name="actions" :project="p" />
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
import { ArrowRight, FolderOpened } from '@element-plus/icons-vue'
import { projectLocation } from '../utils/workbenchNavigation'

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
tr { --accent: var(--wb-primary); --accent-bg: var(--wb-primary-soft); }
tr.comparison { --accent: #08766f; --accent-bg: #e5f7f1; }
.project-name { display: flex; align-items: center; gap: 12px; color: var(--wb-text); font-weight: 600; }
.project-name .el-icon { flex: none; border-radius: 9px; background: var(--accent-bg); color: var(--accent); padding: 9px; }
.project-name small { display: block; font-weight: 400; margin-top: 3px; letter-spacing: .4px; color: var(--wb-muted); }
.compact { min-height: 88px; }
.compact td { padding-block: 10px; }
.compact .project-name .el-icon { padding: 8px; }
.count { width: 13%; text-align: center; font-variant-numeric: tabular-nums; }
td.count { font-size: 16px; font-weight: 600; color: var(--wb-text); }
.count span { display: none; }
.archive { display: inline-block; font-size: 13px; line-height: 24px; padding: 0 9px; border-radius: 6px; font-weight: 400; color: var(--wb-muted); background: #f1f4f8; margin-top: 5px; }
.created { width: 138px; font-variant-numeric: tabular-nums; color: var(--wb-muted); }
.links { width: 130px; text-align: right; white-space: nowrap; }
.compact .links { width: 70px; }
.links a { display: inline-flex; gap: 4px; align-items: center; vertical-align: middle; color: var(--wb-primary); font-weight: 500; text-decoration: none; min-height: 32px; }
.links a:hover { text-decoration: underline; }
.links :slotted(button) { margin-left: 18px; }
.remark span { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
:global(.project-note) { max-width: min(500px, 80vw); white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 980px) {
  table, tbody { display: block; }
  thead { display: none; }
  tr { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 12px; padding: 16px 20px; border-top: 1px solid var(--wb-border); align-items: center; }
  td { grid-column: 1 / -1; padding: 0; border: 0; }
  .created { grid-column: 1; }
  .links, .compact .links { grid-column: 2; width: auto; text-align: right; }
  .created { width: auto; font-size: 13px; }
  .links a { min-height: 38px; }
  .compact tr { grid-template-columns: auto 1fr auto; gap: 6px 16px; padding: 14px 16px; }
  .compact td { padding: 0; }
  .compact td:first-child { grid-column: 1 / 3; }
  .compact .links { grid-column: 3; grid-row: 1; }
  .compact td.count { width: auto; grid-column: auto; font-size: 14px; text-align: left; }
  .count span { display: inline; font-size: 13px; color: var(--wb-muted); margin-right: 6px; font-weight: 400; }
  .compact .created { grid-column: 1 / -1; }
}
</style>
