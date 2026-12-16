<template>
  <div class="tab-tools">
    <el-card shadow="never" class="workbench-card">
      <template #header>
        <div class="card-header-row">
          <span>文件管理</span>
          <el-button link type="primary" @click="wb.fetchFiles">刷新</el-button>
        </div>
      </template>
      <el-row :gutter="20">
        <el-col :span="12">
          <FileListColumn
            title="招标文件"
            tag-type="warning"
            :files="wb.tenderFiles"
            :loading="wb.filesLoading"
            empty-text="暂无招标文件"
          />
        </el-col>
        <el-col :span="12">
          <FileListColumn
            title="投标文件"
            tag-type="success"
            :files="wb.bidFiles"
            :loading="wb.filesLoading"
            empty-text="暂无投标文件"
          />
        </el-col>
      </el-row>
    </el-card>

    <el-card shadow="never" class="workbench-card">
      <template #header>详细操作 · 按文件</template>
      <FileOperationsTable />
    </el-card>

    <el-row :gutter="20">
      <el-col :xs="24" :md="12">
        <el-card shadow="never" class="workbench-card tool-group">
          <template #header>文档处理</template>
          <p class="group-desc">请在上方表格中选择具体文件执行解析与切片。</p>
        </el-card>
        <el-card shadow="never" class="workbench-card tool-group">
          <template #header>评分规则</template>
          <div class="btn-group">
            <el-button type="primary" :loading="wb.scoreItemLoadingMap[wb.firstTenderFile?.id]" :disabled="!wb.firstTenderFile" @click="wb.handleExtractStructuredRules()">
              提取结构化规则
            </el-button>
            <el-button :disabled="!wb.firstTenderFile" @click="wb.showStructuredRules()">查看结构化规则</el-button>
            <el-button type="danger" :loading="wb.scoreItemLoadingMap[wb.firstTenderFile?.id]" :disabled="!wb.firstTenderFile" @click="wb.handleExtractScoreItems()">
              提取评分规则
            </el-button>
            <el-button :disabled="!wb.firstTenderFile" @click="wb.showScoreRuleTree()">查看评分规则</el-button>
          </div>
        </el-card>
      </el-col>
      <el-col :xs="24" :md="12">
        <el-card shadow="never" class="workbench-card tool-group">
          <template #header>证据检索</template>
          <div class="btn-group">
            <el-button type="primary" :loading="wb.evidenceSearching" @click="wb.handleSearchEvidence">检索投标证据</el-button>
            <el-button type="warning" :loading="wb.vectorIndexing" @click="wb.handleIndexVectors">建立向量索引</el-button>
            <el-button type="success" :loading="wb.vectorSearching" @click="wb.handleVectorSearchEvidence">Reranker精排检索</el-button>
            <el-button @click="wb.showEvidenceResults">查看证据结果</el-button>
          </div>
        </el-card>
        <el-card shadow="never" class="workbench-card tool-group">
          <template #header>AI评分</template>
          <div class="btn-group">
            <el-button type="danger" :loading="wb.aiScoringLoading" @click="wb.handleGenerateAIScore">生成AI评分</el-button>
            <el-button @click="wb.showAIScoreResults">查看评分结果</el-button>
          </div>
        </el-card>
        <el-card shadow="never" class="workbench-card tool-group">
          <template #header>报告</template>
          <div class="btn-group">
            <el-button type="primary" :loading="wb.excelExporting" @click="wb.handleExportExcel">导出Excel</el-button>
            <el-button type="success" :loading="wb.wordExporting" @click="wb.handleExportWord">导出Word</el-button>
          </div>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { inject } from 'vue'

import FileListColumn from './FileListColumn.vue'
import FileOperationsTable from './FileOperationsTable.vue'

const wb = inject('wb')
</script>

<style scoped>
.card-header-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.tool-group {
  margin-bottom: 20px;
}

.group-desc {
  margin: 0;
  font-size: 13px;
  color: #6e6e73;
}

.btn-group {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
</style>
