import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import StoryReaderPage from '../pages/StoryReaderPage'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'
import {
  storiesApi,
  scenesApi,
  choicesApi,
  stateApi,
  actionApi,
  endingsApi,
  aiApi,
} from '../api/client'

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
  },
  endingsApi: {
    list: vi.fn(),
  },
  aiApi: {
    getDynamicChoices: vi.fn(() => Promise.resolve({ generation_status: 'success', choices: [] })),
    generateNarrative: vi.fn(() =>
      Promise.resolve({
        status: 'success',
        narrative: {
          narrative_text: 'The lantern reveals the keeper’s final vow, and the hearth burns forever.',
          dialogue: [{ character_name: 'Aiko', dialogue: 'We can finally rest.' }],
        },
      })
    ),
  },
}))

describe('Ending Page Lifecycle & Regression Tests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  function renderReader(initialPath = '/stories/10') {
    return render(
      <MemoryRouter initialEntries={[initialPath]}>
        <LanguageProvider>
          <ToastProvider>
            <Routes>
              <Route path="/stories/:storyId" element={<StoryReaderPage />} />
              <Route path="/stories/new" element={<div>New Story Route</div>} />
              <Route path="/dashboard" element={<div>Dashboard Route</div>} />
            </Routes>
          </ToastProvider>
        </LanguageProvider>
      </MemoryRouter>
    )
  }

  it('transitions from active scene to EndingScreen upon selecting final choice and links to /stories/new', async () => {
    storiesApi.get
      .mockResolvedValueOnce({ id: 10, title: 'Lanterns of Mayoiga', status: 'active', story_language: 'English' })
      .mockResolvedValueOnce({ id: 10, title: 'Lanterns of Mayoiga', status: 'completed', story_language: 'English' })

    scenesApi.list.mockResolvedValue([
      { id: 1, scene_number: 1, location: 'Inner Sanctum', mood: 'Tense', content: 'A threshold awaits.', is_ending: false },
      { id: 2, scene_number: 2, location: 'Timeless Sanctuary', mood: 'Serene', content: 'The hearth burns forever.', is_ending: true, scene_image_url: '/api/generated-images/end2.png' },
    ])

    stateApi.get
      .mockResolvedValueOnce({ current_scene_id: 1, turn_number: 1, yugen_meter: 55, characters: [{ id: 1, name: 'Aiko' }] })
      .mockResolvedValueOnce({ current_scene_id: 2, turn_number: 2, yugen_meter: 80, characters: [{ id: 1, name: 'Aiko' }] })

    choicesApi.list.mockResolvedValue([
      { id: 99, choice_text: 'Light the guardian flame' },
    ])

    actionApi.submitChoice.mockResolvedValue({
      story_id: 10,
      turn_number: 2,
      current_scene_id: 2,
      is_ending: true,
      achieved_endings: [{ id: 2, name: 'Timeless Sanctuary', seal_text: '霧の守り人' }],
    })

    endingsApi.list.mockResolvedValue([
      { id: 1, name: 'Unveiled Dawn', seal_text: '夜明け' },
      { id: 2, name: 'Timeless Sanctuary', seal_text: '霧の守り人' },
    ])

    renderReader('/stories/10')

    const choiceBtn = await screen.findByRole('button', { name: /Light the guardian flame/i })
    fireEvent.click(choiceBtn)

    // EndingScreen should render the achieved ending (NOT list[0] 'Unveiled Dawn')
    expect(await screen.findByRole('heading', { name: 'Timeless Sanctuary' })).toBeInTheDocument()
    expect(screen.getByText(/The hearth burns forever/i)).toBeInTheDocument()

    // New Story CTA on EndingScreen must point to /stories/new (not broken /create)
    const newStoryLink = screen.getByRole('link', { name: /Begin New Story|Begin/i })
    expect(newStoryLink).toHaveAttribute('href', '/stories/new')

    // Ending narrative generation fires and renders on EndingScreen
    expect(aiApi.generateNarrative).toHaveBeenCalledWith(
      '10',
      { choice_text: 'Light the guardian flame' },
      expect.any(Object)
    )
    expect(
      await screen.findByText(/The lantern reveals the keeper’s final vow/i)
    ).toBeInTheDocument()
    expect(screen.getByText(/We can finally rest/i)).toBeInTheDocument()
  })

  it('displays EndingScreen on refresh / direct open of a completed story even if endingsApi fails', async () => {
    storiesApi.get.mockResolvedValue({
      id: 11,
      title: 'Blackwood Abbey',
      status: 'completed',
      story_language: 'English',
      cover_image_url: '/api/generated-images/abbey_cover.png',
    })
    scenesApi.list.mockResolvedValue([
      { id: 5, scene_number: 1, location: 'Chapel Nave', mood: 'Quiet', content: 'Candles flicker.', is_ending: false },
      { id: 6, scene_number: 2, location: 'Dawn Belltower', mood: 'Calm', content: 'Morning breaks over the abbey.', is_ending: true },
    ])
    // Even if runtime state still points to scene 5, completed story resolves to ending scene 6
    stateApi.get.mockResolvedValue({
      current_scene_id: 5,
      turn_number: 4,
      yugen_meter: 70,
      characters: [],
    })
    endingsApi.list.mockRejectedValue(new Error('Endings endpoint unavailable'))

    renderReader('/stories/11')

    expect(await screen.findByRole('heading', { name: 'Dawn Belltower' })).toBeInTheDocument()
    expect(screen.getByText(/Morning breaks over the abbey/i)).toBeInTheDocument()
  })

  it('shows recoverable error screen when an active story has no valid current scene', async () => {
    storiesApi.get.mockResolvedValue({ id: 12, title: 'Broken Story', status: 'active' })
    scenesApi.list.mockResolvedValue([])
    stateApi.get.mockResolvedValue({ current_scene_id: null, turn_number: 1, yugen_meter: 50, characters: {} })

    renderReader('/stories/12')

    expect(await screen.findByRole('button', { name: /Try Again|Retry/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Return|Dashboard/i })).toHaveAttribute('href', '/dashboard')
  })

  it('renders active scene dialogue cleanly when runtime.characters is a backend dictionary object', async () => {
    storiesApi.get.mockResolvedValue({ id: 4494, title: 'house', status: 'active', story_language: 'French' })
    scenesApi.list.mockResolvedValue([
      {
        id: 13132,
        scene_number: 6,
        location: 'Le Sanctum Intérieur',
        mood: 'Profond et résonnant',
        content: 'Aoi: "Yūgen—La beauté subtile des mystères."\nLes lanternes s’illuminent.',
        is_ending: false,
      },
    ])
    stateApi.get.mockResolvedValue({
      current_scene_id: 13132,
      turn_number: 6,
      yugen_meter: 50,
      characters: {
        Aoi: { name: 'Aoi', role: 'Archivist', portrait_image_url: '/api/generated-images/aoi_4494.png' },
      },
    })
    choicesApi.list.mockResolvedValue([{ id: 1, choice_text: 'Allumer la flamme' }])

    renderReader('/stories/4494')

    expect(await screen.findByText(/Les lanternes s’illuminent/i)).toBeInTheDocument()
    const portrait = screen.getByAltText('Aoi')
    expect(portrait).toHaveAttribute('src', '/api/generated-images/aoi_4494.png')
  })
})
