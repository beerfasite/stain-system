export const filterHistory = (slides, query, category) => {
  const text = query.trim().toLowerCase()
  const wsiExtensions = new Set(['tif', 'tiff', 'svs', 'ndpi', 'scn', 'mrxs'])
  return slides.filter(slide => {
    const name = (slide.filename || slide.file_id || '').toLowerCase()
    if (text && !name.includes(text)) return false
    if (!category) return true
    const isWsi = wsiExtensions.has(name.split('.').pop())
    return category === 'wsi' ? isWsi : !isWsi
  })
}

// 固定上传开始时的归属；同名只作提示，不能作为患者身份判断。
export const captureUploadPatient = (mode, caseId, form) => {
  if (mode === 'existing') {
    if (!caseId) throw new Error('请先选择切片归属的患者')
    return { caseId, payload: null }
  }
  if (!form.patient_name?.trim()) throw new Error('新建患者请填写患者姓名')
  const payload = Object.fromEntries(Object.entries(form).filter(([, value]) => value !== '' && value != null))
  payload.patient_name = form.patient_name.trim()
  return { caseId: '', payload }
}

export const associateUpload = async (pending, { createCase, addSlideToCase }) => {
  if (!pending.caseId) {
    const result = await createCase(pending.payload)
    pending.caseId = result.data.case_id
  }
  await addSlideToCase(pending.caseId, pending.fileId)
}


export const bestEvaluatedModel = (evaluations, patchId) =>
  evaluations.filter(item => item.patch_id === patchId && item.is_best)
    .sort((a, b) => (b.evaluated_at || 0) - (a.evaluated_at || 0))[0]?.model_id || ''

// 裁切当前视野与切片的交集；保持宽高比例，长边映射到输出尺寸。
export const currentViewRoi = ({ x, y, zoom, windowW, windowH, slideW, slideH, outputSize }) => {
  if (![x, y].every(Number.isFinite) || ![zoom, windowW, windowH, slideW, slideH, outputSize].every(value => Number.isFinite(value) && value > 0)) {
    throw new Error('切片视野尚未准备好')
  }
  const left = Math.max(0, Math.round(x))
  const top = Math.max(0, Math.round(y))
  const right = Math.min(slideW, Math.round(x + windowW / zoom))
  const bottom = Math.min(slideH, Math.round(y + windowH / zoom))
  if (left >= right || top >= bottom) throw new Error('当前视野没有切片内容')
  const width = right - left
  const height = bottom - top
  const scale = outputSize / Math.max(width, height)
  return {
    roi_x: left, roi_y: top, roi_w: width, roi_h: height,
    output_w: Math.max(1, Math.round(width * scale)),
    output_h: Math.max(1, Math.round(height * scale))
  }
}
