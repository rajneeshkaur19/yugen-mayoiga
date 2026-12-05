import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import StoryReaderPage from '../pages/StoryReaderPage'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'

const mockState = vi.hoisted(() => ({
  getDynamicChoicesSignal: null,
}))

vi.mock('../api/client', () => ({
  storiesApi: {
    get: vi.fn(),
  },
  scenesApi: {
    list: vi.fn(),
    generateImage: vi.fn(() => Promise.resolve(null)),
  },
  choicesApi: {
    list: vi.fn(),
  },
  stateApi: {
    get: vi.fn(),
  },
  actionApi: {
    submitChoice: vi.fn(),
    submitAiAction: vi.fn(),
  },
  aiApi: {
    getDynamicChoices: vi.fn((_storyId, opts = {}) => {
      mockState.getDynamicChoicesSignal = opts.signal || null
      return Promise.resolve({
        generation_status: 'success',
        choices: [
          {
            choice_id: 'dyn_1',
            choice_text: 'Listen to the cedar wind',
            action_intent: 'listen',
            scene_id: 10,
          },
        ],
      })
    }),
    generateNarrative: vi.fn(() => Promise.resolve({ status: 'success', narrative: null })),
  },
}))

import { aiApi, choicesApi, scenesApi, stateApi, storiesApi } from '../api/client'

function renderReader() {
  return render(
    <MemoryRouter initialEntries={['/stories/1']}>
      <LanguageProvider>
        <ToastProvider>
          <Routes>
            <Route path="/stories/:storyId" element={<StoryReaderPage />} />
          </Routes>
        </ToastProvider>
      </LanguageProvider>
    </MemoryRouter>
  )
}

describe('StoryReaderPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockState.getDynamicChoicesSignal = null
  })

  it('renders loaded scene content, choices, and aborts dynamic-choices on unmount', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Whisper of Cedar',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 1,
      yugen_meter: 80,
      narrative_generated_scene_ids: [10],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Shrouded Torii Pavilion',
        mood: 'Eerie',
        content: 'Mist curls around the stone lantern.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([
      { id: 100, choice_text: 'Approach the lantern' },
    ])

    const { unmount } = renderReader()

    await waitFor(() => {
      expect(screen.getByText('Mist curls around the stone lantern.')).toBeInTheDocument()
      expect(screen.getByText('Approach the lantern')).toBeInTheDocument()
    })
    expect(mockState.getDynamicChoicesSignal).toBeInstanceOf(AbortSignal)
    expect(mockState.getDynamicChoicesSignal.aborted).toBe(false)

    unmount()
    expect(mockState.getDynamicChoicesSignal.aborted).toBe(true)
  })

  it('displays error state when story loading fails', async () => {
    storiesApi.get.mockRejectedValue(new Error('Story not found'))
    stateApi.get.mockRejectedValue(new Error('Story not found'))
    scenesApi.list.mockRejectedValue(new Error('Story not found'))

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Unable to open this story.')).toBeInTheDocument()
    })
  })

  it('shows recoverable narrative error when generateNarrative returns unavailable', async () => {
    aiApi.generateNarrative.mockResolvedValueOnce({
      status: 'unavailable',
      narrative: null,
      error_message: 'Provider in cooldown',
    })
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 80,
      narrative_generated_scene_ids: [],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Clocktower',
        mood: 'Tense',
        content: 'Initial scaffold.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])

    renderReader()

    await waitFor(() => {
      expect(aiApi.generateNarrative).toHaveBeenCalledTimes(1)
    })
    await waitFor(() => {
      expect(screen.getAllByRole('alert').length).toBeGreaterThanOrEqual(1)
    })
  })
})
