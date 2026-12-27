import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 300000
})

// ========== 已有接口 ==========
export const uploadFile = (file) => {
  const formData = new FormData()
  formData.append('file', file)
  return api.post('/upload', formData)
}

export const getSlideInfo = (fileId) => api.get('/slide-info', { params: { file_id: fileId } })
export const getOverviewUrl = (fileId) => `/api/overview?file_id=${fileId}`
export const getDZIUrl = (fileId) => `/api/slide/${fileId}.dzi`
export const deleteFile = (fileId) => api.delete(`/slide/${fileId}`)
export const getSlideDownloadUrl = (fileId) => `/api/slides/${encodeURIComponent(fileId)}/download`

// ========== 【新增】模型管理接口 ==========
export const getModels = () => api.get('/models')
export const getModel = (modelId) => api.get(`/models/${modelId}`)

// ========== 【新增】历史图像库接口 ==========
export const getHistory = (params = {}) => api.get('/history', { params })

// ========== 【新增】ROI 裁切接口 ==========
export const cropRoi = (data) => api.post('/roi/crop', data)
export const getRoiImageUrl = (roiId) => `/api/roi/image?roi_id=${roiId}`

// ========== 【新增】AI 染色任务接口 ==========
export const createStainTask = (data) => api.post('/stain/task', data)
export const getStainTask = (taskId) => api.get(`/stain/task/${taskId}`)
export const listStainTasks = (status) => api.get('/stain/tasks', { params: status ? { status } : {} })
export const cancelStainTask = (taskId) => api.delete(`/stain/task/${taskId}`)
export const getStainResultUrl = (taskId) => `/api/stain/result?task_id=${taskId}`
export const compareStainResults = (taskIds) => api.post('/stain/compare', taskIds)

// ========== 【新增】染色方向接口 ==========
export const getStainDirections = () => api.get('/stain-directions')

// ========== 【新增】Patch 裁切接口 ==========
export const cropGrid = (fileId, data) => api.post(`/slides/${fileId}/crop-grid`, data)
export const getCropJobStatus = (jobId) => api.get(`/crop-grid/${jobId}/status`)
export const cropRoiNormalized = (fileId, data) => api.post(`/slides/${fileId}/crop-roi`, data)
export const listPatches = (slideId) => api.get('/patches', { params: slideId ? { slide_id: slideId } : {} })
export const getPatchThumbUrl = (patchId) => `/api/patches/${patchId}/thumb`
export const getPatchImageUrl = (patchId) => `/api/patches/${encodeURIComponent(patchId)}/image`
export const deletePatch = (patchId) => api.delete(`/patches/${patchId}`)

// ========== 【新增】批量染色任务接口 ==========
export const createBatchStainTask = (data) => api.post('/stain/batch-task', data)
export const listBatchTasks = (status, patchId) => api.get('/stain/batch-tasks', { params: { ...(status ? { status } : {}), ...(patchId ? { patch_id: patchId } : {}) } })
export const deleteBatchTask = (taskId) => api.delete(`/stain/batch-tasks/${taskId}`)
export const getBatchTaskStatus = (taskId) => api.get(`/stain/tasks/${taskId}`)
export const retryBatchTask = (taskId) => api.post(`/stain/tasks/${taskId}/retry`)
export const getBatchTaskPatchResults = (taskId, patchId) => api.get(`/stain/tasks/${taskId}/patch/${patchId}`)
export const getPatchComparisons = (taskId, params, signal) =>
  api.get(`/stain/tasks/${encodeURIComponent(taskId)}/patch-comparisons`, { params, signal })
export const getBatchStainResultUrl = (taskId, patchId, modelId) =>
  `/api/stain/batch-result?task_id=${taskId}&patch_id=${patchId}&model_id=${modelId}`

// ========== 【新增】拼回大图接口 ==========
export const getAssembledBlockUrl = (taskId, modelId, viewX, viewY, zoom, windowW, windowH) =>
  `/api/stain/assembled-block?task_id=${taskId}&model_id=${modelId}&view_x=${viewX}&view_y=${viewY}&zoom=${zoom}&window_w=${windowW}&window_h=${windowH}`

// ========== 【新增】医生诊断批注接口 ==========
export const createEvaluation = (data) => api.post('/stain/evaluation', data)
export const listEvaluations = (taskId) => api.get('/stain/evaluations', { params: taskId ? { task_id: taskId } : {} })
export const getSlideHistory = (fileId) => api.get(`/slides/${fileId}/history`)

// ========== 【新增】病例管理接口 ==========
export const createCase = (data) => api.post('/cases', data)
export const updateCase = (caseId, data) => api.put(`/cases/${caseId}`, data)
export const deleteCase = (caseId) => api.delete(`/cases/${caseId}`)
export const addSlideToCase = (caseId, fileId) => api.post(`/cases/${caseId}/slides`, { file_id: fileId })
export const listCases = () => api.get('/cases')
export const getCaseDetail = (caseId) => api.get(`/cases/${caseId}`)

// ========== 【新增】切片列表接口 ==========
export const listSlides = () => api.get('/slides')
export const reloadSlides = () => api.post('/reload')

export default api
