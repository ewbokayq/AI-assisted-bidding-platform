<template>
  <el-table v-loading="wb.filesLoading" :data="wb.files" empty-text="暂无上传文件" class="ops-table">
    <el-table-column prop="original_filename" label="文件名" min-width="200" show-overflow-tooltip />
    <el-table-column label="类型" width="100">
      <template #default="{ row }">
        <el-tag :type="row.file_type === 'tender' ? 'warning' : 'success'" size="small">
          {{ row.file_type === 'tender' ? '招标' : '投标' }}
        </el-tag>
      </template>
    </el-table-column>
    <el-table-column label="大小" width="100">
      <template #default="{ row }">{{ wb.formatSize(row.file_size) }}</template>
    </el-table-column>
    <el-table-column label="解析状态" width="100">
      <template #default="{ row }">
        <el-tag :type="wb.parseStatusType(row.parse_status)" size="small">
          {{ wb.parseStatusText(row.parse_status) }}
        </el-tag>
      </template>
    </el-table-column>
    <el-table-column label="操作" min-width="420" fixed="right">
      <template #default="{ row }">
        <el-button type="primary" link :loading="wb.parseLoadingMap[row.id]" @click="wb.handleParse(row)">
          解析文件
        </el-button>
        <el-button type="warning" link :loading="wb.chunkLoadingMap[row.id]" @click="wb.handleGenerateChunks(row)">
          生成切片
        </el-button>
        <el-button type="success" link @click="wb.showParseResult(row)">查看解析结果</el-button>
        <el-button type="info" link @click="wb.showChunks(row)">查看切片</el-button>
        <template v-if="row.file_type === 'tender'">
          <el-button
            type="danger"
            link
            :loading="wb.scoreItemLoadingMap[row.id]"
            @click="wb.handleExtractScoreItems(row)"
          >
            提取评分项
          </el-button>
          <el-button type="primary" link @click="wb.showScoreRuleTree(row)">查看评分规则</el-button>
        </template>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import { inject } from 'vue'

const wb = inject('wb')
</script>

