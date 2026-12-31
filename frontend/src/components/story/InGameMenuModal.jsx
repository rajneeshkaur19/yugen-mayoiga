import { Link } from 'react-router-dom'
import { useLanguage } from '../../context/LanguageContext'
import { useModalAccessibility } from '../../hooks/useModalAccessibility'

export default function InGameMenuModal({
  isOpen,
  onClose,
  story = null,
  onSave = () => {},
  onUndo = () => {},
  canUndo = false,
  undoLoading = false,
}) {
  const { t } = useLanguage()
  const dialogRef = useModalAccessibility(isOpen, onClose)
  if (!isOpen) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div onClick={onClose} className="fixed inset-0 bg-black/80 backdrop-blur-md" />

      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="story-menu-title"
        tabIndex={-1}
        className="story-modal-panel relative z-10 w-full max-w-md overflow-hidden rounded-2xl border border-white/10 bg-[#14191E] text-[#F1EEE8] shadow-2xl p-6 sm:p-8 space-y-6"
      >
        <div className="flex items-center justify-between border-b border-white/10 pb-4">
          <div>
            <h2 id="story-menu-title" className="font-cinematic text-2xl font-semibold text-[#F1EEE8]">
              {t.ui.sanctuaryMenu}
            </h2>
            <p className="text-xs text-[#858A8D] mt-0.5">
              {story?.title || t.dashboard.activeChronicle}
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg border border-white/10 p-2 text-[#858A8D] hover:text-[#F1EEE8] transition"
            aria-label={t.ui.close}
          >
            ✕
          </button>
        </div>

        <div className="space-y-3">
          <button
            onClick={() => {
              onSave()
              onClose()
            }}
            className="flex w-full items-center justify-between rounded-xl border border-[#C4AD88]/30 bg-[#1B2228] p-4 text-left transition hover:border-[#C4AD88] hover:bg-[#C4AD88]/10"
          >
            <div>
              <span className="font-cinematic text-lg font-medium text-[#F1EEE8] block">{t.ui.saveProgress}</span>
              <span className="text-xs text-[#858A8D]">{t.ui.saveProgressDesc}</span>
            </div>
            <span className="text-xs text-[#C4AD88]">💾 {t.ui.saveShort}</span>
          </button>

          <button
            type="button"
            data-testid="menu-undo-button"
            disabled={!canUndo || undoLoading}
            onClick={async () => {
              await onUndo()
              onClose()
            }}
            className="flex w-full items-center justify-between rounded-xl border border-[#C4AD88]/25 bg-[#1B2228] p-4 text-left transition hover:border-[#C4AD88] hover:bg-[#C4AD88]/10 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <div>
              <span className="font-cinematic text-lg font-medium text-[#F1EEE8] block">{t.ui.undoTurn}</span>
              <span className="text-xs text-[#858A8D]">
                {canUndo ? t.ui.undoTurnDesc : t.ui.undoUnavailable}
              </span>
            </div>
            <span className="text-xs text-[#C4AD88]">
              {undoLoading ? t.ui.undoingTurn : `↺ ${t.ui.undoShort}`}
            </span>
          </button>

          <Link
            to="/dashboard"
            className="flex w-full items-center justify-between rounded-xl border border-white/10 bg-[#101317] p-4 text-left transition hover:border-white/20 hover:bg-[#1B2228]"
          >
            <div>
              <span className="font-cinematic text-lg font-medium text-[#F1EEE8] block">{t.ui.returnLibrary}</span>
              <span className="text-xs text-[#858A8D]">{t.ui.exitArchive}</span>
            </div>
            <span className="text-xs text-[#858A8D]">← {t.ui.archiveShort}</span>
          </Link>
        </div>

        <div className="border-t border-white/10 pt-4 flex justify-between items-center text-xs text-[#858A8D]">
          <span>Yūgen Mayoiga · Story Engine</span>
          <button
            onClick={onClose}
            className="rounded-lg border border-white/10 bg-[#101317] px-4 py-2 text-xs text-[#F1EEE8] hover:border-white/20 transition"
          >
            {t.ui.resumeStory}
          </button>
        </div>
      </div>
    </div>
  )
}
