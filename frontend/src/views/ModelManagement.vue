<template>
  <SidebarLayout>
    <!-- 顶部操作栏 -->
    <div class="page-toolbar">
      <div class="toolbar-left">
        <el-input v-model="searchQuery" placeholder="搜索模型名称..." prefix-icon="el-icon-search" style="width: 240px;" clearable />
        <el-select v-model="filterCategory" placeholder="分类筛选" clearable style="width: 180px;" @change="loadModels">
          <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
        </el-select>
        <el-select v-model="filterStatus" placeholder="状态筛选" clearable style="width: 160px;" @change="loadModels">
          <el-option label="模拟中" value="模拟中" />
          <el-option label="可用" value="可用" />
          <el-option label="离线" value="离线" />
        </el-select>
      </div>
      <div class="toolbar-right">
        <el-button type="primary" icon="el-icon-plus" @click="showAddDialog = true">新增模型</el-button>
        <el-button icon="el-icon-upload2" @click="importModels">批量导入</el-button>
        <el-button icon="el-icon-refresh" @click="loadModels">刷新</el-button>
      </div>
    </div>

    <!-- 模型卡片网格 -->
    <div class="model-grid">
      <el-card 
        v-for="model in filteredModels" 
        :key="model.id" 
        class="model-card"
        shadow="hover"
      >
        <div class="model-header">
          <div class="model-icon" :class="model.status === '模拟中' ? 'bg-blue' : model.status === '离线' ? 'bg-gray' : 'bg-green'">
            <i :class="model.is_mock ? 'el-icon-cpu' : 'el-icon-connection'"></i>
          </div>
          <div class="model-status-badge" :class="model.status === '模拟中' ? 'mock' : model.status === '离线' ? 'offline' : 'online'">
            {{ model.status }}
          </div>
        </div>
        
        <div class="model-body">
          <h3 class="model-name">{{ model.name }}</h3>
          <div class="model-meta">
            <el-tag size="small" type="info">{{ model.category }}</el-tag>
            <span class="version">v{{ model.version }}</span>
          </div>
          <p class="model-desc">{{ model.description }}</p>
        </div>
        
        <div class="model-footer">
          <div class="params-preview">
            <span class="label">参数:</span>
            <span v-for="(v, k) in model.params" :key="k" class="param-tag">{{ v.label }}</span>
          </div>
          <div class="model-actions">
            <el-button size="small" type="text" icon="el-icon-edit" @click="editModel(model)">编辑</el-button>
            <el-button size="small" type="text" icon="el-icon-video-play" @click="testModel(model)">测试</el-button>
            <el-button size="small" type="text" icon="el-icon-delete" @click="deleteModel(model)">删除</el-button>
          </div>
        </div>
      </el-card>

      <!-- 新增卡片 -->
      <el-card class="model-card add-card" shadow="hover" @click="showAddDialog = true">
        <div class="add-icon">
          <i class="el-icon-plus"></i>
        </div>
        <span>新增模型</span>
      </el-card>
    </div>

    <!-- 新增/编辑对话框 -->
    <el-dialog v-model="showAddDialog" title="模型配置" width="600px">
      <el-form :model="editingModel" label-width="100px">
        <el-form-item label="模型名称">
          <el-input v-model="editingModel.name" placeholder="例如：模拟 HE 染色" />
        </el-form-item>
        <el-form-item label="所属分类">
          <el-input v-model="editingModel.category" placeholder="例如：H&E 染色" />
        </el-form-item>
        <el-form-item label="转换方向">
          <el-input v-model="editingModel.direction" placeholder="例如：虚拟染色" />
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="editingModel.status">
            <el-option label="可用" value="可用" />
            <el-option label="模拟中" value="模拟中" />
            <el-option label="离线" value="离线" />
          </el-select>
        </el-form-item>
        <el-form-item label="接口地址">
          <el-input v-model="editingModel.endpoint" placeholder="http://your-model-service/api/染he" />
        </el-form-item>
        <el-form-item label="模型描述">
          <el-input v-model="editingModel.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showAddDialog = false">取消</el-button>
        <el-button type="primary" @click="saveModel">保存</el-button>
      </template>
    </el-dialog>
  </SidebarLayout>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import SidebarLayout from '../components/SidebarLayout.vue'
import { getModels } from '../api/wsi'

const models = ref([])
const searchQuery = ref('')
const filterCategory = ref('')
const filterStatus = ref('')
const showAddDialog = ref(false)

const categories = computed(() => [...new Set(models.value.map(m => m.category))])

const filteredModels = computed(() => {
  return models.value.filter(m => {
    if (searchQuery.value && !m.name.toLowerCase().includes(searchQuery.value.toLowerCase())) return false
    if (filterCategory.value && m.category !== filterCategory.value) return false
    if (filterStatus.value && m.status !== filterStatus.value) return false
    return true
  })
})

const loadModels = async () => {
  try {
    const res = await getModels()
    models.value = res.data.models || []
  } catch (e) {
    console.error(e)
    // Mock 数据降级
    models.value = [
      { id: 'mock_he', name: '模拟 HE 染色', category: 'H&E 染色', status: '模拟中', is_mock: true, version: '1.0.0', description: '基于色彩映射模拟 Hematoxylin-Eosin 染色效果', params: { stain_intensity: { label: '染色强度' } } },
      { id: 'mock_pas', name: '模拟 PAS 染色', category: '糖类染色', status: '模拟中', is_mock: true, version: '1.0.0', description: 'Periodic Acid-Schiff 染色模拟', params: {} },
      { id: 'real_he', name: '真实 HE 染色模型', category: 'H&E 染色', status: '离线', is_mock: false, version: '2.0.0', description: '待接入的真实 AI 模型', params: {} }
    ]
  }
}

const editingModel = ref({})
const editModel = (m) => { editingModel.value = { ...m }; showAddDialog.value = true }
const saveModel = () => { ElMessage.success('保存成功（Mock）'); showAddDialog.value = false }
const deleteModel = async (m) => {
  await ElMessageBox.confirm(`确定删除模型「${m.name}」？`, '提示', { type: 'warning' })
  ElMessage.success('已删除（Mock）')
}
const testModel = (m) => ElMessage.info(`测试「${m.name}」...（Mock）`)
const importModels = () => ElMessage.info('批量导入（Mock）')

onMounted(() => loadModels())
</script>

<style scoped>
.page-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.toolbar-left {
  display: flex;
  gap: 12px;
}

.toolbar-right {
  display: flex;
  gap: 10px;
}

.model-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 20px;
}

.model-card {
  border-radius: 12px;
  transition: transform 0.2s;
  position: relative;
}

.model-card:hover {
  transform: translateY(-2px);
}

.model-card :deep(.el-card__body) {
  padding: 18px;
}

.model-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 12px;
}

.model-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  color: #fff;
}

.model-icon.bg-blue { background: linear-gradient(135deg, #409eff, #67b8ff); }
.model-icon.bg-green { background: linear-gradient(135deg, #67c23a, #85ce61); }
.model-icon.bg-gray { background: linear-gradient(135deg, #909399, #b4b9bf); }

.model-status-badge {
  font-size: 11px;
  padding: 3px 10px;
  border-radius: 12px;
  font-weight: 500;
}

.model-status-badge.mock { background: #ecf5ff; color: #409eff; }
.model-status-badge.online { background: #f0f9eb; color: #67c23a; }
.model-status-badge.offline { background: #f4f4f5; color: #909399; }

.model-body { margin-bottom: 14px; }

.model-name {
  font-size: 16px;
  font-weight: 600;
  color: #1a2035;
  margin: 0 0 8px 0;
}

.model-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}

.version { font-size: 12px; color: #909399; }

.model-desc {
  font-size: 12px;
  color: #606266;
  margin: 0;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.model-footer {
  border-top: 1px solid #ebeef5;
  padding-top: 12px;
}

.params-preview {
  font-size: 11px;
  color: #909399;
  margin-bottom: 8px;
}

.param-tag {
  display: inline-block;
  background: #f4f4f5;
  padding: 1px 6px;
  border-radius: 3px;
  margin-right: 4px;
  color: #606266;
}

.model-actions {
  display: flex;
  gap: 4px;
}

.add-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 200px;
  border: 2px dashed #d9d9d9;
  cursor: pointer;
  color: #909399;
  transition: all 0.2s;
}

.add-card:hover {
  border-color: #409eff;
  color: #409eff;
  background: #f0f7ff;
}

.add-icon {
  font-size: 36px;
  margin-bottom: 10px;
}
</style>
