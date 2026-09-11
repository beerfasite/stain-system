import { createRouter, createWebHistory } from 'vue-router'
import Home from '../views/Home.vue'
import WSIViewer from '../components/WSIViewer.vue'
import ModelManagement from '../views/ModelManagement.vue'
import HistoryLibrary from '../views/HistoryLibrary.vue'
import TaskCenter from '../views/TaskCenter.vue'
import ResultCompare from '../views/ResultCompare.vue'
import PatchList from '../views/PatchList.vue'
import PatchDetail from '../views/PatchDetail.vue'
import CaseManagement from '../views/CaseManagement.vue'

const routes = [
  {
    path: '/',
    name: 'Home',
    component: Home
  },
  {
    path: '/viewer/:fileId',
    name: 'WSIViewer',
    component: WSIViewer,
    props: true
  },
  {
    path: '/models',
    name: 'ModelManagement',
    component: ModelManagement
  },
  {
    path: '/history',
    name: 'HistoryLibrary',
    component: HistoryLibrary
  },
  {
    path: '/tasks',
    name: 'TaskCenter',
    component: TaskCenter
  },
  {
    path: '/compare/:taskGroupId?',
    name: 'ResultCompare',
    component: ResultCompare,
    props: true
  },
  {
    path: '/patches/:fileId',
    name: 'PatchList',
    component: PatchList,
    props: true
  },
  {
    path: '/patch/:patchId',
    name: 'PatchDetail',
    component: PatchDetail,
    props: true
  },
  {
    path: '/cases',
    name: 'CaseManagement',
    component: CaseManagement
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

export default router
