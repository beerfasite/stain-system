<template>
  <div class="upload-page">
    <header class="page-header">
      <div class="logo-section">
        <div class="logo-icon">🔬</div>
        <div class="logo-text">
          <h1>WSI 智能分析系统</h1>
          <p>Whole Slide Image Viewer</p>
        </div>
      </div>
    </header>

    <main class="upload-main">
      <div class="upload-card">
        <h2 class="card-title">上传医学切片图像</h2>
        <p class="card-subtitle">支持超大尺寸病理切片的无缝浏览与精准定位</p>

        <div
          class="upload-area"
          :class="{ dragover: isDragover }"
          @click="triggerUpload"
          @dragover.prevent="isDragover = true"
          @dragleave="isDragover = false"
          @drop.prevent="handleDrop"
        >
          <div class="upload-icon-wrapper">
            <svg class="upload-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
              <path d="M12 16V4m0 0l-4 4m4-4l4 4" stroke-linecap="round" stroke-linejoin="round"/>
              <path d="M3 15v4a2 2 0 002 2h14a2 2 0 002-2v-4" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </div>
          <div class="upload-text">点击或拖拽上传 WSI 文件</div>
          <div class="upload-hint">支持 .tif, .tiff, .svs 格式</div>
          <input
            ref="fileInput"
            type="file"
            accept=".tif,.tiff,.svs"
            class="file-input"
            @change="handleFileSelect"
          />
        </div>

        <div class="feature-list">
          <div class="feature-item">
            <span class="feature-icon">🔍</span>
            <span>无极缩放</span>
          </div>
          <div class="feature-item">
            <span class="feature-icon">🎯</span>
            <span>精准定位</span>
          </div>
          <div class="feature-item">
            <span class="feature-icon">🗺️</span>
            <span>全局导航</span>
          </div>
        </div>
      </div>
    </main>

    <footer class="page-footer">
      <p>Powered by OpenSlide & PyQt5</p>
    </footer>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'

const emit = defineEmits(['upload-success'])
const router = useRouter()

const fileInput = ref(null)
const isDragover = ref(false)

const triggerUpload = () => {
  fileInput.value?.click()
}

const handleFileSelect = (event) => {
  const file = event.target.files[0]
  if (file) {
    uploadFile(file)
  }
}

const handleDrop = (event) => {
  isDragover.value = false
  const file = event.dataTransfer.files[0]
  if (file) {
    uploadFile(file)
  }
}

const uploadFile = async (file) => {
  if (!file.name.match(/\.(tif|tiff|svs)$/i)) {
    alert('仅支持 .tif, .tiff, .svs 格式')
    return
  }

  const formData = new FormData()
  formData.append('file', file)

  try {
    const response = await fetch('/api/upload', {
      method: 'POST',
      body: formData
    })
    const result = await response.json()
    emit('upload-success', result)
    if (result.file_id) {
      router.push(`/viewer/${result.file_id}`)
    }
  } catch (error) {
    alert('上传失败: ' + error.message)
  }
}
</script>

<style scoped>
.upload-page {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
}

.page-header {
  padding: 24px 40px;
  background: rgba(255, 255, 255, 0.1);
  backdrop-filter: blur(10px);
}

.logo-section {
  display: flex;
  align-items: center;
  gap: 16px;
}

.logo-icon {
  font-size: 40px;
  filter: drop-shadow(0 2px 4px rgba(0,0,0,0.1));
}

.logo-text h1 {
  font-size: 22px;
  font-weight: 700;
  color: #ffffff;
  margin: 0;
  text-shadow: 0 1px 2px rgba(0,0,0,0.1);
}

.logo-text p {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.8);
  margin: 4px 0 0 0;
}

.upload-main {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px 20px;
}

.upload-card {
  background: #ffffff;
  border-radius: 20px;
  padding: 48px 40px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.3);
  text-align: center;
  max-width: 520px;
  width: 100%;
}

.card-title {
  font-size: 26px;
  font-weight: 700;
  color: #1a1a2e;
  margin: 0 0 8px 0;
}

.card-subtitle {
  font-size: 14px;
  color: #6b7280;
  margin: 0 0 32px 0;
}

.upload-area {
  border: 2px dashed #d1d5db;
  border-radius: 16px;
  padding: 48px 32px;
  cursor: pointer;
  transition: all 0.3s ease;
  background: #f9fafb;
}

.upload-area:hover {
  border-color: #667eea;
  background: #f0f4ff;
  transform: translateY(-2px);
}

.upload-area.dragover {
  border-color: #764ba2;
  background: #f5f0ff;
  transform: scale(1.02);
}

.upload-icon-wrapper {
  margin-bottom: 16px;
}

.upload-icon {
  width: 56px;
  height: 56px;
  color: #667eea;
  margin: 0 auto;
}

.upload-text {
  font-size: 16px;
  font-weight: 600;
  color: #374151;
  margin-bottom: 8px;
}

.upload-hint {
  color: #9ca3af;
  font-size: 13px;
}

.file-input {
  display: none;
}

.feature-list {
  display: flex;
  justify-content: center;
  gap: 32px;
  margin-top: 32px;
  padding-top: 24px;
  border-top: 1px solid #e5e7eb;
}

.feature-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  color: #6b7280;
}

.feature-icon {
  font-size: 18px;
}

.page-footer {
  padding: 20px;
  text-align: center;
  background: rgba(0, 0, 0, 0.1);
}

.page-footer p {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.7);
  margin: 0;
}
</style>
