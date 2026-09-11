<template>
  <div class="patch-detail-container">
    <!-- 顶部工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-button @click="goBack" icon="ArrowLeft">返回</el-button>
        <el-divider direction="vertical" />
        <span class="title">Patch 详情</span>
        <el-tag v-if="patchInfo.patch_id" type="info" style="margin-left: 12px;">
          {{ patchInfo.patch_id }}
        </el-tag>
      </div>
      <div class="toolbar-right">
        <el-button @click="refreshResults" icon="Refresh">刷新结果</el-button>
      </div>
    </div>

    <!-- 加载状态 -->
    <div v-if="loading" class="loading-container">
      <el-spin size="large">
        <template #tip>加载中...</template>
      </el-spin>
    </div>

    <!-- 主内容区 -->
    <div v-else class="content-wrapper">
      <!-- 左侧：Patch 信息 -->
      <div class="left-panel">
        <el-card class="info-card">
          <template #header>
            <span>Patch 信息</span>
          </template>
          <div class="info-grid">
            <div class="info-item">
              <span class="label">ID:</span>
              <span class="value">{{ patchInfo.patch_id }}</span>
            </div>
            <div class="info-item">
              <span class="label">模式:</span>
              <el-tag :type="patchInfo.mode === 'grid' ? 'primary' : 'success'" size="small">
                {{ patchInfo.mode === 'grid' ? '网格' : 'ROI' }}
              </el-tag>
            </div>
            <div class="info-item">
              <span class="label">位置 (X, Y):</span>
              <span class="value">{{ patchInfo.x }}, {{ patchInfo.y }}</span>
            </div>
            <div class="info-item">
              <span class="label">尺寸 (W × H):</span>
              <span class="value">{{ patchInfo.w }} × {{ patchInfo.h }}</span>
            </div>
          </div>
        </el-card>

        <!-- 原始图像 -->
        <el-card class="original-image-card">
          <template #header>
            <span>原始 Patch</span>
          </template>
          <div class="image-container">
            <img :src="patchInfo.thumb_url" alt="Original Patch" />
          </div>
        </el-card>
      </div>

      <!-- 右侧：染色结果对比 -->
      <div class="right-panel">
        <!-- 任务选择 -->
        <el-card v-if="tasks.length > 0" class="task-selector-card">
          <template #header>
            <span>选择染色任务</span>
          </template>
          <el-select
            v-model="selectedTaskId"
            placeholder="请选择任务"
            @change="loadTaskResults"
            style="width: 100%;"
          >
            <el-option
              v-for="task in tasks"
              :key="task.task_id"
              :label="`${task.stain_direction} - ${task.task_id}`"
              :value="task.task_id"
            >
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <span>{{ task.stain_direction }}</span>
                <el-tag
                  :type="task.status === 'completed' ? 'success' : 'warning'"
                  size="small"
                >
                  {{ getStatusText(task.status) }}
                </el-tag>
              </div>
            </el-option>
          </el-select>
        </el-card>

        <!-- 染色结果网格 -->
        <div v-if="selectedTaskId && results.length > 0" class="results-grid">
          <el-card
            v-for="result in results"
            :key="result.model_id"
            class="result-card"
            :class="{ 'is-best': isBestModel(result.model_id) }"
          >
            <template #header>
              <div class="result-header">
                <span class="model-name">{{ result.model_name }}</span>
                <el-tag v-if="isBestModel(result.model_id)" type="success" size="small">
                  最佳
                </el-tag>
              </div>
            </template>

            <!-- 染色结果图像 -->
            <div v-if="result.status === 'done'" class="result-content">
              <div class="result-image" @click="showImageDialog(result)">
                <img :src="result.stained_image_url" :alt="result.model_name" />
                <div class="image-overlay">
                  <el-icon class="zoom-icon" :size="32"><ZoomIn /></el-icon>
                </div>
              </div>

              <!-- 评价表单 -->
              <div class="evaluation-form">
                <el-form size="small">
                  <el-form-item>
                    <el-checkbox
                      :model-value="isBestModel(result.model_id)"
                      @change="setBestModel(result.model_id)"
                    >
                      标记为最佳模型
                    </el-checkbox>
                  </el-form-item>

                  <el-form-item label="诊断批注">
                    <el-input
                      v-model="result.diagnosis"
                      type="textarea"
                      :rows="3"
                      placeholder="请输入诊断意见..."
                    />
                  </el-form-item>

                  <el-form-item>
                    <el-button
                      @click="saveEvaluation(result)"
                      type="primary"
                      size="small"
                      :loading="result.saving"
                    >
                      保存批注
                    </el-button>
                  </el-form-item>
                </el-form>
              </div>

              <!-- 已有评价 -->
              <div v-if="result.evaluations && result.evaluations.length > 0" class="existing-evaluations">
                <el-divider content-position="left">历史批注</el-divider>
                <div
                  v-for="(ev, idx) in result.evaluations"
                  :key="idx"
                  class="evaluation-item"
                >
                  <div class="eval-header">
                    <span class="evaluator">{{ ev.evaluator }}</span>
                    <span class="eval-time">{{ formatTime(ev.evaluated_at) }}</span>
                  </div>
                  <div class="eval-content">{{ ev.diagnosis }}</div>
                </div>
              </div>
            </div>

            <!-- 失败状态 -->
            <div v-else-if="result.status === 'failed'" class="result-error">
              <el-alert type="error" :closable="false">
                <template #title>染色失败</template>
                {{ result.error || '未知错误' }}
              </el-alert>
            </div>

            <!-- 处理中 -->
            <div v-else class="result-loading">
              <el-spin>
                <template #tip>处理中...</template>
              </el-spin>
            </div>
          </el-card>
        </div>

        <!-- 空状态 -->
        <div v-else-if="!selectedTaskId" class="empty-state">
          <el-empty description="请选择一个染色任务查看结果" />
        </div>

        <div v-else-if="results.length === 0" class="empty-state">
          <el-empty description="该任务暂无结果" />
        </div>
      </div>
    </div>

    <!-- 图像放大对话框 -->
    <el-dialog
      v-model="showImagePreview"
      :title="previewImage.title"
      width="80%"
      top="5vh"
    >
      <div class="preview-container">
        <img :src="previewImage.url" :alt="previewImage.title" class="preview-image" />
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ZoomIn } from '@element-plus/icons-vue'
import {
  listPatches,
  listBatchTasks,
  getBatchTaskPatchResults,
  createEvaluation,
  listEvaluations,
  getBatchStainResultUrl
} from '../api/wsi'

const route = useRoute()
const router = useRouter()

const patchId = ref(route.params.patchId)
const loading = ref(false)

const patchInfo = ref({})
const tasks = ref([])
const selectedTaskId = ref('')
const results = ref([])
const bestModelId = ref('')

const showImagePreview = ref(false)
const previewImage = ref({ url: '', title: '' })

// 加载 Patch 信息
const loadPatchInfo = async () => {
  try {
    const res = await listPatches()
    const allPatches = res.data.patches || []
    const patch = allPatches.find(p => p.patch_id === patchId.value)

    if (patch) {
      patchInfo.value = patch
    } else {
      ElMessage.error('Patch 不存在')
      goBack()
    }
  } catch (error) {
    console.error('加载 Patch 信息失败:', error)
    ElMessage.error('加载 Patch 信息失败')
  }
}

// 加载包含该 patch 的染色任务
const loadRelatedTasks = async () => {
  try {
    const res = await listBatchTasks(null, patchId.value)
    tasks.value = (res.data.tasks || []).filter(t => t.status === 'completed')
    // URL 带 taskId 时自动选中（从对比页下钻进来）
    const fromUrl = route.query.taskId
    const target = tasks.value.find(t => t.task_id === fromUrl)
    if (target) {
      selectedTaskId.value = target.task_id
      await loadTaskResults()
    } else if (tasks.value.length === 1) {
      // 只有一个任务也自动选中
      selectedTaskId.value = tasks.value[0].task_id
      await loadTaskResults()
    }
  } catch (error) {
    console.error('加载任务列表失败:', error)
  }
}

// 加载任务结果
const loadTaskResults = async () => {
  if (!selectedTaskId.value) return

  loading.value = true
  try {
    const res = await getBatchTaskPatchResults(selectedTaskId.value, patchId.value)
    results.value = res.data.results.map(r => ({
      ...r,
      diagnosis: '',
      saving: false,
      evaluations: [],
      stained_image_url: getBatchStainResultUrl(selectedTaskId.value, patchId.value, r.model_id)
    }))

    // 加载已有评价
    await loadExistingEvaluations()
  } catch (error) {
    console.error('加载结果失败:', error)
    ElMessage.error('加载结果失败')
  } finally {
    loading.value = false
  }
}

// 加载已有评价
const loadExistingEvaluations = async () => {
  try {
    const res = await listEvaluations(selectedTaskId.value)
    const evaluations = res.data.evaluations || []

    // 关联评价到对应的结果
    results.value.forEach(result => {
      result.evaluations = evaluations.filter(
        e => e.patch_id === patchId.value && e.model_id === result.model_id
      )

      // 如果有标记为最佳的，设置 bestModelId
      const bestEval = result.evaluations.find(e => e.is_best)
      if (bestEval) {
        bestModelId.value = result.model_id
      }
    })
  } catch (error) {
    console.error('加载评价失败:', error)
  }
}

// 判断是否为最佳模型
const isBestModel = (modelId) => {
  return bestModelId.value === modelId
}

// 设置最佳模型
const setBestModel = (modelId) => {
  bestModelId.value = modelId
}

// 保存评价
const saveEvaluation = async (result) => {
  if (!result.diagnosis && !isBestModel(result.model_id)) {
    ElMessage.warning('请输入诊断批注或标记为最佳模型')
    return
  }

  result.saving = true
  try {
    const data = {
      task_id: selectedTaskId.value,
      patch_id: patchId.value,
      model_id: result.model_id,
      is_best: isBestModel(result.model_id),
      diagnosis: result.diagnosis,
      evaluator: '医生' // 可以从用户系统获取
    }

    await createEvaluation(data)
    ElMessage.success('评价已保存')

    // 清空输入框
    result.diagnosis = ''

    // 重新加载评价
    await loadExistingEvaluations()
  } catch (error) {
    console.error('保存评价失败:', error)
    ElMessage.error('保存评价失败')
  } finally {
    result.saving = false
  }
}

// 显示图像预览
const showImageDialog = (result) => {
  previewImage.value = {
    url: result.stained_image_url,
    title: result.model_name
  }
  showImagePreview.value = true
}

// 刷新结果
const refreshResults = () => {
  if (selectedTaskId.value) {
    loadTaskResults()
  }
}

// 格式化时间
const formatTime = (timestamp) => {
  const date = new Date(timestamp * 1000)
  return date.toLocaleString('zh-CN')
}

// 获取状态文本
const getStatusText = (status) => {
  const statusMap = {
    pending: '等待中',
    running: '运行中',
    completed: '已完成',
    failed: '失败'
  }
  return statusMap[status] || status
}

// 返回
const goBack = () => {
  router.back()
}

onMounted(async () => {
  loading.value = true
  await loadPatchInfo()
  await loadRelatedTasks()
  loading.value = false
})
</script>

<style scoped>
.patch-detail-container {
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

.loading-container {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.content-wrapper {
  flex: 1;
  display: flex;
  overflow: hidden;
  padding: 20px;
  gap: 20px;
}

.left-panel {
  width: 350px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.right-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 20px;
  overflow-y: auto;
}

.info-card {
  flex-shrink: 0;
}

.info-grid {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.info-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.info-item .label {
  color: #909399;
  font-size: 14px;
}

.info-item .value {
  color: #303133;
  font-weight: 500;
}

.original-image-card {
  flex: 1;
  overflow: hidden;
}

.image-container {
  display: flex;
  justify-content: center;
  align-items: center;
  background-color: #f5f7fa;
  border-radius: 4px;
  overflow: hidden;
}

.image-container img {
  max-width: 100%;
  height: auto;
}

.task-selector-card {
  flex-shrink: 0;
}

.results-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(400px, 1fr));
  gap: 20px;
}

.result-card {
  transition: all 0.3s ease;
}

.result-card:hover {
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
}

.result-card.is-best {
  border: 2px solid #67c23a;
  box-shadow: 0 4px 16px rgba(103, 194, 58, 0.3);
}

.result-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.model-name {
  font-weight: 600;
  color: #303133;
}

.result-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.result-image {
  position: relative;
  width: 100%;
  height: 300px;
  background-color: #f5f7fa;
  border-radius: 4px;
  overflow: hidden;
  cursor: pointer;
}

.result-image img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.image-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-color: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: opacity 0.3s ease;
}

.result-image:hover .image-overlay {
  opacity: 1;
}

.zoom-icon {
  color: white;
}

.evaluation-form {
  padding: 16px;
  background-color: #f5f7fa;
  border-radius: 4px;
}

.existing-evaluations {
  margin-top: 16px;
}

.evaluation-item {
  padding: 12px;
  background-color: #f5f7fa;
  border-radius: 4px;
  margin-bottom: 8px;
}

.eval-header {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
}

.evaluator {
  font-weight: 600;
  color: #409eff;
}

.eval-time {
  font-size: 12px;
  color: #909399;
}

.eval-content {
  color: #606266;
  line-height: 1.6;
}

.result-error, .result-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 200px;
}

.empty-state {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.preview-container {
  display: flex;
  justify-content: center;
  align-items: center;
  background-color: #000;
  min-height: 70vh;
}

.preview-image {
  max-width: 100%;
  max-height: 70vh;
  object-fit: contain;
}
</style>
