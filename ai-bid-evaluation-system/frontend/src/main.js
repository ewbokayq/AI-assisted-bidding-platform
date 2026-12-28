import { createApp } from 'vue'
import {
  ElAlert, ElButton, ElCard, ElCheckbox, ElCol,
  ElCollapse, ElCollapseItem, ElContainer, ElDescriptions, ElDescriptionsItem,
  ElDialog, ElDrawer, ElEmpty, ElForm, ElFormItem,
  ElHeader, ElIcon, ElInput, ElInputNumber, ElMain,
  ElMenu, ElMenuItem, ElOption, ElPopover, ElProgress,
  ElRadio, ElRadioGroup, ElResult, ElRow, ElSelect,
  ElSwitch, ElTabPane, ElTable, ElTableColumn, ElTabs,
  ElTag, ElTooltip, ElTree, ElUpload, ElLoading
} from 'element-plus'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'

const app = createApp(App).use(router)
const components = [
  ElAlert, ElButton, ElCard, ElCheckbox, ElCol,
  ElCollapse, ElCollapseItem, ElContainer, ElDescriptions, ElDescriptionsItem,
  ElDialog, ElDrawer, ElEmpty, ElForm, ElFormItem,
  ElHeader, ElIcon, ElInput, ElInputNumber, ElMain,
  ElMenu, ElMenuItem, ElOption, ElPopover, ElProgress,
  ElRadio, ElRadioGroup, ElResult, ElRow, ElSelect,
  ElSwitch, ElTabPane, ElTable, ElTableColumn, ElTabs,
  ElTag, ElTooltip, ElTree, ElUpload
]
for (const component of components) app.component(component.name, component)
app.use(ElLoading)
app.mount('#app')
