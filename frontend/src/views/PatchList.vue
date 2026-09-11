<template>
  <div class="patch-list-container">
    <!-- 顶部工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-button @click="goBack" icon="ArrowLeft">返回</el-button>
        <el-divider direction="vertical" />
        <span class="title">Patch 列表</span>
        <el-tag v-if="slideInfo.filename" type="info" style="margin-left: 12px">
          {{ slideInfo.filename }}
        </el-tag>
      </div>
      <div class="toolbar-right">
        <el-button @click="showCropDialog = true" type="primary" icon="Crop">
          裁切 Patch
        </el-button>
        <el-button
          @click="showBatchStainDialog = true"
          type="success"
          icon="MagicStick"
          :disabled="selectedPatches.length === 0"
        >
          批量染色 ({{ selectedPatches.length }})
        </el-button>
      </div>
    </div>

    <!-- 加载状态 -->
    <div
      v-if="loading"
      v-loading="true"
      class="loading-container"
      element-loading-text="加载 Patch 列表中..."
    ></div>

    <!-- Patch 网格 -->
    <div v-else-if="patches.length > 0" class="patch-grid">
      <!-- 全选控制 -->
      <div class="select-all-bar">
        <el-checkbox
          v-model="selectAll"
          :indeterminate="isIndeterminate"
          @change="handleSelectAll"
        >
          全选 ({{ selectedPatches.length }}/{{ patches.length }})
        </el-checkbox>
        <el-button
          v-if="selectedPatches.length > 0"
          @click="clearSelection"
          text
          type="info"
        >
          清除选择
        </el-button>
      </div>

      <!-- Patch 卡片网格 -->
      <div class="grid-container">
        <div
          v-for="patch in patches"
          :key="patch.patch_id"
          class="patch-card"
          :class="{ selected: isSelected(patch.patch_id) }"
          @click="toggleSelect(patch.patch_id)"
        >
          <div class="card-header">
            <el-checkbox
              :model-value="isSelected(patch.patch_id)"
              @click.stop
              @change="toggleSelect(patch.patch_id)"
            />
            <el-tag :type="patch.mode === 'grid' ? 'primary' : 'success'" size="small">
              {{ patch.mode === 'grid' ? '网格' : 'ROI' }}
            </el-tag>
          </div>

          <div class="card-image">
            <img :src="patch.thumb_url" :alt="patch.patch_id" />
          </div>

          <div class="card-footer">
            <div class="patch-info">
              <div class="info-item">
                <span class="label">位置:</span>
                <span class="value">{{ patch.x }}, {{ patch.y }}</span>
              </div>
              <div class="info-item">
                <span class="label">尺寸:</span>
                <span class="value">{{ patch.w }} × {{ patch.h }}</span>
              </div>
            </div>
            <el-button
              @click.stop="viewPatchDetail(patch.patch_id)"
              size="small"
              text
              type="primary"
            >
              查看详情
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <!-- 空状态 -->
    <div v-else class="empty-container">
      <el-empty description="暂无 Patch，请先进行裁切">
        <el-button @click="showCropDialog = true" type="primary">开始裁切</el-button>
      </el-empty>
    </div>

    <!-- 裁切对话框 -->
    <el-dialog
      v-model="showCropDialog"
      title="裁切 Patch"
      width="600px"
      :close-on-click-modal="!cropping"
      :close-on-press-escape="!cropping"
      :show-close="!cropping"
    >
      <!-- 裁切进度 -->
      <div v-if="cropping" class="crop-progress">
        <el-progress
          :percentage="cropTotal > 0 ? Math.round(cropProgress / cropTotal * 100) : 0"
          :stroke-width="18"
          striped
          striped-flow
        />
        <p style="text-align: center; color: #606266; margin: 8px 0 0;">
          正在后台裁切 {{ cropProgress }} / {{ cropTotal || '...' }} 个 Patch，请勿关闭页面
        </p>
      </div>
      <el-tabs v-else v-model="cropMode">
        <!-- 自动网格裁切 -->
        <el-tab-pane label="自动网格裁切" name="grid">
          <el-form :model="gridCropForm" label-width="120px">
            <el-form-item label="输出尺寸">
              <el-input-number
                v-model="gridCropForm.output_size"
                :min="512"
                :max="2048"
                :step="256"
              />
              <span style="margin-left: 8px; color: #909399;">px</span>
            </el-form-item>

            <el-form-item label="重叠区域">
              <el-input-number
                v-model="gridCropForm.overlap"
                :min="0"
                :max="512"
                :step="32"
              />
              <span style="margin-left: 8px; color: #909399;">px</span>
            </el-form-item>

            <el-form-item label="裁切区域">
              <el-radio-group v-model="gridCropForm.useRegion">
                <el-radio :value="false">整个 WSI</el-radio>
                <el-radio :value="true">指定区域</el-radio>
              </el-radio-group>
            </el-form-item>

            <el-form-item v-if="gridCropForm.useRegion" label="区域坐标">
              <el-row :gutter="10">
                <el-col :span="6">
                  <el-input v-model.number="gridCropForm.region.x" placeholder="X" />
                </el-col>
                <el-col :span="6">
                  <el-input v-model.number="gridCropForm.region.y" placeholder="Y" />
                </el-col>
                <el-col :span="6">
                  <el-input v-model.number="gridCropForm.region.w" placeholder="宽" />
                </el-col>
                <el-col :span="6">
                  <el-input v-model.number="gridCropForm.region.h" placeholder="高" />
                </el-col>
              </el-row>
            </el-form-item>

            <el-alert
              type="info"
              :closable="false"
              show-icon
              style="margin-top: 16px;"
            >
              <template #title>
                网格裁切将在 Level 0 最高分辨率下裁切，零像素损失
              </template>
            </el-alert>
          </el-form>
        </el-tab-pane>

        <!-- 手动 ROI 裁切 -->
        <el-tab-pane label="手动 ROI 裁切" name="roi">
          <el-alert
            type="warning"
            :closable="false"
            show-icon
            style="margin-bottom: 16px;"
          >
            <template #title>
              请先在 WSI Viewer 中框选 ROI 区域
            </template>
          </el-alert>
          <el-button @click="goToViewer" type="primary" style="width: 100%;">
            前往 WSI Viewer 框选 ROI
          </el-button>
        </el-tab-pane>
      </el-tabs>

      <template #footer>
        <el-button @click="showCropDialog = false" :disabled="cropping">取消</el-button>
        <el-button
          v-if="cropMode === 'grid' && !cropping"
          @click="startGridCrop"
          type="primary"
        >
          开始裁切
        </el-button>
      </template>
    </el-dialog>

    <!-- 批量染色对话框 -->
    <el-dialog
      v-model="showBatchStainDialog"
      title="批量染色"
      width="600px"
    >
      <el-form :model="batchStainForm" label-width="120px">
        <el-form-item label="染色方向">
          <el-select v-model="batchStainForm.stain_direction" placeholder="请选择染色方向">
            <el-option
              v-for="dir in stainDirections"
              :key="dir.id"
              :label="dir.name"
              :value="dir.id"
            >
              <span>{{ dir.name }}</span>
              <span style="color: #909399; font-size: 12px; margin-left: 8px;">
                {{ dir.description }}
              </span>
            </el-option>
          </el-select>
        </el-form-item>

        <el-form-item label="选择模型">
          <el-checkbox-group v-model="batchStainForm.model_ids">
            <el-checkbox
              v-for="model in availableModels"
              :key="model.id"
              :value="model.id"
              :disabled="model.status !== '可用'"
            >
              {{ model.name }}
              <el-tag
                v-if="model.is_mock"
                type="warning"
                size="small"
                style="margin-left: 4px;"
              >
                Mock
              </el-tag>
            </el-checkbox>
          </el-checkbox-group>
        </el-form-item>

        <el-form-item label="染色参数">
          <div style="width: 100%;">
            <div class="param-item">
              <span class="param-label">染色强度</span>
              <el-slider
                v-model="batchStainForm.stain_params.stain_intensity"
                :min="0.1"
                :max="1.0"
                :step="0.05"
                show-input
              />
            </div>
            <div class="param-item">
              <span class="param-label">对比度</span>
              <el-slider
                v-model="batchStainForm.stain_params.contrast"
                :min="0.5"
                :max="2.0"
                :step="0.1"
                show-input
              />
            </div>
            <div class="param-item">
              <span class="param-label">饱和度</span>
              <el-slider
                v-model="batchStainForm.stain_params.saturation"
                :min="0.5"
                :max="2.0"
                :step="0.1"
                show-input
              />
            </div>
          </div>
        </el-form-item>

        <el-alert
          type="info"
          :closable="false"
          show-icon
        >
          <template #title>
            将对 {{ selectedPatches.length }} 个 Patch × {{ batchStainForm.model_ids.length }} 个模型
            = {{ selectedPatches.length * batchStainForm.model_ids.length }} 个任务进行染色
          </template>
        </el-alert>
      </el-form>

      <template #footer>
        <el-button @click="showBatchStainDialog = false">取消</el-button>
        <el-button
          @click="startBatchStain"
          type="primary"
          :loading="staining"
          :disabled="batchStainForm.model_ids.length === 0 || !batchStainForm.stain_direction"
        >
          开始染色
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  listPatches,
  cropGrid,
  getCropJobStatus,
  getStainDirections,
  getModels,
  createBatchStainTask,
  getSlideInfo
} from '../api/wsi'

const route = useRoute()
const router = useRouter()

const fileId = ref(route.params.fileId)
const loading = ref(false)
const cropping = ref(false)
const staining = ref(false)

const patches = ref([])
const selectedPatches = ref([])
const slideInfo = ref({})
const stainDirections = ref([])
const models = ref([])

const showCropDialog = ref(false)
const showBatchStainDialog = ref(false)
const cropMode = ref('grid')

// 网格裁切表单
const gridCropForm = ref({
  output_size: 1024,
  overlap: 128,
  useRegion: false,
  region: { x: 0, y: 0, w: 1000, h: 1000 }
})

// 批量染色表单
const batchStainForm = ref({
  stain_direction: 'HE',
  model_ids: ['mock_default'],
  stain_params: {
    stain_intensity: 0.7,
    contrast: 1.2,
    saturation: 1.1
  }
})

// 全选状态
const selectAll = ref(false)
const isIndeterminate = computed(() => {
  const count = selectedPatches.value.length
  return count > 0 && count < patches.value.length
})

// 可用模型（根据染色方向过滤）
const availableModels = computed(() => {
  const direction = batchStainForm.value.stain_direction
  return models.value.filter(m =>
    m.supported_stains && m.supported_stains.includes(direction)
  )
})

// 判断是否选中
const isSelected = (patchId) => {
  return selectedPatches.value.includes(patchId)
}

// 切换选择
const toggleSelect = (patchId) => {
  const index = selectedPatches.value.indexOf(patchId)
  if (index > -1) {
    selectedPatches.value.splice(index, 1)
  } else {
    selectedPatches.value.push(patchId)
  }
  updateSelectAllState()
}

// 全选/取消全选
const handleSelectAll = (val) => {
  if (val) {
    selectedPatches.value = patches.value.map(p => p.patch_id)
  } else {
    selectedPatches.value = []
  }
}

// 清除选择
const clearSelection = () => {
  selectedPatches.value = []
  selectAll.value = false
}

// 更新全选状态
const updateSelectAllState = () => {
  selectAll.value = selectedPatches.value.length === patches.value.length && patches.value.length > 0
}

// 加载数据
const loadPatches = async () => {
  loading.value = true
  try {
    const res = await listPatches(fileId.value)
    patches.value = res.data.patches || []
    ElMessage.success(`加载成功，共 ${patches.value.length} 个 Patch`)
  } catch (error) {
    console.error('加载 Patch 失败:', error)
    ElMessage.error('加载 Patch 失败')
  } finally {
    loading.value = false
  }
}

const loadSlideInfo = async () => {
  try {
    const res = await getSlideInfo(fileId.value)
    slideInfo.value = res.data
  } catch (error) {
    console.error('加载切片信息失败:', error)
  }
}

const loadStainDirections = async () => {
  try {
    const res = await getStainDirections()
    stainDirections.value = res.data.directions || []
  } catch (error) {
    console.error('加载染色方向失败:', error)
  }
}

const loadModels = async () => {
  try {
    const res = await getModels()
    models.value = res.data.models || []
  } catch (error) {
    console.error('加载模型列表失败:', error)
  }
}

// 开始网格裁切（后台任务 + 进度轮询）
const cropProgress = ref(0)
const cropTotal = ref(0)
let cropPollTimer = null

const stopCropPolling = () => {
  if (cropPollTimer) {
    clearInterval(cropPollTimer)
    cropPollTimer = null
  }
}

const pollCropJob = (jobId) => {
  return new Promise((resolve, reject) => {
    cropPollTimer = setInterval(async () => {
      try {
        const res = await getCropJobStatus(jobId)
        const job = res.data
        cropProgress.value = job.progress || 0
        cropTotal.value = job.total || 0
        if (job.status === 'completed') {
          stopCropPolling()
          resolve(job)
        } else if (job.status === 'failed') {
          stopCropPolling()
          reject(new Error(job.message || '裁切失败'))
        }
      } catch (e) {
        stopCropPolling()
        reject(e)
      }
    }, 1000)
  })
}

const startGridCrop = async () => {
  cropping.value = true
  cropProgress.value = 0
  cropTotal.value = 0
  try {
    const data = {
      output_size: gridCropForm.value.output_size,
      overlap: gridCropForm.value.overlap,
      region: gridCropForm.value.useRegion ? gridCropForm.value.region : null
    }

    // 提交后台裁切任务
    const res = await cropGrid(fileId.value, data)
    const jobId = res.data.job_id
    cropTotal.value = res.data.total || 0

    // 轮询进度直到完成
    const job = await pollCropJob(jobId)
    ElMessage.success(`裁切成功，生成 ${job.total_patches} 个 Patch`)
    showCropDialog.value = false

    // 重新加载列表
    await loadPatches()
  } catch (error) {
    console.error('裁切失败:', error)
    ElMessage.error('裁切失败: ' + (error.response?.data?.detail || error.message))
  } finally {
    stopCropPolling()
    cropping.value = false
  }
}

// 开始批量染色
const startBatchStain = async () => {
  if (selectedPatches.value.length === 0) {
    ElMessage.warning('请先选择 Patch')
    return
  }

  if (batchStainForm.value.model_ids.length === 0) {
    ElMessage.warning('请至少选择一个模型')
    return
  }

  staining.value = true
  try {
    const data = {
      patch_ids: selectedPatches.value,
      model_ids: batchStainForm.value.model_ids,
      stain_direction: batchStainForm.value.stain_direction,
      stain_params: batchStainForm.value.stain_params
    }

    const res = await createBatchStainTask(data)
    ElMessage.success('批量染色任务已创建')
    showBatchStainDialog.value = false

    // 跳转到任务中心
    router.push(`/tasks?highlight=${res.data.task_id}`)
  } catch (error) {
    console.error('创建染色任务失败:', error)
    ElMessage.error('创建染色任务失败: ' + (error.response?.data?.detail || error.message))
  } finally {
    staining.value = false
  }
}

// 查看 Patch 详情
const viewPatchDetail = (patchId) => {
  router.push(`/patch/${patchId}`)
}

// 前往 Viewer
const goToViewer = () => {
  router.push(`/viewer/${fileId.value}`)
}

// 返回
const goBack = () => {
  router.back()
}

onMounted(() => {
  loadPatches()
  loadSlideInfo()
  loadStainDirections()
  loadModels()
})
</script>

<style scoped>
.patch-list-container {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background-color: #f5f7fa;
}

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 24px;
  background-color: white;
  border-bottom: 1px solid #e4e7ed;
}

.toolbar-left {
  display: flex;
  align-items: center;
}

.toolbar-right {
  display: flex;
  gap: 12px;
}

.title {
  font-size: 18px;
  font-weight: 600;
  color: #303133;
}

.loading-container, .empty-container {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.patch-grid {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

.select-all-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  background-color: white;
  border-radius: 8px;
  margin-bottom: 16px;
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.06);
}

.grid-container {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 20px;
}

.patch-card {
  background-color: white;
  border-radius: 8px;
  overflow: hidden;
  cursor: pointer;
  transition: all 0.3s ease;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
}

.patch-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
}

.patch-card.selected {
  border: 2px solid #409eff;
  box-shadow: 0 4px 16px rgba(64, 158, 255, 0.3);
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px;
  background-color: #f5f7fa;
}

.card-image {
  width: 100%;
  height: 200px;
  overflow: hidden;
  background-color: #f0f0f0;
}

.card-image img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.card-footer {
  padding: 12px;
}

.patch-info {
  margin-bottom: 8px;
}

.info-item {
  display: flex;
  justify-content: space-between;
  margin-bottom: 4px;
  font-size: 13px;
}

.info-item .label {
  color: #909399;
}

.info-item .value {
  color: #303133;
  font-weight: 500;
}

.param-item {
  margin-bottom: 20px;
}

.param-label {
  display: block;
  margin-bottom: 8px;
  color: #606266;
  font-size: 14px;
}
</style>
