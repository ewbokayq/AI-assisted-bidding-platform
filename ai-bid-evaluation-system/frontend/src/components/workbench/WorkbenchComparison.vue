<template>
  <div class="comparison">
    <header class="bar">
      <div>
        <h2>标书对标</h2>
        <p>按同一套招标规则，逐项核对我方与中标方的原文和证明材料。</p>
      </div>
      <div class="bar actions">
        <el-select v-if="history.length" :model-value="selected" placeholder="查看对标历史"
                   aria-label="对标历史" @change="open" :disabled="busy" class="history">
          <el-option v-for="item in history" :key="item.id" :value="item.id"
                     :label="'#' + item.id + '  ·  ' + date(item.started_at) + '  ·  ' + status[item.status]" />
        </el-select>
        <el-button v-if="selected" @click="edit()" :disabled="busy">新建对标</el-button>
        <el-button v-if="rows.length && !running" type="primary" @click="download">导出 Excel</el-button>
      </div>
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon>
      <el-button link type="primary" @click="refresh">刷新记录</el-button>
    </el-alert>

    <section v-if="!selected" class="project-panel setup" v-loading="loading">
      <div class="groups">
        <div v-for="(label, key, index) in roles" :key="key" class="role">
          <div class="bar">
            <h3><span class="number">0{{ index + 1 }}</span>{{ label }}</h3>
            <el-button link type="primary" @click="inputs[key].click()" :disabled="busy">
              <el-icon><Upload /></el-icon> 上传
            </el-button>
          </div>
          <input hidden multiple type="file" :ref="el => inputs[key] = el" :accept="TENDER_UPLOAD_ACCEPT"
                 :aria-label="'上传' + label" @change="upload(key, $event.target)" />
          <p>{{ hints[key] }}</p>
          <el-select multiple filterable clearable v-model="draft[key]" :disabled="busy"
                     :aria-label="label" placeholder="选择项目文件或上传" no-data-text="请先上传文件">
            <el-option v-for="f in options(key)" :key="f.id" :value="f.id"
                       :label="f.original_filename + ' · #' + f.id" :disabled="taken(key, f.id)">
              {{ f.original_filename }} · #{{ f.id }}
            </el-option>
          </el-select>
          <small v-if="draft[key].length">已选 {{ draft[key].length }} 份</small>
        </div>
      </div>
      <div class="bar footer">
        <p>支持 Excel、Word 和 PDF。每组可多选，双方文件分别检索。<br />
          评审模型 · {{ wb.evaluationModelSelection?.selected?.llm || '自动选择' }}
          <el-button link type="primary" @click="wb.activeTab = 'evaluation'">调整模型</el-button>
        </p>
        <el-button type="primary" size="large" :loading="busy" :disabled="!ready || loading" @click="start">
          开始 AI 对标
        </el-button>
      </div>
    </section>

    <template v-else-if="run">
      <section class="project-panel run">
        <div class="bar">
          <h3>对标记录 #{{ run.id }}　<el-tag :type="stateColor">{{ status[run.status] }}</el-tag></h3>
          <small>{{ run.model }} · {{ date(run.started_at) }}</small>
        </div>
        <div class="groups">
          <div v-for="(label, role) in roles" :key="role">
            <small>{{ label }}</small>
            <a v-for="f in run.files[role]" :key="f.id" :href="preview(f.id)" target="_blank" rel="noopener">{{ f.name }} · #{{ f.id }}</a>
          </div>
        </div>
        <div class="bar">
          <p>{{ run.message }}</p>
          <el-button v-if="!running" link type="primary" @click="edit(true)">沿用文件重新对标</el-button>
        </div>
        <el-progress v-if="running" :percentage="run.progress" />
        <details v-if="run.warnings?.length" class="warn" open>
          <summary>{{ run.warnings.length }} 条评分规则提取提示，请对照原表复核</summary>
          <div v-for="(warning, i) in run.warnings" :key="i">{{ warning }}</div>
        </details>
        <div v-if="run.summary" class="summary">
          <h3>综合评审</h3>
          <div>{{ run.summary }}</div>
          <small>分析仅供复盘，不代表实际得分或中标原因。未找到证据的条目需人工核实。</small>
        </div>
      </section>

      <section v-if="rows.length" class="project-panel">
        <div class="bar filters">
          <div class="actions bar">
            <button v-for="name in filters" :key="name" :aria-pressed="filter === name" @click="filter = name">
              {{ name }} <strong>{{ count(name) }}</strong>
            </button>
          </div>
          <el-input v-model="search" clearable :prefix-icon="Search" placeholder="搜索规则、原文或建议" />
        </div>
        <div v-if="filtered.length" class="reader">
          <nav aria-label="评分规则">
            <button v-for="r in filtered" :key="r.no" :aria-pressed="current === r" @click="focus = r.no">
              <span>{{ r.no }}. {{ r.name }}</span>
              <small :class="tone(r.verdict)">{{ r.verdict }} · {{ r.max_score }} 分</small>
            </button>
          </nav>
          <article :key="current.no">
            <div class="bar">
              <h3>{{ current.no }}. {{ current.name }} <small>满分 {{ current.max_score }} 分</small></h3>
              <strong :class="tone(current.verdict)">{{ current.verdict }}</strong>
            </div>
            <p>{{ current.rule }}</p>
            <p v-if="current.required">所需证明 · {{ current.required }}</p>
            <a :href="preview(current.file_id, current.page_start)" target="_blank" rel="noopener">
              {{ location(current) }} {{ anchor(current) }} ↗
            </a>
            <details v-if="current.source && !current.source.includes(current.rule)">
              <summary>查看招标摘录</summary>{{ current.source }}
            </details>
            <div class="pair">
              <section v-for="side in ['ours', 'winner']" :key="side">
                <h4>{{ roles[side] }}</h4>
                <template v-if="current[side]">
                  <blockquote>{{ current[side].quote }}</blockquote>
                  <a :href="preview(current[side].file_id, current[side].page_start)" target="_blank" rel="noopener">
                    {{ location(current[side]) }} ↗
                  </a>
                  <p>{{ current[side].assessment }}</p>
                  <details><summary>展开原文上下文</summary>{{ current[side].content }}</details>
                </template>
                <template v-else>
                  <p>未定位到可核实的响应原文</p>
                  <details v-for="hit in current.candidates?.[side]" :key="hit.chunk_id">
                    <summary>候选片段 · {{ location(hit) }}</summary>{{ hit.content }}
                  </details>
                </template>
              </section>
            </div>
            <p v-if="current.error" class="warn">{{ current.error }}</p>
            <h4>差距与影响</h4><p>{{ current.gap }}</p>
            <h4>我方改进建议</h4><p>{{ current.action }}</p>
          </article>
        </div>
        <el-empty v-else description="没有匹配的评分项" />
      </section>
    </template>
    <el-skeleton v-else-if="loading" animated />
  </div>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElSkeleton, ElMessage } from 'element-plus'
import { Search, Upload } from '@element-plus/icons-vue'
import request, { API_BASE_URL } from '../../api/request'
import { uploadProjectFile } from '../../api/files'
import { TENDER_UPLOAD_ACCEPT, validateUploadFile } from '../../utils/fileUploadPolicy'
import { buildFilePreviewPath } from '../../utils/filePreviewWindow'

const wb = inject('wb')
const path = '/api/projects/' + wb.projectId + '/comparisons'
const roles = { tender: '招标文件', ours: '我方标书', winner: '中标方标书' }
const hints = { tender: '提取共同的评分标准', ours: '待分析的投标文件及附件', winner: '作为参照的中标文件及附件' }
const status = { queued: '排队中', running: '对标中', interrupted: '等待恢复', failed: '未完成',
  partial_failed: '部分失败', completed: '已完成', cancelled: '已取消' }
const filters = ['全部', '我方有差距', '我方有优势', '基本相当', '待核实']
const tone = name => ({ 我方有差距: 'gap', 我方有优势: 'good', 待核实: 'warn' }[name])
const draft = reactive({ tender: [], ours: [], winner: [] })
const inputs = {}
const history = ref([])
const run = ref(null)
const selected = ref(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const search = ref('')
const filter = ref('全部')
const focus = ref(0)
const options = key => (key === 'tender' ? wb.tenderFiles : wb.bidFiles) || []
const taken = (key, id) => key !== 'tender' && draft[key === 'ours' ? 'winner' : 'ours'].includes(id)
const ready = computed(() => Object.entries(draft).every(([key, ids]) =>
  ids.length && ids.every(id => !taken(key, id) && options(key).some(f => f.id === id))))
const running = computed(() => ['queued', 'running', 'interrupted'].includes(run.value?.status))
const stateColor = computed(() => running.value ? 'primary' : run.value?.status === 'completed' ? 'success' : 'warning')
const rows = computed(() => (run.value?.rows || []).map((r, i) => ({ ...r, no: i + 1 })))
const count = name => name === '全部' ? rows.value.length : rows.value.filter(r => r.verdict === name).length
const filtered = computed(() => rows.value.filter(r => (filter.value === '全部' || r.verdict === filter.value) &&
  [r.name, r.rule, r.ours?.quote, r.winner?.quote, r.gap, r.action].join(' ').includes(search.value.trim())))
const current = computed(() => filtered.value.find(r => r.no === focus.value) || filtered.value[0])
const date = value => (value || '').replace('T', ' ').slice(0, 16)
const preview = (id, page) => buildFilePreviewPath({ id, project_id: wb.projectId }) + (page ? '&page=' + page : '')
const anchor = r => r.source?.match(/^\[.*?\](至\[.*?\])?/)?.[0] || ''
function location(hit) {
  const name = Object.values(run.value.files).flat().find(f => f.id === hit.file_id)?.name
  const page = hit.page_start
  const end = hit.page_end && hit.page_end !== page ? '–' + hit.page_end : ''
  return [name, page && '第' + page + end + '页', hit.title_path].filter(Boolean).join(' · ')
}
function download() {
  window.location.assign(API_BASE_URL + path + '/' + selected.value + '/excel')
}

let initial = true
let timer
let revision = 0
let nextPreview = 40
function stop() {
  revision++
  clearTimeout(timer)
  loading.value = false
}
function edit(reuse = false) {
  stop()
  for (const key in draft) draft[key] = reuse ? run.value.files[key].map(f => f.id) : []
  selected.value = run.value = null
  error.value = ''
  filter.value = '全部'
}
function open(id) {
  stop()
  run.value = null
  selected.value = id
  search.value = ''
  filter.value = '全部'
  focus.value = 0
  refresh()
}
async function refresh() {
  stop()
  const ticket = revision
  loading.value = !run.value
  try {
    const result = await request.get(path, { silent: true })
    if (ticket !== revision) return
    history.value = result.data
    error.value = ''
    if (!selected.value && initial && history.value.length) selected.value = history.value[0].id
    initial = false
    const info = history.value.find(h => h.id === selected.value)
    if (!info) {
      if (selected.value) error.value = '未找到本次对标记录，请重新选择。'
      return
    }
    if (run.value && info.status === run.value.status && (!running.value || info.progress < nextPreview)) {
      Object.assign(run.value, info)
    } else {
      const detail = await request.get(path + '/' + info.id, { silent: true })
      if (ticket !== revision) return
      run.value = detail.data
      nextPreview = Math.max(42, run.value.progress + 8)
    }
    if (running.value && wb.activeTab === 'compare') timer = setTimeout(refresh, 3500)
  } catch {
    if (ticket === revision) error.value = '对标记录加载失败，请刷新。后台任务不受影响。'
  } finally {
    if (ticket === revision) loading.value = false
  }
}

watch(() => wb.activeTab, tab => tab === 'compare' ? refresh() : stop(), { immediate: true })
onBeforeUnmount(stop)

async function upload(key, input) {
  const files = Array.from(input.files)
  input.value = ''
  initial = false
  const fileType = key === 'tender' ? 'tender' : 'bid'
  busy.value = true
  try {
    for (const file of files) {
      const reason = validateUploadFile(fileType, file.name)
      if (reason) { ElMessage.warning(reason); continue }
      const { data } = await uploadProjectFile({ projectId: wb.projectId, fileType, file })
      draft[key].push(data.id)
    }
  } catch {
    error.value = '上传未全部完成，请检查已选文件后补传。'
  } finally {
    try { await wb.fetchFiles() }
    catch { error.value = '文件列表刷新失败，请刷新页面后从项目文件中选择。' }
    finally { busy.value = false }
  }
}
async function start() {
  if (!ready.value || busy.value) return
  busy.value = true
  try {
    const { data } = await request.post(path, { ...draft, model_selection: wb.evaluationModelSelection })
    open(data.id)
  } catch (err) {
    error.value = err.response?.data?.message || '启动结果未知，请先刷新记录。'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.comparison { display: grid; gap: 18px; color: var(--wb-text); font-size: 14px; overflow-wrap: anywhere; }
.bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
h2, h3, h4, p, blockquote { margin: 0; }
h2 { font-size: 22px; letter-spacing: .03em; }
h3 { font-size: 16px; }
h4 { font-size: 14px; }
p, details, blockquote, .summary { line-height: 1.8; white-space: pre-line; }
p { color: #425773; margin-top: 5px; }
small { color: var(--wb-muted); font-size: 13px; font-weight: normal; }
a { display: block; color: var(--wb-primary); text-decoration: none; font-size: 13px; margin: 6px 0; }
a:hover { text-decoration: underline; }
.history { width: 260px; }
.groups, .pair { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; padding: 22px; }
.role, .pair section { padding: 18px; border-radius: 10px; background: #f6f8fc; }
.role p { margin: 12px 0; font-size: 13px; }
.role small { display: block; margin-top: 10px; }
.number { color: var(--wb-primary); margin-right: 9px; font-size: 13px; }
.footer, .filters { padding: 15px 22px; }
.footer { border-top: 1px solid var(--wb-border); }
.footer p { margin: 0; font-size: 13px; }
.run { padding: 20px 22px; }
.run .groups { padding: 16px 0; }
.summary { margin-top: 16px; padding: 16px 18px; border-radius: 8px; background: #f1f6ff; }
.summary div { margin: 6px 0; }
.filters { border-bottom: 1px solid var(--wb-border); }
.filters .el-input { width: 242px; }
button[aria-pressed] { cursor: pointer; background: transparent; color: var(--wb-muted); border: none; font-size: 14px; padding: 8px 12px; border-radius: 7px; }
button[aria-pressed]:hover { background: #f4f7fa; }
button[aria-pressed=true] { color: var(--wb-primary); background: var(--wb-primary-soft); }
.reader { display: grid; grid-template-columns: minmax(230px, 23%) minmax(0, 1fr); }
nav { max-height: 72vh; overflow-y: auto; padding: 10px; border-right: 1px solid var(--wb-border); }
nav button { text-align: left; width: 100%; line-height: 1.6; padding: 12px; }
nav small { display: block; margin-top: 5px; }
article { padding: 24px; }
article p { margin: 8px 0; }
.pair { grid-template-columns: 1fr 1fr; padding: 18px 0; align-items: stretch; }
.pair section { min-width: 0; border-top: 3px solid var(--wb-primary); }
.pair section:last-child { background: #f1f9f8; border-color: #087f78; }
blockquote { margin-top: 10px; font-size: 15px; }
details { margin-top: 10px; font-size: 13px; }
summary { cursor: pointer; font-weight: 500; }
.good { color: #087f78; }
.warn { color: #945306; }
.gap { color: #bd3544; }
@media (max-width: 1000px) {
  .groups, .pair, .reader { grid-template-columns: 1fr; }
  nav { max-height: 230px; border-right: 0; border-bottom: 1px solid var(--wb-border); }
  .groups, .run, article, .filters { padding: 14px; }
  .actions { gap: 4px; }
}
</style>
