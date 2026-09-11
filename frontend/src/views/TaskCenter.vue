<template>
  <SidebarLayout>
    <div class="page-toolbar">
      <div class="toolbar-left">
        <el-radio-group v-model="filterStatus" @change="loadTasks">
          <el-radio-button label="">全部</el-radio-button>
          <el-radio-button label="pending">等待中</el-radio-button>
          <el-radio-button label="running">处理中</el-radio-button>
          <el-radio-button label="completed">已完成</el-radio-button>
        </el-radio-group>
      </div>
      <div class="toolbar-right">
        <el-tag type="info">共 {{ total }} 个任务</el-tag>
        <el-button icon="el-icon-refresh" @click="loadTasks">刷新</el-button>
      </div>
    </div>

    <!-- 任务列表 -->
    <div class="task-list">
      <div
        v-for="task in taskList"
        :key="task.task_id"
        class="task-card"
        :class="task.status"
      >
        <div class="task-left">
          <div class="task-icon" :class="getStatusClass(task.status)">
            <i v-if="task.status === 'pending'" class="el-icon-time"></i>
            <i v-else-if="task.status === 'running'" class="el-icon-loading"></i>
            <i v-else-if="task.status === 'completed'" class="el-icon-circle-check"></i>
            <i v-else class="el-icon-close"></i>
          </div>
        </div>

        <div class="task-body">
          <div class="task-header">
            <h3 class="task-title">
              {{ dirName(task.stain_direction) }} 染色
              <span class="task-sub">{{ task.patch_count }} 个 Patch × {{ task.model_ids.length }} 个模型</span>
            </h3>
            <div class="task-tags">
              <el-tag
                v-for="name in task.model_names"
                :key="name"
                size="small"
                type="info"
              >
                {{ name }}
              </el-tag>
              <span class="task-file">{{ task.file_id }}</span>
            </div>
          </div>

          <div class="task-progress" v-if="task.status !== 'completed'">
            <el-progress
              :percentage="task.progress"
              :stroke-width="8"
            />
            <div class="progress-detail">
              {{ task.done_count }}/{{ task.total }} 已完成
              <span v-if="task.failed_count > 0" class="failed-detail">，{{ task.failed_count }} 失败</span>
            </div>
          </div>

          <div class="task-info">
            <span class="info-item">
              <i class="el-icon-timer"></i>
              {{ formatTime(task.created_at) }}
            </span>
            <span v-if="task.completed_at" class="info-item">
              <i class="el-icon-circle-check"></i>
              完成于 {{ formatTime(task.completed_at) }}
            </span>
          </div>
        </div>

        <div class="task-right">
          <template v-if="task.status === 'completed'">
            <el-button type="success" size="small" icon="el-icon-view" @click="viewResult(task)">
              查看对比
            </el-button>
            <el-button
              v-if="task.failed_count > 0"
              size="small"
              icon="el-icon-refresh-right"
              :loading="retrying === task.task_id"
              @click="retryFailed(task)"
            >
              重试失败 ({{ task.failed_count }})
            </el-button>
          </template>
          <template v-else-if="task.status === 'running' || task.status === 'pending'">
            <el-tag size="small" type="warning">处理中</el-tag>
          </template>
        </div>
      </div>

      <el-empty v-if="taskList.length === 0 && !loading" description="暂无染色任务">
        <el-button type="primary" @click="goToHome">上传切片开始</el-button>
      </el-empty>
    </div>
  </SidebarLayout>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SidebarLayout from '../components/SidebarLayout.vue'
import { listBatchTasks, retryBatchTask } from '../api/wsi'
import { ElMessage } from 'element-plus'

const route = useRoute()
const router = useRouter()
const taskList = ref([])
const total = ref(0)
const filterStatus = ref('')
const loading = ref(false)
const retrying = ref('')
let pollTimer = null

const loadTasks = async () => {
  loading.value = true
  try {
    const res = await listBatchTasks(filterStatus.value || undefined)
    taskList.value = res.data.tasks || []
    total.value = res.data.total || 0
  } catch (e) {
    console.error('加载任务失败:', e)
    taskList.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

const formatTime = (ts) => {
  if (!ts) return '-'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

const dirName = (id) => {
  const map = { HE: 'HE', Ki67: 'Ki-67', PAS: 'PAS', Masson: 'Masson', IHC: 'IHC' }
  return map[id] || id
}

const getStatusClass = (s) => ({ pending: 'waiting', running: 'processing', completed: 'done', failed: 'error' }[s] || '')

const viewResult = (task) => {
  router.push(`/compare?taskId=${task.task_id}`)
}

// 重试失败子任务
const retryFailed = async (task) => {
  retrying.value = task.task_id
  try {
    const res = await retryBatchTask(task.task_id)
    if (res.data.retried > 0) {
      ElMessage.success(res.data.message || `正在重试 ${res.data.retried} 个失败项`)
      task.status = 'running' // 立即更新 UI，轮询会刷新进度
      setTimeout(loadTasks, 500)
    } else {
      ElMessage.info(res.data.message || '没有需要重试的失败项')
    }
  } catch (e) {
    ElMessage.error(`重试失败：${e.response?.data?.detail || e.message}`)
  } finally {
    retrying.value = ''
  }
}

const goToHome = () => router.push('/')

onMounted(() => {
  loadTasks()
  // 有运行中任务时轮询刷新
  pollTimer = setInterval(() => {
    const hasActive = taskList.value.some(t => t.status === 'running' || t.status === 'pending')
    if (hasActive || route.query.highlight) loadTasks()
  }, 2000)
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>

<style scoped>
.page-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.toolbar-left, .toolbar-right { display: flex; gap: 12px; align-items: center; }

.task-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.task-card {
  background: #fff;
  border-radius: 12px;
  padding: 18px 20px;
  display: flex;
  gap: 16px;
  border-left: 4px solid #ebeef5;
  transition: all 0.2s;
}

.task-card.completed { border-left-color: #67c23a; }
.task-card.running { border-left-color: #409eff; }
.task-card.pending { border-left-color: #e6a23c; }

.task-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  color: #fff;
  flex-shrink: 0;
}

.task-icon.waiting { background: linear-gradient(135deg, #e6a23c, #f0c78a); }
.task-icon.processing { background: linear-gradient(135deg, #409eff, #67b8ff); animation: pulse 1.5s infinite; }
.task-icon.done { background: linear-gradient(135deg, #67c23a, #85ce61); }
.task-icon.error { background: linear-gradient(135deg, #f56c6c, #f89898); }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.6; }
}

.task-body { flex: 1; min-width: 0; }

.task-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  flex-wrap: wrap;
  gap: 6px;
}

.task-title {
  font-size: 15px;
  font-weight: 600;
  color: #1a2035;
  margin: 0;
}

.task-sub {
  font-size: 12px;
  font-weight: normal;
  color: #909399;
  margin-left: 8px;
}

.task-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.task-file {
  font-size: 12px;
  color: #909399;
  font-family: monospace;
}

.task-progress { margin: 10px 0; }

.progress-detail {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
}

.failed-detail { color: #f56c6c; }

.task-info {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: #909399;
  flex-wrap: wrap;
}

.info-item i { margin-right: 4px; }

.task-right {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-end;
  justify-content: center;
  flex-shrink: 0;
}
</style>
