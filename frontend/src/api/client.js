export function resolveApiBaseUrl(rawBase = import.meta.env?.VITE_API_BASE_URL) {
  const trimmed = typeof rawBase === 'string' ? rawBase.trim().replace(/\/+$/, '') : ''
  return trimmed || '/api'
}

export function resolveAssetUrl(url, rawBase = import.meta.env?.VITE_API_BASE_URL) {
  if (!url || typeof url !== 'string') return url
  if (/^(https?:|data:|blob:)/i.test(url)) return url
  const apiBase = resolveApiBaseUrl(rawBase)
  if (apiBase === '/api') return url
  if (url.startsWith('/api/generated-images/') || url.startsWith('/generated-images/')) {
    const cleanPath = url.replace(/^\/api(?=\/generated-images\/)/, '')
    return `${apiBase}${cleanPath}`
  }
  return url
}

const API_BASE_URL = resolveApiBaseUrl()

export function getToken() {
  return localStorage.getItem('yugen_access_token')
}

export function setToken(token) {
  localStorage.setItem('yugen_access_token', token)
}

export function clearToken() {
  localStorage.removeItem('yugen_access_token')
}

const DEFAULT_REQUEST_TIMEOUT_MS = 45000

async function request(endpoint, options = {}) {
  const token = getToken()
  const { timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS, signal: externalSignal, ...fetchOptions } = options
  const isFormData = typeof FormData !== 'undefined' && fetchOptions.body instanceof FormData
  const headers = {
    ...(fetchOptions.body && !isFormData ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...fetchOptions.headers,
  }

  const controller = new AbortController()
  let timedOut = false
  let timeoutId = null

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort(externalSignal.reason)
    } else {
      externalSignal.addEventListener('abort', () => controller.abort(externalSignal.reason), { once: true })
    }
  }

  if (timeoutMs > 0) {
    timeoutId = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeoutMs)
  }

  const baseUrl = resolveApiBaseUrl()
  let response
  try {
    response = await fetch(`${baseUrl}${endpoint}`, {
      ...fetchOptions,
      headers,
      signal: controller.signal,
    })
  } catch (err) {
    if (timedOut) {
      throw new Error('Request timed out. Please try again.')
    }
    throw err
  } finally {
    if (timeoutId) clearTimeout(timeoutId)
  }

  const data = await response.json().catch(() => null)

  if (!response.ok) {
    if (response.status === 401 && token && !endpoint.startsWith('/auth/login')) {
      clearToken()
      window.dispatchEvent(new Event('yugen:unauthorized'))
    }
    let message = `Request failed (${response.status})`
    if (typeof data?.detail === 'string') {
      message = data.detail
    } else if (Array.isArray(data?.detail) && data.detail.length > 0) {
      message = data.detail
        .map((item) => item?.msg || item?.message || JSON.stringify(item))
        .join('; ')
    }
    throw new Error(message)
  }

  return data
}

export const authApi = {
  register: (userData) => request('/auth/register', {
    method: 'POST',
    body: JSON.stringify(userData),
  }),

  login: async (credentials) => {
    const data = await request('/auth/login', {
      method: 'POST',
      body: JSON.stringify(credentials),
    })
    setToken(data.access_token)
    return data
  },

  forgotPassword: (email) => request('/auth/forgot-password', {
    method: 'POST',
    body: JSON.stringify({ email }),
  }),

  resetPassword: (token, newPassword) => request('/auth/reset-password', {
    method: 'POST',
    body: JSON.stringify({ token, new_password: newPassword }),
  }),

  me: () => request('/auth/me'),
  logout: () => clearToken(),
}

export const storiesApi = {
  list: () => request('/stories'),
  get: (storyId) => request(`/stories/${storyId}`),
  create: (storyData) => request('/stories', {
    method: 'POST',
    body: JSON.stringify(storyData),
  }),
  initialize: (storyId, payload = {}) => request(`/stories/${storyId}/initialize`, {
    method: 'POST',
    body: JSON.stringify(payload),
  }),
  update: (storyId, data) => request(`/stories/${storyId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),
  delete: (storyId) => request(`/stories/${storyId}`, {
    method: 'DELETE',
  }),
  generateCover: (storyId, force = false) =>
    request(`/stories/${storyId}/generate-cover${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  uploadCover: (storyId, file) => {
    const formData = new FormData()
    formData.append('file', file)
    return request(`/stories/${storyId}/cover-upload`, {
      method: 'POST',
      body: formData,
    })
  },
  getArtworkGallery: (storyId) => request(`/stories/${storyId}/artwork-gallery`),
}

export const scenesApi = {
  list: (storyId) => request(`/stories/${storyId}/scenes`),
  create: (storyId, sceneData) => request(`/stories/${storyId}/scenes`, {
    method: 'POST',
    body: JSON.stringify(sceneData),
  }),
  generateImage: (storyId, sceneId) =>
    request(`/stories/${storyId}/scenes/${sceneId}/generate-image`, {
      method: 'POST',
    }),
  update: (storyId, sceneId, data) =>
    request(`/stories/${storyId}/scenes/${sceneId}`, {
      method: 'PATCH',
      body: JSON.stringify(data),
    }),
}

export const choicesApi = {
  list: (storyId, sceneId) =>
    request(`/stories/${storyId}/scenes/${sceneId}/choices`),

  create: (storyId, sceneId, choiceData) =>
    request(`/stories/${storyId}/scenes/${sceneId}/choices`, {
      method: 'POST',
      body: JSON.stringify(choiceData),
    }),
}

export const stateApi = {
  get: (storyId) => request(`/stories/${storyId}/state`),
  getYugenMeter: (storyId) => request(`/stories/${storyId}/yugen-meter`),
}

export const actionApi = {
  submitChoice: (storyId, actionData) => request(`/stories/${storyId}/choice`, {
    method: 'POST',
    body: JSON.stringify(actionData),
  }),
  submitAiAction: (storyId, actionData) => request(`/stories/${storyId}/ai-action`, {
    method: 'POST',
    body: JSON.stringify(actionData),
  }),
  interpretAction: (storyId, actionData) => request(`/stories/${storyId}/interpret-action`, {
    method: 'POST',
    body: JSON.stringify(actionData),
  }),
  undo: (storyId) => request(`/stories/${storyId}/undo`, {
    method: 'POST',
  }),
}

export const charactersApi = {
  list: (storyId) => request(`/stories/${storyId}/characters`),
  get: (storyId, characterId) => request(`/stories/${storyId}/characters/${characterId}`),
  create: (storyId, data) => request(`/stories/${storyId}/characters`, {
    method: 'POST',
    body: JSON.stringify(data),
  }),
  update: (storyId, characterId, data) => request(`/stories/${storyId}/characters/${characterId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  }),
  generatePortrait: (storyId, characterId) => request(`/stories/${storyId}/characters/${characterId}/generate-portrait`, {
    method: 'POST',
  }),
}

export const memoriesApi = {
  list: (storyId, characterId) =>
    request(`/stories/${storyId}/memories${characterId ? `?character_id=${characterId}` : ''}`),
  create: (storyId, memoryData) =>
    request(`/stories/${storyId}/memories`, {
      method: 'POST',
      body: JSON.stringify(memoryData),
    }),
}

export const endingsApi = {
  list: (storyId) => request(`/stories/${storyId}/endings`),
  create: (storyId, endingData) =>
    request(`/stories/${storyId}/endings`, {
      method: 'POST',
      body: JSON.stringify(endingData),
    }),
}

export const aiApi = {
  generateLocationImage: (data) =>
    request('/ai/generate-location-image', {
      method: 'POST',
      body: JSON.stringify(data),
    }),
  getDynamicChoices: (storyId, options = {}) =>
    request(`/stories/${storyId}/dynamic-choices`, options),
  generateNarrative: (storyId, data = {}, options = {}) =>
    request(`/stories/${storyId}/generate-narrative`, {
      ...options,
      timeoutMs: options.timeoutMs ?? 170000,
      method: 'POST',
      body: JSON.stringify(data),
    }),
}

export const feedbackApi = {
  submit: (data) =>
    request('/feedback', {
      method: 'POST',
      body: JSON.stringify(data),
    }),
}





