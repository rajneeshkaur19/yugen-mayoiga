import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, NavLink, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { useLanguage } from '../context/LanguageContext'
import { storiesApi } from '../api/client'
import ArtworkGalleryModal from '../components/story/ArtworkGalleryModal'
import './dashboard.css'

/**
 * Maps stories to relevant environmental cover artwork with support for generated cover_image_url.
 */
function getStoryDefaultCover(story) {
  const title = (story?.title || '').toLowerCase()
  const genre = (story?.genre || '').toLowerCase()

  if (title.includes('abandoned') || title.includes('house') || title.includes('mayoiga')) {
    return '/assets/story-covers/cover-abandoned-house.png'
  }
  if (title.includes('station') || title.includes('train') || genre.includes('thriller')) {
    return '/assets/story-covers/cover-silent-station.png'
  }
  if (title.includes('letter') || title.includes('midnight') || genre.includes('romance')) {
    return '/assets/story-covers/cover-midnight-letters.png'
  }
  if (title.includes('shrine') || title.includes('rain') || genre.includes('horror')) {
    return '/assets/story-covers/cover-shrine-rain.png'
  }
  if (title.includes('bamboo') || title.includes('forest') || genre.includes('adventure')) {
    return '/assets/story-covers/cover-bamboo-forest.png'
  }
  return '/assets/story-covers/cover-lost-village.png'
}

function getStoryCover(story) {
  if (story?.cover_image_url) {
    return story.cover_image_url
  }
  return getStoryDefaultCover(story)
}

/**
 * Returns an authentic thematic Kanji stamp for cards.
 */
function getStoryKanji(story) {
  const genre = (story?.genre || '').toLowerCase()
  if (genre.includes('mystery')) return '迷'
  if (genre.includes('thriller')) return '怖'
  if (genre.includes('fantasy')) return '幻'
  if (genre.includes('romance')) return '愛'
  if (genre.includes('horror')) return '怪'
  return '幽'
}

function SanctuaryBrand({ t, onNavigate }) {
  return (
    <Link
      to="/dashboard"
      onClick={onNavigate}
      className="group flex min-w-0 items-center gap-3"
    >
      <span className="dashboard-brand-emblem flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl">
        <svg viewBox="0 0 40 40" className="h-8 w-8" fill="none" aria-hidden="true">
          <path d="M8 29 15 11l10 16 7-14M8 29l17-2" stroke="currentColor" strokeWidth="1.1" />
          <circle cx="8" cy="29" r="2.1" fill="currentColor" />
          <circle cx="15" cy="11" r="2.5" fill="currentColor" />
          <circle cx="25" cy="27" r="2" fill="currentColor" />
          <circle cx="32" cy="13" r="2.3" fill="currentColor" />
          <circle cx="20" cy="7" r="1" fill="currentColor" opacity=".65" />
          <circle cx="34" cy="31" r="1" fill="currentColor" opacity=".55" />
        </svg>
      </span>
      <span className="min-w-0">
        <span className="block truncate font-cinematic text-[1.03rem] font-semibold tracking-[0.16em] text-[#F1EEE8] transition-colors group-hover:text-[#D9C9A8]">
          YŪGEN MAYOIGA
        </span>
        <span className="mt-1 block text-[9px] uppercase tracking-[0.25em] text-[#858A8D]">
          {t.dashboard.storySanctuary}
        </span>
      </span>
    </Link>
  )
}

function ConstellationNavigation({ featuredStory, onNavigate, onOpenPreferences, t }) {
  const itemClass = ({ isActive }) =>
    `dashboard-constellation-link group flex min-h-12 items-center gap-3 rounded-xl px-3 py-2 text-sm transition-all duration-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8] ${
      isActive
        ? 'is-active border border-[#C4AD88]/20 bg-white/[0.055] text-[#F1EEE8]'
        : 'border border-transparent text-[#B5B2AC] hover:border-white/[0.07] hover:bg-white/[0.035] hover:text-[#F1EEE8]'
    }`

  return (
    <nav
      aria-label={t.dashboard.storySanctuary}
      className="dashboard-constellation-nav mt-8 space-y-2"
    >
      <NavLink to="/dashboard" end onClick={onNavigate} className={itemClass}>
        <span className="dashboard-constellation-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.45">
            <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 5.5c2.6-.9 5-.3 7.5 1.3 2.5-1.6 4.9-2.2 7.5-1.3v13c-2.6-.9-5-.3-7.5 1.3-2.5-1.6-4.9-2.2-7.5-1.3v-13Z" />
            <path strokeLinecap="round" d="M12 7v12.8" />
          </svg>
        </span>
        <span className="relative z-[1]">{t.dashboard.chronicleLibrary}</span>
      </NavLink>

      <NavLink to="/stories/new" onClick={onNavigate} className={itemClass}>
        <span className="dashboard-constellation-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path strokeLinecap="round" d="M12 5v14M5 12h14" />
            <circle cx="12" cy="12" r="8.5" />
          </svg>
        </span>
        <span className="relative z-[1]">{t.dashboard.newStory}</span>
      </NavLink>

      {featuredStory && (
        <NavLink
          to={`/stories/${featuredStory.id}`}
          onClick={onNavigate}
          className={itemClass}
        >
          <span className="dashboard-constellation-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
              <circle cx="12" cy="12" r="8.5" />
              <path strokeLinecap="round" strokeLinejoin="round" d="m10 8.5 5.5 3.5-5.5 3.5v-7Z" />
            </svg>
          </span>
          <span className="relative z-[1]">{t.dashboard.continuePlaying}</span>
          <span className="dashboard-journey-spark ml-auto" aria-hidden="true">✦</span>
        </NavLink>
      )}

      <button
        type="button"
        onClick={() => {
          onNavigate?.()
          onOpenPreferences()
        }}
        aria-haspopup="dialog"
        aria-controls="dashboard-preferences-dialog"
        className="dashboard-constellation-link group flex min-h-12 w-full items-center gap-3 rounded-xl border border-transparent px-3 py-2 text-left text-sm text-[#B5B2AC] transition-all duration-300 hover:border-white/[0.07] hover:bg-white/[0.035] hover:text-[#F1EEE8] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8]"
      >
        <span className="dashboard-constellation-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4">
            <circle cx="12" cy="12" r="3" />
            <path strokeLinecap="round" strokeLinejoin="round" d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-1.7 2.9-.2-.1a1.7 1.7 0 0 0-1.8.1l-.2.1h-3.4l-.1-.2a1.7 1.7 0 0 0-1.5-1 1.7 1.7 0 0 0-.8.2l-.2.1-2.9-1.7.1-.2a1.7 1.7 0 0 0-.1-1.8l-.1-.2v-3.4l.2-.1a1.7 1.7 0 0 0 .8-1.5 1.7 1.7 0 0 0-.2-.8l-.1-.2 1.7-2.9.2.1a1.7 1.7 0 0 0 1.8-.1l.2-.1h3.4l.1.2a1.7 1.7 0 0 0 1.5 1 1.7 1.7 0 0 0 .8-.2l.2-.1 2.9 1.7-.1.2a1.7 1.7 0 0 0 .1 1.8l.1.2v3.4l-.2.1a1.7 1.7 0 0 0-.8 1.5" />
          </svg>
        </span>
        <span className="relative z-[1]">{t.dashboard.preferences}</span>
      </button>
    </nav>
  )
}

function AccountSanctuary({ user, storyCount, loading, hasError, langCode, onLogout, t }) {
  const displayName = user?.username || user?.email
  const initials = displayName?.trim().charAt(0).toLocaleUpperCase(langCode.toLowerCase())
  const formattedCount = loading || hasError
    ? '—'
    : new Intl.NumberFormat(langCode.toLowerCase()).format(storyCount)
  const chronicleCount = loading || hasError
    ? '—'
    : (storyCount === 1
      ? t.dashboard.chronicleCountSingular
      : t.dashboard.chronicleCountPlural
    ).replace('{count}', formattedCount)

  return (
    <section className="dashboard-account mt-auto border-t border-white/[0.09] pt-5">
      <p className="mb-3 px-1 text-[9px] font-medium uppercase tracking-[0.24em] text-[#858A8D]">
        {t.dashboard.accountInformation}
      </p>
      <details className="dashboard-account-details group">
        <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl p-2 transition hover:bg-white/[0.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8] [&::-webkit-details-marker]:hidden">
          <span className="dashboard-account-avatar flex h-10 w-10 shrink-0 items-center justify-center rounded-full font-cinematic text-sm text-[#D9C9A8]" aria-hidden="true">
            {initials || (
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor">
                <path d="m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5L12 2Z" />
              </svg>
            )}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-xs font-medium text-[#F1EEE8]">
              {displayName || t.dashboard.accountInformation}
            </span>
            <span className="mt-1 block truncate text-[10px] text-[#858A8D]" aria-busy={loading}>
              {chronicleCount}
            </span>
          </span>
          <svg className="dashboard-account-chevron h-4 w-4 shrink-0 text-[#858A8D] transition-transform group-open:rotate-180" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <path d="m5 7.5 5 5 5-5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </summary>
        <div className="space-y-3 px-3 pb-3 pt-2 text-[11px]">
          {user?.username && (
            <div className="flex flex-col gap-1">
              <span className="text-[#858A8D]">{t.dashboard.usernameLabel}</span>
              <span className="break-all text-[#D7DCE0]">{user.username}</span>
            </div>
          )}
          {user?.email && (
            <div className="flex flex-col gap-1">
              <span className="text-[#858A8D]">{t.dashboard.emailLabel}</span>
              <span className="break-all text-[#D7DCE0]">{user.email}</span>
            </div>
          )}
          <div className="flex items-center justify-between gap-3 border-t border-white/[0.07] pt-3">
            <span className="text-[#858A8D]">{t.dashboard.chroniclesSaved}</span>
            <span className="font-mono text-[#D9C9A8]" aria-busy={loading}>{formattedCount}</span>
          </div>
        </div>
      </details>
      <button
        type="button"
        onClick={onLogout}
        className="mt-3 flex w-full items-center gap-3 rounded-xl border border-white/[0.08] bg-black/10 px-3 py-2.5 text-xs text-[#B5B2AC] transition hover:border-[#A33B42]/40 hover:bg-[#A33B42]/[0.08] hover:text-[#F1EEE8] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8]"
      >
        <svg className="h-4 w-4 text-[#A33B42]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" d="M10 17l5-5-5-5m5 5H3m9-9h5a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3h-5" />
        </svg>
        <span>{t.dashboard.signOut}</span>
      </button>
    </section>
  )
}

function SidebarContents({
  featuredStory,
  user,
  storyCount,
  loading,
  hasError,
  langCode,
  onLogout,
  onNavigate,
  onOpenPreferences,
  t,
}) {
  return (
    <div className="flex min-h-full flex-col">
      <SanctuaryBrand t={t} onNavigate={onNavigate} />
      <ConstellationNavigation
        featuredStory={featuredStory}
        onNavigate={onNavigate}
        onOpenPreferences={onOpenPreferences}
        t={t}
      />
      <AccountSanctuary
        user={user}
        storyCount={storyCount}
        loading={loading}
        hasError={hasError}
        langCode={langCode}
        onLogout={onLogout}
        t={t}
      />
    </div>
  )
}

export default function DashboardPage() {
  const { user, logout } = useAuth()
  const { showToast } = useToast()
  const { langCode, setLanguageCode, languages, t } = useLanguage()
  const navigate = useNavigate()

  const [stories, setStories] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [deletingStory, setDeletingStory] = useState(null)
  const [isDeleting, setIsDeleting] = useState(false)

  // Navigation & Filter state
  const [searchQuery, setSearchQuery] = useState('')
  const [selectedFilter, setSelectedFilter] = useState('all')
  const [sortBy, setSortBy] = useState('newest')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [settingsModalOpen, setSettingsModalOpen] = useState(false)
  const [galleryStory, setGalleryStory] = useState(null)
  const mobileMenuButtonRef = useRef(null)
  const mobileDrawerRef = useRef(null)

  const closeMobileNav = useCallback((restoreFocus = false) => {
    setMobileNavOpen(false)
    if (restoreFocus) {
      window.requestAnimationFrame(() => mobileMenuButtonRef.current?.focus())
    }
  }, [])

  useEffect(() => {
    if (!mobileNavOpen) return undefined

    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const drawer = mobileDrawerRef.current
    const focusableElements = drawer?.querySelectorAll(
      'a[href], button:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
    )
    focusableElements?.[0]?.focus()

    function handleDrawerKeyDown(event) {
      if (event.key === 'Escape') {
        event.preventDefault()
        closeMobileNav(true)
        return
      }

      if (event.key !== 'Tab' || !drawer) return
      const focusable = Array.from(drawer.querySelectorAll(
        'a[href], button:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
      ))
      if (!focusable.length) {
        event.preventDefault()
        drawer.focus()
        return
      }

      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    window.addEventListener('keydown', handleDrawerKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', handleDrawerKeyDown)
    }
  }, [mobileNavOpen, closeMobileNav])

  const loadStories = useCallback(async () => {
    setLoading(true)
    setError(false)
    try {
      const data = await storiesApi.list()
      setStories(Array.isArray(data) ? data : [])
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadStories()
  }, [loadStories])

  function handleLogout() {
    logout()
    showToast(t.ui.departed, 'success')
    navigate('/', { replace: true })
  }

  async function confirmDelete() {
    if (!deletingStory) return
    setIsDeleting(true)
    try {
      await storiesApi.delete(deletingStory.id)
      setStories((current) => current.filter((item) => item.id !== deletingStory.id))
      showToast(`"${deletingStory.title}" ${t.dashboard.deleteToast}`, 'success')
      setDeletingStory(null)
    } catch (err) {
      showToast(t.dashboard.deleteError, 'error')
    } finally {
      setIsDeleting(false)
    }
  }

  // Filter and sort computation
  const filteredStories = useMemo(() => {
    return stories
      .filter((story) => {
        const matchesSearch =
          (story.title || '').toLowerCase().includes(searchQuery.toLowerCase()) ||
          (story.genre || '').toLowerCase().includes(searchQuery.toLowerCase()) ||
          (story.theme || '').toLowerCase().includes(searchQuery.toLowerCase())

        if (!matchesSearch) return false

        if (selectedFilter === 'all') return true
        if (selectedFilter === 'in-progress') return story.status !== 'completed'
        if (selectedFilter === 'completed') return story.status === 'completed'
        return (story.genre || '').toLowerCase() === selectedFilter.toLowerCase()
      })
      .sort((a, b) => {
        if (sortBy === 'newest') {
          return new Date(b.created_at || 0) - new Date(a.created_at || 0)
        }
        if (sortBy === 'oldest') {
          return new Date(a.created_at || 0) - new Date(b.created_at || 0)
        }
        if (sortBy === 'title') {
          return (a.title || '').localeCompare(b.title || '')
        }
        return 0
      })
  }, [stories, searchQuery, selectedFilter, sortBy])

  // Identify featured story for prominent continue card
  // MUST strictly select an active in-progress story so "Resume Active Journey"
  // always opens an active playthrough, never a completed story's EndingScreen.
  // If no stories are active (e.g. all are completed), featuredStory is null.
  const featuredStory =
    stories.find(s => s.status !== 'completed' && s.status !== 'abandoned') || null

  return (
    <div className="flex min-h-screen min-w-0 bg-[#101317] font-sans text-[#F1EEE8] selection:bg-[#A33B42] selection:text-white">
      <aside className="dashboard-sidebar sticky top-0 hidden h-screen w-[18rem] shrink-0 overflow-y-auto border-r border-white/[0.08] p-6 md:flex">
        <SidebarContents
          featuredStory={featuredStory}
          user={user}
          storyCount={stories.length}
          loading={loading}
          hasError={error}
          langCode={langCode}
          onLogout={handleLogout}
          onOpenPreferences={() => setSettingsModalOpen(true)}
          t={t}
        />
      </aside>

      <header className="dashboard-mobile-header fixed inset-x-0 top-0 z-40 flex items-center justify-between border-b border-white/[0.08] px-4 py-3 backdrop-blur-xl md:hidden">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="dashboard-brand-emblem flex h-9 w-9 shrink-0 items-center justify-center rounded-xl">
            <svg viewBox="0 0 40 40" className="h-6 w-6" fill="none" aria-hidden="true">
              <path d="M8 29 15 11l10 16 7-14M8 29l17-2" stroke="currentColor" strokeWidth="1.3" />
              <circle cx="8" cy="29" r="2" fill="currentColor" />
              <circle cx="15" cy="11" r="2.3" fill="currentColor" />
              <circle cx="25" cy="27" r="1.8" fill="currentColor" />
              <circle cx="32" cy="13" r="2" fill="currentColor" />
            </svg>
          </span>
          <span className="truncate font-cinematic text-sm font-semibold tracking-[0.13em] text-[#F1EEE8]">
            YŪGEN MAYOIGA
          </span>
        </div>

        <button
          ref={mobileMenuButtonRef}
          type="button"
          onClick={() => setMobileNavOpen((open) => !open)}
          aria-label={t.ui.toggleMenu}
          aria-controls={mobileNavOpen ? 'dashboard-mobile-navigation' : undefined}
          aria-expanded={mobileNavOpen}
          className="ml-3 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/[0.035] text-[#D7DCE0] transition hover:border-[#C4AD88]/40 hover:text-[#D9C9A8] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8]"
        >
          {mobileNavOpen ? (
            <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          ) : (
            <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          )}
        </button>
      </header>

      {mobileNavOpen && (
        <div
          className="dashboard-mobile-overlay md:hidden"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeMobileNav(true)
          }}
        >
          <aside
            ref={mobileDrawerRef}
            id="dashboard-mobile-navigation"
            role="dialog"
            aria-modal="true"
            aria-label={t.dashboard.storySanctuary}
            tabIndex={-1}
            className="dashboard-sidebar dashboard-mobile-drawer flex h-full w-[min(88vw,22rem)] flex-col overflow-y-auto border-r border-white/[0.1] p-5 shadow-2xl"
          >
            <div className="mb-4 flex justify-end">
              <button
                type="button"
                onClick={() => closeMobileNav(true)}
                aria-label={t.dashboard.menuClose}
                className="flex h-10 w-10 items-center justify-center rounded-xl border border-white/10 text-[#B5B2AC] transition hover:border-[#C4AD88]/40 hover:text-[#F1EEE8] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#D9C9A8]"
              >
                <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
                  <path strokeLinecap="round" d="m6 6 12 12M18 6 6 18" />
                </svg>
              </button>
            </div>
            <SidebarContents
              featuredStory={featuredStory}
              user={user}
              storyCount={stories.length}
              loading={loading}
              hasError={error}
              langCode={langCode}
              onLogout={handleLogout}
              onNavigate={() => closeMobileNav()}
              onOpenPreferences={() => setSettingsModalOpen(true)}
              t={t}
            />
          </aside>
        </div>
      )}

      <main className="dashboard-content mx-auto min-w-0 w-full max-w-7xl flex-1 space-y-10 overflow-y-auto px-4 py-8 pt-20 sm:px-6 md:pt-10">
        {/* Welcome / Sanctuary Hero Header */}
        <section className="relative overflow-hidden rounded-2xl border border-white/[0.08] bg-[#171C21] p-8 sm:p-12 shadow-2xl">
          {/* Atmospheric Environmental Backdrop with Gradient */}
          <div
            className="absolute inset-0 bg-cover bg-center bg-no-repeat opacity-55 filter brightness-95 contrast-125"
            style={{ backgroundImage: "url('/assets/backgrounds/mayoiga-estate-night.png')" }}
          />
          <div className="absolute inset-0 bg-gradient-to-r from-[#171C21] via-[#171C21]/70 to-transparent" />

          <div className="relative z-10 max-w-2xl min-w-0">
            <div className="inline-flex items-center gap-2 rounded-full border border-[#C4AD88]/30 bg-[#101317]/80 px-3.5 py-1 text-xs text-[#C4AD88] font-mono mb-4">
              <span className="h-1.5 w-1.5 rounded-full bg-[#A33B42] animate-pulse" />
              <span>{t.dashboard.sanctuaryArchive}</span>
              <span className="text-[#858A8D]">· 迷い家</span>
            </div>

            <h1 className="font-cinematic text-3xl sm:text-4xl lg:text-5xl font-semibold tracking-wide text-[#F1EEE8] break-words [overflow-wrap:anywhere]">
              {t.dashboard.welcomeBack}, {user?.username || t.dashboard.wanderer}.
            </h1>

            <p className="font-cinematic text-lg italic text-[#D7DCE0] mt-3">
              {t.dashboard.welcomeQuote}
            </p>

            <p className="text-xs sm:text-sm text-[#858A8D] mt-3 leading-relaxed">
              {t.dashboard.welcomeBody}
            </p>

            <div className="mt-8 flex flex-wrap gap-4 items-center">
              <Link
                to="/stories/new"
                className="group flex items-center gap-2.5 rounded-lg border border-[#A33B42] bg-[#A33B42] px-6 py-3 text-xs sm:text-sm font-semibold text-[#F1EEE8] shadow-lg hover:bg-[#702B34] transition hover:shadow-[0_0_20px_rgba(163,59,66,0.5)]"
              >
                <span>{t.dashboard.beginNewStory}</span>
                <span className="text-[#C4AD88] transition-transform group-hover:translate-x-1">→</span>
              </Link>

              {featuredStory && (
                <Link
                  to={`/stories/${featuredStory.id}`}
                  className="rounded-lg border border-white/15 bg-[#1B2228]/80 px-6 py-3 text-xs sm:text-sm font-medium text-[#D7DCE0] hover:border-[#C4AD88]/50 hover:text-white transition backdrop-blur-sm"
                >
                  {t.dashboard.resumeJourney}
                </Link>
              )}
            </div>
          </div>
        </section>

        {/* ─────────────────────────────────────────────────────────────
            4. CONTINUE PLAYING (FEATURED ACTIVE STORY)
        ───────────────────────────────────────────────────────────── */}
        {featuredStory && (
          <section className="space-y-4">
            <div className="flex items-center justify-between border-b border-white/[0.08] pb-3">
              <div className="flex items-center gap-2">
                <span className="text-xs font-cinematic text-[#C4AD88]">✦</span>
                <h2 className="font-cinematic text-2xl font-semibold text-[#F1EEE8]">
                  {t.dashboard.continueJourney}
                </h2>
              </div>
              <span className="text-xs font-mono text-[#858A8D]">{t.dashboard.activeChronicle}</span>
            </div>

            <div className="group relative overflow-hidden rounded-2xl border border-white/[0.08] bg-[#171C21] transition hover:border-[#C4AD88]/40 hover:shadow-[0_15px_30px_rgba(0,0,0,0.5)]">
              <div className="grid lg:grid-cols-12 items-stretch">
                {/* Environmental Art Preview (Col 1-5) */}
                <div className="lg:col-span-5 relative h-56 sm:h-64 lg:h-auto overflow-hidden bg-[#101317]">
                  <img
                    src={getStoryCover(featuredStory)}
                    alt={featuredStory.title}
                    onError={(e) => {
                      e.currentTarget.onerror = null
                      e.currentTarget.src = getStoryDefaultCover(featuredStory)
                    }}
                    className="h-full w-full object-cover transition-transform duration-700 group-hover:scale-105"
                  />
                  <div className="absolute inset-0 bg-gradient-to-t lg:bg-gradient-to-r from-[#171C21] via-transparent to-black/30" />

                  {/* Japanese Kanji Stamp */}
                  <span className="absolute top-4 left-4 rounded-md border border-white/20 bg-black/60 px-2 py-1 font-cinematic text-xs text-[#C4AD88] backdrop-blur-sm">
                    {getStoryKanji(featuredStory)}
                  </span>
                </div>

                {/* Narrative Details (Col 6-12) */}
                <div className="lg:col-span-7 min-w-0 p-6 sm:p-8 flex flex-col justify-between">
                  <div>
                    <div className="flex items-center gap-3">
                      <span className="rounded-full bg-[#A33B42] px-3 py-0.5 text-[10px] font-semibold text-white">
                        {t.createOptions.genreNames[featuredStory.genre || 'Mystery'] || featuredStory.genre || t.createOptions.genreNames.Mystery}
                      </span>
                      <span className="text-xs text-[#858A8D] font-mono">
                        {t.createOptions.seasons[featuredStory.season || 'Autumn'] || featuredStory.season || t.createOptions.seasons.Autumn} · {t.createOptions.tones[featuredStory.tone || 'Melancholic'] || featuredStory.tone || t.createOptions.tones.Melancholic}
                      </span>
                    </div>

                    <h3 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition mt-2">
                      {featuredStory.title}
                    </h3>

                    <p className="mt-2 text-xs sm:text-sm text-[#858A8D] line-clamp-2 leading-relaxed">
                      {featuredStory.theme || t.dashboard.defaultTheme}
                    </p>
                  </div>

                  {/* Progress Bar & Actions */}
                  <div className="mt-6 pt-5 border-t border-white/[0.08] flex flex-col sm:flex-row sm:flex-wrap sm:items-center justify-between gap-4">
                    <div className="space-y-1.5 flex-1 min-w-[180px] sm:max-w-xs">
                      <div className="flex justify-between text-[11px] font-mono">
                        <span className="text-[#858A8D]">{t.dashboard.manuscriptState}</span>
                        <span className="text-[#C4AD88]">{t.dashboard.inProgress}</span>
                      </div>
                      <div className="h-1.5 w-full rounded-full bg-white/5 overflow-hidden">
                        <div className="h-full rounded-full bg-gradient-to-r from-[#A33B42] to-[#C4AD88] w-2/3" />
                      </div>
                    </div>

                    <Link
                      to={`/stories/${featuredStory.id}`}
                      className="inline-flex items-center justify-center gap-2 rounded-lg border border-[#A33B42] bg-[#A33B42] px-6 py-2.5 text-xs font-semibold text-[#F1EEE8] hover:bg-[#702B34] transition shadow-[0_0_15px_rgba(163,59,66,0.4)]"
                    >
                      <span>{t.dashboard.continueStory}</span>
                      <span>→</span>
                    </Link>
                  </div>
                </div>
              </div>
            </div>
          </section>
        )}

        {/* ─────────────────────────────────────────────────────────────
            5. STORY LIBRARY GRID WITH FILTERS & SEARCH
        ───────────────────────────────────────────────────────────── */}
        <section className="space-y-6">
          <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 border-b border-white/[0.08] pb-4">
            <div>
              <p className="text-xs uppercase tracking-widest text-[#C4AD88] font-mono">{t.dashboard.archiveCollection}</p>
              <h2 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] mt-1">
                {t.dashboard.title}
              </h2>
            </div>

            {/* Search Input & Controls */}
            <div className="flex flex-wrap items-center gap-3">
              {/* Search */}
              <div className="relative">
                <input
                  type="text"
                  placeholder={t.dashboard.searchPlaceholder}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-48 sm:w-60 rounded-lg border border-white/10 bg-[#101317] px-3.5 py-2 text-xs text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/50 transition"
                />
                {searchQuery && (
                  <button
                    onClick={() => setSearchQuery('')}
                    className="absolute right-2.5 top-2.5 text-xs text-[#858A8D] hover:text-white"
                  >
                    ✕
                  </button>
                )}
              </div>

              {/* Sort Dropdown */}
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                className="rounded-lg border border-white/10 bg-[#101317] px-3 py-2 text-xs text-[#D7DCE0] outline-none focus:border-[#C4AD88]/50 transition"
              >
                <option value="newest">{t.dashboard.newestFirst}</option>
                <option value="oldest">{t.dashboard.oldestFirst}</option>
                <option value="title">{t.dashboard.alphabetical}</option>
              </select>
            </div>
          </div>

          {/* Filter Pills */}
          <div className="flex items-center gap-2 overflow-x-auto pb-2 text-xs">
            {['all', 'in-progress', 'completed', 'Mystery', 'Psychological Thriller', 'Dark Fantasy', 'Sci-Fi', 'Gothic Horror', 'Adventure'].map((f) => (
              <button
                key={f}
                onClick={() => setSelectedFilter(f)}
                className={`rounded-lg px-3.5 py-1.5 capitalize transition whitespace-nowrap ${
                  selectedFilter.toLowerCase() === f.toLowerCase()
                    ? 'border border-[#C4AD88]/50 bg-[#C4AD88]/15 text-[#C4AD88]'
                    : 'border border-white/5 bg-[#171C21] text-[#858A8D] hover:text-[#D7DCE0]'
                }`}
              >
                {f === 'all'
                  ? t.dashboard.filterAll
                  : f === 'in-progress'
                    ? t.dashboard.filterActive
                    : f === 'completed'
                      ? t.dashboard.filterCompleted
                      : t.createOptions.genreNames[f] || f}
              </button>
            ))}
          </div>

          {/* Loading State (Catalog Skeletons) */}
          {loading && (
            <div className="space-y-6" data-testid="catalog-loading">
              <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
                {[1, 2, 3].map((idx) => (
                  <div
                    key={idx}
                    className="overflow-hidden rounded-2xl border border-white/[0.06] bg-[#171C21]/70"
                  >
                    <div className="aspect-video w-full animate-pulse bg-white/[0.05]" />
                    <div className="space-y-3 p-6">
                      <div className="h-3 w-24 animate-pulse rounded bg-white/[0.06]" />
                      <div className="h-6 w-3/4 animate-pulse rounded bg-white/[0.08]" />
                      <div className="h-3 w-full animate-pulse rounded bg-white/[0.05]" />
                    </div>
                  </div>
                ))}
              </div>
              <p className="text-center font-cinematic text-base text-[#858A8D]">{t.dashboard.loading}</p>
            </div>
          )}

          {/* Error State */}
          {!loading && error && (
            <div className="rounded-2xl border border-[#A33B42]/30 bg-[#171C21] p-8 text-center space-y-4">
              <p className="text-sm text-[#A33B42]">{t.dashboard.archiveError}</p>
              <button
                onClick={loadStories}
                className="rounded-lg bg-[#A33B42] px-5 py-2 text-xs font-semibold text-white hover:bg-[#702B34] transition"
              >
                {t.dashboard.reopenArchive}
              </button>
            </div>
          )}

          {/* Empty State */}
          {!loading && !error && filteredStories.length === 0 && (
            <div className="rounded-2xl border border-dashed border-white/10 bg-[#171C21]/40 py-20 px-6 text-center max-w-xl mx-auto space-y-5">
              <div className="inline-flex h-12 w-12 items-center justify-center rounded-full border border-[#C4AD88]/30 bg-[#101317] text-[#C4AD88]">
                <svg className="h-6 w-6" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M2 5h20v2H2V5zm3 3h14v2H5V8zm2 3h2v11H7V11zm8 0h2v11h-2V11zM1 3h22v2H1V3z" />
                </svg>
              </div>
              <h3 className="font-cinematic text-3xl font-semibold text-[#F1EEE8]">
                {t.dashboard.emptyHeading}
              </h3>
              <p className="text-xs text-[#858A8D] leading-relaxed">
                {searchQuery
                  ? t.dashboard.emptyFiltered
                  : t.dashboard.emptyAll}
              </p>
              <div>
                <Link
                  to="/stories/new"
                  className="inline-flex items-center gap-2 rounded-lg border border-[#A33B42] bg-[#A33B42] px-6 py-2.5 text-xs font-semibold text-white shadow hover:bg-[#702B34] transition"
                >
                  <span>{t.dashboard.beginFirstStory}</span>
                  <span>→</span>
                </Link>
              </div>
            </div>
          )}

          {/* Stories Grid */}
          {!loading && !error && filteredStories.length > 0 && (
            <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {filteredStories.map((story) => (
                <article
                  key={story.id}
                  className="group flex flex-col justify-between overflow-hidden rounded-2xl border border-white/[0.08] bg-[#171C21] transition hover:border-[#C4AD88]/40 hover:shadow-[0_15px_30px_rgba(0,0,0,0.6)]"
                >
                  {/* Environmental Image Header (Aspect-Preserved 16:9) */}
                  <div className="relative aspect-video w-full overflow-hidden bg-[#101317]">
                    <img
                      src={getStoryCover(story)}
                      alt={story.title}
                      loading="lazy"
                      onError={(e) => {
                        e.currentTarget.onerror = null
                        e.currentTarget.src = getStoryDefaultCover(story)
                      }}
                      className="h-full w-full object-cover transition-transform duration-700 group-hover:scale-105"
                    />
                    <div className="absolute inset-0 bg-gradient-to-t from-[#171C21] via-transparent to-black/40" />

                    {/* Japanese Kanji Stamp */}
                    <span className="absolute top-3 right-3 rounded-md border border-white/20 bg-black/60 px-2 py-0.5 font-cinematic text-xs text-[#C4AD88] backdrop-blur-sm">
                      {getStoryKanji(story)}
                    </span>

                    {/* Genre Tag */}
                    <span className="absolute bottom-3 left-4 rounded-full bg-[#A33B42] px-2.5 py-0.5 text-[10px] font-semibold text-white">
                      {t.createOptions.genreNames[story.genre || 'Mystery'] || story.genre || t.createOptions.genreNames.Mystery}
                    </span>
                  </div>

                  {/* Card Body */}
                  <div className="flex flex-1 flex-col justify-between p-6">
                    <div>
                      <div className="flex items-center justify-between text-[11px] text-[#858A8D] font-mono">
                        <span>{t.createOptions.seasons[story.season || 'Autumn'] || story.season || t.createOptions.seasons.Autumn} · {t.createOptions.tones[story.tone || 'Atmospheric'] || story.tone || t.createOptions.tones.Atmospheric}</span>
                        {story.status === 'completed' ? (
                          <span className="inline-flex items-center gap-1 rounded-full border border-[#C4AD88]/50 bg-[#C4AD88]/10 px-2 py-0.5 text-[10px] font-semibold text-[#C4AD88]">
                            ✦ {t.dashboard.completed}
                          </span>
                        ) : (
                          <span className="capitalize text-[#C4AD88]">
                            {story.status === 'in-progress'
                              ? t.dashboard.inProgress
                              : story.status === 'active' || !story.status
                                ? t.dashboard.statusActive
                                : story.status}
                          </span>
                        )}
                      </div>

                      <Link to={`/stories/${story.id}`}>
                        <h3 className="font-cinematic text-2xl font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition mt-2">
                          {story.title}
                        </h3>
                      </Link>

                      <p className="mt-2 text-xs text-[#858A8D] line-clamp-2 leading-relaxed">
                        {story.theme || t.dashboard.defaultTheme}
                      </p>
                    </div>

                    {/* Footer Actions */}
                    <div className="mt-6 pt-4 border-t border-white/[0.08] flex items-center justify-between gap-2">
                      <Link
                        to={`/stories/${story.id}`}
                        className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition"
                      >
                        <span>{t.dashboard.openStory}</span>
                        <span>→</span>
                      </Link>

                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setGalleryStory(story)}
                          aria-label={`View artwork gallery for ${story.title}`}
                          title="Artwork Gallery"
                          className="rounded-lg border border-white/10 bg-white/[0.03] px-2.5 py-1.5 text-[11px] text-[#C4AD88] hover:border-[#C4AD88]/40 hover:bg-[#C4AD88]/10 transition"
                        >
                          Gallery
                        </button>

                        <button
                          type="button"
                          onClick={() => setDeletingStory(story)}
                          className="rounded-lg border border-white/5 p-2 text-xs text-[#858A8D] hover:border-[#A33B42]/50 hover:bg-[#A33B42]/10 hover:text-[#A33B42] transition"
                          title={t.ui.deleteStory}
                        >
                          <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                          </svg>
                        </button>
                      </div>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      </main>

      {/* ─────────────────────────────────────────────────────────────
          6. MODALS: DELETE CONFIRMATION & SETTINGS
      ───────────────────────────────────────────────────────────── */}
      {/* Delete Confirmation Modal */}
      {deletingStory && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div onClick={() => setDeletingStory(null)} className="fixed inset-0 bg-black/80 backdrop-blur-md" />
          <div className="relative z-10 w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-[#14191E] text-[#F1EEE8] shadow-2xl p-6 sm:p-8 space-y-6">
            <div className="flex items-center gap-3 text-[#A33B42]">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#A33B42]/20 border border-[#A33B42]/40">
                <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                </svg>
              </div>
              <h3 className="font-cinematic text-2xl font-semibold text-[#F1EEE8]">
                {t.dashboard.deleteTitle}
              </h3>
            </div>

            <p className="text-xs text-[#858A8D] leading-relaxed">
              {t.dashboard.deleteWarningBefore} <strong className="text-[#F1EEE8]">"{deletingStory.title}"</strong>? {t.dashboard.deleteWarning}
            </p>

            <div className="flex justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setDeletingStory(null)}
                className="rounded-lg border border-white/10 px-4 py-2 text-xs text-[#858A8D] hover:text-white transition"
              >
                {t.dashboard.cancel}
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={confirmDelete}
                className="rounded-lg border border-[#A33B42] bg-[#A33B42] px-5 py-2 text-xs font-semibold text-white hover:bg-[#702B34] transition disabled:opacity-50"
              >
                {isDeleting ? t.dashboard.dissolving : t.dashboard.deleteConfirm}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Preferences / Settings Modal */}
      {settingsModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div onClick={() => setSettingsModalOpen(false)} className="fixed inset-0 bg-black/80 backdrop-blur-md" />
          <div className="relative z-10 w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-[#14191E] text-[#F1EEE8] shadow-2xl p-6 sm:p-8 space-y-6">
            <div className="flex items-center justify-between border-b border-white/10 pb-4">
              <div>
                <h3 className="font-cinematic text-2xl font-semibold text-[#F1EEE8]">{t.dashboard.sanctuarySettings}</h3>
                <p className="text-xs text-[#858A8D] mt-0.5">{t.dashboard.customization}</p>
              </div>
              <button onClick={() => setSettingsModalOpen(false)} aria-label={t.dashboard.close} className="text-[#858A8D] hover:text-white">✕</button>
            </div>

            <div className="space-y-4 text-xs">
              <div className="flex justify-between items-center p-3 rounded-lg border border-white/5 bg-[#101317]">
                <span className="text-[#D7DCE0]">{t.dashboard.interfaceAesthetic}</span>
                <span className="font-mono text-[#C4AD88]">{t.dashboard.obsidianActive}</span>
              </div>
              <div className="flex justify-between items-center p-3 rounded-lg border border-white/5 bg-[#101317]">
                <span className="text-[#D7DCE0]">{t.dashboard.language}</span>
                <div className="flex gap-1.5">
                  {languages.map((l) => (
                    <button
                      key={l.code}
                      type="button"
                      onClick={() => setLanguageCode(l.code)}
                      className={`rounded px-2 py-1 text-[11px] font-mono transition ${
                        langCode === l.code
                          ? 'bg-[#A33B42] text-white'
                          : 'bg-[#1B2228] text-[#858A8D] hover:text-white'
                      }`}
                    >
                      {l.code}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="flex justify-end pt-2">
              <button
                onClick={() => setSettingsModalOpen(false)}
                className="rounded-lg border border-white/10 bg-[#1B2228] px-5 py-2 text-xs text-[#F1EEE8] hover:border-white/20 transition"
              >
                {t.dashboard.close}
              </button>
            </div>
          </div>
        </div>
      )}

      <ArtworkGalleryModal
        isOpen={Boolean(galleryStory)}
        onClose={() => setGalleryStory(null)}
        storyId={galleryStory?.id}
        storyTitle={galleryStory?.title}
      />
    </div>
  )
}
