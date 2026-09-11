<template>
  <SidebarLayout>
    <div class="page-toolbar">
      <div class="toolbar-left">
        <el-input v-model="searchQuery" placeholder="搜索文件名..." prefix-icon="el-icon-search" style="width: 240px;" clearable @keyup.enter="loadHistory" />
        <el-select v-model="filterExt" placeholder="格式筛选" clearable style="width: 160px;" @change="loadHistory">
          <el-option label="WSI 格式" value="wsi" />
          <el-option label="普通图片" value="image" />
        </el-select>
      </div>
      <div class="toolbar-right">
        <span class="total-info">共 <b>{{ total }}</b> 个文件</span>
        <el-button icon="el-icon-refresh" @click="loadHistory">刷新</el-button>
      </div>
    </div>

    <el-table :data="historyList" stripe border style="width: 100%;" :loading="loading">
      <el-table-column label="缩略图" width="100">
        <template #default="scope">
          <el-image
            v-if="scope.row.overview_url"
            :src="scope.row.overview_url"
            style="width: 70px; height: 50px; border-radius: 4px;"
            fit="cover"
            :preview-src-list="[scope.row.overview_url]"
            preview-teleported
          />
          <div v-else class="no-preview">
            <i class="el-icon-picture-outline"></i>
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="filename" label="文件名" min-width="220">
        <template #default="scope">
          <div class="filename-cell">
            <i class="el-icon-document"></i>
            <span>{{ scope.row.filename }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="格式" width="120">
        <template #default="scope">
          <el-tag :type="getExtType(scope.row.filename)" size="small">
            {{ getExt(scope.row.filename).toUpperCase() }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="分辨率" width="160">
        <template #default="scope">
          {{ scope.row.dimensions[0] }} × {{ scope.row.dimensions[1] }}
        </template>
      </el-table-column>
      <el-table-column label="层级" prop="level_count" width="80" />
      <el-table-column label="文件大小" width="110">
        <template #default="scope">
          {{ scope.row.file_size_mb || '-' }} MB
        </template>
      </el-table-column>
      <el-table-column label="染色任务" width="110">
        <template #default="scope">
          <el-tag v-if="scope.row.stain_task_count > 0" type="success" size="small">
            {{ scope.row.stain_task_count }} 次
          </el-tag>
          <span v-else class="text-muted">-</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="200" fixed="right">
        <template #default="scope">
          <el-button type="primary" size="small" icon="el-icon-view" @click="openInViewer(scope.row.file_id)">
            查看
          </el-button>
          <el-button type="success" size="small" icon="el-icon-cpu" @click="quickStain(scope.row)">
            染色
          </el-button>
          <el-button size="small" icon="el-icon-download" @click="downloadFile(scope.row)">
            下载
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 快捷染色对话框 -->
    <el-dialog v-model="stainDialog.visible" title="快捷 AI 染色" width="500px">
      <div class="stain-info">
        <p><b>文件:</b> {{ stainDialog.file?.filename }}</p>
        <p><b>分辨率:</b> {{ stainDialog.file?.dimensions?.join(' × ') }}</p>
      </div>
      <el-divider content-position="left">选择模型</el-divider>
      <div class="model-select-list">
        <div 
          v-for="m in mockModels" 
          :key="m.id"
          class="model-select-item"
          :class="{ active: stainDialog.modelId === m.id }"
          @click="stainDialog.modelId = m.id"
        >
          <el-icon :size="18"><component :is="m.is_mock ? 'Cpu' : 'Connection'" /></el-icon>
          <span>{{ m.name }}</span>
          <el-tag size="small" :type="m.status === '模拟中' ? 'info' : m.status === '可用' ? 'success' : 'info'">
            {{ m.status }}
          </el-tag>
        </div>
      </div>
      <template #footer>
        <el-button @click="stainDialog.visible = false">取消</el-button>
        <el-button type="primary" @click="submitStainTask" :loading="stainDialog.submitting">
          开始染色
        </el-button>
      </template>
    </el-dialog>
  </SidebarLayout>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import SidebarLayout from '../components/SidebarLayout.vue'
import { getHistory, getModels, createStainTask } from '../api/wsi'

const router = useRouter()
const loading = ref(false)
const total = ref(0)
const historyList = ref([])
const searchQuery = ref('')
const filterExt = ref('')
const mockModels = ref([])

const stainDialog = ref({
  visible: false,
  file: null,
  modelId: 'mock_he',
  submitting: false
})

const loadHistory = async () => {
  loading.value = true
  try {
    const res = await getHistory()
    historyList.value = res.data.slides || []
    total.value = res.data.total || 0
  } catch (e) {
    console.error(e)
    ElMessage.warning('后端连接失败，显示 Mock 数据')
    historyList.value = [
      { file_id: '34c8c8ce', filename: 'CMU-1.tiff', dimensions: [46000, 32914], level_count: 9, file_size_mb: 320, stain_task_count: 2, overview_url: '/api/overview?file_id=34c8c8ce' },
      { file_id: '4aabf813', filename: 'Result-M25-16444-TTF1-20X.svs', dimensions: [113909, 78893], level_count: 4, file_size_mb: 850, stain_task_count: 1, overview_url: '/api/overview?file_id=4aabf813' }
    ]
    total.value = 2
  }
  loading.value = false
}

const loadModels = async () => {
  try {
    const res = await getModels()
    mockModels.value = res.data.models || []
  } catch (e) {
    mockModels.value = [
      { id: 'mock_he', name: '模拟 HE 染色', status: '模拟中', is_mock: true },
      { id: 'mock_pas', name: '模拟 PAS 染色', status: '模拟中', is_mock: true },
      { id: 'mock_masson', name: '模拟 Masson 染色', status: '模拟中', is_mock: true }
    ]
  }
}

const getExt = (name) => {
  const idx = name.lastIndexOf('.')
  return idx > -1 ? name.substring(idx + 1) : ''
}

const getExtType = (name) => {
  const ext = getExt(name).toLowerCase()
  if (['svs', 'ndpi', 'mrxs'].includes(ext)) return 'primary'
  if (['tif', 'tiff'].includes(ext)) return 'success'
  return 'info'
}

const openInViewer = (fileId) => router.push(`/viewer/${fileId}`)
const downloadFile = (row) => ElMessage.info(`下载 ${row.filename}（Mock）`)

const quickStain = (row) => {
  stainDialog.value.file = row
  stainDialog.value.visible = true
}

const submitStainTask = async () => {
  if (!stainDialog.value.modelId) return
  stainDialog.value.submitting = true
  try {
    const res = await createStainTask({
      file_id: stainDialog.value.file.file_id,
      model_id: stainDialog.value.modelId,
      params: {}
    })
    ElMessage.success('任务已创建！')
    stainDialog.value.visible = false
    router.push('/tasks')
  } catch (e) {
    ElMessage.error('创建任务失败')
  }
  stainDialog.value.submitting = false
}

onMounted(() => {
  loadHistory()
  loadModels()
})
</script>

<style scoped>
.page-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.toolbar-left { display: flex; gap: 12px; }
.toolbar-right { display: flex; gap: 10px; }
.total-info { font-size: 13px; color: #606266; }
.total-info b { color: #409eff; font-size: 16px; margin: 0 3px; }

.filename-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.no-preview {
  width: 70px;
  height: 50px;
  background: #f4f4f5;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #c0c4cc;
  font-size: 20px;
}

.text-muted { color: #c0c4cc; }

.stain-info { background: #f5f7fa; padding: 12px; border-radius: 6px; margin-bottom: 12px; }
.stain-info p { margin: 4px 0; font-size: 13px; color: #606266; }

.model-select-list { display: flex; flex-direction: column; gap: 8px; }
.model-select-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border: 2px solid #ebeef5;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
}
.model-select-item:hover { border-color: #409eff; background: #f5f7fa; }
.model-select-item.active { border-color: #409eff; background: #ecf5ff; }
.model-select-item span { flex: 1; font-size: 14px; }
</style>
