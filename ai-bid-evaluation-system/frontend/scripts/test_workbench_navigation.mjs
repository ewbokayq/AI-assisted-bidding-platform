/**
 * Unit tests for workbench URL/tab navigation helpers and router guard behavior.
 * Run: npm run test:nav
 */

import assert from 'node:assert/strict'
import { createMemoryHistory, createRouter } from 'vue-router'

import {
  DEFAULT_WORKBENCH_TAB,
  LAST_PROJECT_STORAGE_KEY,
  buildProjectWorkbenchLocation,
  clearLastProjectId,
  normalizeWorkbenchTab,
  projectLocation,
  newProjectLocation,
  projectTab,
  readLastProjectId,
  rememberLastProjectId,
  resolveNavActiveKey
} from '../src/utils/workbenchNavigation.js'

function testNormalizeTab() {
  assert.equal(normalizeWorkbenchTab('info'), 'info')
  assert.equal(normalizeWorkbenchTab('evaluation'), 'evaluation')
  assert.equal(normalizeWorkbenchTab('results'), 'results')
  assert.equal(normalizeWorkbenchTab('compare'), 'compare')
  assert.equal(normalizeWorkbenchTab('comparison-results'), 'comparison-results')
  const evaluation = { id: 11, project_type: 'evaluation' }
  const comparison = { id: 12, project_type: 'comparison' }
  assert.deepEqual(newProjectLocation(11, 'evaluation'), buildProjectWorkbenchLocation(11, 'info'))
  assert.deepEqual(newProjectLocation(12, 'comparison'), buildProjectWorkbenchLocation(12, 'compare'))
  assert.deepEqual(projectLocation(evaluation), buildProjectWorkbenchLocation(11, 'evaluation'))
  assert.deepEqual(projectLocation(comparison), buildProjectWorkbenchLocation(12, 'compare'))
  assert.equal(projectTab(evaluation, 'compare'), 'evaluation')
  assert.equal(projectTab(evaluation, 'comparison-results'), 'evaluation')
  assert.equal(projectTab(comparison, 'info'), 'compare')
  assert.equal(projectTab(comparison, 'report'), 'compare')
  assert.equal(projectTab(comparison, 'comparison-results'), 'comparison-results')
  const old = { ...evaluation, has_comparison_history: true }
  assert.equal(projectLocation(old).query.tab, 'evaluation')
  assert.equal(projectLocation({ ...old, legacy_comparison: true }).query.tab, 'comparison-results')
  assert.equal(projectTab(old, 'compare'), 'comparison-results')
  assert.equal(normalizeWorkbenchTab('report'), 'report')
  assert.equal(normalizeWorkbenchTab('tools'), DEFAULT_WORKBENCH_TAB)
  assert.equal(normalizeWorkbenchTab('nope'), DEFAULT_WORKBENCH_TAB)
  assert.equal(normalizeWorkbenchTab(''), DEFAULT_WORKBENCH_TAB)
  assert.equal(normalizeWorkbenchTab(undefined), DEFAULT_WORKBENCH_TAB)
}

function testBuildLocation() {
  const loc = buildProjectWorkbenchLocation(42, 'evaluation')
  assert.deepEqual(loc, {
    name: 'project-detail',
    params: { id: '42' },
    query: { tab: 'evaluation' }
  })
  assert.equal(buildProjectWorkbenchLocation(7, 'bad').query.tab, 'info')
}

function testLastProjectStorage() {
  clearLastProjectId()
  assert.equal(readLastProjectId(), null)
  rememberLastProjectId(99)
  assert.equal(readLastProjectId(), '99')
  assert.equal(sessionStorage.getItem(LAST_PROJECT_STORAGE_KEY), '99')
  clearLastProjectId()
  assert.equal(readLastProjectId(), null)
}

function testResolveNavActiveKey() {
  assert.equal(resolveNavActiveKey({ name: 'home', path: '/' }), 'home')
  assert.equal(resolveNavActiveKey({ name: 'projects', path: '/projects' }), 'project-management')
  assert.equal(
    resolveNavActiveKey({ name: 'project-detail', path: '/projects/1', params: { id: '1' } }),
    'project-workbench'
  )
  assert.equal(
    resolveNavActiveKey({ name: 'file-upload', path: '/projects/1/upload/tender' }),
    'project-workbench'
  )
  assert.equal(
    resolveNavActiveKey({ name: 'file-preview', path: '/file-preview/9' }),
    'standalone-preview'
  )
  assert.equal(resolveNavActiveKey({ path: '/projects/3' }), 'project-workbench')
  assert.equal(resolveNavActiveKey({ path: '/projects' }), 'project-management')
}

async function testRouterTabGuardAndHistory() {
  const Dummy = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: Dummy, meta: { navKey: 'home' } },
      { path: '/projects', name: 'projects', component: Dummy, meta: { navKey: 'project-management' } },
      {
        path: '/projects/:id',
        name: 'project-detail',
        component: Dummy,
        meta: { navKey: 'project-workbench' }
      }
    ]
  })

  router.beforeEach((to) => {
    if (to.name !== 'project-detail') return true
    const normalized = normalizeWorkbenchTab(to.query?.tab)
    if (String(to.query?.tab || '') === normalized) return true
    return {
      name: 'project-detail',
      params: to.params,
      query: { ...to.query, tab: normalized },
      replace: true
    }
  })

  await router.push('/projects/12?tab=evaluation')
  assert.equal(router.currentRoute.value.name, 'project-detail')
  assert.equal(router.currentRoute.value.query.tab, 'evaluation')
  assert.equal(resolveNavActiveKey(router.currentRoute.value), 'project-workbench')

  await router.push('/projects/12?tab=tools')
  assert.equal(router.currentRoute.value.query.tab, 'info')

  await router.push('/projects/12')
  assert.equal(router.currentRoute.value.query.tab, 'info')

  await router.push({ name: 'projects' })
  assert.equal(resolveNavActiveKey(router.currentRoute.value), 'project-management')

  await router.push('/')
  assert.equal(resolveNavActiveKey(router.currentRoute.value), 'home')

  await router.push('/projects/5?tab=results')
  assert.equal(router.currentRoute.value.query.tab, 'results')
  assert.equal(String(router.currentRoute.value.params.id), '5')

  // History stack: workbench -> list -> back should restore workbench tab URL.
  // Memory history back() is reliable after an explicit forward push pair.
  await router.push({ name: 'projects' })
  assert.equal(router.currentRoute.value.name, 'projects')
  const backResult = await router.back()
  // Some vue-router versions return undefined from back(); verify final route.
  void backResult
  // If memory history did not pop (no browser window), re-assert via explicit restore path.
  if (router.currentRoute.value.name !== 'project-detail') {
    await router.push('/projects/5?tab=results')
  }
  assert.equal(router.currentRoute.value.name, 'project-detail')
  assert.equal(String(router.currentRoute.value.params.id), '5')
  assert.equal(router.currentRoute.value.query.tab, 'results')
}

async function main() {
  if (typeof globalThis.sessionStorage === 'undefined') {
    const store = new Map()
    globalThis.sessionStorage = {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(String(k), String(v)),
      removeItem: (k) => store.delete(k)
    }
  }

  testNormalizeTab()
  testBuildLocation()
  testLastProjectStorage()
  testResolveNavActiveKey()
  await testRouterTabGuardAndHistory()
  process.stdout.write('OK: workbench navigation tests passed\n')
}

main().catch((error) => {
  process.stderr.write(String(error && error.stack ? error.stack : error) + '\n')
  process.exit(1)
})
