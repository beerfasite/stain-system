<template>
  <el-container class="home-container" style="height: 100vh;">
    <!-- 侧边栏 -->
    <el-aside width="220px" class="sidebar">
      <div class="sidebar-header">
        <div class="logo">
          <i class="el-icon-microscope" style="font-size: 32px;"></i>
          <div class="logo-text">
            <span class="logo-title">WSI 智能分析系统</span>
            <span class="logo-subtitle">病理全切片分析平台</span>
          </div>
        </div>
      </div>
      
      <el-menu
        :default-active="activeMenu"
        class="sidebar-menu"
        background-color="#1a2035"
        text-color="#b8c4d4"
        active-text-color="#fff"
        unique-opened
        router
      >
        <el-menu-item index="/">
          <i class="el-icon-layout"></i>
          <span>工作台</span>
        </el-menu-item>
        <el-menu-item index="/cases">
          <i class="el-icon-notebook-2"></i>
          <span>病例管理</span>
        </el-menu-item>
        <el-menu-item index="/tasks">
          <i class="el-icon-s-order"></i>
          <span>任务中心</span>
        </el-menu-item>
        <el-menu-item index="/compare">
          <i class="el-icon-picture-outline-round"></i>
          <span>结果对比</span>
        </el-menu-item>
        <el-menu-item index="/models">
          <i class="el-icon-cpu"></i>
          <span>模型管理</span>
        </el-menu-item>
        <el-menu-item index="/history">
          <i class="el-icon-folder-opened"></i>
          <span>染色历史</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <!-- 主内容区 -->
    <el-container>
      <!-- 顶部导航栏 -->
      <el-header class="main-header">
        <div class="header-title">
          <h1>工作台</h1>
          <p class="header-subtitle">欢迎使用 WSI 病理全切片智能分析系统</p>
        </div>
        <div class="header-actions">
          <el-button type="primary" @click="handleUpload">
            <i class="el-icon-upload"></i>
            上传切片
          </el-button>
        </div>
      </el-header>

      <!-- 内容区域 -->
      <el-main class="main-content">
        <!-- 数据看板 -->
        <div class="dashboard">
          <el-card class="stat-card" shadow="hover">
            <div class="stat-icon bg-blue">
              <i class="el-icon-user-plus"></i>
            </div>
            <div class="stat-info">
              <span class="stat-value">{{ todayCases }}</span>
              <span class="stat-label">今日新增病例</span>
            </div>
          </el-card>

          <el-card class="stat-card" shadow="hover">
            <div class="stat-icon bg-green">
              <i class="el-icon-cpu"></i>
            </div>
            <div class="stat-info">
              <span class="stat-value">{{ aiProcessed }}</span>
              <span class="stat-label">AI 已处理切片</span>
            </div>
          </el-card>

          <el-card class="stat-card" shadow="hover">
            <div class="stat-icon bg-orange">
              <i class="el-icon-hard-drive"></i>
            </div>
            <div class="stat-info">
              <span class="stat-value">{{ storageUsed }}%</span>
              <span class="stat-label">存储空间使用</span>
            </div>
          </el-card>

          <el-card class="stat-card" shadow="hover">
            <div class="stat-icon bg-purple">
              <i class="el-icon-check-circle"></i>
            </div>
            <div class="stat-info">
              <span class="stat-value">{{ completedCases }}</span>
              <span class="stat-label">已完成诊断</span>
            </div>
          </el-card>
        </div>

        <!-- 上传区域 -->
        <el-card class="upload-section" shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-title"><i class="el-icon-upload"></i> 快速上传</span>
            </div>
          </template>

          <!-- 患者归属（必填）：上传的切片必须归属到某个患者档案 -->
          <div class="patient-section">
            <div class="patient-section-title">
              <span style="color: #f56c6c; margin-right: 4px;">*</span>
              切片归属患者
            </div>
            <el-radio-group v-model="patientMode">
              <el-radio value="existing">已有患者</el-radio>
              <el-radio value="new">新建患者</el-radio>
            </el-radio-group>

            <!-- 已有患者：下拉搜索选择 -->
            <div v-if="patientMode === 'existing'" class="patient-picker">
              <el-select
                v-model="selectedCaseId"
                filterable
                placeholder="按姓名 / 病理号搜索并选择患者"
                style="width: 100%; max-width: 420px;"
              >
                <el-option
                  v-for="c in existingCases"
                  :key="c.case_id"
                  :label="`${c.patient_name || '未命名'}（${c.case_number || '无病理号'} · ${c.slide_count || 0} 张切片）`"
                  :value="c.case_id"
                />
              </el-select>
            </div>

            <!-- 新建患者 -->
            <el-form v-else :model="caseForm" label-width="90px" class="case-form" inline>
              <el-form-item label="患者姓名" required>
                <el-input v-model="caseForm.patient_name" placeholder="张某某" style="width: 140px;" />
              </el-form-item>
              <el-form-item label="病理号">
                <el-input v-model="caseForm.case_number" placeholder="B20260908001" style="width: 160px;" />
              </el-form-item>
              <el-form-item label="性别">
                <el-select v-model="caseForm.gender" placeholder="选择" style="width: 80px;" clearable>
                  <el-option label="男" value="男" />
                  <el-option label="女" value="女" />
                </el-select>
              </el-form-item>
              <el-form-item label="年龄">
                <el-input-number v-model="caseForm.age" :min="0" :max="150" style="width: 110px;" />
              </el-form-item>
              <el-form-item label="取材部位">
                <el-input v-model="caseForm.biopsy_site" placeholder="胃 / 皮肤..." style="width: 140px;" />
              </el-form-item>
              <el-form-item label="临床诊断">
                <el-input v-model="caseForm.clinical_diagnosis" placeholder="胃部肿物待查" style="width: 180px;" />
              </el-form-item>
              <div v-if="sameNameCase" class="same-name-hint">
                已存在同名患者「{{ sameNameCase.patient_name }}」，上传后将直接归入其档案
              </div>
            </el-form>
          </div>

          <el-upload
            ref="uploadRef"
            :show-file-list="false"
            :before-upload="beforeUpload"
            :http-request="customUpload"
            accept=".tif,.tiff,.svs,.ndpi,.scn,.mrxs,.jpg,.jpeg,.png"
            drag
            class="upload-area"
          >
            <i class="el-icon-upload" style="font-size: 48px; color: #409eff;"></i>
            <div class="el-upload__text">
              将文件拖到此处，或<em>点击上传</em>
            </div>
            <div class="el-upload__tip">
              支持 .tif, .tiff, .svs, .ndpi, .scn, .mrxs, .jpg, .jpeg, .png 格式
            </div>
          </el-upload>
        </el-card>

        <!-- 病例列表 -->
        <el-card class="cases-table" shadow="hover">
          <template #header>
            <div class="card-header">
              <span class="card-title"><i class="el-icon-folder-opened"></i> 病例列表</span>
              <el-input 
                v-model="searchQuery" 
                placeholder="搜索病例..." 
                class="search-input"
                prefix-icon="el-icon-search"
              ></el-input>
            </div>
          </template>

          <el-table 
            :data="filteredCases" 
            stripe 
            border
            style="width: 100%"
            :loading="loading"
          >
            <el-table-column prop="patientName" label="患者姓名" width="100">
              <template #default="scope">
                <el-tag type="info" size="small">{{ scope.row.patientName }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="caseNo" label="病理号" width="120" />
            <el-table-column prop="filename" label="文件名" />
            <el-table-column prop="dimensions" label="尺寸" width="150" />
            <el-table-column prop="level_count" label="层级" width="80" />
            <el-table-column prop="status" label="诊断状态" width="120">
              <template #default="scope">
                <el-tag 
                  :type="scope.row.status === 'AI已分析' ? 'success' : 'warning'" 
                  size="small"
                >
                  {{ scope.row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="operationTime" label="操作时间" width="150" />
            <el-table-column label="操作" width="180">
              <template #default="scope">
                <el-button 
                  type="primary" 
                  size="small" 
                  icon="el-icon-search"
                  @click="viewFile(scope.row.file_id)"
                >
                  查看
                </el-button>
                <el-button 
                  type="danger" 
                  size="small" 
                  icon="el-icon-delete"
                  @click="handleDeleteFile(scope.row.file_id)"
                >
                  删除
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { uploadFile, deleteFile, createCase, addSlideToCase, listCases } from '../api/wsi'

const router = useRouter()
const route = useRoute()
const uploadRef = ref()
const searchQuery = ref('')
const loading = ref(false)
const caseList = ref([])

const activeMenu = computed(() => route.path)

// 患者归属（上传必填）
const patientMode = ref('existing')   // existing=选已有患者 / new=新建患者
const selectedCaseId = ref('')
const existingCases = ref([])
const caseForm = ref({
  patient_name: '',
  case_number: '',
  gender: '',
  age: undefined,
  biopsy_site: '',
  clinical_diagnosis: ''
})

// 新建患者时，若已存在同名患者则提示（上传时自动归档，不重复建档）
const sameNameCase = computed(() => {
  if (patientMode.value !== 'new' || !caseForm.value.patient_name?.trim()) return null
  return existingCases.value.find(
    c => (c.patient_name || '').trim() === caseForm.value.patient_name.trim()
  ) || null
})

// 校验：上传前必须明确归属患者
const validatePatient = () => {
  if (patientMode.value === 'existing') {
    if (!selectedCaseId.value) {
      ElMessage.error('请先选择切片归属的患者（或在下方切换为新建患者）')
      return null
    }
    return selectedCaseId.value
  }
  if (!caseForm.value.patient_name?.trim()) {
    ElMessage.error('新建患者请填写患者姓名')
    return null
  }
  return 'new'
}

// 统计数据（简化版）
const todayCases = computed(() => caseList.value.length)
const aiProcessed = computed(() => caseList.value.filter(c => c.status === '已上传').length)
const storageUsed = ref(68)
const completedCases = computed(() => caseList.value.filter(c => c.status === '已染色').length)

// 病例数量统计
const caseCount = ref(0)

const loadCases = async () => {
  try {
    const res = await listCases()
    const cases = res.data.cases || []
    caseCount.value = cases.length
    return cases
  } catch (e) {
    console.warn('加载病例列表失败:', e)
    return []
  }
}

// 从后端拉真实文件列表
const loadSlides = async () => {
  try {
    const res = await fetch('/api/slides')
    if (!res.ok) return
    const data = await res.json()
    caseList.value = (data.slides || []).map(s => ({
      file_id: s.file_id,
      patientName: '未关联',
      caseNo: '-',
      filename: s.filename || s.file_id,
      dimensions: s.dimensions ? `${s.dimensions[0]} × ${s.dimensions[1]}` : '-',
      level_count: s.level_count || 0,
      status: '已上传',
      operationTime: s.upload_time || '-'
    }))
    // 用病例详情补充患者信息
    try {
      const cases = await loadCases()
      for (const c of cases) {
        const detail = await fetch(`/api/cases/${c.case_id}`).then(r => r.json()).catch(() => null)
        if (!detail) continue
        for (const fid of detail.slides || []) {
          const row = caseList.value.find(x => x.file_id === fid)
          if (row) {
            row.patientName = detail.patient_name || '未命名'
            row.caseNo = detail.case_number || '-'
          }
        }
      }
    } catch (e) { /* 病例信息可选 */ }
  } catch (e) {
    console.warn('加载切片列表失败:', e)
  }
}

onMounted(async () => {
  // 加载已有患者列表（上传归属必填）
  try {
    const res = await listCases()
    existingCases.value = res.data.cases || []
  } catch (e) {
    console.warn('加载患者列表失败:', e)
  }
  loadSlides()
})

const filteredCases = computed(() => {
  if (!searchQuery.value) return caseList.value
  const query = searchQuery.value.toLowerCase()
  return caseList.value.filter(item => 
    item.filename.toLowerCase().includes(query) ||
    item.file_id.toLowerCase().includes(query)
  )
})

// 上传前校验
const beforeUpload = (file) => {
  const allowedTypes = ['.tif', '.tiff', '.svs', '.ndpi', '.scn', '.mrxs', '.jpg', '.jpeg', '.png']
  const fileExt = '.' + file.name.split('.').pop().toLowerCase()
  if (!allowedTypes.includes(fileExt)) {
    ElMessage.error('不支持的文件格式！')
    return false
  }
  return true
}

// 自定义上传逻辑
const customUpload = async (options) => {
  // 上传前必须明确归属患者
  const patientCheck = validatePatient()
  if (!patientCheck) return

  try {
    loading.value = true
    ElMessage.info('正在上传并处理文件，请稍候...')
    const res = await uploadFile(options.file)
    const fileId = res.data.file_id

    // 关联切片到患者档案（失败不影响切片本身）
    try {
      let caseId
      if (patientCheck === 'new') {
        if (sameNameCase.value) {
          // 已存在同名患者：直接归入其档案，不重复建档
          caseId = sameNameCase.value.case_id
          ElMessage.info(`已存在同名患者，切片归入「${sameNameCase.value.patient_name}」的档案`)
        } else {
          const payload = { ...caseForm.value }
          // 过滤空值
          Object.keys(payload).forEach(k => {
            if (payload[k] === '' || payload[k] === undefined) delete payload[k]
          })
          const caseRes = await createCase(payload)
          caseId = caseRes.data.case_id
        }
      } else {
        caseId = patientCheck
      }
      await addSlideToCase(caseId, fileId)
      // 刷新患者列表（切片数变化）
      listCases().then(r => { existingCases.value = r.data.cases || [] }).catch(() => {})
    } catch (e) {
      console.warn('病例关联失败（不影响切片）:', e)
      ElMessage.warning('患者关联失败，切片已正常上传，可稍后在病例管理中手动关联')
    }

    ElMessage.success('上传成功！正在跳转...')
    // 刷新列表
    await loadSlides()
    // 直接跳转查看器
    router.push(`/viewer/${fileId}`)
  } catch (e) {
    loading.value = false
    ElMessage.error(`上传失败：${e.response?.data?.detail || e.message}`)
  } finally {
    loading.value = false
  }
}

const handleUpload = () => {
  uploadRef.value.$el.click()
}

const viewFile = (fileId) => {
  router.push(`/viewer/${fileId}`)
}

const handleDeleteFile = async (fileId) => {
  try {
    await ElMessageBox.confirm(
      '确定要删除这个切片吗？',
      '提示',
      { type: 'warning' }
    )
    await deleteFile(fileId)
    await loadSlides()
    ElMessage.success('删除成功！')
  } catch (e) {
    if (e !== 'cancel') {
      ElMessage.error('删除失败')
    }
  }
}
</script>

<style scoped>
.home-container {
  background-color: #f5f7fa;
}

.sidebar {
  background: linear-gradient(180deg, #1a2035 0%, #252d44 100%);
  border-right: 1px solid rgba(255, 255, 255, 0.08);
}

.sidebar-header {
  padding: 20px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.logo {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #fff;
}

.logo-text {
  display: flex;
  flex-direction: column;
}

.logo-title {
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 1px;
}

.logo-subtitle {
  font-size: 10px;
  color: #6b7a90;
  margin-top: 2px;
}

.sidebar-menu {
  padding-top: 20px;
}

.main-header {
  background: #fff;
  padding: 0 30px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #e8ecf0;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.05);
}

.header-title h1 {
  font-size: 20px;
  font-weight: 600;
  color: #1a2035;
  margin: 0;
}

.header-subtitle {
  font-size: 13px;
  color: #8c98a8;
  margin: 4px 0 0 0;
}

.header-actions {
  display: flex;
  gap: 12px;
}

.main-content {
  padding: 24px;
  overflow-y: auto;
}

.dashboard {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 20px;
  margin-bottom: 24px;
}

.stat-card {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 20px;
  border-radius: 12px;
}

.stat-icon {
  width: 56px;
  height: 56px;
  border-radius: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  color: #fff;
}

.stat-icon.bg-blue {
  background: linear-gradient(135deg, #409eff 0%, #67b8ff 100%);
}

.stat-icon.bg-green {
  background: linear-gradient(135deg, #67c23a 0%, #85ce61 100%);
}

.stat-icon.bg-orange {
  background: linear-gradient(135deg, #e6a23c 0%, #f0c78a 100%);
}

.stat-icon.bg-purple {
  background: linear-gradient(135deg, #909399 0%, #b4b9bf 100%);
}

.stat-info {
  display: flex;
  flex-direction: column;
}

.stat-value {
  font-size: 28px;
  font-weight: 700;
  color: #1a2035;
}

.stat-label {
  font-size: 13px;
  color: #8c98a8;
  margin-top: 4px;
}

.upload-section {
  margin-bottom: 24px;
  border-radius: 12px;
}

.patient-section {
  padding: 14px 16px;
  margin-bottom: 16px;
  background: #f0f7ff;
  border: 1px solid #d4e7fc;
  border-radius: 8px;
}

.patient-section-title {
  font-size: 14px;
  font-weight: 600;
  color: #1a2035;
  margin-bottom: 10px;
}

.patient-picker {
  margin-top: 10px;
}

.same-name-hint {
  width: 100%;
  padding: 6px 10px;
  font-size: 13px;
  color: #b88230;
  background: #fdf6ec;
  border-radius: 4px;
}

.case-form {
  padding: 8px 12px;
  margin-bottom: 14px;
  background: #f8fafc;
  border-radius: 8px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.card-title {
  font-size: 15px;
  font-weight: 600;
  color: #1a2035;
}

.search-input {
  width: 220px;
}

.upload-area {
  border: 2px dashed #d9d9d9;
  border-radius: 8px;
  padding: 40px;
  text-align: center;
  transition: all 0.3s ease;
}

.upload-area:hover {
  border-color: #409eff;
  background-color: #f0f7ff;
}

.cases-table {
  border-radius: 12px;
}

.el-table {
  --el-table-header-text-color: #6b7a90;
  --el-table-row-hover-bg-color: #f5f7fa;
}
</style>