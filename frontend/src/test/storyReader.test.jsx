import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import StoryReaderPage from '../pages/StoryReaderPage'
import MemoriesModal from '../components/memory/MemoriesModal'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'

const mockState = vi.hoisted(() => ({
  getDynamicChoicesSignal: null,
}))

vi.mock('../api/client', () => ({
  resolveAssetUrl: (url) => url,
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
    undo: vi.fn(),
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
  memoriesApi: {
    list: vi.fn(() => Promise.resolve([])),
  },
}))

import { actionApi, aiApi, choicesApi, memoriesApi, scenesApi, stateApi, storiesApi } from '../api/client'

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

  it('shows subtle deterministic fallback notice only when narrative comes from deterministic fallback', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 50,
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
    aiApi.generateNarrative.mockResolvedValueOnce({
      status: 'success',
      is_fallback: true,
      generation_source: 'deterministic_fallback',
      scene: {
        id: 10,
        scene_number: 1,
        location: 'Clocktower',
        mood: 'Tense',
        content: 'At Clocktower, the atmosphere remains tense.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
      narrative: {
        narrative_text: 'At Clocktower, the atmosphere remains tense.',
        scene_mood: 'Tense',
        dialogue: [],
        model_name: 'deterministic-engine',
        tokens_used: 0,
      },
    })

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('At Clocktower, the atmosphere remains tense.')).toBeInTheDocument()
      expect(screen.getByTestId('deterministic-fallback-notice')).toHaveTextContent('Deterministic Fallback')
    })
  })

  it('does not show deterministic fallback notice for normal AI-generated responses', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 50,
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
    aiApi.generateNarrative.mockResolvedValueOnce({
      status: 'success',
      is_fallback: false,
      generation_source: 'ai',
      scene: {
        id: 10,
        scene_number: 1,
        location: 'Clocktower',
        mood: 'Tense',
        content: 'Lantern light flickers across the clocktower stones.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
      narrative: {
        narrative_text: 'Lantern light flickers across the clocktower stones.',
        scene_mood: 'Tense',
        dialogue: [],
        model_name: 'gemini-3.8-flash',
        tokens_used: 64,
      },
    })

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Lantern light flickers across the clocktower stones.')).toBeInTheDocument()
    })
    expect(screen.queryByTestId('deterministic-fallback-notice')).not.toBeInTheDocument()
  })

  it('clears deterministic fallback notice when a subsequent AI generation succeeds', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'Scary Station',
      status: 'active',
      story_language: 'Hindi',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 50,
      narrative_generated_scene_ids: [],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Platform Four',
        mood: 'भावपूर्ण',
        content: 'Initial scaffold.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([
      { id: 7, choice_text: 'Inspect the platform clock', risk_level: 'low', next_scene_id: 10 },
    ])
    actionApi.submitChoice.mockResolvedValue({
      story_id: 1,
      turn_number: 1,
      yugen_meter: 52,
      current_scene_id: 10,
      narrative_generated_scene_ids: [],
    })
    aiApi.generateNarrative
      .mockResolvedValueOnce({
        status: 'success',
        is_fallback: true,
        generation_source: 'deterministic_fallback',
        narrative: {
          narrative_text: 'Fallback prose.',
          scene_mood: 'भावपूर्ण',
          dialogue: [],
          model_name: 'deterministic-engine',
          tokens_used: 0,
        },
      })
      .mockResolvedValueOnce({
        status: 'success',
        is_fallback: false,
        generation_source: 'ai',
        scene: {
          id: 10,
          scene_number: 1,
          location: 'Platform Four',
          mood: 'भावपूर्ण',
          content: 'मेई लिन ने घड़ी की ओर देखा और रहस्य उजागर हुआ।',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
        narrative: {
          narrative_text: 'मेई लिन ने घड़ी की ओर देखा और रहस्य उजागर हुआ।',
          scene_mood: 'भावपूर्ण',
          dialogue: [],
          model_name: 'qwen3:4b-q4_K_M',
          tokens_used: 120,
        },
      })

    renderReader()

    await waitFor(() => {
      expect(screen.getByTestId('deterministic-fallback-notice')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Inspect the platform clock'))

    await waitFor(() => {
      expect(screen.getByText('मेई लिन ने घड़ी की ओर देखा और रहस्य उजागर हुआ।')).toBeInTheDocument()
    })
    expect(screen.queryByTestId('deterministic-fallback-notice')).not.toBeInTheDocument()
  })

  it('disables undo at turn 0 and executes undo cleanly on turn > 0', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 50,
      narrative_generated_scene_ids: [10],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Clocktower',
        mood: 'Tense',
        content: 'Initial scene.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])

    const firstRender = renderReader()

    await waitFor(() => {
      expect(screen.getByText('Initial scene.')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Menu'))
    expect(await screen.findByTestId('menu-undo-button')).toBeDisabled()
    firstRender.unmount()

    vi.clearAllMocks()

    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get
      .mockResolvedValueOnce({
        current_scene_id: 11,
        turn_number: 1,
        yugen_meter: 45,
        narrative_generated_scene_ids: [10, 11],
      })
      .mockResolvedValueOnce({
        current_scene_id: 10,
        turn_number: 0,
        yugen_meter: 50,
        narrative_generated_scene_ids: [10],
      })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Clocktower',
        mood: 'Tense',
        content: 'Initial scene.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
      {
        id: 11,
        scene_number: 2,
        location: 'Belfry',
        mood: 'Eerie',
        content: 'Second scene.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])
    actionApi.undo.mockResolvedValueOnce({
      story_id: 1,
      turn_number: 0,
      undone_turn: 1,
      current_scene_id: 10,
      scene_content: 'Initial scene.',
      scene_location: 'Clocktower',
      scene_mood: 'Tense',
      is_ending: false,
      yugen_meter: 50,
      story_status: 'active',
    })

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Second scene.')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Menu'))
    const undoBtn = await screen.findByTestId('menu-undo-button')
    expect(undoBtn).toBeEnabled()
    fireEvent.click(undoBtn)

    await waitFor(() => {
      expect(actionApi.undo).toHaveBeenCalledWith('1')
      expect(screen.getByText('Initial scene.')).toBeInTheDocument()
    })
  })

  it('handles undo API failure gracefully without corrupting current scene', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Seventh Chime',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 11,
      turn_number: 1,
      yugen_meter: 45,
      narrative_generated_scene_ids: [10, 11],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 11,
        scene_number: 2,
        location: 'Belfry',
        mood: 'Eerie',
        content: 'Second scene.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])
    actionApi.undo.mockRejectedValueOnce(new Error('Nothing to undo'))

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Second scene.')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Menu'))
    const undoBtn = await screen.findByTestId('menu-undo-button')
    fireEvent.click(undoBtn)

    await waitFor(() => {
      expect(actionApi.undo).toHaveBeenCalledWith('1')
      expect(screen.getByText('Second scene.')).toBeInTheDocument()
    })
  })

  it('transitions to new scene on choice click and does not abort narrative continuation', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'hello',
      status: 'active',
      story_language: 'English',
    })
    stateApi.get
      .mockResolvedValueOnce({
        current_scene_id: 10,
        turn_number: 0,
        yugen_meter: 50,
        narrative_generated_scene_ids: [10],
      })
      .mockResolvedValueOnce({
        current_scene_id: 11,
        turn_number: 1,
        yugen_meter: 55,
        narrative_generated_scene_ids: [10],
      })
    scenesApi.list
      .mockResolvedValueOnce([
        {
          id: 10,
          scene_number: 1,
          location: 'Bamboo Clearing',
          mood: 'Eerie',
          content: 'Opening scene.',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
        {
          id: 11,
          scene_number: 2,
          location: 'Sunken Lantern Hollow',
          mood: 'Tense',
          content: 'Hollow seed.',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
      ])
      .mockResolvedValueOnce([
        {
          id: 10,
          scene_number: 1,
          location: 'Bamboo Clearing',
          mood: 'Eerie',
          content: 'Opening scene.',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
        {
          id: 11,
          scene_number: 2,
          location: 'Sunken Lantern Hollow',
          mood: 'Tense',
          content: 'Hollow seed.',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
      ])
    choicesApi.list
      .mockResolvedValueOnce([
        { id: 100, choice_text: 'Enter Sunken Lantern Hollow', next_scene_id: 11 },
      ])
      .mockResolvedValueOnce([])
    actionApi.submitChoice.mockResolvedValueOnce({
      story_id: 1,
      turn_number: 1,
      current_scene_id: 11,
      is_ending: false,
      yugen_meter: 55,
      achieved_endings: [],
    })
    let capturedSignal = null
    aiApi.generateNarrative.mockImplementationOnce((_storyId, _data, opts = {}) => {
      capturedSignal = opts.signal || null
      return Promise.resolve({
        status: 'success',
        is_fallback: false,
        generation_source: 'ai',
        scene: {
          id: 11,
          scene_number: 2,
          location: 'Sunken Lantern Hollow',
          mood: 'Tense',
          content: 'You descend into Sunken Lantern Hollow.',
          scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
          is_ending: false,
        },
        narrative: {
          narrative_text: 'You descend into Sunken Lantern Hollow.',
          scene_mood: 'Tense',
          dialogue: [],
          model_name: 'gemini-3.8-flash',
          tokens_used: 48,
        },
      })
    })

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Enter Sunken Lantern Hollow')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByText('Enter Sunken Lantern Hollow'))

    await waitFor(() => {
      expect(screen.getByText('You descend into Sunken Lantern Hollow.')).toBeInTheDocument()
    })
    expect(capturedSignal).not.toBeNull()
    expect(capturedSignal.aborted).toBe(false)
  })

  it('displays EndingScreen and hides playable choices when story reaches completion', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'hello',
      status: 'completed',
      story_language: 'English',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 20,
      turn_number: 2,
      yugen_meter: 30,
      narrative_generated_scene_ids: [10, 20],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 20,
        scene_number: 5,
        location: 'Forest Mist Altar',
        mood: 'Resolved',
        content: 'You shatter the ancient pact at its source, releasing the bound spirits.',
        scene_image_url: '/assets/backgrounds/rain-soaked-shrine.png',
        is_ending: true,
      },
    ])
    choicesApi.list.mockResolvedValue([
      { id: 999, choice_text: 'Should not render on ending', next_scene_id: 20 },
    ])

    renderReader()

    await waitFor(() => {
      expect(
        screen.getByText('You shatter the ancient pact at its source, releasing the bound spirits.')
      ).toBeInTheDocument()
    })
    expect(screen.queryByText('Should not render on ending')).not.toBeInTheDocument()
    expect(choicesApi.list).not.toHaveBeenCalled()
    expect(aiApi.getDynamicChoices).not.toHaveBeenCalled()
  })

  it('preserves user-selected cover_image_url on scene 1 without triggering generateImage', async () => {
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'Missing at Platform Four',
      status: 'active',
      story_language: 'English',
      cover_image_url: '/assets/story-covers/cover-silent-station.png',
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 10,
      turn_number: 0,
      yugen_meter: 50,
      narrative_generated_scene_ids: [10],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 10,
        scene_number: 1,
        location: 'Silent Station Platform',
        mood: 'Tense',
        content: 'Opening platform scene.',
        scene_image_url: null,
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])

    renderReader()

    await waitFor(() => {
      expect(screen.getByText('Opening platform scene.')).toBeInTheDocument()
    })
    expect(scenesApi.generateImage).not.toHaveBeenCalled()
  })

  it('keeps user-selected cover_image_url permanent on scene 2+ and ending even if scene_image_url differs', async () => {
    const selectedCover = '/assets/story-covers/cover-silent-station.png'
    storiesApi.get.mockResolvedValue({
      id: 1,
      title: 'The Last Train Never Arrived',
      status: 'active',
      story_language: 'English',
      cover_image_url: selectedCover,
    })
    stateApi.get.mockResolvedValue({
      current_scene_id: 11,
      turn_number: 1,
      yugen_meter: 50,
      narrative_generated_scene_ids: [10, 11],
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 11,
        scene_number: 2,
        location: 'Old Signal Box',
        mood: 'Tense',
        content: 'Scene 2 investigating the missing train.',
        scene_image_url: '/assets/backgrounds/unrelated-generated.png',
        is_ending: false,
      },
    ])
    choicesApi.list.mockResolvedValue([])

    const { container } = renderReader()

    await waitFor(() => {
      expect(screen.getByText('Scene 2 investigating the missing train.')).toBeInTheDocument()
    })
    expect(scenesApi.generateImage).not.toHaveBeenCalled()
    const bgDiv = container.querySelector('.reader-shell > div')
    expect(bgDiv.style.backgroundImage).toContain(selectedCover)
  })

  it('opens Memory Vault once without infinite re-fetching when runtimeMemories is undefined', async () => {
    memoriesApi.list.mockResolvedValue([
      {
        id: 42,
        event: 'Discovered the hidden timetable under the lantern.',
        type: 'player_choice',
        importance: 85,
        emotional_weight: 20,
        status: 'normal',
        created_turn: 1,
      },
    ])

    const onClose = vi.fn()
    const { rerender } = render(
      <LanguageProvider>
        <MemoriesModal
          isOpen={true}
          onClose={onClose}
          storyId="1"
          runtimeMemories={undefined}
          storyTitle="The Last Train"
        />
      </LanguageProvider>
    )

    await waitFor(() => {
      expect(screen.getByText(/Discovered the hidden timetable under the lantern/i)).toBeInTheDocument()
    })

    // Re-rendering with runtimeMemories still undefined must NOT re-trigger memoriesApi.list
    rerender(
      <LanguageProvider>
        <MemoriesModal
          isOpen={true}
          onClose={onClose}
          storyId="1"
          runtimeMemories={undefined}
          storyTitle="The Last Train"
        />
      </LanguageProvider>
    )

    expect(memoriesApi.list).toHaveBeenCalledTimes(1)
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})
