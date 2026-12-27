import test from 'node:test'
import assert from 'node:assert/strict'
import { filterHistory, captureUploadPatient, associateUpload, bestEvaluatedModel, currentViewRoi } from '../src/utils/workflows.js'
import { isModelAvailable, preferredModel, responseError } from '../src/utils/stain.js'

test('history search and file category filters combine without changing input', () => {
  const slides = [{ filename: 'Case1.SVS' }, { filename: 'Case1.PNG' }, { filename: 'Case2.tiff' }]
  assert.deepEqual(filterHistory(slides, ' case1 ', 'wsi'), [slides[0]])
  assert.deepEqual(filterHistory(slides, 'CASE1', 'image'), [slides[1]])
  assert.equal(filterHistory(slides, '', '').length, 3)
})

test('patient ownership is captured before upload and does not follow later form changes', () => {
  const form = { patient_name: ' 王同学 ', age: 0, diagnosis: '', gender: '男' }
  const captured = captureUploadPatient('new', '', form)
  form.patient_name = '另一个人'
  assert.deepEqual(captured, { caseId: '', payload: { patient_name: '王同学', age: 0, gender: '男' } })
  assert.deepEqual(captureUploadPatient('existing', 'case_1', form), { caseId: 'case_1', payload: null })
  assert.throws(() => captureUploadPatient('existing', '', form), /选择/)
  assert.throws(() => captureUploadPatient('new', '', { patient_name: ' ' }), /姓名/)
})

test('retrying a failed slide association reuses the created patient', async () => {
  let creates = 0
  const calls = []
  const pending = { caseId: '', payload: { patient_name: '王同学' }, fileId: 'slide_1' }
  const api = {
    createCase: async () => { creates++; return { data: { case_id: 'case_1' } } },
    addSlideToCase: async (...args) => { calls.push(args); if (calls.length === 1) throw new Error('offline') }
  }
  await assert.rejects(associateUpload(pending, api), /offline/)
  await associateUpload(pending, api)
  assert.equal(creates, 1)
  assert.deepEqual(calls, [['case_1', 'slide_1'], ['case_1', 'slide_1']])
})

test('best model follows newest evaluation for the selected patch', () => {
  const evaluations = [
    { patch_id: 'a', model_id: 'old', is_best: true, evaluated_at: 1 },
    { patch_id: 'b', model_id: 'unrelated', is_best: true, evaluated_at: 9 },
    { patch_id: 'a', model_id: 'new', is_best: true, evaluated_at: 2 }
  ]
  assert.equal(bestEvaluatedModel(evaluations, 'a'), 'new')
  assert.equal(bestEvaluatedModel(evaluations, 'missing'), '')
  assert.equal(evaluations[0].model_id, 'old')
})

const view = { x: -20, y: -10, zoom: 2, windowW: 100, windowH: 100, slideW: 100, slideH: 70, outputSize: 512 }
test('ROI clips the real intersection and preserves rectangular aspect', () => {
  assert.deepEqual(currentViewRoi(view), { roi_x: 0, roi_y: 0, roi_w: 30, roi_h: 40, output_w: 384, output_h: 512 })
  assert.deepEqual(currentViewRoi({ ...view, x: 80, y: 60 }), { roi_x: 80, roi_y: 60, roi_w: 20, roi_h: 10, output_w: 512, output_h: 256 })
})

test('empty or unready view cannot become an invalid crop request', () => {
  assert.throws(() => currentViewRoi({ ...view, x: -1000 }), /没有切片/)
  for (const change of [{ zoom: 0 }, { x: NaN }, { y: Infinity }, { windowH: 0 }]) {
    assert.throws(() => currentViewRoi({ ...view, ...change }), /未准备好/)
  }
})

test('model selection prefers a working real model and handles unavailable models', () => {
  const mock = { is_mock: true, status: '模拟中' }
  const offline = { is_mock: false, status: '可用', availability_error: 'missing weights' }
  const real = { is_mock: false, status: '在线' }
  assert.equal(preferredModel([mock, offline, real]), real)
  assert.equal(preferredModel([offline, mock]), mock)
  assert.equal(preferredModel([offline]), undefined)
  assert.equal(isModelAvailable(undefined), false)
})

test('API error details survive and non-JSON failures have a readable fallback', async () => {
  assert.equal((await responseError({ status: 503, json: async () => ({ detail: '模型权重不存在' }) })).message, '模型权重不存在')
  assert.equal((await responseError({ status: 502, json: async () => { throw new Error('html') } })).message, '请求失败（HTTP 502）')
})
