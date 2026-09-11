<template>
  <div
    ref="containerRef"
    class="mini-viewer"
    @wheel.prevent="handleWheel"
    @mousedown="handleMouseDown"
    @mousemove="handleMouseMove"
    @mouseup="handleMouseUp"
    @mouseleave="handleMouseUp"
  >
    <canvas ref="canvasRef" class="mini-canvas"></canvas>
    <div class="mini-loading" v-if="loading">加载中...</div>
    <div class="mini-hint">拖拽平移 · 滚轮缩放</div>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted, watch } from 'vue'

/**
 * 迷你染色查看器（对比页用）
 * source='original': 请求 /api/slide-block（原图）
 * source='stained':  请求 /api/stain/assembled-block（拼回大图）
 * 视图状态由父组件统一持有（props.view），实现多画布同步对比
 */
const props = defineProps({
  source: { type: String, required: true }, // 'original' | 'stained'
  fileId: { type: String, default: '' },
  taskId: { type: String, default: '' },
  modelId: { type: String, default: '' },
  view: { type: Object, required: true }, // { x, y, zoom }
  slideW: { type: Number, default: 0 },
  slideH: { type: Number, default: 0 }
})

const emit = defineEmits(['update:view'])

const containerRef = ref(null)
const canvasRef = ref(null)
const loading = ref(false)

let cw = 0   // canvas css width
let ch = 0   // canvas css height
let abortCtrl = null
let resizeObserver = null
let dragging = false
let dragStart = null
let lastImg = null     // 最近一次成功获取的画面（用于交互中的零请求预览）
let lastView = null    // 该画面获取时的视图状态
let renderTimer = null // 防抖拉取定时器

const clampView = (x, y, zoom) => {
  let nx = x, ny = y
  if (props.slideW && props.slideH) {
    const viewW = cw / zoom
    const viewH = ch / zoom
    const maxX = Math.max(0, props.slideW - viewW)
    const maxY = Math.max(0, props.slideH - viewH)
    nx = Math.max(0, Math.min(x, maxX))
    ny = Math.max(0, Math.min(y, maxY))
  }
  return { x: nx, y: ny, zoom }
}

const setView = (v) => {
  emit('update:view', clampView(v.x, v.y, v.zoom))
}

// ---------- 渲染 ----------
// 交互中用缓存画面即时变换重绘（平移/缩放预览，不发任何请求）
const drawCached = () => {
  if (!lastImg || !lastView || !canvasRef.value || !cw || !ch) return
  const canvas = canvasRef.value
  canvas.width = cw
  canvas.height = ch
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#111'
  ctx.fillRect(0, 0, cw, ch)
  const { x, y, zoom } = props.view
  const k = zoom / lastView.zoom
  ctx.drawImage(
    lastImg,
    (lastView.x - x) * zoom,
    (lastView.y - y) * zoom,
    lastImg.width * k,
    lastImg.height * k
  )
}

// 防抖拉取真实画面（交互停止 delay 毫秒后才请求）
const scheduleRender = (delay = 150) => {
  if (renderTimer) clearTimeout(renderTimer)
  renderTimer = setTimeout(() => {
    renderTimer = null
    render()
  }, delay)
}

const buildUrl = () => {
  const { x, y, zoom } = props.view
  if (props.source === 'stained') {
    return `/api/stain/assembled-block?task_id=${props.taskId}&model_id=${props.modelId}` +
      `&view_x=${x}&view_y=${y}&zoom=${zoom}&window_w=${cw}&window_h=${ch}`
  }
  return `/api/slide-block?file_id=${props.fileId}` +
    `&view_x=${x}&view_y=${y}&zoom=${zoom}&window_w=${cw}&window_h=${ch}`
}

let inFlightUrl = null // 当前在途请求的 URL

const render = async () => {
  if (!cw || !ch) return
  const canvas = canvasRef.value
  if (!canvas) return

  const reqUrl = buildUrl()
  // 相同 URL 的请求已在途：不重复发起，也不中止重来
  if (abortCtrl && inFlightUrl === reqUrl) return

  canvas.width = cw
  canvas.height = ch
  const ctx = canvas.getContext('2d')
  ctx.fillStyle = '#111'
  ctx.fillRect(0, 0, cw, ch)

  if (abortCtrl) abortCtrl.abort()
  abortCtrl = new AbortController()
  inFlightUrl = reqUrl
  loading.value = true

  try {
    const res = await fetch(reqUrl, { signal: abortCtrl.signal })
    if (!res.ok) {
      ctx.fillStyle = '#553'
      ctx.fillRect(0, 0, cw, ch)
      ctx.fillStyle = '#c99'
      ctx.font = '13px sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText('暂无染色数据', cw / 2, ch / 2)
      return
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const img = new Image()
    await new Promise((resolve, reject) => {
      img.onload = resolve
      img.onerror = reject
      img.src = blobUrl
    })
    // 检查视图是否已变（拖拽中丢弃过期帧）
    ctx.drawImage(img, 0, 0, cw, ch)
    // 缓存本帧，供交互中的零请求预览使用
    lastImg = img
    lastView = { x: props.view.x, y: props.view.y, zoom: props.view.zoom }
    URL.revokeObjectURL(blobUrl)
  } catch (e) {
    if (e.name !== 'AbortError') console.warn('渲染失败:', e)
  } finally {
    loading.value = false
    inFlightUrl = null
  }
}

// ---------- 交互 ----------
const handleWheel = (e) => {
  const rect = containerRef.value.getBoundingClientRect()
  const mx = e.clientX - rect.left
  const my = e.clientY - rect.top
  const { x, y, zoom } = props.view
  // 鼠标指向的 level0 坐标
  const px = x + mx / zoom
  const py = y + my / zoom
  const factor = e.deltaY < 0 ? 1.25 : 0.8
  let nz = zoom * factor
  nz = Math.max(0.005, Math.min(10, nz))
  setView({ x: px - mx / nz, y: py - my / nz, zoom: nz })
}

const handleMouseDown = (e) => {
  dragging = true
  const { x, y, zoom } = props.view
  dragStart = { sx: e.clientX, sy: e.clientY, x, y, zoom }
}

const handleMouseMove = (e) => {
  if (!dragging || !dragStart) return
  const dx = (e.clientX - dragStart.sx) / dragStart.zoom
  const dy = (e.clientY - dragStart.sy) / dragStart.zoom
  setView({ x: dragStart.x - dx, y: dragStart.y - dy, zoom: dragStart.zoom })
}

const handleMouseUp = () => {
  if (dragging) scheduleRender(0) // 拖拽结束立即拉取真实画面
  dragging = false
  dragStart = null
}

// ---------- 生命周期 ----------
const setupSize = () => {
  if (!containerRef.value) return
  const rect = containerRef.value.getBoundingClientRect()
  if (rect.width > 0 && rect.height > 0) {
    const changed = Math.abs(rect.width - cw) > 2 || Math.abs(rect.height - ch) > 2
    cw = Math.round(rect.width)
    ch = Math.round(rect.height)
    if (changed) scheduleRender(50) // 走防抖：若视图随即被重置，避免发出注定被中止的请求
  }
}

onMounted(() => {
  setupSize()
  resizeObserver = new ResizeObserver(setupSize)
  resizeObserver.observe(containerRef.value)
})

onUnmounted(() => {
  if (resizeObserver) resizeObserver.disconnect()
  if (abortCtrl) abortCtrl.abort()
  if (renderTimer) clearTimeout(renderTimer)
})

// 视图变化时：先用缓存画面即时预览（零请求），交互停止后再拉取真实画面
watch(() => props.view, () => {
  drawCached()
  scheduleRender()
}, { deep: true })
watch(() => props.modelId, () => { lastImg = null; render() })
watch(() => props.taskId, () => { lastImg = null; render() })
</script>

<style scoped>
.mini-viewer {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: #111;
  cursor: grab;
  user-select: none;
}

.mini-viewer:active {
  cursor: grabbing;
}

.mini-canvas {
  display: block;
  width: 100%;
  height: 100%;
}

.mini-loading {
  position: absolute;
  top: 8px;
  left: 8px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 4px;
  pointer-events: none;
}

.mini-hint {
  position: absolute;
  bottom: 6px;
  right: 8px;
  color: rgba(255, 255, 255, 0.4);
  font-size: 10px;
  pointer-events: none;
}
</style>
