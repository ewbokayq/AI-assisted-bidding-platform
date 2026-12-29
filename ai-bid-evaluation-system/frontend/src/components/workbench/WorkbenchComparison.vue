<template>
  <ComparisonSetup v-if="setupOpened" v-show="!showResults" :project-id="project.id"
                   :roles="roles" :reuse="reuse" @started="open" />
  <div v-if="showResults" class="comparison">
    <header class="bar">
      <h2>{{ archive ? '历史对标结果' : '对标记录' }}</h2>
      <div class="bar actions">
        <el-select v-if="history.length" :model-value="selected" placeholder="查看对标历史"
                   aria-label="对标历史" @change="open" class="history">
          <el-option v-for="item in history" :key="item.id" :value="item.id"
                     :label="'#' + item.id + '  ·  ' + date(item.started_at) + '  ·  ' + status[item.status]" />
        </el-select>
        <el-button v-if="rows.length && !running" type="primary" @click="download">导出 Excel</el-button>
      </div>
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon>
      <el-button link type="primary" @click="refresh">刷新记录</el-button>
    </el-alert>

    <template v-if="run">
      <section class="project-panel run">
        <div class="bar">
          <h3>对标记录 #{{ run.id }}　<el-tag :type="stateColor">{{ status[run.status] }}</el-tag></h3>
          <small>{{ date(run.started_at) }}</small>
        </div>
        <div class="models">
          <span v-for="(name, key) in boundModels" :key="key">
            {{ modelLabels[key] || key }} · {{ name }}
          </span>
        </div>
        <div class="groups">
          <div v-for="(label, role) in roles" :key="role">
            <small>{{ label }}</small>
            <a v-for="f in run.files[role]" :key="f.id" :href="preview(f.id)" target="_blank" rel="noopener">{{ f.name }} · #{{ f.id }}</a>
          </div>
        </div>
        <div class="bar">
          <p>{{ run.message }}</p>
          <el-button v-if="!archive && !running" link type="primary" @click="configure(true)">沿用文件重新对标</el-button>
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
    <el-empty v-else-if="!error" class="project-panel" description="暂无对标结果">
      <el-button v-if="!archive" type="primary" @click="configure()">去配置 AI 对标</el-button>
    </el-empty>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElSkeleton } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import request, { API_BASE_URL } from '../../api/request'
import { buildFilePreviewPath } from '../../utils/filePreviewWindow'
import ComparisonSetup from './ComparisonSetup.vue'

const { project } = defineProps({ project: { type: Object, required: true } })
const route = useRoute()
const router = useRouter()
const archive = project.project_type !== 'comparison'
const showResults = computed(() => archive || route.query.tab === 'comparison-results')
const setupOpened = ref(false)
const reuse = ref(null)
const path = '/api/projects/' + project.id + '/comparisons'
const roles = { tender: '招标文件', ours: '我方标书', winner: '中标方标书' }
const modelLabels = { llm: '大语言模型', document_parse: '文档解析', embedding: '向量检索', reranker: '证据精排' }
const status = { queued: '排队中', running: '对标中', interrupted: '等待恢复', failed: '未完成',
  partial_failed: '部分失败', completed: '已完成', cancelled: '已取消' }
const filters = ['全部', '我方有差距', '我方有优势', '基本相当', '待核实']
const tone = name => ({ 我方有差距: 'gap', 我方有优势: 'good', 待核实: 'warn' }[name])
const history = ref([])
const run = ref(null)
const selected = ref(null)
const loading = ref(false)
const error = ref('')
const search = ref('')
const filter = ref('全部')
const focus = ref(0)
const boundModels = computed(() => Object.fromEntries(
  Object.entries(run.value?.models || { llm: run.value?.model }).filter(([, name]) => name)
))
const running = computed(() => ['queued', 'running', 'interrupted'].includes(run.value?.status))
const stateColor = computed(() => running.value ? 'primary' : run.value?.status === 'completed' ? 'success' : 'warning')
const rows = computed(() => (run.value?.rows || []).map((r, i) => ({ ...r, no: i + 1 })))
const count = name => name === '全部' ? rows.value.length : rows.value.filter(r => r.verdict === name).length
const filtered = computed(() => rows.value.filter(r => (filter.value === '全部' || r.verdict === filter.value) &&
  [r.name, r.rule, r.ours?.quote, r.winner?.quote, r.gap, r.action].join(' ').includes(search.value.trim())))
const current = computed(() => filtered.value.find(r => r.no === focus.value) || filtered.value[0])
const date = value => (value || '').replace('T', ' ').slice(0, 16)
const preview = (id, page) => buildFilePreviewPath({ id, project_id: project.id }) + (page ? '&page=' + page : '')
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

let timer
let revision = 0
let nextPreview = 40
function stop() {
  revision++
  clearTimeout(timer)
  loading.value = false
}
function configure(restore = false) {
  if (archive) return
  if (restore) reuse.value = { ...run.value.files }
  router.push({ name: 'project-detail', params: { id: project.id }, query: { tab: 'compare' } })
}
function open(id) {
  router.push({ name: 'project-detail', params: { id: project.id },
    query: { tab: 'comparison-results', runId: String(id) } })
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
    if (!selected.value && history.value.length) selected.value = history.value[0].id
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
    if (running.value) timer = setTimeout(refresh, 3500)
  } catch {
    if (ticket === revision) error.value = '对标记录加载失败，请刷新。后台任务不受影响。'
  } finally {
    if (ticket === revision) loading.value = false
  }
}

watch([showResults, () => route.query.runId], ([results, id]) => {
  stop()
  if (!results) {
    setupOpened.value = true
    return
  }
  selected.value = Number(id) || null
  run.value = null
  error.value = search.value = ''
  filter.value = '全部'
  focus.value = 0
  refresh()
}, { immediate: true })
onBeforeUnmount(stop)
</script>

<style scoped>
.comparison { display: grid; grid-template-columns: minmax(0, 1fr); gap: 18px; color: var(--wb-text); font-size: 14px; overflow-wrap: anywhere; }
.bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
h2, h3, h4, p, blockquote { margin: 0; }
h2 { font-size: 17px; letter-spacing: .03em; }
h3 { font-size: 16px; }
h4 { font-size: 14px; }
p, details, blockquote, .summary { line-height: 1.8; white-space: pre-line; }
p { color: #425773; margin-top: 5px; }
small { color: var(--wb-muted); font-size: 13px; font-weight: normal; }
a { display: block; color: var(--wb-primary); text-decoration: none; font-size: 13px; margin: 6px 0; }
a:hover { text-decoration: underline; }
.actions { max-width: 100%; }
.history { width: min(260px, 100%); }
.models { display: flex; flex-wrap: wrap; gap: 6px 22px; font-size: 13px; color: var(--wb-muted); margin-top: 14px; }
.groups, .pair { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; padding: 22px; }
.pair section { padding: 18px; border-radius: 10px; background: #f6f8fc; }
.run { padding: 20px 22px; }
.run .groups { padding: 16px 0; }
.summary { margin-top: 16px; padding: 16px 18px; border-radius: 8px; background: #f1f6ff; }
.summary div { margin: 6px 0; }
.filters { padding: 15px 22px; border-bottom: 1px solid var(--wb-border); }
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
  .groups, .pair, .reader { grid-template-columns: minmax(0, 1fr); }
  nav { max-height: 230px; border-right: 0; border-bottom: 1px solid var(--wb-border); }
  .groups, .run, article, .filters { padding: 14px; }
  .actions { gap: 4px; }
}
</style>
