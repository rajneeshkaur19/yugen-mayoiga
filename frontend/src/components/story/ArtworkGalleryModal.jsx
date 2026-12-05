import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { storiesApi } from '../../api/client'

const CATEGORY_LABELS = {
  all: 'All Artwork',
  cover: 'Cover',
  scene: 'Scenes',
  portrait: 'Portraits',
}

const STATUS_BADGE = {
  generated: {
    label: 'Generated',
    className: 'border-emerald-400/30 bg-emerald-500/15 text-emerald-200',
  },
  cached: {
    label: 'Cached',
    className: 'border-sky-400/30 bg-sky-500/15 text-sky-200',
  },
  fallback: {
    label: 'Fallback',
    className: 'border-amber-400/30 bg-amber-500/15 text-amber-200',
  },
  missing: {
    label: 'Missing',
    className: 'border-white/15 bg-white/5 text-[#9BA0A6]',
  },
}

export default function ArtworkGalleryModal({
  isOpen,
  onClose,
  storyId,
  storyTitle = 'Story Artwork',
}) {
  const [items, setItems] = useState([])
  const [resolvedTitle, setResolvedTitle] = useState(storyTitle)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [activeCategory, setActiveCategory] = useState('all')
  const [lightboxItem, setLightboxItem] = useState(null)
  const [brokenUrls, setBrokenUrls] = useState(() => new Set())
  const requestSeqRef = useRef(0)

  const fetchGallery = useCallback(async () => {
    if (!storyId) return
    const reqId = ++requestSeqRef.current
    setLoading(true)
    setError(null)
    try {
      const data = await storiesApi.getArtworkGallery(storyId)
      if (requestSeqRef.current !== reqId) return
      setItems(Array.isArray(data?.items) ? data.items : [])
      if (data?.story_title) {
        setResolvedTitle(data.story_title)
      }
    } catch (err) {
      if (requestSeqRef.current !== reqId) return
      setError(err?.message || 'Unable to load artwork gallery.')
    } finally {
      if (requestSeqRef.current === reqId) {
        setLoading(false)
      }
    }
  }, [storyId])

  useEffect(() => {
    if (!isOpen) {
      setLightboxItem(null)
      return
    }
    setResolvedTitle(storyTitle)
    fetchGallery()
  }, [isOpen, storyTitle, fetchGallery])

  useEffect(() => {
    if (!isOpen) return undefined
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        if (lightboxItem) {
          setLightboxItem(null)
        } else {
          onClose?.()
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [isOpen, lightboxItem, onClose])

  const filteredItems = useMemo(() => {
    if (activeCategory === 'all') return items
    return items.filter((item) => item.category === activeCategory)
  }, [items, activeCategory])

  const markBroken = (url) => {
    if (!url) return
    setBrokenUrls((prev) => {
      const next = new Set(prev)
      next.add(url)
      return next
    })
  }

  if (!isOpen) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-md"
      role="dialog"
      aria-modal="true"
      aria-label={`${resolvedTitle} Artwork Gallery`}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          if (lightboxItem) setLightboxItem(null)
          else onClose?.()
        }
      }}
    >
      <div className="relative flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-[#C4AD88]/25 bg-[#0D1015] text-[#F1EEE8] shadow-2xl">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] px-6 py-4">
          <div>
            <p className="text-[10px] uppercase tracking-[0.24em] text-[#D9C9A8]/80">
              Visual Archive
            </p>
            <h2 className="mt-0.5 font-cinematic text-xl font-semibold tracking-wide text-[#F1EEE8]">
              {resolvedTitle}
            </h2>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={fetchGallery}
              disabled={loading}
              className="rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-[#D5D1C8] transition hover:border-[#D9C9A8]/40 hover:text-white disabled:opacity-50"
            >
              {loading ? 'Refreshing...' : 'Refresh'}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close artwork gallery"
              className="rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-xs text-[#D5D1C8] transition hover:border-[#D9C9A8]/40 hover:text-white"
            >
              Close
            </button>
          </div>
        </div>

        {/* Category Filter Tabs */}
        <div className="flex flex-wrap items-center gap-2 border-b border-white/[0.06] bg-[#10141B] px-6 py-3">
          {Object.entries(CATEGORY_LABELS).map(([key, label]) => {
            const active = activeCategory === key
            const count =
              key === 'all'
                ? items.length
                : items.filter((item) => item.category === key).length
            return (
              <button
                key={key}
                type="button"
                onClick={() => setActiveCategory(key)}
                className={`rounded-full px-3.5 py-1 text-xs font-medium transition ${
                  active
                    ? 'border border-[#D9C9A8]/50 bg-[#D9C9A8]/15 text-[#F4E7CC]'
                    : 'border border-white/[0.08] bg-white/[0.02] text-[#A2A5AA] hover:border-white/20 hover:text-[#F1EEE8]'
                }`}
              >
                {label} ({count})
              </button>
            )
          })}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6">
          {error && (
            <div className="mb-4 flex items-center justify-between gap-4 rounded-xl border border-rose-500/30 bg-rose-950/30 px-4 py-3 text-sm text-rose-200">
              <span>{error}</span>
              <button
                type="button"
                onClick={fetchGallery}
                className="shrink-0 rounded-lg border border-rose-300/30 bg-rose-500/20 px-3 py-1 text-xs font-medium text-rose-100 hover:bg-rose-500/30"
              >
                Retry
              </button>
            </div>
          )}

          {loading && items.length === 0 ? (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3" data-testid="gallery-skeleton">
              {[1, 2, 3].map((n) => (
                <div
                  key={n}
                  className="h-52 animate-pulse rounded-xl border border-white/[0.06] bg-white/[0.04]"
                />
              ))}
            </div>
          ) : filteredItems.length === 0 ? (
            <div className="rounded-xl border border-white/[0.07] bg-white/[0.02] px-6 py-12 text-center">
              <p className="text-sm text-[#B5B2AC]">
                No artwork items in this category yet.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {filteredItems.map((item) => {
                const badge = STATUS_BADGE[item.image_status] || STATUS_BADGE.missing
                const hasRenderableImage = Boolean(item.image_url) && !brokenUrls.has(item.image_url)
                const isPortrait = item.category === 'portrait'

                return (
                  <article
                    key={item.item_id}
                    className="group flex flex-col overflow-hidden rounded-xl border border-white/[0.08] bg-[#141821] transition hover:border-[#D9C9A8]/35"
                  >
                    <div
                      className={`relative w-full overflow-hidden bg-[#0A0C10] ${
                        isPortrait ? 'aspect-square max-h-60' : 'aspect-video'
                      }`}
                    >
                      {hasRenderableImage ? (
                        <button
                          type="button"
                          onClick={() => setLightboxItem(item)}
                          className="block h-full w-full cursor-zoom-in focus:outline-none"
                          aria-label={`Inspect ${item.title}`}
                        >
                          <img
                            src={item.image_url}
                            alt={item.title}
                            loading="lazy"
                            onError={() => markBroken(item.image_url)}
                            className="h-full w-full object-cover transition duration-500 group-hover:scale-[1.03]"
                          />
                        </button>
                      ) : (
                        <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 bg-gradient-to-br from-[#161B24] to-[#0B0E14] px-4 text-center">
                          <span className="text-[11px] uppercase tracking-[0.2em] text-[#8E939B]">
                            {item.category}
                          </span>
                          <span className="text-xs text-[#6E747D]">
                            Artwork unavailable
                          </span>
                        </div>
                      )}

                      <span
                        className={`absolute left-3 top-3 rounded-full border px-2.5 py-0.5 text-[10px] font-medium uppercase tracking-wider backdrop-blur-sm ${badge.className}`}
                      >
                        {badge.label}
                      </span>
                    </div>

                    <div className="flex flex-1 flex-col justify-between p-4">
                      <div>
                        <p className="text-[10px] uppercase tracking-[0.2em] text-[#D9C9A8]/75">
                          {item.category}
                          {item.scene_number ? ` · Scene ${item.scene_number}` : ''}
                        </p>
                        <h3 className="mt-1 truncate text-sm font-semibold text-[#F1EEE8]">
                          {item.title}
                        </h3>
                        {item.subtitle && (
                          <p className="mt-0.5 truncate text-xs text-[#9BA0A6]">
                            {item.subtitle}
                          </p>
                        )}
                      </div>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </div>

        {/* Lightbox */}
        {lightboxItem && (
          <div
            className="fixed inset-0 z-60 flex items-center justify-center bg-black/90 p-6"
            role="dialog"
            aria-modal="true"
            aria-label={`Lightbox preview for ${lightboxItem.title}`}
            onClick={() => setLightboxItem(null)}
          >
            <div
              className="relative max-h-[90vh] max-w-4xl overflow-hidden rounded-2xl border border-[#D9C9A8]/30 bg-[#0D1015] p-4"
              onClick={(e) => e.stopPropagation()}
            >
              <img
                src={lightboxItem.image_url}
                alt={lightboxItem.title}
                className="max-h-[75vh] w-auto rounded-xl object-contain"
              />
              <div className="mt-3 flex items-center justify-between gap-4">
                <div>
                  <h4 className="text-sm font-semibold text-[#F1EEE8]">
                    {lightboxItem.title}
                  </h4>
                  {lightboxItem.subtitle && (
                    <p className="text-xs text-[#9BA0A6]">{lightboxItem.subtitle}</p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => setLightboxItem(null)}
                  className="rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs text-[#F1EEE8] hover:bg-white/10"
                >
                  Close Preview
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
