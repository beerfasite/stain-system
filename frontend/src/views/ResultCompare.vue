<template>
  <SidebarLayout>
    <div class="compare-container">
      <!-- 左侧：任务选择栏 -->
      <div class="compare-sidebar">
        <div class="sidebar-section">
          <h4><i class="el-icon-folder"></i> 选择染色任务</h4>
          <div class="task-select-list">
            <div
              v-for="t in completedTasks"
              :key="t.task_id"
              class="task-select-item"
              :class="{ active: selectedTaskId === t.task_id }"
              @click="selectTask(t)"
            >
              <div class="task-info">
                <div class="task-name">
                  {{ dirName(t.stain_direction) }}
                  <span class="patch-count">{{ t.patch_count }} patches</span>
                </div>
                <div class="task-meta">
                  <span class="file-id">{{ t.file_id }}</span>
                  <span class="task-time">{{ formatTime(t.created_at) }}</span>
                </div>
                <div class="model-chips">
                  <el-tag
                    v-for="name in t.model_names"
                    :key="name"
                    size="small"
                    type="info"
                  >
                    {{ name }}
                  </el-tag>
                </div>
              </div>
            </div>
          </div>
          <el-empty
            v-if="completedTasks.length === 0"
            description="暂无已完成的染色任务"
            :image-size="60"
          >
            <el-button type="primary" size="small" @click="goToPatchList">
              前往批量染色
            </el-button>
          </el-empty>
        </div>

        <div class="sidebar-section action-section" v-if="selectedTask">
          <el-button type="primary" icon="el-icon-back" @click="resetView">
            重置视图
          </el-button>
          <el-button icon="el-icon-grid" type="success" plain @click="drilldownDialogVisible = true">
            Patch 级下钻对比
          </el-button>
        </div>
      </div>

      <!-- 右侧：对比视图区（原图 + 各模型拼回大图，同步缩放/平移） -->
      <div class="compare-main">
        <template v-if="selectedTask">
          <div class="compare-header">
            <span>{{ selectedTask.file_id }} · {{ dirName(selectedTask.stain_direction) }} 染色 · {{ selectedTask.patch_count }} 个 Patch</span>
            <span class="zoom-label">缩放 {{ (sharedView.zoom * 100).toFixed(1) }}%</span>
          </div>
          <div class="grid-compare" :style="gridStyle">
            <!-- 原图 -->
            <div class="compare-cell">
              <div class="compare-cell-header">
                <span class="model-badge">原始 WSI</span>
                <el-tag size="small" type="info">原图</el-tag>
              </div>
              <div class="compare-cell-body">
                <MiniStainViewer
                  source="original"
                  :file-id="selectedTask.file_id"
                  :view="sharedView"
                  :slide-w="slideW"
                  :slide-h="slideH"
                  @update:view="onViewUpdate"
                />
              </div>
            </div>
            <!-- 各模型拼回大图 -->
            <div v-for="mid in selectedTask.model_ids" :key="mid" class="compare-cell">
              <div class="compare-cell-header">
                <span class="model-badge">{{ modelName(mid) }}</span>
                <el-tag size="small" type="success">染色</el-tag>
              </div>
              <div class="compare-cell-body">
                <MiniStainViewer
                  source="stained"
                  :task-id="selectedTask.task_id"
                  :model-id="mid"
                  :view="sharedView"
                  :slide-w="slideW"
                  :slide-h="slideH"
                  @update:view="onViewUpdate"
                />
              </div>
            </div>
          </div>
        </template>
        <el-empty v-else description="请从左侧选择一个已完成的染色任务开始对比" />
      </div>

      <!-- Patch 下钻选择弹窗 -->
      <el-dialog
        v-model="drilldownDialogVisible"
        title="选择 Patch 查看多模型对比与诊断批注"
        width="720px"
      >
        <div class="drilldown-grid">
          <div
            v-for="pid in selectedTask?.patch_ids || []"
            :key="pid"
            class="drilldown-item"
            @click="goToPatchDetail(pid)"
          >
            <img :src="`/api/patches/${pid}/thumb`" :alt="pid" loading="lazy" />
            <div class="drilldown-label">{{ pid }}</div>
          </div>
        </div>
        <el-empty
          v-if="!(selectedTask?.patch_ids || []).length"
          description="该任务没有 Patch"
          :image-size="60"
        />
      </el-dialog>
    </div>
  </SidebarLayout>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SidebarLayout from '../components/SidebarLayout.vue'
import MiniStainViewer from '../components/MiniStainViewer.vue'
import { listBatchTasks, getSlideInfo } from '../api/wsi'

const route = useRoute()
const router = useRouter()

const completedTasks = ref([])
const selectedTaskId = ref('')
const slideW = ref(0)
const slideH = ref(0)

// 所有画布共享的视图状态（同步缩放/平移）
const sharedView = ref({ x: 0, y: 0, zoom: 0.05 })

const selectedTask = computed(() =>
  completedTasks.value.find(t => t.task_id === selectedTaskId.value)
)

const dirName = (id) => {
  const map = { HE: 'HE', Ki67: 'Ki-67', PAS: 'PAS', Masson: 'Masson', IHC: 'IHC' }
  return map[id] || id
}

const modelName = (mid) =>
  selectedTask.value?.model_names?.[selectedTask.value.model_ids.indexOf(mid)] || mid

const formatTime = (ts) => {
  if (!ts) return '-'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

const gridStyle = computed(() => {
  const n = (selectedTask.value?.model_ids?.length || 0) + 1
  return { gridTemplateColumns: `repeat(${n <= 2 ? n : 2}, 1fr)` }
})

const loadTasks = async () => {
  try {
    const res = await listBatchTasks('completed')
    completedTasks.value = res.data.tasks || []
    // URL 参数指定任务，或默认选第一个
    const tid = route.query.taskId
    const target = completedTasks.value.find(t => t.task_id === tid) || completedTasks.value[0]
    if (target) await selectTask(target)
  } catch (e) {
    console.error('加载任务列表失败:', e)
  }
}

let loadedFileId = ''

const selectTask = async (t) => {
  selectedTaskId.value = t.task_id
  // 切换到不同切片时加载尺寸并重置视图（拼回大图与原图同一坐标系）
  if (t.file_id && t.file_id !== loadedFileId) {
    loadedFileId = t.file_id
    try {
      const res = await getSlideInfo(t.file_id)
      const dims = res.data.dimensions || [0, 0]
      slideW.value = dims[0]
      slideH.value = dims[1]
    } catch (e) {
      console.warn('加载切片信息失败:', e)
    }
  }
  resetView()
}

const resetView = () => {
  // 优先对准 patch 覆盖区域，否则适应全图
  const b = selectedTask.value?.bounds
  if (b && b.w > 0 && b.h > 0) {
    // 用实际画布尺寸计算（硬编码估算会导致 patch 被裁掉显示不全）
    const el = document.querySelector('.mini-viewer')
    const vw = el ? el.clientWidth : 700
    const vh = el ? el.clientHeight : 500
    // 缩放到 bounds 完整可见并留 10% 边距
    const zoom = Math.max(Math.min(vw / b.w, vh / b.h) * 0.9, 0.001)
    // 视口 = 画布/zoom，让 bounds 在视口中居中
    sharedView.value = {
      x: b.x + b.w / 2 - (vw / zoom) / 2,
      y: b.y + b.h / 2 - (vh / zoom) / 2,
      zoom
    }
  } else {
    sharedView.value = {
      x: 0, y: 0,
      zoom: Math.min(800 / (slideW.value || 1), 600 / (slideH.value || 1))
    }
  }
}

const onViewUpdate = (v) => {
  sharedView.value = v
}

const goToPatchList = () => {
  if (selectedTask.value?.file_id) {
    router.push(`/patches/${selectedTask.value.file_id}`)
  }
}

// Patch 级下钻
const drilldownDialogVisible = ref(false)
const goToPatchDetail = (pid) => {
  drilldownDialogVisible.value = false
  router.push(`/patch/${pid}?taskId=${selectedTask.value.task_id}`)
}

onMounted(loadTasks)
</script>

<style scoped>
.compare-container {
  display: flex;
  gap: 20px;
  height: calc(100vh - 120px);
}

.compare-sidebar {
  width: 280px;
  background: #fff;
  border-radius: 12px;
  padding: 18px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
  flex-shrink: 0;
}

.sidebar-section h4 {
  font-size: 13px;
  font-weight: 600;
  color: #1a2035;
  margin: 0 0 10px 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.sidebar-section h4 i { color: #409eff; }

.task-select-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.task-select-item {
  padding: 10px;
  border-radius: 8px;
  border: 1px solid #ebeef5;
  cursor: pointer;
  transition: all 0.2s;
}

.task-select-item:hover { background: #f5f7fa; }
.task-select-item.active { border-color: #409eff; background: #ecf5ff; }

.task-name {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.patch-count {
  font-size: 11px;
  color: #909399;
  font-weight: normal;
}

.task-meta {
  display: flex;
  gap: 8px;
  margin-top: 4px;
  font-size: 11px;
  color: #909399;
  font-family: monospace;
}

.model-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}

.action-section {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.compare-main {
  flex: 1;
  background: #fff;
  border-radius: 12px;
  padding: 16px;
  overflow: auto;
  display: flex;
  flex-direction: column;
}

.compare-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  color: #606266;
  margin-bottom: 12px;
}

.zoom-label {
  font-family: monospace;
  color: #909399;
}

.grid-compare {
  flex: 1;
  display: grid;
  gap: 14px;
  min-height: 0;
}

.compare-cell {
  border: 1px solid #ebeef5;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 320px;
}

.compare-cell-header {
  background: #f5f7fa;
  padding: 8px 14px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #ebeef5;
}

.model-badge {
  font-size: 13px;
  font-weight: 600;
  color: #1a2035;
}

.compare-cell-body {
  flex: 1;
  min-height: 0;
  background: #111;
}

.drilldown-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 12px;
  max-height: 60vh;
  overflow-y: auto;
  padding: 4px;
}

.drilldown-item {
  border: 1px solid #ebeef5;
  border-radius: 8px;
  overflow: hidden;
  cursor: pointer;
  transition: all 0.2s;
  background: #fff;
}

.drilldown-item:hover {
  border-color: #409eff;
  box-shadow: 0 2px 12px rgba(64, 158, 255, 0.3);
  transform: translateY(-2px);
}

.drilldown-item img {
  width: 100%;
  aspect-ratio: 1;
  object-fit: cover;
  display: block;
  background: #f5f7fa;
}

.drilldown-label {
  font-size: 11px;
  color: #909399;
  font-family: monospace;
  padding: 4px 8px;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
