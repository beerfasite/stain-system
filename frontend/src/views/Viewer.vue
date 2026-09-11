<template>
  <el-container class="viewer-container" style="height: 100vh;">
    <!-- 顶部工具栏 -->
    <el-header class="viewer-header">
      <div class="header-left">
        <el-button @click="goBack" class="back-btn">
          <i class="el-icon-arrow-left"></i>
          返回
        </el-button>
        <div class="file-info">
          <h2 class="file-title">{{ fileId }}</h2>
          <span class="file-dimensions" v-if="slideDimensions.width">
            尺寸: {{ slideDimensions.width }} × {{ slideDimensions.height }}
          </span>
        </div>
      </div>

      <!-- 标注工具组 -->
      <div class="toolbar-group">
        <span class="group-label">标注工具</span>
        <el-button 
          :type="activeTool === 'rectangle' ? 'primary' : 'default'" 
          :icon="activeTool === 'rectangle' ? 'el-icon-square' : 'el-icon-square'"
          @click="setTool('rectangle')"
          title="矩形框"
        >
          矩形框
        </el-button>
        <el-button 
          :type="activeTool === 'polygon' ? 'primary' : 'default'" 
          icon="el-icon-shape"
          @click="setTool('polygon')"
          title="多边形"
        >
          多边形
        </el-button>
        <el-button 
          :type="activeTool === 'ruler' ? 'primary' : 'default'" 
          icon="el-icon-ruler"
          @click="setTool('ruler')"
          title="测距尺"
        >
          测距尺
        </el-button>
        <el-button 
          type="default" 
          icon="el-icon-delete"
          @click="clearAnnotations"
          title="清除标注"
        >
          清除
        </el-button>
      </div>

      <!-- 缩放控制 -->
      <div class="toolbar-group">
        <span class="group-label">缩放控制</span>
        <el-button @click="zoomOut" icon="el-icon-minus" title="缩小"></el-button>
        <span class="zoom-display">{{ zoomPercent }}%</span>
        <el-button @click="zoomIn" icon="el-icon-plus" title="放大"></el-button>
        <el-button @click="resetView" icon="el-icon-refresh" title="重置视角">重置</el-button>
      </div>

      <!-- 核心操作区 -->
      <div class="toolbar-group actions-group">
        <el-button 
          type="danger" 
          icon="el-icon-cpu" 
          size="default"
          @click="runAIAnalysis"
          :loading="aiAnalyzing"
        >
          运行 AI 细胞筛查
        </el-button>
        <el-button 
          type="primary" 
          icon="el-icon-download" 
          size="default"
          @click="exportReport"
        >
          导出病理报告
        </el-button>
      </div>
    </el-header>

    <!-- 主内容区 -->
    <el-container class="viewer-body">
      <!-- 左侧导航缩略图 -->
      <el-aside width="220px" class="overview-panel">
        <div class="panel-header">
          <h3><i class="el-icon-map"></i> 全局导航</h3>
        </div>
        <div class="overview-wrapper">
          <img
            v-if="wsiViewerRef?.overviewUrl"
            :src="wsiViewerRef.overviewUrl.value"
            class="overview-img"
            @click="handleOverviewClick"
            alt="导航图"
          >
          <div
            class="viewport-indicator"
            :style="viewportIndicatorStyle"
          ></div>
        </div>
        <div class="overview-info">
          <div class="info-item">
            <span class="info-label">缩放:</span>
            <span class="info-value">{{ zoomPercent }}%</span>
          </div>
          <div class="info-item">
            <span class="info-label">坐标:</span>
            <span class="info-value">({{ currentX }}, {{ currentY }})</span>
          </div>
        </div>
      </el-aside>

      <!-- 中间画布区域 -->
      <el-main class="canvas-area">
        <WSIViewer ref="wsiViewerRef" :file-id="fileId" />
      </el-main>

      <!-- 右侧边栏 -->
      <el-aside width="300px" class="right-panel">
        <el-tabs v-model="activeTab" type="card" class="panel-tabs">
          <!-- AI 分析结果 -->
          <el-tab-pane label="AI 分析结果" name="ai-results">
            <div class="tab-content">
              <div class="section-header">
                <h4><i class="el-icon-brain"></i> 检测结果</h4>
                <span class="analysis-status" :class="aiStatus">
                  {{ aiStatusText }}
                </span>
              </div>
              
              <div class="analysis-summary">
                <div class="summary-item">
                  <span class="summary-label">总检测区域</span>
                  <span class="summary-value">12 个区域</span>
                </div>
                <div class="summary-item">
                  <span class="summary-label">异常发现</span>
                  <span class="summary-value highlight">3 处</span>
                </div>
              </div>

              <div class="result-list">
                <div 
                  v-for="(result, index) in aiResults" 
                  :key="index" 
                  class="result-item"
                  @click="focusOnResult(result)"
                >
                  <div class="result-header">
                    <span class="result-icon" :class="result.level">
                      <i :class="result.icon"></i>
                    </span>
                    <span class="result-title">{{ result.title }}</span>
                  </div>
                  <div class="result-confidence">
                    <span class="confidence-label">置信度</span>
                    <el-progress 
                      :percentage="result.confidence" 
                      :color="getConfidenceColor(result.confidence)"
                      :show-text="false"
                      stroke-width="4"
                    />
                    <span class="confidence-value">{{ result.confidence }}%</span>
                  </div>
                  <p class="result-desc">{{ result.description }}</p>
                </div>
              </div>
            </div>
          </el-tab-pane>

          <!-- 人工标注记录 -->
          <el-tab-pane label="人工标注记录" name="annotations">
            <div class="tab-content">
              <div class="section-header">
                <h4><i class="el-icon-edit"></i> 标注记录</h4>
                <span class="annotation-count">{{ annotations.length }} 条记录</span>
              </div>

              <div class="annotation-list">
                <div 
                  v-for="(annotation, index) in annotations" 
                  :key="index" 
                  class="annotation-item"
                >
                  <div class="annotation-header">
                    <span class="annotation-icon">
                      <i :class="annotation.icon"></i>
                    </span>
                    <div class="annotation-info">
                      <span class="annotation-title">{{ annotation.title }}</span>
                      <span class="annotation-time">{{ annotation.time }}</span>
                    </div>
                    <el-button 
                      type="text" 
                      icon="el-icon-delete" 
                      size="small"
                      @click="deleteAnnotation(index)"
                    ></el-button>
                  </div>
                  <div v-if="annotation.measure" class="annotation-measure">
                    <span class="measure-label">测量值:</span>
                    <span class="measure-value">{{ annotation.measure }}</span>
                  </div>
                  <p v-if="annotation.note" class="annotation-note">{{ annotation.note }}</p>
                </div>
              </div>

              <div class="add-annotation">
                <el-button type="primary" icon="el-icon-plus" size="small" @click="addAnnotation">
                  添加标注
                </el-button>
              </div>
            </div>
          </el-tab-pane>
        </el-tabs>
      </el-aside>
    </el-container>
  </el-container>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import WSIViewer from '../components/WSIViewer.vue'

const route = useRoute()
const router = useRouter()
const fileId = ref(route.params.fileId)
const wsiViewerRef = ref(null)
const aiAnalyzing = ref(false)

// 工具栏状态
const activeTool = ref('rectangle')
const activeTab = ref('ai-results')

// 从 WSIViewer 获取的实时数据
const slideDimensions = computed(() => {
  if (!wsiViewerRef.value?.slideDimensions?.value) {
    return { width: 0, height: 0 }
  }
  return wsiViewerRef.value.slideDimensions.value
})

const zoomPercent = computed(() => {
  if (!wsiViewerRef.value?.zoomLevel) return 100
  return Math.round(wsiViewerRef.value.zoomLevel.value * 100)
})

const currentX = computed(() => {
  if (!wsiViewerRef.value?.viewX) return 0
  return Math.round(wsiViewerRef.value.viewX.value)
})

const currentY = computed(() => {
  if (!wsiViewerRef.value?.viewY) return 0
  return Math.round(wsiViewerRef.value.viewY.value)
})

const viewportIndicatorStyle = computed(() => {
  if (!wsiViewerRef.value) return {}

  const slideW = wsiViewerRef.value.slideDimensions?.value?.width || 1
  const slideH = wsiViewerRef.value.slideDimensions?.value?.height || 1
  const viewX = wsiViewerRef.value.viewX?.value || 0
  const viewY = wsiViewerRef.value.viewY?.value || 0
  const zoomLevel = wsiViewerRef.value.zoomLevel?.value || 1
  const canvasWidth = wsiViewerRef.value.canvasWidth?.value || 800
  const canvasHeight = wsiViewerRef.value.canvasHeight?.value || 600

  const overviewImg = document.querySelector('.overview-img')
  if (!overviewImg || !overviewImg.naturalWidth) return {}

  const contentW = overviewImg.clientWidth || 150
  const contentH = overviewImg.clientHeight || 150

  const scaleX = contentW / slideW
  const scaleY = contentH / slideH

  const level0ViewportW = canvasWidth / zoomLevel
  const level0ViewportH = canvasHeight / zoomLevel

  const viewLeft = viewX * scaleX
  const viewTop = viewY * scaleY
  const viewWidth = Math.min(contentW - viewLeft, level0ViewportW * scaleX)
  const viewHeight = Math.min(contentH - viewTop, level0ViewportH * scaleY)

  return {
    width: `${Math.max(0, viewWidth)}px`,
    height: `${Math.max(0, viewHeight)}px`,
    left: `${Math.max(0, viewLeft)}px`,
    top: `${Math.max(0, viewTop)}px`,
    boxSizing: 'border-box'
  }
})

// Mock 数据 - AI 分析结果
const aiStatus = ref('completed')
const aiResults = ref([
  {
    title: '恶性肿瘤细胞区',
    confidence: 85,
    description: '在切片左上区域发现疑似恶性肿瘤细胞聚集，建议进一步观察细胞核形态。',
    level: 'danger',
    icon: 'el-icon-warning'
  },
  {
    title: '淋巴细胞浸润',
    confidence: 72,
    description: '观察到中等程度的淋巴细胞浸润，提示可能存在免疫反应。',
    level: 'warning',
    icon: 'el-icon-info'
  },
  {
    title: '腺体结构异常',
    confidence: 68,
    description: '部分腺体结构呈现不规则形态，需结合病理特征综合判断。',
    level: 'info',
    icon: 'el-icon-help'
  }
])

// Mock 数据 - 人工标注记录
const annotations = ref([
  {
    title: '测量长度',
    icon: 'el-icon-ruler',
    time: '2024-01-15 14:32',
    measure: '1.25mm',
    note: ''
  },
  {
    title: '标注区域 A',
    icon: 'el-icon-square',
    time: '2024-01-15 14:28',
    measure: '',
    note: '可疑区域，建议重点关注'
  },
  {
    title: '标注区域 B',
    icon: 'el-icon-shape',
    time: '2024-01-15 14:25',
    measure: '',
    note: '正常组织结构'
  }
])

const aiStatusText = computed(() => {
  const statusMap = {
    pending: '待分析',
    analyzing: '分析中...',
    completed: '已完成'
  }
  return statusMap[aiStatus.value]
})

const getConfidenceColor = (confidence) => {
  if (confidence >= 80) return '#f56c6c'
  if (confidence >= 60) return '#e6a23c'
  return '#67c23a'
}

const zoomIn = () => {
  if (!wsiViewerRef.value) return
  const currentZoom = wsiViewerRef.value.zoomLevel.value
  wsiViewerRef.value.navigateTo(
    wsiViewerRef.value.viewX.value,
    wsiViewerRef.value.viewY.value,
    currentZoom * 1.2
  )
}

const zoomOut = () => {
  if (!wsiViewerRef.value) return
  const currentZoom = wsiViewerRef.value.zoomLevel.value
  wsiViewerRef.value.navigateTo(
    wsiViewerRef.value.viewX.value,
    wsiViewerRef.value.viewY.value,
    currentZoom / 1.2
  )
}

const resetView = () => {
  if (!wsiViewerRef.value) return
  wsiViewerRef.value.navigateTo(
    wsiViewerRef.value.slideDimensions.value.width / 2 - wsiViewerRef.value.canvasWidth.value / 2,
    wsiViewerRef.value.slideDimensions.value.height / 2 - wsiViewerRef.value.canvasHeight.value / 2,
    Math.min(
      wsiViewerRef.value.canvasWidth.value / wsiViewerRef.value.slideDimensions.value.width,
      wsiViewerRef.value.canvasHeight.value / wsiViewerRef.value.slideDimensions.value.height
    )
  )
}

const handleOverviewClick = (event) => {
  if (!wsiViewerRef.value) return

  const slideW = wsiViewerRef.value.slideDimensions.value.width
  const slideH = wsiViewerRef.value.slideDimensions.value.height
  if (!slideW || !slideH) return

  const imgElement = event.currentTarget
  const rect = imgElement.getBoundingClientRect()
  const clickX = event.clientX - rect.left
  const clickY = event.clientY - rect.top

  const contentW = imgElement.clientWidth
  const contentH = imgElement.clientHeight

  const scaleX = slideW / contentW
  const scaleY = slideH / contentH
  const targetX = clickX * scaleX
  const targetY = clickY * scaleY

  const baseZoom = Math.min(
    wsiViewerRef.value.canvasWidth.value / slideW,
    wsiViewerRef.value.canvasHeight.value / slideH
  )

  let newZoom = wsiViewerRef.value.zoomLevel.value
  if (newZoom <= baseZoom * 1.5) {
    newZoom = baseZoom * 3.0
  }

  const viewportW = wsiViewerRef.value.canvasWidth.value / newZoom
  const viewportH = wsiViewerRef.value.canvasHeight.value / newZoom

  let newViewX = targetX - viewportW / 2
  let newViewY = targetY - viewportH / 2

  const maxX = Math.max(0, slideW - viewportW)
  const maxY = Math.max(0, slideH - viewportH)
  newViewX = Math.max(0, Math.min(newViewX, maxX))
  newViewY = Math.max(0, Math.min(newViewY, maxY))

  wsiViewerRef.value.navigateTo(newViewX, newViewY, newZoom)
}

const goBack = () => {
  router.push('/')
}

const setTool = (tool) => {
  activeTool.value = tool
  ElMessage.info(`已选择${tool === 'rectangle' ? '矩形框' : tool === 'polygon' ? '多边形' : '测距尺'}工具`)
}

const clearAnnotations = () => {
  ElMessage.info('已清除所有标注')
}

const runAIAnalysis = async () => {
  aiAnalyzing.value = true
  aiStatus.value = 'analyzing'
  
  setTimeout(() => {
    aiAnalyzing.value = false
    aiStatus.value = 'completed'
    ElMessage.success('AI 细胞筛查完成！')
  }, 3000)
}

const exportReport = () => {
  ElMessage.info('病理报告正在生成...')
  setTimeout(() => {
    ElMessage.success('病理报告导出成功！')
  }, 1500)
}

const focusOnResult = (result) => {
  ElMessage.info(`正在定位到: ${result.title}`)
}

const addAnnotation = () => {
  annotations.value.unshift({
    title: '新标注',
    icon: activeTool.value === 'ruler' ? 'el-icon-ruler' : activeTool.value === 'polygon' ? 'el-icon-shape' : 'el-icon-square',
    time: new Date().toLocaleString('zh-CN'),
    measure: '',
    note: ''
  })
  ElMessage.success('标注已添加')
}

const deleteAnnotation = (index) => {
  annotations.value.splice(index, 1)
  ElMessage.info('标注已删除')
}
</script>

<style scoped>
.viewer-container {
  background-color: #f5f7fa;
}

.viewer-header {
  background: #1a2035;
  padding: 0 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.header-left {
  display: flex;
  align-items: center;
  gap: 20px;
}

.back-btn {
  color: #b8c4d4;
  border-color: rgba(255, 255, 255, 0.1);
}

.back-btn:hover {
  background-color: rgba(255, 255, 255, 0.1);
  color: #fff;
}

.file-info {
  display: flex;
  flex-direction: column;
}

.file-title {
  font-size: 16px;
  font-weight: 600;
  color: #fff;
  margin: 0;
}

.file-dimensions {
  font-size: 12px;
  color: #6b7a90;
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: rgba(255, 255, 255, 0.05);
  border-radius: 8px;
}

.group-label {
  font-size: 12px;
  color: #6b7a90;
  padding-right: 8px;
  border-right: 1px solid rgba(255, 255, 255, 0.1);
}

.zoom-display {
  min-width: 60px;
  text-align: center;
  font-size: 14px;
  font-weight: 600;
  color: #409eff;
}

.actions-group {
  gap: 12px;
  background: transparent;
}

.viewer-body {
  flex: 1;
  overflow: hidden;
}

.overview-panel {
  background: #fff;
  border-right: 1px solid #e8ecf0;
  display: flex;
  flex-direction: column;
}

.panel-header {
  padding: 15px 20px;
  border-bottom: 1px solid #e8ecf0;
}

.panel-header h3 {
  font-size: 14px;
  font-weight: 600;
  color: #1a2035;
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.overview-wrapper {
  position: relative;
  padding: 15px;
  flex: 1;
}

.overview-img {
  max-width: 100%;
  cursor: crosshair;
  border: 1px solid #e8ecf0;
  border-radius: 6px;
  background: #f5f7fa;
}

.viewport-indicator {
  position: absolute;
  border: 2px solid #f56c6c;
  background: rgba(245, 108, 108, 0.2);
  pointer-events: none;
  border-radius: 2px;
}

.overview-info {
  padding: 12px 15px;
  border-top: 1px solid #e8ecf0;
  background: #fafbfc;
}

.info-item {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
}

.info-item:last-child {
  margin-bottom: 0;
}

.info-label {
  font-size: 12px;
  color: #8c98a8;
}

.info-value {
  font-size: 12px;
  font-weight: 500;
  color: #1a2035;
  font-variant-numeric: tabular-nums;
}

.canvas-area {
  background: #0f0f1a;
  flex: 1;
  overflow: hidden;
}

.right-panel {
  background: #fff;
  border-left: 1px solid #e8ecf0;
}

.panel-tabs {
  height: 100%;
}

.tab-content {
  padding: 15px;
  height: calc(100% - 48px);
  overflow-y: auto;
}

.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 15px;
}

.section-header h4 {
  font-size: 14px;
  font-weight: 600;
  color: #1a2035;
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.analysis-status {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 4px;
}

.analysis-status.completed {
  background: #e8f5e9;
  color: #2e7d32;
}

.analysis-status.analyzing {
  background: #fff3e0;
  color: #e65100;
}

.analysis-status.pending {
  background: #f5f5f5;
  color: #757575;
}

.annotation-count {
  font-size: 12px;
  color: #8c98a8;
}

.analysis-summary {
  display: flex;
  gap: 16px;
  padding: 12px;
  background: #fafbfc;
  border-radius: 8px;
  margin-bottom: 15px;
}

.summary-item {
  display: flex;
  flex-direction: column;
}

.summary-label {
  font-size: 12px;
  color: #8c98a8;
}

.summary-value {
  font-size: 18px;
  font-weight: 600;
  color: #1a2035;
  margin-top: 4px;
}

.summary-value.highlight {
  color: #f56c6c;
}

.result-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-item {
  padding: 12px;
  border: 1px solid #e8ecf0;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s ease;
}

.result-item:hover {
  border-color: #409eff;
  background: #f0f7ff;
}

.result-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.result-icon {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
}

.result-icon.danger {
  background: #fef0f0;
  color: #f56c6c;
}

.result-icon.warning {
  background: #fffbe6;
  color: #e6a23c;
}

.result-icon.info {
  background: #ecf5ff;
  color: #409eff;
}

.result-title {
  font-size: 13px;
  font-weight: 600;
  color: #1a2035;
}

.result-confidence {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.confidence-label {
  font-size: 11px;
  color: #8c98a8;
  min-width: 40px;
}

.confidence-value {
  font-size: 12px;
  font-weight: 600;
  color: #1a2035;
  min-width: 40px;
  text-align: right;
}

.result-desc {
  font-size: 12px;
  color: #6b7a90;
  margin: 0;
  line-height: 1.5;
}

.annotation-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 15px;
}

.annotation-item {
  padding: 12px;
  border: 1px solid #e8ecf0;
  border-radius: 8px;
}

.annotation-header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.annotation-icon {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: #ecf5ff;
  color: #409eff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
}

.annotation-info {
  flex: 1;
}

.annotation-title {
  font-size: 13px;
  font-weight: 500;
  color: #1a2035;
  display: block;
}

.annotation-time {
  font-size: 11px;
  color: #8c98a8;
}

.annotation-measure {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e8ecf0;
}

.measure-label {
  font-size: 11px;
  color: #8c98a8;
}

.measure-value {
  font-size: 13px;
  font-weight: 600;
  color: #409eff;
}

.annotation-note {
  font-size: 12px;
  color: #6b7a90;
  margin: 8px 0 0 0;
  padding-top: 8px;
  border-top: 1px dashed #e8ecf0;
}

.add-annotation {
  text-align: center;
}
</style>