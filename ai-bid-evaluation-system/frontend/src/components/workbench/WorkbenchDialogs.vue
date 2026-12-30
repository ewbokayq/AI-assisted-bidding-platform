<template>
  <div class="workbench-dialogs">
    <el-dialog
      v-model="wb.stepFilePickDialogVisible"
      :title="wb.stepFilePickTitle"
      width="520px"
      destroy-on-close
      @close="wb.cancelStepFilePick"
    >
      <div class="step-file-pick-list">
        <button
          v-for="file in wb.stepFilePickCandidates"
          :key="file.id"
          type="button"
          class="step-file-pick-item"
          @click="wb.confirmStepFilePick(file)"
        >
          <span class="step-file-pick-name">{{ file.original_filename }}</span>
          <el-tag size="small" :type="file.file_type === 'tender' ? 'warning' : 'success'">
            {{ file.file_type === 'tender' ? '招标' : '投标' }}
          </el-tag>
        </button>
      </div>
    </el-dialog>

    <el-dialog
      v-model="wb.parseFilePickDialogVisible"
      title="查看解析结果"
      width="620px"
      destroy-on-close
    >
      <div class="evidence-combo-header">
        <div class="evidence-combo-title">当前文件组合：</div>
        <div class="evidence-combo-line">招标：{{ wb.selectedTenderFileText }}</div>
        <div class="evidence-combo-line">投标：{{ wb.selectedBidFileText }}</div>
      </div>

      <div v-if="wb.parseFilePickTenderFiles.length" class="parse-file-pick-section">
        <h4 class="parse-file-pick-heading">招标文件</h4>
        <div
          v-for="file in wb.parseFilePickTenderFiles"
          :key="`tender-${file.file_id}`"
          class="parse-file-pick-row"
        >
          <span class="parse-file-pick-name">{{ file.original_filename || file.filename }}</span>
          <el-button type="primary" link @click="wb.showParseResultByFileId(file.file_id, file.original_filename || file.filename)">
            查看解析结果
          </el-button>
        </div>
      </div>

      <div v-if="wb.parseFilePickBidFiles.length" class="parse-file-pick-section">
        <h4 class="parse-file-pick-heading">投标文件</h4>
        <div
          v-for="file in wb.parseFilePickBidFiles"
          :key="`bid-${file.file_id}`"
          class="parse-file-pick-row"
        >
          <span class="parse-file-pick-name">{{ file.original_filename || file.filename }}</span>
          <el-button type="primary" link @click="wb.showParseResultByFileId(file.file_id, file.original_filename || file.filename)">
            查看解析结果
          </el-button>
        </div>
      </div>

      <el-empty
        v-if="!wb.parseFilePickTenderFiles.length && !wb.parseFilePickBidFiles.length"
        description="当前组合暂无可查看的解析文件"
      />
    </el-dialog>

    <el-dialog
      v-model="wb.chunkModeDialogVisible"
      title="选择切片方式"
      width="720px"
      :close-on-click-modal="false"
      destroy-on-close
    >
      <p class="chunk-mode-tip">每个文件单选一种方式，打开时已选中普通切片。点击底部「确认」后才会开始；取消或关闭不会切片。</p>
      <div v-if="wb.chunkModeFiles.length" class="chunk-mode-list">
        <div v-for="file in wb.chunkModeFiles" :key="file.file_id" class="chunk-mode-row">
          <div class="chunk-mode-name" :title="file.file_name">
            <el-tag size="small" effect="plain">{{ file.file_type === 'tender' ? '招标' : '投标' }}</el-tag>
            <span>{{ file.file_name }}</span>
          </div>
          <el-radio-group v-model="file.mode">
            <el-radio label="plain" value="plain">普通切片</el-radio>
            <el-radio label="chapter" value="chapter">按章节切片</el-radio>
          </el-radio-group>
        </div>
      </div>
      <el-empty v-else description="当前没有需要切片的文件" />
      <template #footer>
        <el-button @click="wb.chunkModeDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="wb.chunkModeSaving" @click="wb.submitChunkModes">
          确认
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="wb.outlineConfirmDialogVisible"
      :title="wb.outlineViewReadonly ? '历史大纲与切片策略（只读）' : '文档大纲识别与切片策略确认'"
      width="98vw"
      class="outline-confirm-dialog"
      destroy-on-close
    >
      <el-alert
        v-if="wb.outlineViewReadonly"
        title="正在查看历史执行快照中的大纲与确认结果，不可修改，也不会重新触发评标。"
        type="info"
        show-icon
        :closable="false"
        class="history-readonly-alert"
      />
      <div v-loading="wb.outlineDialogLoading" class="outline-confirm-layout">
        <div v-if="wb.outlineBidConfirmFiles.length" class="outline-file-tabs">
          <el-tabs
            :model-value="String(wb.outlineActiveFileId || '')"
            @tab-change="(name) => wb.switchOutlineFile(Number(name))"
          >
            <el-tab-pane
              v-for="file in wb.outlineBidConfirmFiles"
              :key="file.file_id"
              :name="String(file.file_id)"
            >
              <template #label>
                <span class="outline-tab-label">
                  <span>{{ file.file_name || ('文件#' + file.file_id) }}</span>
                  <el-tag size="small" :type="wb.outlineStatusTagType(file.confirmation_status)">
                    {{ wb.outlineStatusText(file.confirmation_status) }}
                  </el-tag>
                </span>
              </template>
            </el-tab-pane>
          </el-tabs>
        </div>

        <div class="outline-left-panel">
          <h4 class="outline-section-title">区域1：文档大纲预览</h4>
          <div class="outline-left-body">
            <el-empty v-if="!wb.activeOutlineProfile" description="暂无当前文件大纲识别结果" />
            <template v-else>
              <div
                class="outline-current-file-name"
                :title="wb.activeOutlineProfile.file_name || ('文件#' + wb.activeOutlineProfile.file_id)"
              >
                {{ wb.activeOutlineProfile.file_name || ('文件#' + wb.activeOutlineProfile.file_id) }}
              </div>
              <el-tree
                :data="wb.activeOutlineProfile.outline_tree || []"
                node-key="node_id"
                :expand-on-click-node="false"
                default-expand-all
              >
                <template #default="{ data }">
                  <span class="outline-tree-node">
                    <span class="outline-tree-title" :title="data.title">{{ data.title }}</span>
                    <el-tag size="small" type="info">{{ data.pattern_label }}</el-tag>
                    <el-tag size="small" effect="plain">{{ data.page_start }}-{{ data.page_end }}页</el-tag>
                  </span>
                </template>
              </el-tree>
            </template>
          </div>
        </div>

        <div class="outline-right-panel">
          <div class="outline-section outline-section--rules">
            <h4 class="outline-section-title">区域2：标题层级规则配置</h4>
            <div class="outline-section-body">
              <p class="outline-tip">当前文件独立配置标题层级规则，修改不会影响其他投标文件。</p>
              <div v-if="wb.outlineLevelRules.length" class="outline-rules-list">
                <div
                  v-for="(rule, index) in wb.outlineLevelRules"
                  :key="index"
                  class="outline-rule-item"
                >
                  <span class="outline-rule-label">第{{ wb.chineseOrdinal(rule.level_index) }}层级</span>
                  <el-select
                    :model-value="rule.pattern_key"
                    size="small"
                    placeholder="选择标题格式"
                    class="outline-rule-select"
                    :disabled="wb.outlineViewReadonly"
                    @change="(val) => wb.onOutlineRuleFormatChange(rule, val)"
                  >
                    <el-option
                      v-for="opt in wb.outlineTitleFormatOptions"
                      :key="opt.pattern_key"
                      :label="`${opt.label}（${opt.example}）`"
                      :value="opt.pattern_key"
                    />
                  </el-select>
                  <el-button
                    v-if="!wb.outlineViewReadonly"
                    type="danger"
                    link
                    @click="wb.handleRemoveOutlineLevel(index)"
                  >
                    删除
                  </el-button>
                </div>
              </div>
              <el-empty v-else description="暂无可配置层级规则" />
              <div v-if="!wb.outlineViewReadonly" class="outline-rule-actions">
                <el-button size="small" @click="wb.handleAddOutlineLevel">新增层级</el-button>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="wb.outlineDialogLoading"
                  @click="wb.handleSaveOutlineRules"
                >
                  保存规则并重新生成大纲
                </el-button>
                <el-button size="small" type="primary" @click="wb.handleConfirmLevelRules">
                  确认标题层级规则
                </el-button>
              </div>
            </div>
          </div>

          <div class="outline-section outline-section--strategy">
            <h4 class="outline-section-title">区域3：切片策略</h4>
            <div class="outline-section-body outline-section-body--strategy">
              <template v-if="wb.outlineRegion3Visible">
                <p class="outline-tip">请选择按哪个层级进行切片：</p>
                <el-radio-group
                  v-if="wb.outlineLevelOptions.length"
                  v-model="wb.outlineSelectedChunkLevel"
                  class="outline-level-radios"
                  :disabled="wb.outlineViewReadonly"
                >
                  <el-radio
                    v-for="item in wb.outlineLevelOptions"
                    :key="item.value"
                    :label="item.value"
                  >
                    {{ item.label }}
                  </el-radio>
                </el-radio-group>
                <p v-else class="outline-section-hint outline-section-hint--inline">
                  暂无可选切片层级，请先保存并确认标题层级规则
                </p>
              </template>
              <p v-else class="outline-section-hint">
                请先确认标题层级规则后选择切片策略
              </p>
            </div>
            <div v-if="!wb.outlineViewReadonly" class="outline-section-actions">
              <el-button
                v-show="wb.outlineRegion3Visible"
                size="small"
                type="primary"
                :loading="wb.outlineDialogLoading"
                :disabled="!wb.outlineLevelOptions.length"
                @click="wb.handleConfirmChunkStrategy"
              >
                确认切片策略
              </el-button>
            </div>
          </div>

          <div class="outline-section outline-section--preview">
            <h4 class="outline-section-title">区域4：切片预览</h4>
            <div class="outline-section-body outline-preview-body">
              <div v-show="wb.outlineRegion4Visible" class="outline-preview-content">
                <el-descriptions :column="1" border size="small" class="outline-preview-summary">
                  <el-descriptions-item label="当前切片层级">
                    {{ wb.outlineSelectedLevelText }}
                  </el-descriptions-item>
                  <el-descriptions-item label="预计生成 chunk">
                    {{ wb.outlineSelectedPreview?.estimated_chunk_count ?? 0 }} 个
                  </el-descriptions-item>
                  <el-descriptions-item label="章节数量">
                    {{ wb.outlineSelectedPreview?.section_count ?? 0 }} 个 section
                  </el-descriptions-item>
                  <el-descriptions-item label="包含 fallback section">
                    {{ wb.outlineSelectedPreview?.includes_fallback_section ? '是' : '否' }}
                  </el-descriptions-item>
                  <el-descriptions-item label="最大 chunk 长度">
                    {{ wb.outlineSelectedPreview?.max_chunk_length ?? 3000 }} 字以内
                  </el-descriptions-item>
                </el-descriptions>
                <div v-if="wb.outlineSelectedPreview" class="outline-preview-file">
                  <div
                    class="outline-preview-file-name"
                    :title="wb.outlineSelectedPreview.file_name || wb.outlineProfileNameMap[wb.outlineSelectedPreview.file_id] || ('文件#' + wb.outlineSelectedPreview.file_id)"
                  >
                    {{ wb.outlineSelectedPreview.file_name || wb.outlineProfileNameMap[wb.outlineSelectedPreview.file_id] || ('文件#' + wb.outlineSelectedPreview.file_id) }}
                    <span class="outline-preview-file-meta">
                      {{ wb.outlineSelectedPreview.section_count }} 个 section / {{ wb.outlineSelectedPreview.estimated_chunk_count }} 个 chunk
                    </span>
                  </div>
                  <ol class="outline-preview-list">
                    <li v-for="(section, idx) in (wb.outlineSelectedPreview.sections || [])" :key="idx">
                      <span class="outline-preview-title" :title="section.title">{{ section.title }}</span>
                      <el-tag v-if="section.is_fallback_section" size="small" type="info" class="outline-preview-tag">
                        未细分兜底
                      </el-tag>
                      <div
                        class="outline-preview-path"
                        :title="section.section_path || section.title_path"
                      >
                        {{ section.section_path || section.title_path }}
                      </div>
                      <span class="outline-preview-meta">
                        内容约 {{ section.content_chars }} 字 /
                        预计 {{ section.estimated_chunk_count }} 个 chunk
                        <span v-if="section.over_limit" class="outline-preview-over">（预计拆分为 {{ section.estimated_chunk_count }} 个 chunk）</span>
                      </span>
                    </li>
                  </ol>
                </div>
                <el-empty
                  v-else
                  description="所选层级暂无可切片章节，请调整层级规则或切片层级"
                />
              </div>
              <p v-show="!wb.outlineRegion4Visible" class="outline-section-hint">
                请先确认切片策略后查看切片预览
              </p>
            </div>
          </div>
        </div>
      </div>

      <template #footer>
        <div class="dialog-footer outline-dialog-footer">
          <div class="outline-footer-left">
            <el-button :disabled="wb.outlineActiveFileIndex <= 0" @click="wb.handlePrevOutlineFile">上一个文件</el-button>
            <el-button
              :disabled="wb.outlineActiveFileIndex < 0 || wb.outlineActiveFileIndex >= wb.outlineBidConfirmFiles.length - 1"
              @click="wb.handleNextOutlineFile"
            >
              下一个文件
            </el-button>
          </div>
          <div class="outline-footer-right">
            <template v-if="wb.outlineViewReadonly">
              <el-button type="primary" @click="wb.outlineConfirmDialogVisible = false">关闭</el-button>
            </template>
            <template v-else>
              <el-button :loading="wb.outlineDialogLoading" @click="wb.handleReRecognizeOutline">重新识别标题</el-button>
              <el-button
                type="warning"
                :loading="wb.outlineDialogLoading"
                :disabled="!wb.outlineAllBidFilesConfirmed"
                @click="wb.handleContinueEvaluation"
              >
                继续评标
              </el-button>
            </template>
          </div>
        </div>
      </template>
    </el-dialog>

    <el-dialog v-model="wb.resultDialogVisible" :title="wb.parseResultDialogTitle" width="720px" destroy-on-close>
      <el-descriptions :column="1" border>
        <el-descriptions-item label="解析状态">
          <el-tag :type="wb.parseStatusType(wb.parseResult?.parse_status)">
            {{ wb.parseStatusText(wb.parseResult?.parse_status) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="解析方式">{{ wb.parseResult?.parser || '-' }}</el-descriptions-item>
        <el-descriptions-item label="文档类型">{{ wb.documentTypeText(wb.parseResult?.document_type) }}</el-descriptions-item>
        <el-descriptions-item label="总页数">{{ wb.parseResult?.total_pages || '-' }}</el-descriptions-item>
        <el-descriptions-item label="文字页数量">{{ wb.parseResult?.text_pages ?? '-' }}</el-descriptions-item>
        <el-descriptions-item label="图片页数量">{{ wb.parseResult?.image_pages ?? '-' }}</el-descriptions-item>
        <el-descriptions-item label="Markdown路径">{{ wb.parseResult?.markdown_path || '-' }}</el-descriptions-item>
        <el-descriptions-item label="JSON路径">{{ wb.parseResult?.json_path || '-' }}</el-descriptions-item>
        <el-descriptions-item label="文本路径">{{ wb.parseResult?.text_path || '-' }}</el-descriptions-item>
        <el-descriptions-item label="解析时间">{{ wb.parseResult?.parse_time || '-' }}</el-descriptions-item>
      </el-descriptions>
      <div class="result-section">
        <el-button type="primary" @click="wb.showTableValidationFromParseDialog">查看表格结构化结果</el-button>
      </div>
      <div class="result-section">
        <h3>内容预览</h3>
        <el-input :model-value="wb.parseResult?.content_preview || '暂无内容预览'" type="textarea" :rows="10" readonly />
      </div>
      <div v-if="wb.parseResult?.merged_text_preview" class="result-section">
        <h3>merged_text 预览</h3>
        <el-input :model-value="wb.parseResult.merged_text_preview" type="textarea" :rows="8" readonly />
      </div>
      <div v-if="(wb.parseResult?.tables || []).length" class="result-section">
        <h3>表格解析结果（{{ (wb.parseResult?.tables || []).length }}）</h3>
        <el-tabs>
          <el-tab-pane label="原始表格预览">
            <el-collapse>
              <el-collapse-item
                v-for="(table, index) in (wb.parseResult?.tables || [])"
                :key="table.table_id || `${table.source_sheet || 'table'}-${index}`"
                :title="`${table.title || table.table_id || `表格${index + 1}`}`"
                :name="String(index)"
              >
                <el-descriptions :column="2" border size="small" class="table-meta">
                  <el-descriptions-item label="table_id">{{ table.table_id || '-' }}</el-descriptions-item>
                  <el-descriptions-item label="source_type">{{ table.source_type || '-' }}</el-descriptions-item>
                  <el-descriptions-item label="sheet">{{ table.source_sheet || table.sheet_name || '-' }}</el-descriptions-item>
                  <el-descriptions-item label="page_no">{{ table.page_no ?? '-' }}</el-descriptions-item>
                </el-descriptions>
                <el-input
                  :model-value="table.markdown_table || table.plain_text || '暂无表格内容'"
                  type="textarea"
                  :rows="10"
                  readonly
                />
              </el-collapse-item>
            </el-collapse>
          </el-tab-pane>
          <el-tab-pane label="结构化JSON">
            <el-collapse>
              <el-collapse-item
                v-for="(table, index) in (wb.parseResult?.tables || [])"
                :key="`json-${table.table_id || index}`"
                :title="`${table.title || table.table_id || `表格${index + 1}`}`"
                :name="`json-${index}`"
              >
                <el-input
                  :model-value="JSON.stringify(table, null, 2)"
                  type="textarea"
                  :rows="16"
                  readonly
                />
              </el-collapse-item>
            </el-collapse>
          </el-tab-pane>
        </el-tabs>
      </div>
      <div v-if="wb.parseResult?.error_message" class="result-section">
        <h3>错误信息</h3>
        <el-alert :title="wb.parseResult.error_message" type="error" show-icon :closable="false" />
      </div>
    </el-dialog>

    <el-dialog
      v-model="wb.tableValidationDialogVisible"
      :title="wb.tableValidationFileName ? `表格结构化解析验证 - ${wb.tableValidationFileName}` : '表格结构化解析验证'"
      width="1180px"
      destroy-on-close
    >
      <div v-loading="wb.tableValidationLoading">
        <el-empty v-if="!wb.tableValidationTables.length" description="该文件暂无结构化表格结果" />
        <el-collapse v-else>
          <el-collapse-item
            v-for="(table, index) in wb.tableValidationTables"
            :key="table.table_id || `table-${index}`"
            :name="String(index)"
          >
            <template #title>
              <span class="table-validate-title">
                {{ table.title || table.table_id || `表格${index + 1}` }}
                <el-tag size="small" class="table-validate-tag">table_id: {{ table.table_id || '-' }}</el-tag>
              </span>
            </template>

            <el-alert
              v-if="table.structure_confidence === 'low'"
              type="warning"
              :closable="false"
              show-icon
              title="该表格结构识别置信度较低，请人工复核。"
              class="table-validate-alert"
            />

            <el-descriptions :column="4" border size="small" class="table-meta">
              <el-descriptions-item label="table_id">{{ table.table_id || '-' }}</el-descriptions-item>
              <el-descriptions-item label="source_type">{{ table.source_type || '-' }}</el-descriptions-item>
              <el-descriptions-item label="sheet_name">{{ table.sheet_name || table.source_sheet || '-' }}</el-descriptions-item>
              <el-descriptions-item label="page_no">{{ table.page_no ?? '-' }}</el-descriptions-item>
              <el-descriptions-item label="structure_confidence">{{ table.structure_confidence || '-' }}</el-descriptions-item>
              <el-descriptions-item label="warning">{{ table.warning || '-' }}</el-descriptions-item>
              <el-descriptions-item label="merged_cells">{{ table.merged_cells_count ?? (table.merged_cells || []).length }}</el-descriptions-item>
              <el-descriptions-item label="rows">{{ table.row_count ?? (table.rows || []).length }}</el-descriptions-item>
              <el-descriptions-item label="headers" :span="4">
                <el-input :model-value="JSON.stringify(table.headers || [], null, 2)" type="textarea" :rows="3" readonly />
              </el-descriptions-item>
            </el-descriptions>

            <el-tabs>
              <el-tab-pane label="原始表格预览">
                <div class="table-preview-wrap">
                  <table class="table-preview-grid">
                    <tbody>
                      <tr v-for="(row, rowIndex) in table.previewRows" :key="`r-${rowIndex}`">
                        <td
                          v-for="(cell, cellIndex) in row.cells"
                          v-show="!cell.hidden"
                          :key="`c-${rowIndex}-${cellIndex}`"
                          :rowspan="cell.rowspan"
                          :colspan="cell.colspan"
                          :class="{ 'is-header': row.kind === 'header' }"
                        >
                          <div>{{ cell.value || '-' }}</div>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </el-tab-pane>
              <el-tab-pane label="结构化JSON">
                <div class="table-json-actions">
                  <el-button size="small" @click="wb.copyTableJson(table)">复制JSON</el-button>
                </div>
                <el-input
                  :model-value="JSON.stringify(table.structured_table_json || table, null, 2)"
                  type="textarea"
                  :rows="14"
                  readonly
                />
              </el-tab-pane>
              <el-tab-pane label="进入Chunk后的文本">
                <el-input :model-value="table.chunk_text || table.plain_text || '-'" type="textarea" :rows="12" readonly />
              </el-tab-pane>
            </el-tabs>
          </el-collapse-item>
        </el-collapse>
      </div>
    </el-dialog>

    <el-dialog v-model="wb.chunksDialogVisible" title="文档切片" width="980px" destroy-on-close>
      <p v-if="!wb.chunksLoading && wb.chunks?.length">
        切片版本 {{ wb.chunks[0].version_key?.slice(0, 12) || '旧版' }}
      </p>
      <el-table v-loading="wb.chunksLoading" :data="wb.chunks" empty-text="暂无切片">
        <el-table-column prop="chunk_index" label="序号" width="70" />
        <el-table-column prop="title_path" label="标题路径" min-width="260" show-overflow-tooltip />
        <el-table-column prop="chunk_level_rule" label="切片层级" width="130" show-overflow-tooltip />
        <el-table-column label="页码" width="100">
          <template #default="{ row }">{{ row.page_start || '-' }}-{{ row.page_end || '-' }}</template>
        </el-table-column>
        <el-table-column label="分段" width="100">
          <template #default="{ row }">{{ row.chunk_part_index || 1 }}/{{ row.chunk_part_total || 1 }}</template>
        </el-table-column>
        <el-table-column prop="content_length" label="长度" width="90" />
        <el-table-column label="内容预览" min-width="260">
          <template #default="{ row }">{{ wb.previewContent(row.content) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button type="primary" link @click="wb.showChunkDetail(row)">查看全文</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog v-model="wb.chunkDetailDialogVisible" title="切片详情" width="760px" destroy-on-close>
      <el-descriptions :column="1" border>
        <el-descriptions-item label="所属章节">{{ wb.selectedChunk?.section_title || wb.selectedChunk?.title || '-' }}</el-descriptions-item>
        <el-descriptions-item label="标题路径">{{ wb.selectedChunk?.title_path || '-' }}</el-descriptions-item>
        <el-descriptions-item label="切片层级">{{ wb.selectedChunk?.chunk_level_rule || '-' }}</el-descriptions-item>
        <el-descriptions-item label="当前分段">
          {{ wb.selectedChunk?.chunk_part_index || 1 }}/{{ wb.selectedChunk?.chunk_part_total || 1 }}
        </el-descriptions-item>
        <el-descriptions-item label="未细分兜底">
          {{ wb.chunkFallbackText(wb.selectedChunk) }}
        </el-descriptions-item>
        <el-descriptions-item label="页码">{{ wb.selectedChunk?.page_start || '-' }}-{{ wb.selectedChunk?.page_end || '-' }}</el-descriptions-item>
        <el-descriptions-item label="内容长度">{{ wb.selectedChunk?.content_length || 0 }}</el-descriptions-item>
      </el-descriptions>
      <div class="result-section">
        <el-input :model-value="wb.selectedChunk?.content || ''" type="textarea" :rows="16" readonly />
      </div>
    </el-dialog>

    <el-dialog v-model="wb.scoreItemsDialogVisible" title="评分规则树" width="1180px" destroy-on-close>
      <div class="evidence-combo-header">
        <div class="evidence-combo-title">当前文件组合：</div>
        <div class="evidence-combo-line">招标：{{ wb.selectedTenderFileText }}</div>
        <div class="evidence-combo-line">投标：{{ wb.selectedBidFileText }}</div>
      </div>
      <div v-if="wb.scoreRuleAspectSummary.length" class="evidence-combo-line">
        识别到 {{ wb.scoreRuleAspectSummary.length }} 个评分方面（按招标文件分组）：
        <span v-for="aspect in wb.scoreRuleAspectSummary" :key="aspect.id">
          {{ aspect.name }}（{{ aspect.count }} 条，最高 {{ aspect.max_score }}）　
        </span>
      </div>
      <el-alert v-if="wb.scoreRuleQualityWarnings.length" type="warning" show-icon :closable="false" class="score-alert">
        <template #title>有 {{ wb.scoreRuleQualityWarnings.length }} 条提取质量提示，可继续评标</template>
        <div v-for="(warning, index) in wb.scoreRuleQualityWarnings.slice(0, 20)" :key="index">{{ warning }}</div>
        <div v-if="wb.scoreRuleQualityWarnings.length > 20">其余提示请查看评标步骤结果。</div>
      </el-alert>
      <el-empty v-if="!wb.scoreItemsLoading && !wb.scoreRuleTree.length" description="暂无评分规则" />
      <div v-loading="wb.scoreItemsLoading" class="aspect-rule-list">
        <el-card
          v-for="aspect in wb.scoreRuleTree"
          :key="aspect.id || aspect.aspect_id || aspect.tender_file_id"
          shadow="never"
          class="aspect-rule-card"
        >
          <template #header>
            <div class="aspect-card-header">
              <span>{{ aspect.title || aspect.category || aspect.label }}</span>
              <span class="aspect-card-meta">最低 {{ wb.aspectNodeMinScore(aspect) }}，最高 {{ wb.aspectNodeMaxScore(aspect) }}</span>
            </div>
          </template>
          <el-table
            :data="aspect.children?.length ? [aspect] : [aspect]"
            row-key="id"
            default-expand-all
            :tree-props="{ children: 'children' }"
            empty-text="该招标文件暂无评分规则"
          >
            <el-table-column prop="label" label="评分规则结构" min-width="240" show-overflow-tooltip />
            <el-table-column prop="node_type" label="节点类型" width="100">
              <template #default="{ row }">{{ wb.scoreNodeTypeText(row.node_type) }}</template>
            </el-table-column>
            <el-table-column prop="category" label="评分方面" width="120" />
            <el-table-column prop="min_score" label="最低分" width="90" />
            <el-table-column prop="max_score" label="最高分" width="90" />
            <el-table-column prop="score_rule" label="评审内容" min-width="260" show-overflow-tooltip />
            <el-table-column prop="source_text" label="来源工作表 / 位置" min-width="220" show-overflow-tooltip />
            <el-table-column prop="evidence_required" label="证明材料" min-width="180" show-overflow-tooltip />
            <el-table-column label="来源页码" width="110">
              <template #default="{ row }">{{ wb.formatSourcePages(row) }}</template>
            </el-table-column>
          </el-table>
        </el-card>
      </div>
    </el-dialog>

    <el-dialog v-model="wb.structuredRulesDialogVisible" title="结构化评分规则查看器" width="1280px" destroy-on-close>
      <el-alert
        title="左侧保留来源 Sheet / 行号 / 单元格范围，右侧展示结构化 JSON；支持人工修正后保存。"
        type="info"
        show-icon
        :closable="false"
        class="alert-block"
      />
      <el-table
        v-loading="wb.structuredRulesLoading"
        :data="wb.structuredRules"
        empty-text="暂无结构化评分规则"
      >
        <el-table-column prop="source_sheet" label="Sheet" width="160" />
        <el-table-column prop="source_row_index" label="行号" width="80" />
        <el-table-column prop="source_cell_range" label="单元格范围" width="140" />
        <el-table-column label="原始表头" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.raw_headers_json || '-' }}</template>
        </el-table-column>
        <el-table-column prop="item_name" label="评分项" min-width="220" show-overflow-tooltip />
        <el-table-column prop="category" label="类别" width="120" />
        <el-table-column prop="sub_category" label="子类别" width="120" />
        <el-table-column prop="score_mode" label="打分形式" width="120" />
        <el-table-column label="主客观" width="90">
          <template #default="{ row }">{{ row.is_objective ? '客观' : '主观/人工' }}</template>
        </el-table-column>
        <el-table-column prop="max_score" label="分值" width="90" />
        <el-table-column prop="rule_text" label="评分说明" min-width="240" show-overflow-tooltip />
        <el-table-column prop="mapping_confidence" label="置信度" width="100" />
        <el-table-column prop="mapping_status" label="映射状态" width="120" />
        <el-table-column label="结构化JSON" min-width="280" show-overflow-tooltip>
          <template #default="{ row }">{{ row.structured_json || '-' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button type="primary" link @click="wb.showStructuredRuleEdit(row)">人工修正</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog
      v-model="wb.structuredRuleEditDialogVisible"
      title="人工修正结构化评分规则"
      width="760px"
      destroy-on-close
    >
      <el-form v-if="wb.selectedStructuredRule" label-width="110px">
        <el-form-item label="评分项">
          <el-input v-model="wb.selectedStructuredRule.item_name" />
        </el-form-item>
        <el-form-item label="评分类别">
          <el-input v-model="wb.selectedStructuredRule.category" />
        </el-form-item>
        <el-form-item label="子类别">
          <el-input v-model="wb.selectedStructuredRule.sub_category" />
        </el-form-item>
        <el-form-item label="打分形式">
          <el-input v-model="wb.selectedStructuredRule.score_mode" />
        </el-form-item>
        <el-form-item label="是否客观">
          <el-switch v-model="wb.selectedStructuredRule.is_objective" />
        </el-form-item>
        <el-form-item label="最高分">
          <el-input-number v-model="wb.selectedStructuredRule.max_score" :step="0.5" />
        </el-form-item>
        <el-form-item label="评分说明">
          <el-input v-model="wb.selectedStructuredRule.rule_text" type="textarea" :rows="4" />
        </el-form-item>
        <el-form-item label="证明材料">
          <el-input v-model="wb.selectedStructuredRule.evidence_required" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="结构化JSON">
          <el-input v-model="wb.selectedStructuredRule.structured_json" type="textarea" :rows="8" />
        </el-form-item>
        <el-form-item label="修正备注">
          <el-input v-model="wb.selectedStructuredRule.correction_note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="wb.structuredRuleEditDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="wb.structuredRuleSaving" @click="wb.saveStructuredRuleEdit">
          保存修正
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="wb.evidenceDialogVisible" title="证据候选结果" width="1100px" destroy-on-close>
      <div class="evidence-combo-header">
        <div class="evidence-combo-title">当前文件组合：</div>
        <div class="evidence-combo-line">招标：{{ wb.evidenceViewTenderText }}</div>
        <div class="evidence-combo-line">投标：{{ wb.evidenceViewBidText }}</div>
      </div>

      <div v-loading="wb.evidenceLoading">
        <el-empty v-if="wb.evidenceGroups.length === 0" description="暂无证据候选" />
        <el-collapse v-else>
          <el-collapse-item v-for="group in wb.evidenceGroups" :key="group.score_item_id" :name="group.score_item_id">
            <template #title>
              <span class="evidence-group-title">
                {{ group.score_item?.item_name || '评分项' }}
                <span class="evidence-score">最高分：{{ group.score_item?.max_score || '-' }}</span>
                <el-tag v-if="!group.hasValidEvidence" type="warning" size="small" effect="plain" class="evidence-warn-tag">
                  未找到有效证据
                </el-tag>
              </span>
            </template>
            <el-alert
              v-if="!group.hasValidEvidence"
              title="未找到明确相关证据，请人工复核"
              type="warning"
              show-icon
              :closable="false"
              class="evidence-no-valid-alert"
            />
            <p class="score-rule">{{ group.score_item?.score_rule || '暂无评分规则' }}</p>
            <div class="evidence-card-list">
              <div
                v-for="(row, index) in group.candidates"
                :key="row.id"
                class="evidence-card"
                :class="{ 'evidence-card--invalid': !row.is_valid_evidence }"
              >
                <div class="evidence-card-head">
                  <span class="evidence-card-index">证据{{ index + 1 }}</span>
                  <el-tag
                    :type="wb.confidenceTagType(row.confidence_level)"
                    :class="{ 'confidence-tag-low': row.confidence_level === 'low' }"
                    size="small"
                    effect="light"
                  >
                    {{ wb.confidenceLevelText(row.confidence_level) }}
                  </el-tag>
                  <el-tag v-if="row.is_valid_evidence" type="success" size="small" effect="plain">有效证据</el-tag>
                  <el-tag v-else type="info" size="small" effect="plain">仅供复核</el-tag>
                </div>
                <div class="evidence-card-meta">
                  <span>精排分：{{ row.rerank_score ?? '-' }}</span>
                  <span>向量分：{{ row.vector_score ?? '-' }}</span>
                  <span>页码：{{ row.page_start || '-' }}-{{ row.page_end || '-' }}</span>
                </div>
                <p class="evidence-card-file">{{ row.bid_file?.original_filename || '-' }}</p>
                <p class="evidence-card-path" :title="row.chunk_title_path">{{ row.chunk_title_path || '-' }}</p>
                <p class="evidence-card-preview">{{ wb.previewEvidence(row) }}</p>
                <div class="evidence-card-actions">
                  <el-button type="primary" link @click="wb.showEvidenceDetail(row)">查看全文</el-button>
                </div>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>
      </div>
    </el-dialog>

    <el-dialog v-model="wb.evidenceDetailDialogVisible" title="证据全文" width="760px" destroy-on-close>
      <el-descriptions :column="1" border>
        <el-descriptions-item label="评分项名称">{{ wb.selectedEvidence?.score_item?.item_name || '-' }}</el-descriptions-item>
        <el-descriptions-item label="投标文件名">{{ wb.selectedEvidence?.bid_file?.original_filename || '-' }}</el-descriptions-item>
        <el-descriptions-item label="标题路径">{{ wb.selectedEvidence?.chunk_title_path || '-' }}</el-descriptions-item>
        <el-descriptions-item label="页码">{{ wb.formatEvidencePages(wb.selectedEvidence) }}</el-descriptions-item>
        <el-descriptions-item label="匹配分数">{{ wb.selectedEvidence?.match_score || '-' }}</el-descriptions-item>
        <el-descriptions-item label="向量分">{{ wb.selectedEvidence?.vector_score || '-' }}</el-descriptions-item>
        <el-descriptions-item label="精排分">{{ wb.selectedEvidence?.rerank_score || '-' }}</el-descriptions-item>
        <el-descriptions-item label="置信等级">
          <el-tag :type="wb.confidenceTagType(wb.selectedEvidence?.confidence_level)" size="small">
            {{ wb.confidenceLevelText(wb.selectedEvidence?.confidence_level) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="有效证据">
          {{ wb.selectedEvidence?.is_valid_evidence ? '是' : '否（仅供人工复核）' }}
        </el-descriptions-item>
        <el-descriptions-item label="检索方式">{{ wb.searchMethodText(wb.selectedEvidence?.search_method) }}</el-descriptions-item>
        <el-descriptions-item label="匹配原因">{{ wb.selectedEvidence?.match_reason || '-' }}</el-descriptions-item>
      </el-descriptions>
      <div class="result-section">
        <el-input :model-value="wb.evidenceFullText(wb.selectedEvidence)" type="textarea" :rows="16" readonly />
      </div>
    </el-dialog>

    <el-dialog v-model="wb.scoreResultsDialogVisible" title="AI辅助评分结果" width="1280px" destroy-on-close>
      <div v-loading="wb.scoreResultsLoading">
        <div class="evidence-combo-header">
          <div class="evidence-combo-title">当前文件组合：</div>
          <div class="evidence-combo-line">招标：{{ wb.selectedTenderFileText }}</div>
          <div class="evidence-combo-line">投标：{{ wb.selectedBidFileText }}</div>
        </div>
        <el-alert title="AI评分仅作为辅助建议，不能替代评标专家最终结论。" type="warning" show-icon :closable="false" class="score-alert" />
        <el-empty v-if="wb.aiScoreResults.length === 0 && !(wb.reviewWorkbench?.score_tree || []).length" description="暂无AI评分结果" />
        <div v-else-if="(wb.reviewWorkbench?.score_tree || []).length" class="aspect-result-list">
          <el-card
            v-for="aspect in wb.reviewWorkbench.score_tree"
            :key="aspect.id || aspect.aspect_id || aspect.tender_file_id"
            shadow="never"
            class="aspect-result-card"
          >
            <template #header>
              <div class="aspect-card-header">
                <span>{{ aspect.title || aspect.category }} · 评分结果</span>
                <span class="aspect-card-meta">
                  最低：{{ aspect.min_score ?? '-' }}　最高：{{ aspect.max_score }}　AI 建议得分：{{ aspect.suggested_score }}
                </span>
              </div>
            </template>
            <el-table
              :data="[aspect]"
              row-key="id"
              border
              default-expand-all
              :tree-props="{ children: 'children' }"
            >
              <el-table-column prop="label" label="评分层级" min-width="280" show-overflow-tooltip />
              <el-table-column prop="min_score" label="最低分" width="90" />
              <el-table-column prop="max_score" label="最高分" width="90" />
              <el-table-column label="AI建议分" width="100">
                <template #default="{ row }">{{ row.ai_score_result?.suggested_score ?? row.suggested_score ?? '-' }}</template>
              </el-table-column>
              <el-table-column label="评分理由" min-width="220" show-overflow-tooltip>
                <template #default="{ row }">{{ row.ai_score_result?.score_reason || row.score_rule || '-' }}</template>
              </el-table-column>
              <el-table-column label="证据摘要" min-width="200" show-overflow-tooltip>
                <template #default="{ row }">{{ row.ai_score_result?.evidence_summary || '-' }}</template>
              </el-table-column>
              <el-table-column label="风险提示" min-width="180" show-overflow-tooltip>
                <template #default="{ row }">{{ row.ai_score_result?.risk_warning || '-' }}</template>
              </el-table-column>
              <el-table-column label="操作" width="210" fixed="right">
                <template #default="{ row }">
                  <template v-if="row.ai_score_result">
                    <el-button type="primary" link @click="wb.showAIScoreDetail(row.ai_score_result)">查看详情</el-button>
                    <el-button type="success" link @click="wb.confirmAIScore(row.ai_score_result)">确认分数</el-button>
                    <el-button type="warning" link @click="wb.adjustAIScore(row.ai_score_result)">调整分数</el-button>
                  </template>
                </template>
              </el-table-column>
            </el-table>
          </el-card>
        </div>
        <div v-else class="aspect-result-list">
          <el-card
            v-for="aspect in wb.scoreAspectGroups"
            :key="aspect.id || aspect.tender_file_id || aspect.name"
            shadow="never"
            class="aspect-result-card"
          >
            <template #header>
              <div class="aspect-card-header">
                <span>{{ aspect.name }} · 评分结果</span>
                <span class="aspect-card-meta">
                  满分：{{ aspect.itemMaxTotal }} 分　AI 建议得分：{{ aspect.suggestedTotal.toFixed(2) }}
                </span>
              </div>
            </template>
            <el-table :data="aspect.items" border>
              <el-table-column prop="aspect_name" label="评分方面" width="120">
                <template #default="{ row }">{{ row.aspect_name || row.category }}</template>
              </el-table-column>
              <el-table-column prop="item_name" label="评分项名称" min-width="160" show-overflow-tooltip />
              <el-table-column prop="max_score" label="最高分" width="80" />
              <el-table-column prop="suggested_score" label="AI建议分" width="100" />
              <el-table-column prop="score_reason" label="评分理由" min-width="220" show-overflow-tooltip />
              <el-table-column prop="evidence_summary" label="证据摘要" min-width="220" show-overflow-tooltip />
              <el-table-column prop="risk_warning" label="风险提示" min-width="200" show-overflow-tooltip />
              <el-table-column label="AI状态" min-width="220">
                <template #default="{ row }">
                  <el-tag :type="wb.scoreStatusType(row.score_status)" size="small">{{ wb.scoreStatusText(row.score_status) }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="人工确认分" width="110">
                <template #default="{ row }">{{ row.final_score || '-' }}</template>
              </el-table-column>
              <el-table-column label="状态" width="90">
                <template #default="{ row }">{{ wb.reviewStatusText(row.review_status) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="210" fixed="right">
                <template #default="{ row }">
                  <el-button type="primary" link @click="wb.showAIScoreDetail(row)">查看详情</el-button>
                  <el-button type="success" link @click="wb.confirmAIScore(row)">确认分数</el-button>
                  <el-button type="warning" link @click="wb.adjustAIScore(row)">调整分数</el-button>
                </template>
              </el-table-column>
            </el-table>
          </el-card>
        </div>
      </div>
    </el-dialog>

    <el-dialog
      v-model="wb.historyStepViewDialogVisible"
      :title="wb.historyStepViewTitle"
      width="760px"
      destroy-on-close
    >
      <div v-loading="wb.historyStepViewLoading">
        <el-alert
          v-if="wb.historyStepViewMeta?.detail_note"
          :title="wb.historyStepViewMeta.detail_note"
          type="info"
          show-icon
          :closable="false"
          class="history-readonly-alert"
        />
        <el-alert
          v-if="wb.historyStepViewMeta?.unavailable_reason"
          :title="wb.historyStepViewMeta.unavailable_reason"
          type="warning"
          show-icon
          :closable="false"
          class="history-readonly-alert"
        />
        <el-descriptions :column="1" border>
          <el-descriptions-item label="历史执行">
            #{{ wb.historyStepViewMeta?.display_no || wb.selectedHistoryRunId || '—' }}
            <template v-if="wb.historyStepViewMeta?.run_instance_id">
              （{{ wb.historyStepViewMeta.run_instance_id }}）
            </template>
          </el-descriptions-item>
          <el-descriptions-item label="步骤">
            {{ wb.historyStepViewMeta?.step_name || wb.historyStepViewMeta?.step_key || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="状态">
            {{ wb.stepStatusText(wb.historyStepViewMeta?.status) }}
          </el-descriptions-item>
          <el-descriptions-item v-if="wb.historyStepViewMeta?.message" label="步骤说明">
            {{ wb.historyStepViewMeta.message }}
          </el-descriptions-item>
          <el-descriptions-item
            v-for="item in wb.historyStepViewMeta?.fields || []"
            :key="item.label"
            :label="item.label"
          >
            {{ item.value }}
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="(wb.historyStepViewMeta?.rows || []).length" class="result-section">
          <el-table :data="wb.historyStepViewMeta.rows" border size="small" max-height="360">
            <el-table-column
              v-for="col in wb.historyStepViewMeta.rowColumns || []"
              :key="col.prop"
              :prop="col.prop"
              :label="col.label"
              :min-width="col.minWidth || 120"
              show-overflow-tooltip
            />
          </el-table>
        </div>
        <div v-if="wb.historyStepViewMeta?.jsonText" class="result-section">
          <h4>详细数据</h4>
          <el-input :model-value="wb.historyStepViewMeta.jsonText" type="textarea" :rows="12" readonly />
        </div>
      </div>
      <template #footer>
        <el-button
          v-for="action in wb.historyStepViewMeta?.footerActions || []"
          :key="action.key"
          :type="action.type || 'primary'"
          @click="wb.runHistoryStepViewFooterAction(action.key)"
        >
          {{ action.label }}
        </el-button>
        <el-button @click="wb.historyStepViewDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="wb.scoreResultDetailDialogVisible" title="AI评分详情" width="820px" destroy-on-close>
      <el-descriptions :column="1" border>
        <el-descriptions-item label="评分分类">{{ wb.selectedScoreResult?.category || '-' }}</el-descriptions-item>
        <el-descriptions-item label="评分项名称">{{ wb.selectedScoreResult?.item_name || '-' }}</el-descriptions-item>
        <el-descriptions-item label="最高分">{{ wb.selectedScoreResult?.max_score || '-' }}</el-descriptions-item>
        <el-descriptions-item label="AI建议分">{{ wb.selectedScoreResult?.suggested_score ?? '待复核' }}</el-descriptions-item>
        <el-descriptions-item label="人工确认分">{{ wb.selectedScoreResult?.final_score || '-' }}</el-descriptions-item>
        <el-descriptions-item label="审核状态">{{ wb.reviewStatusText(wb.selectedScoreResult?.review_status) }}</el-descriptions-item>
        <el-descriptions-item label="AI状态">
          <el-tag :type="wb.scoreStatusType(wb.selectedScoreResult?.score_status)" size="small">
            {{ wb.scoreStatusText(wb.selectedScoreResult?.score_status) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="人工意见">{{ wb.selectedScoreResult?.reviewer_comment || '-' }}</el-descriptions-item>
        <el-descriptions-item label="证据ID">{{ wb.selectedScoreResult?.evidence_ids || '-' }}</el-descriptions-item>
      </el-descriptions>
      <div class="result-section detail-text">
        <h4>评分理由</h4>
        <p>{{ wb.selectedScoreResult?.score_reason || '-' }}</p>
        <h4>引用证据摘要</h4>
        <p>{{ wb.selectedScoreResult?.evidence_summary || '-' }}</p>
        <h4>风险提示</h4>
        <p>{{ wb.selectedScoreResult?.risk_warning || '-' }}</p>
      </div>
      <div v-if="wb.selectedScoreResult?.raw_ai_response || wb.selectedScoreResult?.error_detail_json" class="result-section">
        <h4>调试信息</h4>
        <el-input
          v-if="wb.selectedScoreResult?.raw_ai_response"
          :model-value="wb.selectedScoreResult?.raw_ai_response"
          type="textarea"
          :rows="6"
          readonly
        />
        <el-input
          v-if="wb.selectedScoreResult?.error_detail_json"
          :model-value="wb.selectedScoreResult?.error_detail_json"
          type="textarea"
          :rows="6"
          readonly
          style="margin-top: 10px;"
        />
      </div>
    </el-dialog>

    <el-dialog
      v-model="wb.improvementFailureDialogVisible"
      title="补强模型生成失败明细"
      width="1080px"
      destroy-on-close
      class="improvement-failure-dialog"
    >
      <div v-loading="wb.improvementFailureDialogLoading" class="improvement-failure-body">
        <div class="improvement-failure-stats">
          <span>总评分项：{{ wb.improvementFailureDialog?.total ?? 0 }}</span>
          <span v-if="wb.improvementFailureDialog?.covered_count != null">已有建议 {{ wb.improvementFailureDialog.covered_count }} 项</span>
          <span>模型生成 {{ wb.improvementFailureDialog?.success_count ?? 0 }} 项</span>
          <span>模型失败 {{ wb.improvementFailureDialog?.failed_count ?? 0 }} 项</span>
          <span v-if="wb.improvementFailureDialog?.fallback_count">其中 {{ wb.improvementFailureDialog.fallback_count }} 项已提供规则建议</span>
          <span v-if="Number(wb.improvementFailureDialog?.pending_count || 0) > 0">
            未处理/进行中：{{ wb.improvementFailureDialog.pending_count }}
          </span>
        </div>

        <el-table
          v-if="(wb.improvementFailureDialog?.failed_items || []).length"
          :data="wb.improvementFailureDialog.failed_items"
          border
          stripe
          height="420"
          row-key="score_item_id"
          empty-text="无"
        >
          <el-table-column type="index" label="序号" width="64" />
          <el-table-column prop="tender_filename" label="所属招标文件" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.tender_filename || (row.tender_file_id != null ? `文件#${row.tender_file_id}` : '—') }}
            </template>
          </el-table-column>
          <el-table-column label="评分项名称" min-width="180">
            <template #default="{ row }">
              <div class="fail-item-name">{{ row.item_name || `评分项#${row.score_item_id || '?'}` }}</div>
              <div v-if="row.generation_source === 'rule_fallback'" class="fail-item-section">已提供规则建议</div>
              <div v-else-if="row.has_completed_content" class="fail-item-section">已保留上一版建议</div>
              <div v-if="row.section_path || row.category" class="fail-item-section">
                {{ row.section_path || row.category }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="失败阶段/类别" width="150" show-overflow-tooltip>
            <template #default="{ row }">
              {{
                row.failure_stage_label ||
                row.diagnosis_summary?.final_stage_label ||
                row.error_category_label ||
                row.error_category ||
                '生成失败'
              }}
            </template>
          </el-table-column>
          <el-table-column label="具体失败原因" min-width="260">
            <template #default="{ row }">
              <el-tooltip
                :content="row.error_message || row.error || '未记录具体失败原因'"
                placement="top"
                :show-after="400"
              >
                <div class="fail-reason-cell">
                  {{ row.error_message || row.error || '未记录具体失败原因' }}
                </div>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="使用模型" width="140" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.model_label || row.model_id || '—' }}
            </template>
          </el-table-column>
          <el-table-column label="重试次数" width="90" align="center">
            <template #default="{ row }">
              {{ row.retry_count != null ? row.retry_count : 0 }}
            </template>
          </el-table-column>
          <el-table-column label="失败时间" width="170">
            <template #default="{ row }">
              {{ formatFailureTime(row.failed_at) }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="120" fixed="right">
            <template #default="{ row }">
              <el-button type="primary" link @click="wb.openImprovementDiagnosisFromItem(row)">
                查看完整诊断
              </el-button>
            </template>
          </el-table-column>
          <el-table-column type="expand" width="48">
            <template #default="{ row }">
              <div class="fail-expand">
                <div><strong>评分项ID：</strong>{{ row.score_item_id ?? '—' }}</div>
                <div class="fail-rule"><strong>评分规则：</strong>{{ row.score_rule || '—' }}</div>
                <div class="fail-reason-full">
                  <strong>完整失败原因：</strong>
                  {{ row.error_message || row.error || '未记录具体失败原因' }}
                </div>
                <div v-if="row.failure_field_path || row.diagnosis_summary?.final_field_path">
                  <strong>失败字段：</strong>
                  {{ row.failure_field_path || row.diagnosis_summary?.final_field_path }}
                </div>
                <div v-if="row.failure_rule_name || row.diagnosis_summary?.final_rule_name">
                  <strong>校验规则：</strong>
                  {{ row.failure_rule_name || row.diagnosis_summary?.final_rule_name }}
                </div>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div v-else class="improvement-failure-empty">
          <template v-if="wb.improvementFailureDialog?.empty_kind === 'legacy_missing'">
            该次历史执行未留存逐项失败原因，不能确认是否曾有失败项。
          </template>
          <template v-else>无</template>
        </div>
      </div>
      <template #footer>
        <el-button type="primary" @click="wb.improvementFailureDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="wb.improvementDiagnosisDialogVisible"
      :title="wb.improvementDiagnosisDialog?.title || '完整失败诊断'"
      width="920px"
      destroy-on-close
      append-to-body
    >
      <div v-loading="wb.improvementDiagnosisDialogLoading">
        <ImprovementFailureDiagnosisPanel
          :diagnosis="wb.improvementDiagnosisDialog?.diagnosis"
          :summary="wb.improvementDiagnosisDialog?.summary"
          :fallback-message="wb.improvementDiagnosisDialog?.fallback_message || ''"
          :fallback-category-label="wb.improvementDiagnosisDialog?.fallback_category_label || ''"
          :model-label="wb.improvementDiagnosisDialog?.model_label || ''"
          :prompt-version="wb.improvementDiagnosisDialog?.prompt_version || ''"
          :request-id="wb.improvementDiagnosisDialog?.request_id || ''"
          :item-name="wb.improvementDiagnosisDialog?.item_name || ''"
          :tender-filename="wb.improvementDiagnosisDialog?.tender_filename || ''"
          :failed-at="wb.improvementDiagnosisDialog?.failed_at || ''"
          :default-expanded="true"
        />
      </div>
      <template #footer>
        <el-button type="primary" @click="wb.improvementDiagnosisDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>

  </div>
</template>

<script setup>
import { inject } from 'vue'

import ImprovementFailureDiagnosisPanel from './results/ImprovementFailureDiagnosisPanel.vue'

function formatFailureTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString()
}

const wb = inject('wb')
</script>

<style scoped>
.chunk-mode-tip {
  margin: 0 0 12px;
  color: #6e6e73;
  font-size: 13px;
  line-height: 1.5;
}

.chunk-mode-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.chunk-mode-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e8e8ed;
  border-radius: 10px;
}

.chunk-mode-name {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 14px;
  color: #1d1d1f;
}

.chunk-mode-name span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.result-section {
  margin-top: 20px;
}

.result-section h3,
.result-section h4 {
  margin: 0 0 12px;
  color: #1d1d1f;
}

.table-meta {
  margin-bottom: 12px;
}

.table-validate-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}

.table-validate-tag {
  margin-left: 8px;
}

.table-validate-alert {
  margin-bottom: 12px;
}

.table-preview-wrap {
  overflow: auto;
  border: 1px solid #e6e8eb;
  border-radius: 8px;
}

.table-preview-grid {
  width: 100%;
  border-collapse: collapse;
  min-width: 720px;
}

.table-preview-grid td {
  border: 1px solid #dcdfe6;
  padding: 8px;
  font-size: 13px;
  color: #1f2937;
  vertical-align: top;
  white-space: pre-wrap;
  word-break: break-word;
}

.table-preview-grid td.is-header {
  background: #f5f7fa;
  font-weight: 600;
}

.table-json-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 8px;
}

.detail-text p {
  margin: 0 0 16px;
  color: #4b5563;
  line-height: 1.7;
}

.evidence-group-title {
  font-weight: 600;
}

.evidence-score {
  margin-left: 12px;
  color: #6b7280;
  font-weight: 400;
}

.evidence-warn-tag {
  margin-left: 10px;
}

.evidence-no-valid-alert {
  margin-bottom: 12px;
}

.evidence-card-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.evidence-card {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid rgba(0, 113, 227, 0.2);
  background: rgba(0, 113, 227, 0.04);
}

.evidence-card--invalid {
  border-color: rgba(0, 0, 0, 0.08);
  background: #f5f5f7;
}

.evidence-card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.evidence-card-index {
  font-weight: 600;
  color: #1d1d1f;
}

.evidence-card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: #6e6e73;
  margin-bottom: 6px;
}

.evidence-card-file {
  margin: 0 0 4px;
  font-size: 13px;
  color: #1d1d1f;
}

.evidence-card-path {
  margin: 0 0 8px;
  font-size: 12px;
  color: #6e6e73;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-card-preview {
  margin: 0 0 8px;
  font-size: 13px;
  color: #424245;
  line-height: 1.6;
}

.evidence-card-actions {
  display: flex;
  justify-content: flex-end;
}

.confidence-tag-low {
  --el-tag-bg-color: #f5f5f7;
  --el-tag-border-color: #d2d2d7;
  --el-tag-text-color: #6e6e73;
}

.score-rule {
  margin: 0 0 12px;
  color: #4b5563;
}

.aspect-rule-list,
.aspect-result-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.aspect-rule-card,
.aspect-result-card {
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
}

.aspect-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-weight: 600;
}

.aspect-card-meta {
  color: #6e6e73;
  font-size: 13px;
  font-weight: 500;
}

.history-readonly-alert {
  margin-bottom: 12px;
}

.score-alert {
  margin-bottom: 12px;
}

.step-file-pick-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.step-file-pick-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  padding: 12px 14px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 10px;
  background: #f5f5f7;
  cursor: pointer;
  text-align: left;
  transition: background 0.2s ease, border-color 0.2s ease;
}

.step-file-pick-item:hover {
  background: rgba(0, 113, 227, 0.08);
  border-color: #0071e3;
}

.step-file-pick-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14px;
  color: #1d1d1f;
}

.evidence-combo-header {
  padding: 12px 16px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 12px;
  margin-bottom: 12px;
  background: #fafafa;
}

.evidence-combo-title {
  font-weight: 600;
  margin-bottom: 6px;
  color: #1d1d1f;
}

.evidence-combo-line {
  font-size: 13px;
  color: #4b5563;
  margin: 2px 0;
}

.parse-file-pick-section {
  margin-top: 16px;
}

.parse-file-pick-heading {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
}

.parse-file-pick-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
  background: #fafafa;
  margin-bottom: 8px;
}

.parse-file-pick-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14px;
  color: #1d1d1f;
}

.outline-confirm-dialog :deep(.el-dialog) {
  display: flex;
  flex-direction: column;
  width: 98vw;
  max-width: 98vw;
  height: 92vh;
  max-height: 92vh;
  margin-top: 4vh;
  margin-bottom: 4vh;
  overflow: hidden;
}

.outline-confirm-dialog :deep(.el-dialog__header) {
  flex-shrink: 0;
}

.outline-confirm-dialog :deep(.el-dialog__body) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  padding-top: 10px;
  padding-bottom: 10px;
}

.outline-confirm-dialog :deep(.el-dialog__footer) {
  flex-shrink: 0;
}

.outline-confirm-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
  gap: 16px;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.outline-file-tabs {
  grid-column: 1 / -1;
  flex-shrink: 0;
  min-width: 0;
}

.outline-tab-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 280px;
}

.outline-tab-label > span:first-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outline-current-file-name {
  margin-bottom: 12px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outline-dialog-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.outline-footer-left,
.outline-footer-right {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.outline-left-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  max-height: 100%;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  padding: 12px;
  box-sizing: border-box;
}

.outline-right-panel {
  display: grid;
  grid-template-rows: minmax(200px, 28%) minmax(160px, 22%) minmax(260px, 50%);
  gap: 12px;
  min-width: 0;
  min-height: 0;
  height: 100%;
  max-height: 100%;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  padding: 12px;
  box-sizing: border-box;
}

.outline-section-title {
  flex: 0 0 auto;
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
}

.outline-left-body {
  flex: 1 1 0;
  min-height: 0;
  min-width: 0;
  overflow: auto;
}

.outline-left-body :deep(.el-tree) {
  width: max-content;
  min-width: 100%;
}

.outline-left-body :deep(.el-tree-node__content) {
  height: auto;
  min-height: 26px;
}

.outline-tree-node {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}

.outline-tree-title {
  flex-shrink: 0;
}

.outline-rules-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.outline-rule-item {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.outline-rule-label {
  font-size: 13px;
  color: #1d1d1f;
  white-space: nowrap;
}

.outline-rule-select {
  width: 100%;
  min-width: 0;
}

.outline-rule-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.outline-section {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  padding: 10px 12px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
  background: #fafafa;
  box-sizing: border-box;
}

.outline-section-body {
  flex: 1 1 0;
  min-height: 80px;
  min-width: 0;
  overflow-x: hidden;
  overflow-y: auto;
}

.outline-section--strategy .outline-section-body--strategy {
  flex: 1 1 0;
  min-height: 0;
}

.outline-section-actions {
  flex: 0 0 auto;
  margin-top: 8px;
  min-height: 32px;
}

.outline-section-hint {
  margin: 0;
  padding: 16px 8px;
  color: #909399;
  font-size: 13px;
  line-height: 1.6;
  text-align: center;
}

.outline-section-hint--inline {
  padding: 8px 0;
  text-align: left;
}

.outline-preview-body {
  position: relative;
  min-height: 120px;
}

.outline-preview-content {
  min-height: 100%;
}

.outline-preview-summary {
  margin-bottom: 8px;
}

.outline-tip {
  margin: 0 0 10px;
  font-size: 12px;
  color: #6e6e73;
  flex-shrink: 0;
}

.outline-level-radios {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.outline-preview-file {
  min-width: 0;
}

.outline-preview-file-name {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 8px;
  font-weight: 600;
  font-size: 13px;
  color: #1d1d1f;
  margin-bottom: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outline-preview-file-meta {
  font-weight: 400;
  font-size: 12px;
  color: #6e6e73;
  flex-shrink: 0;
}

.outline-preview-list {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.outline-preview-list li {
  font-size: 13px;
  color: #424245;
  min-width: 0;
}

.outline-preview-title {
  margin-right: 8px;
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}

.outline-preview-tag {
  margin-right: 8px;
  vertical-align: middle;
}

.outline-preview-path {
  font-size: 12px;
  color: #909399;
  margin: 2px 0 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outline-preview-meta {
  font-size: 12px;
  color: #6e6e73;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outline-preview-over {
  color: #d4380d;
}

.improvement-failure-body {
  min-height: 160px;
}

.improvement-failure-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 14px;
  color: #1d1d1f;
  font-size: 14px;
}

.improvement-failure-empty {
  padding: 48px 12px;
  text-align: center;
  color: #86868b;
  font-size: 16px;
  border: 1px solid #e8e8ed;
  border-radius: 8px;
  background: #fafafa;
}

.fail-item-name {
  font-weight: 500;
  color: #1d1d1f;
  white-space: normal;
  word-break: break-word;
  line-height: 1.4;
}

.fail-item-section {
  margin-top: 4px;
  font-size: 12px;
  color: #86868b;
  white-space: normal;
  word-break: break-word;
}

.fail-reason-cell {
  white-space: normal;
  word-break: break-word;
  line-height: 1.45;
  max-height: 4.2em;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
}

.fail-expand {
  padding: 8px 12px 12px 48px;
  color: #3a3a3c;
  line-height: 1.5;
  font-size: 13px;
}

.fail-rule,
.fail-reason-full {
  margin-top: 8px;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
