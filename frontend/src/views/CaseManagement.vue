<template>
  <SidebarLayout>
    <div class="case-management-container">
    <!-- 顶部工具栏 -->
    <div class="toolbar">
      <div class="toolbar-left">
        <el-tag type="info">
          共 {{ cases.length }} 个病例
        </el-tag>
      </div>
      <div class="toolbar-right">
        <el-button @click="showCreateDialog = true" type="primary" icon="Plus">
          新建病例
        </el-button>
        <el-button @click="loadCases" icon="Refresh">刷新</el-button>
      </div>
    </div>

    <!-- 加载状态 -->
    <div
      v-if="loading"
      v-loading="true"
      class="loading-container"
      element-loading-text="加载病例列表中..."
    ></div>

    <!-- 病例列表 -->
    <div v-else-if="cases.length > 0" class="case-list">
      <el-card
        v-for="caseItem in cases"
        :key="caseItem.case_id"
        class="case-card"
        shadow="hover"
      >
        <div class="case-header">
          <div class="case-title">
            <h3>{{ caseItem.patient_name || '未命名患者' }}</h3>
            <el-tag v-if="caseItem.case_number" type="primary" size="small">
              {{ caseItem.case_number }}
            </el-tag>
          </div>
          <div class="case-actions">
            <el-button
              @click="viewCaseDetail(caseItem.case_id)"
              type="primary"
              size="small"
              text
            >
              查看详情
            </el-button>
            <el-button
              @click="editCase(caseItem)"
              type="warning"
              size="small"
              text
            >
              编辑
            </el-button>
          </div>
        </div>

        <div class="case-info">
          <div class="info-row">
            <span class="label">性别:</span>
            <span class="value">{{ caseItem.gender || '-' }}</span>
          </div>
          <div class="info-row">
            <span class="label">年龄:</span>
            <span class="value">{{ caseItem.age || '-' }}</span>
          </div>
          <div class="info-row">
            <span class="label">切片数:</span>
            <span class="value">{{ caseItem.slide_count }}</span>
          </div>
          <div class="info-row">
            <span class="label">创建时间:</span>
            <span class="value">{{ formatTime(caseItem.created_at) }}</span>
          </div>
        </div>
      </el-card>
    </div>

    <!-- 空状态 -->
    <div v-else class="empty-container">
      <el-empty description="暂无病例">
        <el-button @click="showCreateDialog = true" type="primary">创建第一个病例</el-button>
      </el-empty>
    </div>

    <!-- 创建/编辑病例对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      :title="editingCase ? '编辑病例' : '新建病例'"
      width="600px"
    >
      <el-form :model="caseForm" label-width="120px">
        <el-form-item label="患者姓名" required>
          <el-input v-model="caseForm.patient_name" placeholder="请输入患者姓名" />
        </el-form-item>

        <el-form-item label="病理号">
          <el-input v-model="caseForm.case_number" placeholder="请输入病理号" />
        </el-form-item>

        <el-form-item label="性别">
          <el-radio-group v-model="caseForm.gender">
            <el-radio label="男">男</el-radio>
            <el-radio label="女">女</el-radio>
            <el-radio label="未知">未知</el-radio>
          </el-radio-group>
        </el-form-item>

        <el-form-item label="年龄">
          <el-input-number
            v-model="caseForm.age"
            :min="0"
            :max="150"
            placeholder="请输入年龄"
          />
        </el-form-item>

        <el-form-item label="取材部位">
          <el-input v-model="caseForm.biopsy_site" placeholder="如：肝脏、肺部等" />
        </el-form-item>

        <el-form-item label="临床诊断">
          <el-input
            v-model="caseForm.clinical_diagnosis"
            type="textarea"
            :rows="3"
            placeholder="请输入临床诊断信息"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button @click="saveCase" type="primary" :loading="saving">
          {{ editingCase ? '保存' : '创建' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 病例详情对话框 -->
    <el-dialog
      v-model="showDetailDialog"
      title="病例详情"
      width="800px"
      @close="selectedCase = null"
    >
      <div v-if="selectedCase" class="case-detail">
        <!-- 基本信息 -->
        <el-descriptions title="基本信息" :column="2" border>
          <el-descriptions-item label="患者姓名">
            {{ selectedCase.patient_name || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="病理号">
            {{ selectedCase.case_number || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="性别">
            {{ selectedCase.gender || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="年龄">
            {{ selectedCase.age || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="取材部位" :span="2">
            {{ selectedCase.biopsy_site || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="临床诊断" :span="2">
            {{ selectedCase.clinical_diagnosis || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="创建时间" :span="2">
            {{ formatTime(selectedCase.created_at) }}
          </el-descriptions-item>
        </el-descriptions>

        <!-- 关联切片 -->
        <div class="slides-section">
          <div class="section-header">
            <h3>关联切片 ({{ selectedCase.slides_info?.length || 0 }})</h3>
            <el-button @click="showAddSlideDialog = true" type="primary" size="small">
              添加切片
            </el-button>
          </div>

          <div v-if="selectedCase.slides_info && selectedCase.slides_info.length > 0" class="slides-list">
            <el-card
              v-for="slide in selectedCase.slides_info"
              :key="slide.file_id"
              class="slide-item"
              shadow="hover"
            >
              <div class="slide-info">
                <div class="slide-name">{{ slide.filename }}</div>
                <div class="slide-meta">
                  <span>尺寸: {{ slide.dimensions[0] }} × {{ slide.dimensions[1] }}</span>
                  <span>层级: {{ slide.level_count }}</span>
                </div>
              </div>
              <div class="slide-actions">
                <el-button
                  @click="viewSlide(slide.file_id)"
                  type="primary"
                  size="small"
                  text
                >
                  查看
                </el-button>
              </div>
            </el-card>
          </div>

          <el-empty v-else description="暂无关联切片" />
        </div>

        <!-- 染色历史统计 -->
        <div class="stats-section">
          <el-statistic title="染色历史记录" :value="selectedCase.stain_history_count || 0" />
        </div>
      </div>

      <div v-else class="loading-detail" v-loading="true" element-loading-text="加载中..."></div>
    </el-dialog>

    <!-- 添加切片对话框 -->
    <el-dialog
      v-model="showAddSlideDialog"
      title="添加切片到病例"
      width="500px"
    >
      <el-form label-width="100px">
        <el-form-item label="选择切片">
          <el-select
            v-model="selectedSlideId"
            placeholder="请选择切片"
            style="width: 100%;"
            filterable
          >
            <el-option
              v-for="slide in availableSlides"
              :key="slide.file_id"
              :label="slide.filename"
              :value="slide.file_id"
            />
          </el-select>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showAddSlideDialog = false">取消</el-button>
        <el-button
          @click="addSlideToCase"
          type="primary"
          :loading="addingSlide"
          :disabled="!selectedSlideId"
        >
          添加
        </el-button>
      </template>
    </el-dialog>
    </div>
  </SidebarLayout>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import SidebarLayout from '../components/SidebarLayout.vue'
import {
  listCases,
  createCase,
  getCaseDetail,
  addSlideToCase as addSlideAPI,
  listSlides
} from '../api/wsi'

const router = useRouter()

const loading = ref(false)
const saving = ref(false)
const addingSlide = ref(false)

const cases = ref([])
const selectedCase = ref(null)
const editingCase = ref(null)
const availableSlides = ref([])
const selectedSlideId = ref('')

const showCreateDialog = ref(false)
const showDetailDialog = ref(false)
const showAddSlideDialog = ref(false)

// 病例表单
const caseForm = ref({
  patient_name: '',
  case_number: '',
  gender: '',
  age: null,
  biopsy_site: '',
  clinical_diagnosis: ''
})

// 加载病例列表
const loadCases = async () => {
  loading.value = true
  try {
    const res = await listCases()
    cases.value = res.data.cases || []
  } catch (error) {
    console.error('加载病例列表失败:', error)
    ElMessage.error('加载病例列表失败')
  } finally {
    loading.value = false
  }
}

// 保存病例
const saveCase = async () => {
  if (!caseForm.value.patient_name) {
    ElMessage.warning('请输入患者姓名')
    return
  }

  saving.value = true
  try {
    await createCase(caseForm.value)
    ElMessage.success(editingCase.value ? '保存成功' : '创建成功')
    showCreateDialog.value = false
    resetForm()
    await loadCases()
  } catch (error) {
    console.error('保存病例失败:', error)
    ElMessage.error('保存病例失败')
  } finally {
    saving.value = false
  }
}

// 查看病例详情
const viewCaseDetail = async (caseId) => {
  try {
    const res = await getCaseDetail(caseId)
    selectedCase.value = res.data
    showDetailDialog.value = true
  } catch (error) {
    console.error('加载病例详情失败:', error)
    ElMessage.error('加载病例详情失败')
  }
}

// 编辑病例
const editCase = (caseItem) => {
  editingCase.value = caseItem
  caseForm.value = {
    patient_name: caseItem.patient_name || '',
    case_number: caseItem.case_number || '',
    gender: caseItem.gender || '',
    age: caseItem.age || null,
    biopsy_site: caseItem.biopsy_site || '',
    clinical_diagnosis: caseItem.clinical_diagnosis || ''
  }
  showCreateDialog.value = true
}

// 加载可用切片
const loadAvailableSlides = async () => {
  try {
    const res = await listSlides()
    availableSlides.value = res.data.slides || []
  } catch (error) {
    console.error('加载切片列表失败:', error)
  }
}

// 添加切片到病例
const addSlideToCase = async () => {
  if (!selectedSlideId.value || !selectedCase.value) return

  addingSlide.value = true
  try {
    await addSlideAPI(selectedCase.value.case_id, selectedSlideId.value)
    ElMessage.success('切片已添加到病例')
    showAddSlideDialog.value = false
    selectedSlideId.value = ''

    // 重新加载病例详情
    await viewCaseDetail(selectedCase.value.case_id)
  } catch (error) {
    console.error('添加切片失败:', error)
    ElMessage.error('添加切片失败')
  } finally {
    addingSlide.value = false
  }
}

// 查看切片
const viewSlide = (fileId) => {
  router.push(`/viewer/${fileId}`)
}

// 重置表单
const resetForm = () => {
  caseForm.value = {
    patient_name: '',
    case_number: '',
    gender: '',
    age: null,
    biopsy_site: '',
    clinical_diagnosis: ''
  }
  editingCase.value = null
}

// 格式化时间
const formatTime = (timestamp) => {
  if (!timestamp) return '-'
  const date = new Date(timestamp * 1000)
  return date.toLocaleString('zh-CN')
}

onMounted(() => {
  loadCases()
  loadAvailableSlides()
})
</script>

<style scoped>
.case-management-container {
  display: flex;
  flex-direction: column;
  min-height: 100%;
}

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  margin-bottom: 16px;
  background-color: white;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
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
  min-height: 300px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.case-list {
  padding: 4px;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(400px, 1fr));
  gap: 20px;
  align-content: start;
}

.case-card {
  transition: all 0.3s ease;
}

.case-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12);
}

.case-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 16px;
}

.case-title {
  display: flex;
  align-items: center;
  gap: 12px;
}

.case-title h3 {
  margin: 0;
  font-size: 18px;
  color: #303133;
}

.case-actions {
  display: flex;
  gap: 8px;
}

.case-info {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
}

.info-row {
  display: flex;
  justify-content: space-between;
  padding: 8px;
  background-color: #f5f7fa;
  border-radius: 4px;
}

.info-row .label {
  color: #909399;
  font-size: 14px;
}

.info-row .value {
  color: #303133;
  font-weight: 500;
}

.case-detail {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.slides-section {
  margin-top: 24px;
}

.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.section-header h3 {
  margin: 0;
  font-size: 16px;
  color: #303133;
}

.slides-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.slide-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.slide-info {
  flex: 1;
}

.slide-name {
  font-weight: 600;
  color: #303133;
  margin-bottom: 4px;
}

.slide-meta {
  display: flex;
  gap: 16px;
  font-size: 13px;
  color: #909399;
}

.slide-actions {
  flex-shrink: 0;
}

.stats-section {
  margin-top: 24px;
  padding: 20px;
  background-color: #f5f7fa;
  border-radius: 8px;
}

.loading-detail {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 200px;
}
</style>
