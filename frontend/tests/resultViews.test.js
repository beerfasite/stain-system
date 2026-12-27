// Exercise actual <script setup> state with Vue's renderer, without a browser or model data.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import * as stainUtils from '../src/utils/stain.js'
import * as workflows from '../src/utils/workflows.js'

const renderer = Vue.createRenderer({
  createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
  insert() {}, remove() {}, setText() {}, setElementText() {}, patchProp() {},
  parentNode: () => null, nextSibling: () => null
})
const flush = async () => { await Vue.nextTick(); await new Promise(resolve => setImmediate(resolve)); await Vue.nextTick() }
const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const task = (id, status = 'completed') => ({ task_id: id, status, model_ids: ['model'], model_names: ['模型'], patch_ids: ['patch'], stain_direction: 'CK' })
const mountScript = (t, path, mocks, props = {}, globals = {}) => {
  const { descriptor } = parse(readFileSync(new URL(`../src/${path}`, import.meta.url), 'utf8'))
  const script = compileScript(descriptor, { id: path })
  const bindings = { ...Vue, ...stainUtils, ...workflows, ...mocks, ...globals }
  const names = [...new Set([...Object.keys(script.imports), ...Object.keys(globals)])]
  const source = script.content.replace(/^import[\s\S]*?from ['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const component = new Function(...names, source)(...names.map(name => bindings[name] ?? {}))
  component.render = () => null
  const vnode = Vue.createVNode(component, props)
  const root = {}
  renderer.render(vnode, root)
  t.after(() => renderer.render(null, root))
  return vnode.component.setupState
}
const detailMocks = (route, overrides = {}) => ({
  useRoute: () => route, useRouter: () => ({ back() {} }),
  ElMessage: { error() {}, success() {}, warning() {} },
  listPatches: async () => ({ data: { patches: [{ patch_id: 'patch' }] } }),
  listBatchTasks: async () => ({ data: { tasks: [task('failed-task', 'failed')] } }),
  listEvaluations: async () => ({ data: { evaluations: [] } }),
  getBatchTaskPatchResults: async () => ({ data: { results: [{ model_id: 'model', status: 'missing', stained_image_url: null }] } }),
  ...overrides
})

test('Patch detail retains failed tasks and missing results from the selected task', async t => {
  const route = { params: { patchId: 'patch' }, query: { taskId: 'failed-task' } }
  const state = mountScript(t, 'views/PatchDetail.vue', detailMocks(route))
  await flush()
  assert.equal(state.selectedTaskId, 'failed-task')
  assert.equal(state.results[0].status, 'missing')
  assert.equal(state.results[0].stained_image_url, null)
  assert.equal(state.loading, false)
})

test('Patch detail discards an old response after the user selects another task', async t => {
  const old = deferred()
  const route = { params: { patchId: 'patch' }, query: { taskId: 'old' } }
  const state = mountScript(t, 'views/PatchDetail.vue', detailMocks(route, {
    listBatchTasks: async () => ({ data: { tasks: [task('old'), task('new')] } }),
    getBatchTaskPatchResults: id => id === 'old' ? old.promise : Promise.resolve({ data: { results: [{ model_id: 'new-model', status: 'done', stained_image_url: '/new.jpg' }] } })
  }))
  await flush()
  state.selectedTaskId = 'new'
  await state.loadTaskResults()
  old.resolve({ data: { results: [{ model_id: 'old-model', status: 'done', stained_image_url: '/old.jpg' }] } })
  await flush()
  assert.equal(state.results[0].model_id, 'new-model')
  assert.equal(state.results[0].stained_image_url, '/new.jpg')
})

test('Patch detail follows taskId query changes and reloads the matching results and evaluations', async t => {
  const route = Vue.reactive({ params: { patchId: 'patch' }, query: { taskId: 'first' } })
  const state = mountScript(t, 'views/PatchDetail.vue', detailMocks(route, {
    listBatchTasks: async () => ({ data: { tasks: [task('first'), task('second')] } }),
    getBatchTaskPatchResults: async id => ({ data: { results: [{ model_id: id, status: 'done', stained_image_url: `/${id}.jpg` }] } }),
    listEvaluations: async id => ({ data: { evaluations: [{ patch_id: 'patch', model_id: id, is_best: true }] } })
  }))
  await flush()
  route.query.taskId = 'second'
  await flush()
  assert.equal(state.selectedTaskId, 'second')
  assert.equal(state.results[0].stained_image_url, '/second.jpg')
  assert.equal(state.bestModelId, 'second')
})

test('Gallery cancels old requests and does not replace the new model with late data', async t => {
  const requests = []
  const state = mountScript(t, 'components/PatchComparisonGallery.vue', {
    getPatchComparisons: (taskId, params, signal) => {
      const request = { ...deferred(), params, signal }; requests.push(request); return request.promise
    }
  }, { task: { ...task('gallery'), model_ids: ['first', 'second'] } })
  state.modelId = 'second'
  await Vue.nextTick()
  assert.equal(requests.length, 2)
  assert.equal(requests[0].signal.aborted, true)
  requests[1].resolve({ data: { total: 1, patches: [{ patch_id: 'new-result' }] } })
  await flush()
  requests[0].resolve({ data: { total: 1, patches: [{ patch_id: 'old-result' }] } })
  await flush()
  assert.equal(state.rows[0].patch_id, 'new-result')
  assert.equal(state.loading, false)
})

test('Result compare follows taskId query changes without remounting', async t => {
  const route = Vue.reactive({ query: { taskId: 'first' } })
  const state = mountScript(t, 'views/ResultCompare.vue', {
    useRoute: () => route,
    useRouter: () => ({ replace: ({ query }) => { route.query = query } }),
    listBatchTasks: async () => ({ data: { tasks: [task('first'), task('second')] } }),
    ElMessage: { error() {} }
  })
  await flush()
  assert.equal(state.selectedTaskId, 'first')
  route.query.taskId = 'second'
  await flush()
  assert.equal(state.selectedTaskId, 'second')
  assert.equal(state.selectedTask.task_id, 'second')
})

test('Validation error arrays become readable text rather than an object in the alert', () => {
  assert.equal(stainUtils.apiErrorMessage({ response: { data: { detail: [{ msg: '查询长度超限' }, { msg: '页码无效' }] } } }), '查询长度超限；页码无效')
  assert.equal(stainUtils.apiErrorMessage({ response: { data: { detail: { unknown: true } } } }, '加载失败'), '加载失败')
})

const taskCenterMocks = overrides => ({
  useRouter: () => ({ push() {} }),
  ElMessage: { error() {}, success() {}, info() {} },
  listBatchTasks: async () => ({ data: { tasks: [] } }),
  ...overrides
})

test('Task center keeps polling while completed tasks are filtered and discovers newly completed work', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  let calls = 0
  const state = mountScript(t, 'views/TaskCenter.vue', taskCenterMocks({
    listBatchTasks: async (...args) => {
      assert.deepEqual(args, [])
      calls++
      return { data: { tasks: [task('work', calls === 1 ? 'running' : 'completed')] } }
    }
  }))
  await flush()
  state.filterStatus = 'completed'
  assert.equal(state.taskList.length, 0)
  t.mock.timers.tick(2000)
  await flush()
  assert.equal(calls, 2)
  assert.equal(state.total, 1)
  assert.equal(state.taskList[0].task_id, 'work')
  state.filterStatus = 'failed'
  assert.equal(state.total, 0)
})

test('Task center ignores stale refreshes and does not pile up polling while a request is slow', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  const requests = []
  const state = mountScript(t, 'views/TaskCenter.vue', taskCenterMocks({
    listBatchTasks: () => { const request = deferred(); requests.push(request); return request.promise }
  }))
  t.mock.timers.tick(6000)
  assert.equal(requests.length, 1)
  const latest = state.loadTasks()
  requests[1].resolve({ data: { tasks: [task('latest', 'failed')] } })
  await latest
  requests[0].resolve({ data: { tasks: [task('stale')] } })
  await flush()
  assert.equal(state.taskList[0].task_id, 'latest')
  assert.equal(state.loading, false)
})

test('Task center preserves visible data and reports a refresh error', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  let fail = false
  const state = mountScript(t, 'views/TaskCenter.vue', taskCenterMocks({
    listBatchTasks: async () => {
      if (fail) throw { response: { data: { detail: '服务不可达' } } }
      return { data: { tasks: [task('saved')] } }
    }
  }))
  await flush()
  fail = true
  await state.loadTasks()
  assert.equal(state.taskList[0].task_id, 'saved')
  assert.match(state.loadError, /服务不可达/)
  assert.equal(state.loading, false)
})

test('A retry completed after leaving task center cannot start a refresh or revive polling', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  const cleanup = []
  const retry = deferred()
  let calls = 0
  const state = mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/TaskCenter.vue', taskCenterMocks({
    listBatchTasks: async () => { calls++; return { data: { tasks: [task('retry', 'failed')] } } },
    retryBatchTask: () => retry.promise
  }))
  await flush()
  const pending = state.retryFailed(state.taskList[0])
  cleanup[0]()
  retry.resolve({ data: { retried: 1 } })
  await pending
  t.mock.timers.tick(10000)
  await flush()
  assert.equal(calls, 1)
})

const caseMocks = overrides => ({
  useRouter: () => ({ push() {} }),
  ElMessage: { error() {}, success() {}, warning() {} },
  listCases: async () => ({ data: { cases: [] } }),
  listSlides: async () => ({ data: { slides: [] } }),
  ...overrides
})

test('Case detail keeps the latest patient and a late response cannot reopen a closed dialog', async t => {
  const requests = {}
  const state = mountScript(t, 'views/CaseManagement.vue', caseMocks({
    getCaseDetail: id => { requests[id] = deferred(); return requests[id].promise }
  }))
  const first = state.viewCaseDetail('first')
  const second = state.viewCaseDetail('second')
  requests.second.resolve({ data: { case_id: 'second', patient_name: '患者乙' } })
  await second
  requests.first.resolve({ data: { case_id: 'first', patient_name: '患者甲' } })
  await first
  assert.equal(state.selectedCase.case_id, 'second')
  const closed = state.viewCaseDetail('closed')
  state.showDetailDialog = false
  state.closeCaseDetail()
  requests.closed.resolve({ data: { case_id: 'closed' } })
  await closed
  assert.equal(state.selectedCase, null)
  assert.equal(state.showDetailDialog, false)
})

test('Editing another patient or opening create invalidates earlier patient data', async t => {
  const requests = {}
  const state = mountScript(t, 'views/CaseManagement.vue', caseMocks({
    getCaseDetail: id => { requests[id] = deferred(); return requests[id].promise }
  }))
  const first = state.editCase({ case_id: 'first' })
  const second = state.editCase({ case_id: 'second' })
  requests.second.resolve({ data: { case_id: 'second', patient_name: '患者乙' } })
  await second
  requests.first.resolve({ data: { case_id: 'first', patient_name: '患者甲' } })
  await first
  assert.equal(state.editingCase.case_id, 'second')
  assert.equal(state.caseForm.patient_name, '患者乙')
  const previous = state.editCase({ case_id: 'previous' })
  state.openCreateDialog()
  requests.previous.resolve({ data: { case_id: 'previous', patient_name: '旧患者' } })
  await previous
  assert.equal(state.editingCase, null)
  assert.equal(state.caseForm.patient_name, '')
})

test('Adding a slide can finish after closing case detail without a false failure or reopening it', async t => {
  const addition = deferred()
  const errors = []
  const detailRequests = []
  const associations = []
  const state = mountScript(t, 'views/CaseManagement.vue', caseMocks({
    ElMessage: { error: message => errors.push(message), success() {}, warning() {} },
    getCaseDetail: async id => { detailRequests.push(id); return { data: { case_id: id } } },
    addSlideAPI: (...args) => { associations.push(args); return addition.promise }
  }))
  await state.viewCaseDetail('patient')
  state.selectedSlideId = 'slide'
  const pending = state.addSlideToCase()
  state.showDetailDialog = false
  state.closeCaseDetail()
  addition.resolve({ data: {} })
  await pending
  assert.deepEqual(associations, [['patient', 'slide']])
  assert.deepEqual(detailRequests, ['patient'])
  assert.deepEqual(errors, [])
  assert.equal(state.selectedCase, null)
  assert.equal(state.showDetailDialog, false)
})

test('An old list response cannot restore a case after deleting it', async t => {
  const oldList = deferred()
  const state = mountScript(t, 'views/CaseManagement.vue', caseMocks({
    listCases: () => oldList.promise,
    ElMessageBox: { confirm: async () => {} },
    deleteCase: async () => ({ data: {} })
  }))
  state.cases = [{ case_id: 'removed' }, { case_id: 'kept' }]
  await state.handleDeleteCase(state.cases[0])
  oldList.resolve({ data: { cases: [{ case_id: 'removed' }, { case_id: 'kept' }] } })
  await flush()
  assert.deepEqual(state.cases.map(item => item.case_id), ['kept'])
  assert.equal(state.loading, false)
})

test('An old Patch list cannot restore a deleted Patch after the deletion refresh', async t => {
  const oldList = deferred()
  let calls = 0
  const state = mountScript(t, 'views/PatchList.vue', {
    useRoute: () => ({ params: { fileId: 'slide' } }), useRouter: () => ({ push() {} }),
    ElMessage: { error() {}, success() {} }, ElMessageBox: { confirm: async () => {} },
    listPatches: () => ++calls === 1 ? oldList.promise : Promise.resolve({ data: { patches: [{ patch_id: 'kept' }] } }),
    getSlideInfo: async () => ({ data: {} }),
    getStainDirections: async () => ({ data: { directions: [] } }),
    getModels: async () => ({ data: { models: [] } }),
    deletePatch: async () => ({ data: {} })
  })
  state.patches = [{ patch_id: 'deleted' }, { patch_id: 'kept' }]
  await state.deletePatches(['deleted'])
  oldList.resolve({ data: { patches: [{ patch_id: 'deleted' }, { patch_id: 'kept' }] } })
  await flush()
  assert.deepEqual(state.patches.map(item => item.patch_id), ['kept'])
  assert.equal(state.loading, false)
})

test('A batch creation completed after leaving Patch management cannot redirect the current page', async t => {
  const cleanup = [], navigations = [], creation = deferred()
  const state = mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/PatchList.vue', {
    useRoute: () => ({ params: { fileId: 'slide' } }), useRouter: () => ({ push: path => navigations.push(path) }),
    ElMessage: { error() {}, success() {}, warning() {} },
    listPatches: async () => ({ data: { patches: [{ patch_id: 'patch' }] } }),
    getSlideInfo: async () => ({ data: {} }),
    getStainDirections: async () => ({ data: { directions: [] } }),
    getModels: async () => ({ data: { models: [] } }),
    createBatchStainTask: () => creation.promise
  })
  await flush()
  state.selectedPatches = ['patch']
  state.batchStainForm.model_ids = ['model']
  const pending = state.startBatchStain()
  cleanup[0]()
  creation.resolve({ data: { task_id: 'new-task' } })
  await pending
  assert.deepEqual(navigations, [])
})

const mountViewer = async (t, requests, revoked) => {
  let blobId = 0
  const state = mountScript(t, 'components/WSIViewer.vue', {
    useRoute: () => ({ params: { fileId: 'slide' } }), useRouter: () => ({ push() {} }),
    ElMessage: { error() {}, success() {}, warning() {} }
  }, {}, {
    window: { addEventListener() {}, removeEventListener() {} },
    URL: { createObjectURL: () => `blob:test-${++blobId}`, revokeObjectURL: url => revoked.push(url) },
    fetch: async (url, options) => {
      if (url.startsWith('/api/patch/stain')) {
        const request = { ...deferred(), signal: options.signal }; requests.push(request); return request.promise
      }
      const data = url.startsWith('/api/slide-info') ? { dimensions: [0, 0] }
        : url === '/api/stain-directions' ? { directions: [{ id: 'CK' }] }
        : { models: [{ id: 'first', status: '可用', supported_stains: ['CK'] }, { id: 'second', status: '可用', supported_stains: ['CK'] }] }
      return { ok: true, json: async () => data, blob: async () => new Blob(['overview']) }
    }
  })
  await flush()
  state.openPatchStainDialog({ roi_id: 'first-roi', thumb: '/first.png' })
  return state
}
const imageResponse = { ok: true, blob: async () => new Blob(['image']) }

test('Changing the preview model cancels the old result and cannot replace the new model image', async t => {
  const requests = [], revoked = []
  const state = await mountViewer(t, requests, revoked)
  const old = state.applyPatchStain()
  state.patchStainModelId = 'second'
  assert.equal(requests[0].signal.aborted, true)
  const latest = state.applyPatchStain()
  requests[1].resolve(imageResponse)
  await latest
  const latestUrl = state.patchStainedDataUrl
  assert.equal(state.patchStainApplied, true)
  requests[0].resolve(imageResponse)
  await old
  assert.equal(state.patchStainedDataUrl, latestUrl)
  state.patchStainModelId = 'first'
  assert.equal(state.patchStainApplied, false)
  assert.equal(state.patchStainedDataUrl, '')
  assert.ok(revoked.includes(latestUrl))
})

test('Closing or replacing a Patch preview discards in-flight images and releases completed previews', async t => {
  const requests = [], revoked = []
  const state = await mountViewer(t, requests, revoked)
  const pending = state.applyPatchStain()
  state.openPatchStainDialog({ roi_id: 'second-roi', thumb: '/second.png' })
  assert.equal(requests[0].signal.aborted, true)
  requests[0].resolve(imageResponse)
  await pending
  assert.equal(state.currentPatch.roi_id, 'second-roi')
  assert.equal(state.patchStainedDataUrl, '')
  assert.equal(state.patchStainApplied, false)
  const latest = state.applyPatchStain()
  requests[1].resolve(imageResponse)
  await latest
  const url = state.patchStainedDataUrl
  state.patchDialogVisible = false
  assert.equal(state.patchStainedDataUrl, '')
  assert.ok(revoked.includes(url))
  state.openPatchStainDialog({ roi_id: 'third-roi' })
  const closed = state.applyPatchStain()
  state.patchDialogVisible = false
  requests[2].resolve(imageResponse)
  await closed
  assert.equal(state.patchStainApplied, false)
  assert.equal(state.patchStainedDataUrl, '')
})

const homeMocks = overrides => ({
  useRouter: () => ({ push() {} }),
  ElMessage: { error() {}, success() {}, warning() {}, info() {} },
  ElMessageBox: { confirm: async () => {} },
  listSlides: async () => ({ data: { slides: [] } }),
  listCases: async () => ({ data: { cases: [] } }),
  listBatchTasks: async () => ({ data: { tasks: [] } }),
  ...overrides
})

test('A background upload completes patient association without redirecting after leaving the workbench', async t => {
  const cleanup = [], navigations = [], associations = [], upload = deferred()
  const state = mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/Home.vue', homeMocks({
    useRouter: () => ({ push: path => navigations.push(path) }),
    uploadFile: () => upload.promise,
    addSlideToCase: async (...args) => { associations.push(args) }
  }))
  await flush()
  state.selectedCaseId = 'patient'
  const pending = state.customUpload({ file: {} })
  cleanup[0]()
  upload.resolve({ data: { file_id: 'uploaded-slide' } })
  await pending
  assert.deepEqual(associations, [['patient', 'uploaded-slide']])
  assert.deepEqual(navigations, [])
})

test('Workbench deletion stays visible when refresh fails and an older list returns late', async t => {
  const oldList = deferred()
  let calls = 0
  const state = mountScript(t, 'views/Home.vue', homeMocks({
    listSlides: () => ++calls === 1 ? oldList.promise : Promise.reject(new Error('offline')),
    deleteFile: async () => ({ data: {} })
  }))
  state.caseList = [{ file_id: 'deleted' }, { file_id: 'kept' }]
  await state.handleDeleteFile('deleted')
  oldList.resolve({ data: { slides: [{ file_id: 'deleted' }, { file_id: 'kept' }] } })
  await flush()
  assert.deepEqual(state.caseList.map(item => item.file_id), ['kept'])
})

test('A stale patient detail lookup cannot overwrite a newer workbench refresh', async t => {
  const oldDetail = deferred()
  let calls = 0
  const state = mountScript(t, 'views/Home.vue', homeMocks({
    listSlides: async () => ({ data: { slides: [{ file_id: 'slide' }] } }),
    listCases: async () => ({ data: { cases: ++calls === 1
      ? [{ case_id: 'old' }]
      : [{ case_id: 'new', patient_name: '患者乙', slides: ['slide'] }] } }),
    getCaseDetail: () => oldDetail.promise
  }))
  await flush()
  await state.loadSlides()
  oldDetail.resolve({ data: { case_id: 'old', patient_name: '患者甲', slides: ['slide'] } })
  await flush()
  assert.equal(state.caseList[0].patientName, '患者乙')
})

test('Partial Patch deletion retains only failed items when the follow-up refresh fails', async t => {
  t.mock.method(console, 'warn', () => {})
  t.mock.method(console, 'error', () => {})
  let calls = 0
  const state = mountScript(t, 'views/PatchList.vue', {
    useRoute: () => ({ params: { fileId: 'slide' } }), useRouter: () => ({ push() {} }),
    ElMessage: { error() {}, success() {} }, ElMessageBox: { confirm: async () => {} },
    listPatches: async () => {
      if (++calls > 1) throw new Error('refresh offline')
      return { data: { patches: [{ patch_id: 'deleted' }, { patch_id: 'failed' }, { patch_id: 'kept' }] } }
    },
    getSlideInfo: async () => ({ data: {} }),
    getStainDirections: async () => ({ data: { directions: [] } }),
    getModels: async () => ({ data: { models: [] } }),
    deletePatch: async id => { if (id === 'failed') throw new Error('Patch 正在被任务使用') }
  })
  await flush()
  await state.deletePatches(['deleted', 'failed'])
  assert.deepEqual(state.patches.map(item => item.patch_id), ['failed', 'kept'])
  assert.equal(state.loading, false)
})

test('Task deletion retains the successful removal if the next poll fails', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  let calls = 0
  const state = mountScript(t, 'views/TaskCenter.vue', taskCenterMocks({
    listBatchTasks: async () => {
      if (++calls > 1) throw new Error('offline')
      return { data: { tasks: [task('deleted'), task('kept')] } }
    },
    ElMessageBox: { confirm: async () => {} },
    deleteBatchTask: async () => ({ data: {} })
  }))
  await flush()
  await state.deleteTask(state.taskList[0])
  assert.deepEqual(state.taskList.map(item => item.task_id), ['kept'])
  assert.match(state.loadError, /加载任务失败/)
})

test('Deleting the last comparison task clears its view and URL even if refreshing fails', async t => {
  t.mock.method(console, 'error', () => {})
  const route = Vue.reactive({ query: { taskId: 'deleted', other: 'kept' } })
  let calls = 0
  const state = mountScript(t, 'views/ResultCompare.vue', {
    useRoute: () => route,
    useRouter: () => ({ replace: ({ query }) => { route.query = query } }),
    listBatchTasks: async () => {
      if (++calls > 1) throw new Error('offline')
      return { data: { tasks: [task('deleted')] } }
    },
    ElMessage: { error() {}, success() {} }, ElMessageBox: { confirm: async () => {} },
    deleteBatchTask: async () => ({ data: {} })
  })
  await flush()
  await state.deleteSelectedTask()
  assert.equal(state.completedTasks.length, 0)
  assert.equal(state.selectedTask, undefined)
  assert.deepEqual({ ...route.query }, { other: 'kept' })
})

test('A comparison task list arriving after navigation cannot replace the new page URL', async t => {
  const cleanup = [], replacements = [], list = deferred()
  const state = mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/ResultCompare.vue', {
    useRoute: () => ({ query: {} }),
    useRouter: () => ({ replace: location => replacements.push(location) }),
    listBatchTasks: () => list.promise,
    ElMessage: { error() {} }
  })
  cleanup[0]()
  list.resolve({ data: { tasks: [task('old-page-task')] } })
  await flush()
  assert.deepEqual(replacements, [])
  assert.equal(state.selectedTaskId, '')
})

test('A missing Patch response received after leaving detail cannot navigate back or load tasks', async t => {
  const cleanup = [], patchList = deferred()
  let backCalls = 0, taskCalls = 0
  mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/PatchDetail.vue', detailMocks(
    { params: { patchId: 'missing' }, query: {} }, {
      useRouter: () => ({ back: () => { backCalls++ } }),
      listPatches: () => patchList.promise,
      listBatchTasks: async () => { taskCalls++; return { data: { tasks: [] } } }
    }
  ))
  cleanup[0]()
  patchList.resolve({ data: { patches: [] } })
  await flush()
  assert.equal(backCalls, 0)
  assert.equal(taskCalls, 0)
})

test('A related task response received after leaving Patch detail cannot start result requests', async t => {
  const cleanup = [], taskList = deferred()
  let resultCalls = 0
  const state = mountScript({ after: hook => { cleanup.push(hook); t.after(hook) } }, 'views/PatchDetail.vue', detailMocks(
    { params: { patchId: 'patch' }, query: { taskId: 'old-page-task' } }, {
      listBatchTasks: () => taskList.promise,
      getBatchTaskPatchResults: async () => { resultCalls++; return { data: { results: [] } } }
    }
  ))
  await flush()
  cleanup[0]()
  taskList.resolve({ data: { tasks: [task('old-page-task')] } })
  await flush()
  assert.equal(resultCalls, 0)
  assert.equal(state.selectedTaskId, '')
})
