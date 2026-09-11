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
          <h2 class="file-title">{{ fileName }}</h2>
          <span class="file-dimensions" v-if="slideDimensions.width">
            {{ slideDimensions.width }} × {{ slideDimensions.height }}
          </span>
        </div>
      </div>

      <!-- 缩放控制 -->
      <div class="toolbar-group">
        <span class="group-label">缩放</span>
        <button class="zoom-btn" @click="zoomOut">➖</button>
        <span class="zoom-text">{{ (zoomLevel * 100).toFixed(1) }}%</span>
        <button class="zoom-btn" @click="zoomIn">➕</button>
        <button class="zoom-btn reset-btn" @click="resetView">⟲</button>
      </div>

      <!-- 染色控制区 -->
      <div class="toolbar-group stain-group">
        <span class="group-label">染色方向</span>
        <el-select 
          v-model="stainDirection" 
          placeholder="选择方向" 
          size="default" 
          style="width: 110px;"
          @change="onStainDirectionChange"
        >
          <el-option v-for="d in stainDirections" :key="d.id" :label="d.name" :value="d.id" />
        </el-select>
        <el-select 
          v-model="stainModelId" 
          placeholder="选择模型" 
          size="default" 
          style="width: 160px;"
        >
          <el-option v-for="m in availableModels" :key="m.id" :label="m.name" :value="m.id">
            <span>{{ m.name }}</span>
            <el-tag size="small" style="margin-left: 6px;" :type="m.status === '可用' ? 'success' : 'info'">{{ m.status }}</el-tag>
          </el-option>
        </el-select>
        <el-button 
          type="primary" 
          icon="el-icon-magic-stick" 
          size="default"
          :loading="isStaining"
          :disabled="!stainDirection || !stainModelId"
          @click="applyStain"
        >
          开始染色
        </el-button>
        <el-switch
          v-model="displayMode"
          active-value="stained"
          inactive-value="original"
          active-text="染色"
          inactive-text="原图"
          style="margin-left: 8px;"
          @change="onDisplayModeChange"
        />
        <el-button 
          v-if="displayMode === 'stained'"
          type="success" 
          icon="el-icon-download" 
          size="default"
          @click="saveStainResult"
        >
          保存结果
        </el-button>
      </div>

      <!-- Patch 管理 -->
      <div class="toolbar-group">
        <el-button
          icon="el-icon-grid"
          type="warning"
          plain
          @click="goToPatchManage"
        >
          Patch 管理
        </el-button>
      </div>
    </el-header>

    <!-- 主内容区 -->
    <el-container class="viewer-body">
      <!-- 左侧导航缩略图 -->
      <el-aside width="200px" class="overview-panel">
        <div class="panel-header">
          <h3><i class="el-icon-map"></i> 全局导航</h3>
        </div>
        <div class="overview-wrapper">
          <img 
            v-if="overviewUrl"
            :src="overviewUrl" 
            class="overview-img" 
            @click="handleNavigatorClick" 
            alt="导航图"
          >
          <div 
            class="viewport-indicator"
            :style="navigatorViewportStyle"
          ></div>
        </div>
        <div class="overview-info">
          <div class="info-item">
            <span class="info-label">缩放:</span>
            <span class="info-value">{{ (zoomLevel * 100).toFixed(1) }}%</span>
          </div>
          <div class="info-item">
            <span class="info-label">坐标:</span>
            <span class="info-value">({{ Math.round(viewX) }}, {{ Math.round(viewY) }})</span>
          </div>
        </div>
      </el-aside>

      <!-- 中间画布区域 -->
      <el-main class="canvas-area">
        <div 
          class="viewer-area"
          ref="viewerArea"
          @wheel.prevent="handleWheel"
          @mousedown="handleMouseDown"
          @mousemove="handleMouseMove"
          @mouseup="handleMouseUp"
          @mouseleave="handleMouseUp"
        >
          <canvas 
            ref="canvas" 
            class="slide-canvas"
            :width="canvasWidth"
            :height="canvasHeight"
          ></canvas>

          <div class="loading-mask" v-if="isLoading">
            <div class="loading-spinner"></div>
            <div class="loading-text">正在加载...</div>
          </div>

          <!-- 右下角：染色状态条 -->
          <div class="mode-indicator" v-if="displayMode === 'stained'">
            <i class="el-icon-magic-stick"></i>
            <span>{{ currentStainDirName }} · {{ currentModelName }}</span>
          </div>
        </div>
      </el-main>
    </el-container>

    <!-- Patch 染色弹窗 -->
    <el-dialog 
      v-model="patchDialogVisible" 
      title="Patch 染色预览" 
      width="720px"
      :close-on-click-modal="false"
    >
      <div class="patch-stain-dialog">
        <div class="patch-dialog-controls">
          <span>染色方向:</span>
          <el-select v-model="patchStainDirection" size="small" style="width: 120px;">
            <el-option v-for="d in stainDirections" :key="d.id" :label="d.name" :value="d.id" />
          </el-select>
          <span>模型:</span>
          <el-select v-model="patchStainModelId" size="small" style="width: 160px;">
            <el-option v-for="m in availablePatchModels" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
          <el-button type="primary" size="small" @click="applyPatchStain" :loading="patchStaining">执行染色</el-button>
        </div>
        <div class="patch-compare-row">
          <div class="patch-compare-card">
            <div class="patch-compare-label">原图</div>
            <img v-if="currentPatch?.thumb" :src="currentPatch.thumb" />
          </div>
          <div class="patch-compare-card">
            <div class="patch-compare-label">
              染色结果
              <el-tag v-if="patchStainApplied" size="small" type="success" style="margin-left: 6px;">已染色</el-tag>
            </div>
            <div v-if="patchStainLoading" class="patch-loading">
              <i class="el-icon-loading"></i> 染色中...
            </div>
            <img v-else-if="patchStainedDataUrl" :src="patchStainedDataUrl" />
            <div v-else class="patch-no-result">点击「执行染色」生成结果</div>
          </div>
        </div>
      </div>
    </el-dialog>
  </el-container>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { cropRoi } from '../api/wsi'

// 路由
const route = useRoute()
const router = useRouter()
const fileId = ref(route.params.fileId || 'demo')
const fileName = ref('')  // 从 slide-info 接口获取

// ==================== DOM 引用 ====================
const viewerArea = ref(null)
const canvas = ref(null)
const ctx = ref(null)

// ==================== 核心视口状态参数 ====================
const viewX = ref(0)
const viewY = ref(0)
const zoomLevel = ref(1.0)
const canvasWidth = ref(800)
const canvasHeight = ref(600)

// 状态参数
const isDragging = ref(false)
const isLoading = ref(false)
const lastMousePos = ref({ x: 0, y: 0 })
const slideDimensions = ref({ width: 0, height: 0 })
const slideLevels = ref(0)
const overviewUrl = ref('')

// 请求中断控制器
let abortController = null

// 缓存相关
const cache = new Map()
const CACHE_SIZE = 10
let currentRequestKey = ''

// ==================== 染色系统状态 ====================
const displayMode = ref('original')  // 'original' | 'stained'
const stainDirection = ref('')       // HE, Ki67, PAS, Masson, IHC
const stainModelId = ref('')
const stainDirections = ref([])
const stainModels = ref([])
const isStaining = ref(false)

// 染色参数（可调节）
const stainParams = ref({
  stain_intensity: 0.7,
  contrast: 1.2,
  saturation: 1.1
})

// 根据所选染色方向过滤可用模型
const availableModels = computed(() => {
  if (!stainDirection.value) return stainModels.value
  return stainModels.value.filter(m => 
    m.supported_stains && m.supported_stains.includes(stainDirection.value)
  )
})

// 当前染色方向的中文名
const currentStainDirName = computed(() => {
  const dir = stainDirections.value.find(d => d.id === stainDirection.value)
  return dir?.name || '未选择'
})

// 当前模型的名称
const currentModelName = computed(() => {
  const m = stainModels.value.find(m => m.id === stainModelId.value)
  return m?.name || '未选择'
})

// 参数变化时自动刷新染色视图
const onStainParamChange = () => {
  if (displayMode.value === 'stained') {
    updateViewport()
  }
}

// 加载染色方向和模型列表
const loadStainData = async () => {
  try {
    const dirRes = await fetch('/api/stain-directions')
    stainDirections.value = (await dirRes.json()).directions
    
    const modelRes = await fetch('/api/models')
    stainModels.value = (await modelRes.json()).models
    
    // 默认选中第一项
    if (stainDirections.value.length > 0) {
      stainDirection.value = stainDirections.value[0].id
    }
    if (stainModels.value.length > 0) {
      stainModelId.value = stainModels.value[0].id
    }
  } catch (e) {
    // Mock 降级
    stainDirections.value = [
      { id: 'HE', name: 'HE 染色' },
      { id: 'Ki67', name: 'Ki-67 染色' },
      { id: 'PAS', name: 'PAS 染色' },
      { id: 'Masson', name: 'Masson 染色' },
      { id: 'IHC', name: 'IHC 免疫组化' }
    ]
    stainModels.value = [
      { id: 'mock_default', name: '通用模拟染色引擎', status: '可用', is_mock: true, supported_stains: ['HE', 'Ki67', 'PAS', 'Masson', 'IHC'] },
    ]
    stainDirection.value = 'HE'
    stainModelId.value = 'mock_default'
  }
}

const onStainDirectionChange = () => {
  // 方向变了，自动选第一个支持该方向的模型
  const firstAvailable = availableModels.value[0]
  if (firstAvailable) stainModelId.value = firstAvailable.id
}

const onStainModelChange = () => {}

const applyStain = () => {
  if (!stainDirection.value || !stainModelId.value) return
  displayMode.value = 'stained'
  isStaining.value = true
  // 触发重新加载（updateViewport 会根据 displayMode 自动请求染色块）
  updateViewport()
  // 给一个加载时间感
  setTimeout(() => { isStaining.value = false }, 300)
  ElMessage.success(`已应用 ${stainDirection.value} 染色效果`)
}

const onDisplayModeChange = () => {
  if (displayMode.value === 'stained') {
    if (!stainDirection.value || !stainModelId.value) {
      ElMessage.warning('请先选择染色方向和模型')
      displayMode.value = 'original'
      return
    }
    isStaining.value = true
    updateViewport()
    setTimeout(() => { isStaining.value = false }, 300)
  } else {
    updateViewport()
  }
}

// ==================== ROI 裁切 / Patch ====================
const roiList = ref([])
const roiOutputSize = ref(512)
const cropLoading = ref(false)

// Patch 染色弹窗状态
const patchDialogVisible = ref(false)
const currentPatch = ref(null)
const patchStainDirection = ref('')
const patchStainModelId = ref('')
const patchStainLoading = ref(false)
const patchStainApplied = ref(false)
const patchStainedDataUrl = ref('')

const availablePatchModels = computed(() => availableModels.value)

// 当前选中模型的参数配置（右侧面板参数调节用）
const currentModelParams = computed(() => {
  if (!stainModelId.value) return {}
  const m = stainModels.value.find(m => m.id === stainModelId.value)
  return m?.params || {}
})

// 预设方案
const applyPreset = (preset) => {
  const presets = {
    standard: { stain_intensity: 0.7, contrast: 1.2, saturation: 1.1 },
    deep: { stain_intensity: 0.9, contrast: 1.5, saturation: 1.4 },
    light: { stain_intensity: 0.4, contrast: 0.9, saturation: 0.8 }
  }
  const p = presets[preset]
  Object.keys(p).forEach(k => { stainParams.value[k] = p[k] })
  // 自动重新应用染色
  if (displayMode.value === 'stained') {
    updateViewport()
  }
  ElMessage.info(`已应用「${preset === 'standard' ? '标准' : preset === 'deep' ? '深染' : '浅染'}」预设`)
}

// ROI 裁切
const cropCurrentView = async () => {
  cropLoading.value = true
  try {
    const level0ViewportW = canvasWidth.value / zoomLevel.value
    const level0ViewportH = canvasHeight.value / zoomLevel.value
    
    const res = await cropRoi({
      file_id: fileId.value,
      roi_x: Math.max(0, Math.round(viewX.value)),
      roi_y: Math.max(0, Math.round(viewY.value)),
      roi_w: Math.round(level0ViewportW),
      roi_h: Math.round(level0ViewportH),
      output_w: roiOutputSize.value,
      output_h: roiOutputSize.value
    })
    
    const roi = res.data
    // 获取真实图片 URL 做 thumb
    const thumbUrl = `/api/roi/image?file_id=${fileId.value}&roi_id=${roi.roi_id}`
    roiList.value.push({
      roi_id: roi.roi_id,
      coords: `${roi.roi_coords.x},${roi.roi_coords.y} (${roi.roi_coords.w}×${roi.roi_coords.h})`,
      thumb: thumbUrl
    })
    ElMessage.success(`裁切成功！已加入 Patch 管理（共 ${roiList.value.length} 个），可点击「Patch 管理」查看`)
  } catch (e) {
    console.error('ROI 裁切失败:', e)
    ElMessage.error('裁切失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
  cropLoading.value = false
}

const removeRoi = (idx) => {
  roiList.value.splice(idx, 1)
}

// 保存当前染色视图
const saveStainResult = async () => {
  try {
    // 从 canvas 直接导出为 PNG
    const dataUrl = canvas.value.toDataURL('image/png')
    const link = document.createElement('a')
    const stainTag = stainDirection.value
    const ts = new Date().toISOString().replace(/[:.]/g, '-')
    link.download = `${fileName.value || fileId.value}_${stainTag}_${ts}.png`
    link.href = dataUrl
    link.click()
    ElMessage.success('染色结果已保存！')
  } catch (e) {
    ElMessage.error('保存失败')
  }
}

// Patch 染色弹窗
const openPatchStainDialog = (roi) => {
  currentPatch.value = roi
  patchStainDirection.value = stainDirection.value
  patchStainModelId.value = stainModelId.value
  patchStainedDataUrl.value = ''
  patchStainApplied.value = false
  patchDialogVisible.value = true
}

const applyPatchStain = async () => {
  if (!currentPatch.value) return
  patchStainLoading.value = true
  patchStainApplied.value = false
  try {
    const params = new URLSearchParams({
      file_id: fileId.value,
      roi_id: currentPatch.value.roi_id,
      model_id: patchStainModelId.value,
      stain_direction: patchStainDirection.value,
      stain_intensity: (stainParams.value.stain_intensity ?? 0.7).toString(),
      contrast: (stainParams.value.contrast ?? 1.2).toString(),
      saturation: (stainParams.value.saturation ?? 1.1).toString()
    })
    const res = await fetch(`/api/patch/stain?${params}`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const blob = await res.blob()
    patchStainedDataUrl.value = URL.createObjectURL(blob)
    patchStainApplied.value = true
    ElMessage.success('Patch 染色完成！')
  } catch (e) {
    ElMessage.error('Patch 染色失败')
  }
  patchStainLoading.value = false
}

// ==================== 高性能内置自研双沿节流函数 ====================
function throttle(fn, delay) {
  let lastCall = 0
  let timer = null
  return function (...args) {
    const now = Date.now()
    if (now - lastCall >= delay) {
      if (timer) clearTimeout(timer)
      lastCall = now
      fn.apply(this, args)
    } else {
      if (timer) clearTimeout(timer)
      timer = setTimeout(() => {
        lastCall = Date.now()
        fn.apply(this, args)
      }, delay - (now - lastCall))
    }
  }
}

// ==================== 去抖动函数：等待操作停止后执行 ====================
function debounce(fn, delay) {
  let timer = null
  return function (...args) {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      fn.apply(this, args)
    }, delay)
  }
}

// ==================== 计算属性 ====================
// 导航框计算逻辑
const navigatorViewportStyle = computed(() => {
  const slideW = slideDimensions.value.width
  const slideH = slideDimensions.value.height
  if (!slideW || !slideH) return {}
  
  const overviewImg = document.querySelector('.overview-img')
  if (!overviewImg || !overviewImg.clientWidth) return {}
  
  const contentW = overviewImg.clientWidth
  const contentH = overviewImg.clientHeight
  
  // 缩略图相对于 Level 0 的缩放比例
  const scaleX = contentW / slideW
  const scaleY = contentH / slideH
  
  // Level 0 坐标系下的视口尺寸
  const level0ViewportW = canvasWidth.value / zoomLevel.value
  const level0ViewportH = canvasHeight.value / zoomLevel.value
  
  // 视口左上角在缩略图上的像素位置
  const viewLeft = viewX.value * scaleX
  const viewTop = viewY.value * scaleY
  
  // 视口在缩略图上的像素尺寸
  const viewWidth = level0ViewportW * scaleX
  const viewHeight = level0ViewportH * scaleY
  
  // 处理边界情况：视口指示器应该在缩略图范围内
  // 如果视口超出左边界，指示器左边贴边，宽度减小
  // 如果视口超出右边界，指示器右边贴边
  let indicatorLeft = viewLeft
  let indicatorTop = viewTop
  let indicatorWidth = viewWidth
  let indicatorHeight = viewHeight
  
  // 左边界处理
  if (indicatorLeft < 0) {
    indicatorWidth += indicatorLeft // indicatorLeft 是负数，加上去相当于减
    indicatorLeft = 0
  }
  
  // 上边界处理
  if (indicatorTop < 0) {
    indicatorHeight += indicatorTop
    indicatorTop = 0
  }
  
  // 右边界处理
  if (indicatorLeft + indicatorWidth > contentW) {
    indicatorWidth = contentW - indicatorLeft
  }
  
  // 下边界处理
  if (indicatorTop + indicatorHeight > contentH) {
    indicatorHeight = contentH - indicatorTop
  }
  
  return {
    width: `${Math.max(0, indicatorWidth)}px`,
    height: `${Math.max(0, indicatorHeight)}px`,
    left: `${Math.max(0, indicatorLeft)}px`,
    top: `${Math.max(0, indicatorTop)}px`,
    boxSizing: 'border-box'
  }
})

// ==================== 核心业务方法 ====================

const loadSlideInfo = async () => {
  try {
    const response = await fetch(`/api/slide-info?file_id=${fileId.value}`)
    if (!response.ok) throw new Error(`无法获取元数据: ${response.status}`)
    
    const info = await response.json()
    slideDimensions.value = { 
      width: info.dimensions[0], 
      height: info.dimensions[1] 
    }
    slideLevels.value = info.level_count || 0
    fileName.value = info.filename || info.file_id || fileId.value
    
    if (canvas.value) {
      ctx.value = canvas.value.getContext('2d')
      ctx.value.imageSmoothingEnabled = true
      ctx.value.imageSmoothingQuality = 'high'
    }
  } catch (error) {
    console.error('加载切片信息失败:', error)
  }
}

const initViewport = () => {
  const slideW = slideDimensions.value.width
  const slideH = slideDimensions.value.height
  const windowW = canvasWidth.value
  const windowH = canvasHeight.value

  if (!slideW || !slideH || windowW <= 0 || windowH <= 0) return

  const scaleW = windowW / slideW
  const scaleH = windowH / slideH
  zoomLevel.value = Math.min(scaleW, scaleH)
  zoomLevel.value = Math.max(0.0001, Math.min(zoomLevel.value, 10.0))

  const level0ViewportW = windowW / zoomLevel.value
  const level0ViewportH = windowH / zoomLevel.value
  viewX.value = (slideW - level0ViewportW) / 2
  viewY.value = (slideH - level0ViewportH) / 2

  boundaryCheck()
}

const boundaryCheck = () => {
  const slideW = slideDimensions.value.width
  const slideH = slideDimensions.value.height
  
  const level0ViewportW = canvasWidth.value / zoomLevel.value
  const level0ViewportH = canvasHeight.value / zoomLevel.value

  const maxX = Math.max(0, slideW - level0ViewportW)
  const maxY = Math.max(0, slideH - level0ViewportH)

  viewX.value = Math.max(0, Math.min(viewX.value, maxX))
  viewY.value = Math.max(0, Math.min(viewY.value, maxY))
}

const updateViewport = async () => {
  const windowW = canvasWidth.value
  const windowH = canvasHeight.value

  if (windowW <= 0 || windowH <= 0 || !slideDimensions.value.width) return

  boundaryCheck()

  // 生成请求的唯一标识符（染色/原图使用不同缓存键空间）
  const modePrefix = displayMode.value === 'stained' 
    ? `stain_${stainDirection.value}_${stainModelId.value}_${stainParams.value.stain_intensity}_` 
    : 'orig_'
  const requestKey = `${modePrefix}${fileId.value}_${Math.round(viewX.value)}_${Math.round(viewY.value)}_${zoomLevel.value.toFixed(4)}_${windowW}x${windowH}`

  // 如果请求参数完全相同，跳过重复请求
  if (requestKey === currentRequestKey && !isLoading.value) {
    return
  }

  // 检查缓存
  if (cache.has(requestKey)) {
    const cachedBlob = cache.get(requestKey)
    const img = new Image()
    img.onload = () => {
      if (ctx.value) {
        ctx.value.clearRect(0, 0, windowW, windowH)
        ctx.value.drawImage(img, 0, 0, windowW, windowH)
      }
      isLoading.value = false
    }
    img.src = URL.createObjectURL(cachedBlob)
    currentRequestKey = requestKey
    return
  }

  // 取消之前的请求
  if (abortController) abortController.abort()
  abortController = new AbortController()

  // 根据 displayMode 构造不同的请求
  const params = new URLSearchParams({
    file_id: fileId.value,
    view_x: viewX.value.toString(),
    view_y: viewY.value.toString(),
    zoom: zoomLevel.value.toString(),
    window_w: windowW.toString(),
    window_h: windowH.toString()
  })

  // 染色模式：额外传 model_id + stain_direction + 染色参数
  let apiUrl
  if (displayMode.value === 'stained') {
    params.set('model_id', stainModelId.value)
    params.set('stain_direction', stainDirection.value)
    params.set('stain_intensity', (stainParams.value.stain_intensity ?? 0.7).toString())
    params.set('contrast', (stainParams.value.contrast ?? 1.2).toString())
    params.set('saturation', (stainParams.value.saturation ?? 1.1).toString())
    apiUrl = `/api/stain/block?${params}`
  } else {
    apiUrl = `/api/slide-block?${params}`
  }

  try {
    isLoading.value = true
    const response = await fetch(apiUrl, {
      signal: abortController.signal
    })
    if (!response.ok) throw new Error(`HTTP 异常 ${response.status}`)

    const blob = await response.blob()

    // 缓存新加载的切片块
    if (cache.size >= CACHE_SIZE) {
      const firstKey = cache.keys().next().value
      cache.delete(firstKey)
    }
    cache.set(requestKey, blob)
    currentRequestKey = requestKey

    const img = new Image()
    img.onload = () => {
      if (ctx.value) {
        ctx.value.clearRect(0, 0, windowW, windowH)
        ctx.value.drawImage(img, 0, 0, windowW, windowH)
      }
      isLoading.value = false
    }
    img.src = URL.createObjectURL(blob)
  } catch (error) {
    if (error.name !== 'AbortError') {
      console.error('更新视口失败:', error)
      isLoading.value = false
    }
  }
}

// ==================== 去抖动版本：拖拽时只更新位置，拖拽结束后才加载新切片 ====================
const debouncedUpdateViewport = debounce(updateViewport, 200) // 增加去抖动延迟到 200ms

// 按钮缩放的节流版本
const throttledZoomIn = throttle(() => {
  zoomLevel.value *= 1.2
  zoomLevel.value = Math.min(zoomLevel.value, 10.0)
  debouncedUpdateViewport()
}, 200)

const throttledZoomOut = throttle(() => {
  zoomLevel.value /= 1.2
  zoomLevel.value = Math.max(0.0001, zoomLevel.value)
  debouncedUpdateViewport()
}, 200)

const zoomIn = () => {
  throttledZoomIn()
}

const zoomOut = () => {
  throttledZoomOut()
}

const resetView = () => {
  initViewport()
  updateViewport()
}

const throttledWheel = throttle((event) => {
  if (!viewerArea.value) return

  const rect = viewerArea.value.getBoundingClientRect()
  const mouseX = event.clientX - rect.left
  const mouseY = event.clientY - rect.top

  const level0MouseX = viewX.value + mouseX / zoomLevel.value
  const level0MouseY = viewY.value + mouseY / zoomLevel.value

  const zoomFactor = event.deltaY < 0 ? 1.2 : 1.0 / 1.2
  zoomLevel.value *= zoomFactor
  zoomLevel.value = Math.max(0.0001, Math.min(zoomLevel.value, 10.0))

  viewX.value = level0MouseX - mouseX / zoomLevel.value
  viewY.value = level0MouseY - mouseY / zoomLevel.value

  // 滚轮缩放时使用去抖动，避免频繁加载
  debouncedUpdateViewport()
}, 80) // 增加节流延迟到 80ms

const handleWheel = (event) => {
  throttledWheel(event)
}

const handleMouseDown = (event) => {
  if (event.button !== 0) return 
  isDragging.value = true
  const rect = viewerArea.value.getBoundingClientRect()
  lastMousePos.value = { 
    x: event.clientX - rect.left, 
    y: event.clientY - rect.top 
  }
}

const throttledMouseMove = throttle((event) => {
  if (!isDragging.value || !viewerArea.value) return

  const rect = viewerArea.value.getBoundingClientRect()
  const currentX = event.clientX - rect.left
  const currentY = event.clientY - rect.top

  const deltaX = currentX - lastMousePos.value.x
  const deltaY = currentY - lastMousePos.value.y

  viewX.value -= deltaX / zoomLevel.value
  viewY.value -= deltaY / zoomLevel.value

  lastMousePos.value = { x: currentX, y: currentY }

  // 拖拽时使用去抖动版本，避免频繁请求
  debouncedUpdateViewport()
}, 100) // 增加节流延迟到 100ms

const handleMouseMove = (event) => {
  throttledMouseMove(event)
}

const handleMouseUp = () => {
  isDragging.value = false
  // 拖拽结束后立即更新视口
  updateViewport()
}

// ==========================================
// 核心修复版：带【温和聚焦】机制的导航点击逻辑
// ==========================================
const handleNavigatorClick = (event) => {
  const slideW = slideDimensions.value.width
  const slideH = slideDimensions.value.height
  if (!slideW || !slideH) return

  const imgElement = event.currentTarget
  const rect = imgElement.getBoundingClientRect()

  // 1. 获取点击位置
  const clickX = event.clientX - rect.left
  const clickY = event.clientY - rect.top

  const contentW = imgElement.clientWidth
  const contentH = imgElement.clientHeight

  // 2. 精确映射到 Level 0 下的原图物理坐标 (Target)
  const scaleX = slideW / contentW
  const scaleY = slideH / contentH
  const targetX = clickX * scaleX
  const targetY = clickY * scaleY

  // 3. 温和聚焦机制：如果是全景模式，放大到合适的倍率
  const baseZoom = Math.min(canvasWidth.value / slideW, canvasHeight.value / slideH)
  if (zoomLevel.value <= baseZoom * 1.5) {
    zoomLevel.value = baseZoom * 3.0 // 3倍是一个舒适的局部倍率
  }

  // 4. 计算视口尺寸（Level 0 坐标系下）
  const viewportW = canvasWidth.value / zoomLevel.value
  const viewportH = canvasHeight.value / zoomLevel.value

  // 5. 计算视口左上角位置（居中于点击位置）
  let newViewX = targetX - viewportW / 2
  let newViewY = targetY - viewportH / 2

  // 6. 严格的边界限制
  // 如果视口比切片大，切片应该居中显示
  if (viewportW >= slideW) {
    newViewX = (slideW - viewportW) / 2
  } else {
    newViewX = Math.max(0, Math.min(newViewX, slideW - viewportW))
  }

  if (viewportH >= slideH) {
    newViewY = (slideH - viewportH) / 2
  } else {
    newViewY = Math.max(0, Math.min(newViewY, slideH - viewportH))
  }

  viewX.value = newViewX
  viewY.value = newViewY

  // 7. 立即渲染
  updateViewport()
}

const loadOverview = async () => {
  try {
    const response = await fetch(`/api/overview?file_id=${fileId.value}`)
    if (!response.ok) throw new Error('无法生成导航图')
    const blob = await response.blob()
    if (overviewUrl.value) URL.revokeObjectURL(overviewUrl.value)
    overviewUrl.value = URL.createObjectURL(blob)
  } catch (error) {
    console.error('加载全局导航图失败:', error)
  }
}

const updateCanvasSize = () => {
  if (viewerArea.value) {
    canvasWidth.value = viewerArea.value.clientWidth
    canvasHeight.value = viewerArea.value.clientHeight
    
    nextTick(() => {
      if (canvas.value) {
        canvas.value.width = canvasWidth.value
        canvas.value.height = canvasHeight.value
        if (ctx.value) {
          ctx.value.imageSmoothingEnabled = true
          ctx.value.imageSmoothingQuality = 'high'
        }
      }
    })
  }
}

const throttledResize = throttle(() => {
  updateCanvasSize()
  updateViewport()
}, 100)

// 工具栏方法
const goBack = () => {
  router.push('/')
}

// 进入 Patch 管理页（自动网格裁切 + 批量染色）
const goToPatchManage = () => {
  router.push(`/patches/${fileId.value}`)
}

// ==================== 生命周期挂载 ====================
onMounted(async () => {
  updateCanvasSize()
  await loadSlideInfo()
  initViewport()
  await updateViewport()
  loadOverview()
  loadStainData()  // 加载染色方向和模型列表
  
  window.addEventListener('resize', throttledResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', throttledResize)
  if (abortController) abortController.abort()
  if (overviewUrl.value) URL.revokeObjectURL(overviewUrl.value)
})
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

.actions-group {
  gap: 12px;
  background: transparent;
}

.zoom-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
  cursor: pointer;
  font-size: 14px;
  transition: all 0.2s ease;
}

.zoom-btn:hover {
  background: rgba(255, 255, 255, 0.2);
}

.reset-btn {
  width: auto;
  padding: 0 12px;
  font-size: 13px;
}

.zoom-text {
  font-size: 14px;
  font-weight: 600;
  color: #409eff;
  min-width: 60px;
  text-align: center;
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

.viewer-area {
  width: 100%;
  height: 100%;
  position: relative;
}

.slide-canvas {
  display: block;
  width: 100%;
  height: 100%;
  cursor: grab;
}

.viewer-area:active {
  cursor: grabbing !important;
}

.loading-mask {
  position: absolute;
  top: 15px;
  left: 15px;
  display: flex;
  align-items: center;
  gap: 8px;
  background: rgba(0, 0, 0, 0.75);
  color: #ffffff;
  padding: 8px 14px;
  border-radius: 6px;
  font-size: 12px;
  z-index: 20;
}

.loading-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid rgba(255, 255, 255, 0.3);
  border-top-color: #ffffff;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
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

/* ============ 【新增】AI 虚拟染色 + ROI 裁切面板样式 ============ */
.params-config {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.param-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.param-label {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #606266;
}

.param-label .param-value {
  color: #409eff;
  font-weight: 600;
}

.preset-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.preset-label {
  font-size: 12px;
  color: #8c98a8;
}

.stain-actions {
  margin-top: 16px;
}

.recent-stains {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.recent-item {
  padding: 10px;
  background: #fafbfc;
  border-radius: 6px;
  border: 1px solid #ebeef5;
}

.recent-info {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.recent-model {
  font-size: 12px;
  font-weight: 500;
  color: #303133;
}

.empty-tip {
  text-align: center;
  font-size: 12px;
  color: #c0c4cc;
  padding: 16px 0;
}

.roi-info {
  background: #f5f7fa;
  padding: 12px;
  border-radius: 8px;
  margin-bottom: 12px;
}

.roi-info p {
  margin: 3px 0;
  font-size: 12px;
  color: #606266;
}

.roi-info b {
  color: #1a2035;
}

.roi-size-config {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.roi-label {
  font-size: 12px;
  color: #606266;
}

.roi-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 240px;
  overflow-y: auto;
}

.roi-item {
  display: flex;
  gap: 10px;
  padding: 8px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  align-items: center;
}

.roi-thumb {
  width: 56px;
  height: 56px;
  border-radius: 6px;
  overflow: hidden;
  background: #f4f4f5;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.roi-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.roi-thumb .no-thumb {
  font-size: 20px;
  color: #c0c4cc;
}

.roi-meta {
  flex: 1;
  min-width: 0;
}

.roi-name {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: #303133;
}

.roi-coord {
  font-size: 11px;
  color: #909399;
  font-family: monospace;
}

/* ============ 新增：Patch / ROI 弹出区样式 ============ */
.roi-popover-content {
  padding: 4px;
}

.roi-patch-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(90px, 1fr));
  gap: 8px;
  max-height: 300px;
  overflow-y: auto;
}

.roi-patch-card {
  border: 1px solid #e8ecf0;
  border-radius: 6px;
  padding: 4px;
  background: #fafbfc;
  text-align: center;
}

.roi-patch-card .roi-thumb {
  width: 100%;
  aspect-ratio: 1;
  border-radius: 4px;
  overflow: hidden;
  background: #f0f2f5;
  margin-bottom: 4px;
}

.roi-patch-card .roi-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.roi-patch-card .roi-thumb .no-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: #ccc;
  font-size: 24px;
}

.roi-patch-actions {
  display: flex;
  justify-content: center;
  gap: 6px;
}

/* ============ 新增：染色状态条 ============ */
.mode-indicator {
  position: absolute;
  bottom: 12px;
  right: 12px;
  background: rgba(64, 158, 255, 0.95);
  color: white;
  padding: 6px 14px;
  border-radius: 20px;
  font-size: 12px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
  display: flex;
  align-items: center;
  gap: 6px;
  z-index: 10;
}

/* ============ 新增：Patch 染色弹窗 ============ */
.patch-stain-dialog {
  padding: 10px;
}

.patch-dialog-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid #e8ecf0;
}

.patch-compare-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.patch-compare-card {
  border: 1px solid #e8ecf0;
  border-radius: 8px;
  overflow: hidden;
  background: #fafbfc;
}

.patch-compare-label {
  background: #f0f2f5;
  padding: 8px 12px;
  font-weight: 600;
  font-size: 13px;
  color: #1a2035;
  border-bottom: 1px solid #e8ecf0;
  display: flex;
  align-items: center;
}

.patch-compare-card img {
  width: 100%;
  height: 300px;
  object-fit: contain;
  background: #fff;
}

.patch-compare-card .patch-loading,
.patch-compare-card .patch-no-result {
  height: 300px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #909399;
  font-size: 13px;
}
</style>