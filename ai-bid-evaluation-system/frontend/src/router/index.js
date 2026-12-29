import { createRouter, createWebHistory } from 'vue-router'

const FilePreview = () => import('../views/FilePreview.vue')
const FileUpload = () => import('../views/FileUpload.vue')
const Home = () => import('../views/Home.vue')
const ProjectDetail = () => import('../views/ProjectDetail.vue')
const ProjectList = () => import('../views/ProjectList.vue')
import { normalizeWorkbenchTab, projectLocation } from '../utils/workbenchNavigation'

const routes = [
  {
    path: '/',
    name: 'home',
    component: Home,
    meta: { navKey: 'home', title: '首页' }
  },
  {
    path: '/projects',
    name: 'projects',
    component: ProjectList,
    meta: { navKey: 'project-management', title: '项目管理' }
  },
  {
    path: '/projects/:id',
    name: 'project-detail',
    component: ProjectDetail,
    props: true,
    meta: { navKey: 'project-workbench', title: '项目详情' }
  },
  {
    path: '/projects/:id/upload/:fileType',
    name: 'file-upload',
    component: FileUpload,
    async beforeEnter(to) {
      try {
        const { getProject } = await import('../api/projects')
        const { data } = await getProject(to.params.id)
        return data.project_type === 'comparison' ? projectLocation(data) : true
      } catch {
        return { name: 'projects' }
      }
    },
    props: true,
    meta: { navKey: 'project-workbench', title: '文件上传' }
  },
  {
    path: '/file-preview/:fileId',
    name: 'file-preview',
    component: FilePreview,
    props: true,
    meta: {
      navKey: 'standalone-preview',
      title: '附件预览',
      standalonePreview: true
    }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach((to) => {
  if (to.name !== 'project-detail') return true
  const normalized = normalizeWorkbenchTab(to.query?.tab)
  if (String(to.query?.tab || '') === normalized) return true
  return {
    name: 'project-detail',
    params: to.params,
    query: { ...to.query, tab: normalized },
    hash: to.hash,
    replace: true
  }
})

export default router
