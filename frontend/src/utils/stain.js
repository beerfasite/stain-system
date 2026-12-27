export const isModelAvailable = (model) => Boolean(
  model && ['可用', '在线', '模拟中'].includes(model.status) && !model.availability_error
)

export const preferredModel = (models) =>
  models.find(model => !model.is_mock && isModelAvailable(model)) || models.find(isModelAvailable)

export const apiErrorMessage = (error, fallback = '请求失败，请重试') => {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    const messages = detail.map(item => item?.msg).filter(msg => typeof msg === 'string' && msg)
    if (messages.length) return messages.join('；')
  }
  return fallback
}

export const responseError = async (response) => {
  const data = await response.json().catch(() => null)
  return new Error(typeof data?.detail === 'string' ? data.detail : `请求失败（HTTP ${response.status}）`)
}
