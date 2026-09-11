<template>
  <el-container class="app-layout" style="height: 100vh;">
    <!-- 左侧导航 -->
    <el-aside width="220px" class="sidebar">
      <div class="sidebar-header">
        <div class="logo">
          <i class="el-icon-microscope"></i>
          <div class="logo-text">
            <span class="logo-title">AI 虚拟染色系统</span>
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
        router
      >
        <el-menu-item index="/">
          <i class="el-icon-layout"></i>
          <span>工作台</span>
        </el-menu-item>
        <el-menu-item index="/history">
          <i class="el-icon-folder-opened"></i>
          <span>历史图像库</span>
        </el-menu-item>
        <el-menu-item index="/models">
          <i class="el-icon-cpu"></i>
          <span>模型管理</span>
        </el-menu-item>
        <el-menu-item index="/tasks">
          <i class="el-icon-s-order"></i>
          <span>任务中心</span>
        </el-menu-item>
        <el-menu-item index="/compare">
          <i class="el-icon-picture-outline-round"></i>
          <span>结果对比</span>
        </el-menu-item>
        <el-menu-item index="/cases">
          <i class="el-icon-notebook-2"></i>
          <span>病例管理</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <!-- 主内容区 -->
    <el-container>
      <el-header class="main-header">
        <div class="header-title">
          <h1>{{ title }}</h1>
          <p class="header-subtitle">{{ subtitle }}</p>
        </div>
      </el-header>
      <el-main class="main-content">
        <slot></slot>
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()

const activeMenu = computed(() => {
  const path = route.path
  if (path.startsWith('/viewer')) return '/'
  return path
})

const title = computed(() => {
  const map = {
    '/': '工作台',
    '/history': '历史图像库',
    '/models': '模型管理中心',
    '/tasks': '任务中心',
    '/compare': '结果对比',
    '/cases': '病例管理'
  }
  return map[route.path] || 'AI 虚拟染色系统'
})

const subtitle = computed(() => {
  const map = {
    '/': '欢迎使用病理图像 AI 虚拟染色分析系统',
    '/history': '浏览和管理所有已归档的病理图像',
    '/models': '管理 AI 染色模型，支持 Mock 模拟与真实模型接入',
    '/tasks': '查看和管理所有 AI 染色处理任务',
    '/compare': '多模型结果对比，评估不同模型效果',
    '/cases': '管理病例与患者信息'
  }
  return map[route.path] || ''
})
</script>

<style scoped>
.app-layout {
  background-color: #f5f7fa;
}

.sidebar {
  background: linear-gradient(180deg, #1a2035 0%, #252d44 100%);
  border-right: 1px solid rgba(255, 255, 255, 0.08);
  overflow-y: auto;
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

.logo i {
  font-size: 32px;
  color: #67b8ff;
}

.logo-text {
  display: flex;
  flex-direction: column;
}

.logo-title {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.5px;
}

.logo-subtitle {
  font-size: 11px;
  color: #6b7a90;
  margin-top: 2px;
}

.sidebar-menu {
  padding-top: 16px;
  border-right: none !important;
}

.sidebar-menu .el-menu-item {
  height: 48px;
  line-height: 48px;
  margin: 2px 8px;
  border-radius: 6px;
  font-size: 14px;
}

.sidebar-menu .el-menu-item:hover {
  background-color: rgba(255, 255, 255, 0.08) !important;
}

.sidebar-menu .el-menu-item.is-active {
  background: linear-gradient(90deg, #409eff 0%, #5aafff 100%) !important;
  color: #fff !important;
}

.main-header {
  background: #fff;
  padding: 0 30px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #e8ecf0;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.05);
  height: 72px;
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

.main-content {
  padding: 24px;
  overflow-y: auto;
  background-color: #f5f7fa;
}
</style>
