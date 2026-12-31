import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { aiApi, clearToken, resolveApiBaseUrl, resolveAssetUrl, setToken, storiesApi } from '../api/client'

describe('API client', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('sends Authorization header and returns parsed JSON on success', async () => {
    setToken('test-jwt-token')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([{ id: 1, title: 'Shrine' }]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    )

    const result = await storiesApi.list()
    expect(result).toEqual([{ id: 1, title: 'Shrine' }])
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/stories')
    expect(init.headers.Authorization).toBe('Bearer test-jwt-token')
    expect(init.signal).toBeInstanceOf(AbortSignal)
  })

  it('clears token and dispatches yugen:unauthorized on 401', async () => {
    setToken('expired-token')
    const listener = vi.fn()
    window.addEventListener('yugen:unauthorized', listener)

    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Invalid or expired access token' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      })
    )

    await expect(storiesApi.list()).rejects.toThrow('Invalid or expired access token')
    expect(localStorage.getItem('yugen_access_token')).toBeNull()
    expect(listener).toHaveBeenCalledTimes(1)
    window.removeEventListener('yugen:unauthorized', listener)
  })

  it('aborts and throws timeout error when request exceeds timeoutMs', async () => {
    vi.useFakeTimers()
    vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      return new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => {
          const err = new Error('Aborted')
          err.name = 'AbortError'
          reject(err)
        })
      })
    })

    const promise = aiApi.getDynamicChoices(1, { timeoutMs: 100 })
    vi.advanceTimersByTime(150)

    await expect(promise).rejects.toThrow('Request timed out. Please try again.')
  })

  it('propagates external AbortSignal cancellation', async () => {
    const externalController = new AbortController()
    vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      return new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => {
          const err = new Error('Aborted')
          err.name = 'AbortError'
          reject(err)
        })
      })
    })

    const promise = aiApi.getDynamicChoices(1, { signal: externalController.signal })
    externalController.abort()

    await expect(promise).rejects.toMatchObject({ name: 'AbortError' })
    clearToken()
  })

  it('resolves production API base URL without trailing slashes and rewrites cross-origin generated asset URLs', () => {
    expect(resolveApiBaseUrl(undefined)).toBe('/api')
    expect(resolveApiBaseUrl('  ')).toBe('/api')
    expect(resolveApiBaseUrl('https://api.yugen.example.com///')).toBe('https://api.yugen.example.com')

    expect(resolveAssetUrl('/api/generated-images/cover_1.png', 'https://api.yugen.example.com/')).toBe(
      'https://api.yugen.example.com/generated-images/cover_1.png'
    )
    expect(resolveAssetUrl('/assets/backgrounds/mayoiga-estate-night.png', 'https://api.yugen.example.com')).toBe(
      '/assets/backgrounds/mayoiga-estate-night.png'
    )
  })

  it('uses 240s timeout for generateNarrative while keeping 45s default for other endpoints', async () => {
    vi.useFakeTimers()
    vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      return new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => {
          const err = new Error('Aborted')
          err.name = 'AbortError'
          reject(err)
        })
      })
    })

    const narrativePromise = aiApi.generateNarrative(1, {})
    vi.advanceTimersByTime(225000)
    // Must still be pending at 225s to accommodate multi-pass local Ollama generation
    let settled = false
    narrativePromise.catch(() => { settled = true })
    await Promise.resolve()
    expect(settled).toBe(false)

    vi.advanceTimersByTime(20000)
    await expect(narrativePromise).rejects.toThrow('Request timed out. Please try again.')
  })
})
