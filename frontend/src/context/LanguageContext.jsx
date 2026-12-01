import { createContext, useContext, useMemo, useState } from 'react'
import {
  SUPPORTED_LANGUAGES,
  codeToStoryLanguage,
  storyLanguageToCode,
  translations,
} from '../i18n/translations'

const LanguageContext = createContext(null)

// Missing locale keys safely fall back to English until their translations are added.
const localizedTranslations = (code) => {
  const selected = translations[code] || translations.EN
  return new Proxy(selected, {
    get(target, section) {
      const localSection = target[section]
      const englishSection = translations.EN[section]
      if (
        localSection &&
        typeof localSection === 'object' &&
        !Array.isArray(localSection)
      ) {
        return new Proxy(localSection, {
          get(sectionTarget, key) {
            return sectionTarget[key] ?? englishSection?.[key] ?? key
          },
        })
      }
      return localSection ?? englishSection
    },
  })
}

/**
 * LanguageProvider manages the *UI display language* (langCode / storyLanguage) separately
 * from any individual story's persisted language.
 *
 * Key separation:
 *   - `langCode`        → the global UI locale code ('EN', 'JA', 'HI', 'FR')
 *   - `storyLanguage`   → the backend language string ('English', 'Japanese', etc.)
 *   - Individual story language is loaded from story.story_language on the StoryReaderPage
 *     and must NOT overwrite this global UI language.
 *
 * localStorage keys:
 *   - 'yugen_ui_language'  → persists langCode across page reloads
 *   (story language is NOT stored here; it comes from the story record via the API)
 */
export function LanguageProvider({ children }) {
  const [langCode, setLangCodeState] = useState(() => {
    const saved = localStorage.getItem('yugen_ui_language')
    if (['EN', 'JA', 'HI', 'FR'].includes(saved)) return saved
    return 'EN'
  })

  /**
   * setLanguageCode – updates the global UI language.
   * Called when the user explicitly changes the UI locale selector.
   */
  function setLanguageCode(nextCode) {
    const valid = ['EN', 'JA', 'HI', 'FR'].includes(nextCode) ? nextCode : 'EN'
    setLangCodeState(valid)
    localStorage.setItem('yugen_ui_language', valid)
  }

  /**
   * setStoryLanguage – converts a backend story language string to a langCode
   * and updates the global UI language.
   * Only call this when the user explicitly selects a story creation language
   * on CreateStoryPage – do NOT call it when loading a saved story.
   */
  function setStoryLanguage(storyLang) {
    setLanguageCode(storyLanguageToCode(storyLang))
  }

  const value = useMemo(
    () => ({
      langCode,
      storyLanguage: codeToStoryLanguage(langCode),
      languages: SUPPORTED_LANGUAGES,
      t: localizedTranslations(langCode),
      setLanguageCode,
      setStoryLanguage,
    }),
    [langCode],
  )

  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
}

export function useLanguage() {
  const ctx = useContext(LanguageContext)
  if (!ctx) {
    throw new Error('useLanguage must be used within a LanguageProvider')
  }
  return ctx
}
