<template>
  <section class="project-panel file-select-card">
    <header class="project-toolbar">
      <h2><el-icon><FolderOpened /></el-icon>评标文件</h2>
      <el-button v-if="wb.files.length" type="primary" link @click="goToFiles">
        管理评标文件 <el-icon><ArrowRight /></el-icon>
      </el-button>
    </header>
    <div v-if="wb.filesError" class="empty">
      <p>{{ wb.filesError }}</p>
      <el-button :loading="wb.filesLoading" @click="wb.loadEvaluationStatus({ force: true })">重新加载</el-button>
    </div>
    <div v-else-if="!wb.files.length" class="empty" v-loading="wb.filesLoading">
      <template v-if="!wb.filesLoading">
        <svg viewBox="0 0 106 78" width="96" height="70" fill="none" aria-hidden="true">
          <rect x="51" y="8" width="41" height="54" rx="5" transform="rotate(11 51 8)" fill="#dbe9ff" stroke="#90b2ef"/>
          <rect x="19" y="14" width="41" height="54" rx="5" transform="rotate(-10 19 14)" fill="#eef5ff" stroke="#90b2ef"/>
          <path d="M35 14Q35 9 40 9H65L79 23V65Q79 70 74 70H40Q35 70 35 65Z" fill="white" stroke="#427ad6" stroke-width="2"/>
          <path d="M65 10V20Q65 23 68 23H78" stroke="#427ad6" stroke-width="2"/>
          <path d="M45 30H57M45 39H69M45 48H65M45 57H55" stroke="#97b9ef" stroke-width="3" stroke-linecap="round"/>
          <circle cx="76" cy="59" r="12" fill="#255fc5" stroke="white" stroke-width="2"/>
          <path d="M71 59L75 63L82 55" stroke="white" stroke-width="2" stroke-linecap="round"/>
        </svg>
        <div>
          <strong>还没有评标文件</strong>
          <p>请先在「评标文件」中添加招标文件和投标文件，每类至少一份。</p>
        </div>
        <el-button type="primary" @click="goToFiles">前往评标文件 <el-icon class="el-icon--right"><ArrowRight /></el-icon></el-button>
      </template>
    </div>
    <div v-else class="eval-file-picker">
      <FileSelectionPanel title="招标文件" :files="wb.tenderFiles" :selected="wb.selectedTenderFileIds"
                          @toggle="wb.toggleTenderFile" />
      <FileSelectionPanel title="投标文件" :files="wb.bidFiles" :selected="wb.selectedBidFileIds"
                          @toggle="wb.toggleBidFile" />
    </div>
    <p v-if="wb.evaluationFileHistoryHint" class="previous">{{ wb.evaluationFileHistoryHint }}</p>
  </section>
</template>

<script setup>
import { inject } from 'vue'
import { ArrowRight, FolderOpened } from '@element-plus/icons-vue'
import FileSelectionPanel from './FileSelectionPanel.vue'

const wb = inject('wb')
function goToFiles() {
  wb.activeTab = 'info'
}
</script>

<style scoped>
.eval-file-picker { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 22px; padding: 2px 22px 22px; }
.empty { display: flex; flex-direction: column; align-items: center; text-align: center; gap: 14px; min-height: 165px; padding: 0 22px 26px; }
.empty strong { font-size: 16px; }
.empty p, .previous { font-size: 14px; line-height: 1.6; color: var(--wb-muted); margin: 5px 0 0; }
.previous { white-space: pre-line; overflow-wrap: anywhere; margin: 0 22px 18px; color: #496581; }
@media(max-width: 760px) {
  .eval-file-picker { grid-template-columns: minmax(0,1fr); padding: 0 16px 16px; }
}
</style>
