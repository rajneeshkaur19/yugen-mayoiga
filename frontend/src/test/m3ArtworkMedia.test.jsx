import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import ArtworkGalleryModal from '../components/story/ArtworkGalleryModal'
import StoryReaderPage from '../pages/StoryReaderPage'
import { LanguageProvider } from '../context/LanguageContext'
import { ToastProvider } from '../context/ToastContext'
import { storiesApi, scenesApi, choicesApi, stateApi, aiApi } from '../api/client'

vi.mock('../api/client', () => ({
  resolveAssetUrl: (url) => url,
  storiesApi: {
    get: vi.fn(),
    list: vi.fn(),
    generateCover: vi.fn(),
    uploadCover: vi.fn(),
    getArtworkGallery: vi.fn(),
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
    getDynamicChoices: vi.fn(() =>
      Promise.resolve({ generation_status: 'success', choices: [] })
    ),
    generateLocationImage: vi.fn(),
  },
  charactersApi: {
    list: vi.fn(() => Promise.resolve([])),
    generatePortrait: vi.fn(),
  },
}))

describe('M3 Artwork & Media Intelligence UI', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders ArtworkGalleryModal loading skeleton, items, filters, and lightbox', async () => {
    let resolveGallery
    storiesApi.getArtworkGallery.mockImplementationOnce(
      () => new Promise((resolve) => { resolveGallery = resolve })
    )

    render(
      <ArtworkGalleryModal
        isOpen
        onClose={vi.fn()}
        storyId={10}
        storyTitle="Orbital Ghost"
      />
    )

    expect(screen.getByTestId('gallery-skeleton')).toBeInTheDocument()

    resolveGallery({
      story_id: 10,
      story_title: 'Orbital Ghost',
      items: [
        {
          item_id: 'cover-10',
          category: 'cover',
          title: 'Orbital Ghost',
          subtitle: 'Sci-Fi',
          image_url: '/api/generated-images/cover_10.png',
          image_status: 'generated',
        },
        {
          item_id: 'scene-1',
          category: 'scene',
          title: 'Cryo Bay',
          subtitle: 'Cold',
          image_url: '/assets/fallbacks/cryo.jpg',
          image_status: 'fallback',
          scene_id: 1,
          scene_number: 1,
        },
        {
          item_id: 'character-3',
          category: 'portrait',
          title: 'Dr. Vance',
          subtitle: 'Navigator',
          image_url: null,
          image_status: 'missing',
          character_id: 3,
        },
      ],
    })

    expect(await screen.findByText('Cryo Bay')).toBeInTheDocument()
    expect(screen.getByText('Dr. Vance')).toBeInTheDocument()
    expect(screen.getByText('Generated')).toBeInTheDocument()
    expect(screen.getByText('Fallback')).toBeInTheDocument()
    expect(screen.getByText('Missing')).toBeInTheDocument()

    // Filter to Portraits
    fireEvent.click(screen.getByRole('button', { name: /Portraits \(1\)/i }))
    expect(screen.getByText('Dr. Vance')).toBeInTheDocument()
    expect(screen.queryByText('Cryo Bay')).not.toBeInTheDocument()

    // Filter back to All and open Lightbox on Cover
    fireEvent.click(screen.getByRole('button', { name: /All Artwork \(3\)/i }))
    fireEvent.click(screen.getByRole('button', { name: /Inspect Orbital Ghost/i }))
    expect(screen.getByRole('dialog', { name: /Lightbox preview for Orbital Ghost/i })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Close Preview/i }))
    expect(screen.queryByRole('dialog', { name: /Lightbox preview/i })).not.toBeInTheDocument()
  })

  it('shows non-blocking error banner with Retry when gallery load fails', async () => {
    storiesApi.getArtworkGallery
      .mockRejectedValueOnce(new Error('Network offline'))
      .mockResolvedValueOnce({
        story_id: 5,
        story_title: 'Blackwood Abbey',
        items: [
          {
            item_id: 'cover-5',
            category: 'cover',
            title: 'Blackwood Abbey',
            subtitle: 'Gothic Horror',
            image_url: '/api/generated-images/abbey.png',
            image_status: 'generated',
          },
        ],
      })

    render(
      <ArtworkGalleryModal
        isOpen
        onClose={vi.fn()}
        storyId={5}
        storyTitle="Blackwood Abbey"
      />
    )

    expect(await screen.findByText('Network offline')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Retry/i }))

    await waitFor(() => {
      expect(screen.getByText('Generated')).toBeInTheDocument()
    })
  })

  it('ignores stale gallery response when storyId changes mid-flight', async () => {
    let resolveFirst
    storiesApi.getArtworkGallery
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValueOnce({
        story_id: 2,
        story_title: 'New Story',
        items: [
          {
            item_id: 'cover-2',
            category: 'cover',
            title: 'Fresh Cover',
            subtitle: 'Adventure',
            image_url: '/api/generated-images/fresh.png',
            image_status: 'generated',
          },
        ],
      })

    const { rerender } = render(
      <ArtworkGalleryModal isOpen onClose={vi.fn()} storyId={1} storyTitle="Old Story" />
    )

    rerender(
      <ArtworkGalleryModal isOpen onClose={vi.fn()} storyId={2} storyTitle="New Story" />
    )

    expect(await screen.findByText('Fresh Cover')).toBeInTheDocument()

    // Resolve stale first request after second already rendered
    resolveFirst({
      story_id: 1,
      story_title: 'Old Story',
      items: [
        {
          item_id: 'cover-1',
          category: 'cover',
          title: 'Stale Cover',
          subtitle: 'Mystery',
          image_url: '/api/generated-images/stale.png',
          image_status: 'generated',
        },
      ],
    })

    await waitFor(() => {
      expect(screen.queryByText('Stale Cover')).not.toBeInTheDocument()
      expect(screen.getByText('Fresh Cover')).toBeInTheDocument()
    })
  })

  it('renders scene artwork and matched character portrait in StoryReaderPage', async () => {
    storiesApi.get.mockResolvedValue({
      id: 42,
      title: 'Sunken Astrolabe',
      genre: 'Adventure',
      tone: 'Wondrous',
      season: 'Autumn',
      story_language: 'English',
      cover_image_url: '/api/generated-images/cover_42.png',
    })
    scenesApi.list.mockResolvedValue([
      {
        id: 100,
        story_id: 42,
        scene_number: 1,
        location: 'Astrolabe Chamber',
        mood: 'Awed',
        content: 'Aiko: "The brass rings are turning again."\nGolden gears hum beneath the flooded dome.',
        scene_image_url: '/api/generated-images/scene_100.png',
      },
    ])
    choicesApi.list.mockResolvedValue([
      { id: 1, choice_text: 'Inspect the central dial' },
    ])
    stateApi.get.mockResolvedValue({
      current_scene_id: 100,
      characters: [
        {
          id: 7,
          name: 'Aiko',
          role: 'Archivist',
          portrait_image_url: '/api/generated-images/aiko_portrait.png',
        },
      ],
      memories: [],
      world_state: {},
    })

    render(
      <MemoryRouter initialEntries={['/stories/42']}>
        <LanguageProvider>
          <ToastProvider>
            <Routes>
              <Route path="/stories/:storyId" element={<StoryReaderPage />} />
            </Routes>
          </ToastProvider>
        </LanguageProvider>
      </MemoryRouter>
    )

    const sceneImg = await screen.findByAltText('Astrolabe Chamber')
    expect(sceneImg).toHaveAttribute('src', '/api/generated-images/scene_100.png')

    const portraitImg = await screen.findByAltText('Aiko')
    expect(portraitImg).toHaveAttribute('src', '/api/generated-images/aiko_portrait.png')
  })
})
