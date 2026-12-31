import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import DashboardPage from '../pages/DashboardPage'
import CreateStoryPage from '../pages/CreateStoryPage'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'
import { AuthProvider } from '../context/AuthContext'
import { setToken, storiesApi, aiApi } from '../api/client'

vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    authApi: {
      ...actual.authApi,
      me: vi.fn(() => Promise.resolve({ id: 1, username: 'traveler', email: 't@example.com' })),
      logout: vi.fn(),
    },
    storiesApi: {
      list: vi.fn(() => Promise.resolve([])),
      get: vi.fn(),
      create: vi.fn(() => Promise.resolve({ id: 77, title: 'Sunken Astrolabe' })),
      initialize: vi.fn(() => Promise.resolve({ story_id: 77, first_scene_id: 1, scenes_created: 5 })),
      uploadCover: vi.fn(() => Promise.resolve({ story_id: 77, cover_image_url: '/api/generated-images/upload_ok.png' })),
      delete: vi.fn(() => Promise.resolve()),
      getArtworkGallery: vi.fn(() => Promise.resolve({ story_id: 77, story_title: 'Sunken Astrolabe', items: [] })),
    },
    scenesApi: {
      list: vi.fn(() => Promise.resolve([])),
      create: vi.fn((_storyId, sceneData) => Promise.resolve({ id: Math.floor(Math.random() * 1000) + 10, ...sceneData })),
    },
    choicesApi: {
      create: vi.fn(() => Promise.resolve({ id: 1 })),
    },
    stateApi: {
      get: vi.fn(() => Promise.resolve({})),
    },
    endingsApi: {
      create: vi.fn(() => Promise.resolve({ id: 1 })),
    },
    aiApi: {
      generateLocationImage: vi.fn(),
    },
    charactersApi: {
      create: vi.fn(() => Promise.resolve({ id: 1 })),
    },
  }
})

describe('New Story Navigation & Creation Flow Regression', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setToken('valid-token')
    window.scrollTo = vi.fn()
    URL.createObjectURL = vi.fn(() => 'blob:mock-cover-url')
    URL.revokeObjectURL = vi.fn()
  })

  function renderAppAtDashboard() {
    return render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <LanguageProvider>
            <ToastProvider>
              <Routes>
                <Route path="/dashboard" element={<DashboardPage />} />
                <Route path="/stories/new" element={<CreateStoryPage />} />
                <Route path="/stories/:storyId" element={<div>Story Reader 77</div>} />
              </Routes>
            </ToastProvider>
          </LanguageProvider>
        </AuthProvider>
      </MemoryRouter>
    )
  }

  it('navigates from Dashboard New Story button to CreateStoryPage without crashing and completes creation with Cover Studio', async () => {
    renderAppAtDashboard()

    // 1. Dashboard renders and New Story link is clickable
    const newStoryLinks = await screen.findAllByRole('link', { name: /Begin a New Story|New Story/i })
    expect(newStoryLinks.length).toBeGreaterThan(0)
    fireEvent.click(newStoryLinks[0])

    // 2. CreateStoryPage renders initial form fields (no black screen / ReferenceError)
    const titleInput = await screen.findByLabelText(/Story Title|Title/i)
    expect(titleInput).toBeInTheDocument()
    fireEvent.change(titleInput, { target: { value: 'Sunken Astrolabe' } })

    const premiseInput = screen.getByLabelText(/Premise/i)
    fireEvent.change(premiseInput, { target: { value: 'A clockwork observatory beneath the sea.' } })

    // 3. Navigate through all 4 steps
    const nextButton = () => screen.getByRole('button', { name: /Continue|Next/i })
    fireEvent.click(nextButton()) // Step 1 -> Step 2
    fireEvent.click(nextButton()) // Step 2 -> Step 3
    fireEvent.click(nextButton()) // Step 3 -> Step 4

    // 4. Step 4 Cover Studio renders
    expect(await screen.findByText(/Cover Artwork/i)).toBeInTheDocument()
    expect(screen.getByText(/Cover: default/i)).toBeInTheDocument()

    // 5. Failed AI cover generation does not crash and shows Retry
    aiApi.generateLocationImage.mockRejectedValueOnce(new Error('Provider timeout'))
    fireEvent.click(screen.getByRole('button', { name: /Generate AI Cover/i }))
    expect(await screen.findByText(/Provider timeout/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Retry/i })).toBeInTheDocument()

    // 6. Successful AI cover generation updates status badge
    aiApi.generateLocationImage.mockResolvedValueOnce({
      success: true,
      image_url: '/api/generated-images/cover_77.png',
      image_status: 'generated',
      is_fallback: false,
    })
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }))
    expect(await screen.findByText(/Cover: generated/i)).toBeInTheDocument()

    // 7. Custom PNG upload updates preview and calls uploadCover on submit
    const fileInput = screen.getByLabelText(/Upload custom story cover/i)
    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], 'cover.png', { type: 'image/png' })
    fireEvent.change(fileInput, { target: { files: [pngFile] } })
    expect(await screen.findByText(/Cover: uploaded/i)).toBeInTheDocument()

    // 8. Submit story creation and verify navigation to reader
    const submitBtn = screen.getByRole('button', { name: /Begin Story/i })
    fireEvent.click(submitBtn)

    await waitFor(() => {
      expect(storiesApi.create).toHaveBeenCalledTimes(1)
      expect(storiesApi.initialize).toHaveBeenCalledTimes(1)
      expect(storiesApi.uploadCover).toHaveBeenCalledWith(77, pngFile)
      expect(screen.getByText('Story Reader 77')).toBeInTheDocument()
    })
  })
})
