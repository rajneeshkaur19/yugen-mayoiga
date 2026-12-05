import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { storiesApi, scenesApi, choicesApi, stateApi, endingsApi, aiApi, charactersApi } from '../api/client'
import { useToast } from '../context/ToastContext'
import { useLanguage } from '../context/LanguageContext'
import { useModalAccessibility } from '../hooks/useModalAccessibility'

// Curated atmospheric artworks available as visual anchors
const curatedAtmospheres = [
  { id: 'estate', name: 'Mountain Manor (Mayoiga)', image: '/assets/backgrounds/mayoiga-estate-night.png' },
  { id: 'shrine', name: 'Rain-Soaked Torii Gate', image: '/assets/backgrounds/rain-soaked-shrine.png' },
  { id: 'village', name: 'Midnight Machiya Street', image: '/assets/backgrounds/village-street-night.png' },
  { id: 'bamboo', name: 'Whispering Bamboo Grove', image: '/assets/story-covers/cover-bamboo-forest.png' },
  { id: 'engawa', name: 'Moonlit Engawa Corridor', image: '/assets/backgrounds/midnight-engawa.png' },
  { id: 'station', name: 'Silent Railway Platform', image: '/assets/story-covers/cover-silent-station.png' },
]

// Selectable Setting Environments with actual local assets
const settingOptions = [
  {
    id: 'abandoned-house',
    title: 'The Abandoned House',
    kanji: '迷い家',
    locationName: 'The Secluded Estate',
    image: '/assets/story-covers/cover-abandoned-house.png',
    description: 'A quiet mountain manor where lanterns flicker without oil and shoji doors slide shut unprompted.',
  },
  {
    id: 'silent-station',
    title: 'The Silent Station',
    kanji: '無人駅',
    locationName: 'Platform Four',
    image: '/assets/story-covers/cover-silent-station.png',
    description: 'A fog-shrouded rural railway platform where the timetable lists trains from thirty years ago.',
  },
  {
    id: 'mountain-shrine',
    title: 'The Rain-Soaked Shrine',
    kanji: '古社',
    locationName: 'The Flooded Torii Steps',
    image: '/assets/story-covers/cover-shrine-rain.png',
    description: 'Weathered stone steps climbing into ancient cedar woods, guarded by mossy lanterns and cold mountain rain.',
  },
  {
    id: 'forgotten-village',
    title: 'The Lost Village',
    kanji: '隠れ里',
    locationName: 'Cobblestone Crossing',
    image: '/assets/story-covers/cover-lost-village.png',
    description: 'Empty wooden storefronts and narrow alleys where shadows linger long after the dusk lanterns pass.',
  },
  {
    id: 'bamboo-grove',
    title: 'The Bamboo Grove',
    kanji: '竹林',
    locationName: 'The Whispering Path',
    image: '/assets/story-covers/cover-bamboo-forest.png',
    description: 'Towering green bamboo stalks clicking in the midnight wind, hiding stone altars and faded offerings.',
  },
  {
    id: 'midnight-pagoda',
    title: 'The Midnight Pagoda',
    kanji: '五重塔',
    locationName: 'The Cedar Courtyard',
    image: '/assets/story-covers/cover-midnight-letters.png',
    description: 'Crimson cherry petals drifting over weathered tiles under a glowing, watchful winter moon.',
  },
]

// Genre options
const genreOptions = [
  { id: 'Mystery', kanji: '迷', description: 'Hidden truths, locked rooms, and piecing together forgotten fragments.' },
  { id: 'Psychological Thriller', kanji: '怖', description: 'Doubt, paranoia, and characters whose trust is fragile as ice.' },
  { id: 'Dark Fantasy', kanji: '幻', description: 'Ancient folklore, spirits lingering in mist, and supernatural bargains.' },
  { id: 'Horror', kanji: '怪', description: 'Unsettling silence, things moving in shadows, and irreversible dread.' },
  { id: 'Romance', kanji: '愛', description: 'Bittersweet nostalgia, quiet promises, and bonds that defy time.' },
  { id: 'Adventure', kanji: '探', description: 'Venturing into unexplored halls and uncovering the estate’s boundaries.' },
]

// Tone / Atmosphere options
const toneOptions = [
  'Melancholic',
  'Suspenseful',
  'Quiet',
  'Unsettling',
  'Dreamlike',
  'Eerie',
]

// Seasons
const seasonOptions = ['Autumn', 'Winter', 'Spring', 'Summer']

// Story Languages
const languageOptions = [
  { code: 'English', label: 'English', native: 'English' },
  { code: 'Japanese', label: 'Japanese', native: '日本語' },
  { code: 'Hindi', label: 'Hindi', native: 'हिन्दी' },
  { code: 'French', label: 'French', native: 'Français' },
]

// Story Length options
const lengthOptions = [
  { id: 'short', label: 'Short Journey', chapters: '1–2 Chapters', desc: 'A fleeting mystery focused on a single turning point.' },
  { id: 'medium', label: 'Complete Chronicle', chapters: '3–4 Chapters', desc: 'The balanced journey through the estate with multiple branches.' },
  { id: 'long', label: 'Deep Odyssey', chapters: '5+ Chapters', desc: 'An extensive chronicle with dense character secrets and hidden endings.' },
]

export default function CreateStoryPage() {
  const { showToast } = useToast()
  const { t } = useLanguage()
  const navigate = useNavigate()

  // Wizard Step (1 to 4)
  const [currentStep, setCurrentStep] = useState(1)

  // Form State
  const [title, setTitle] = useState('')
  const [premise, setPremise] = useState('')
  const [selectedSetting, setSelectedSetting] = useState(settingOptions[0])
  const [customSetting, setCustomSetting] = useState('')
  const [genre, setGenre] = useState('Mystery')
  const [tone, setTone] = useState('Melancholic')
  const [season, setSeason] = useState('Autumn')
  // Story language is a per-story choice; always start with 'English' default.
  // This is intentionally independent of the global UI display language.
  const [storyLanguage, setStoryLanguage] = useState('English')
  const [length, setLength] = useState('medium')

  const [submitting, setSubmitting] = useState(false)

  // Custom Location Modal & Live Generation State
  const [customModalOpen, setCustomModalOpen] = useState(false)
  const customModalRef = useModalAccessibility(customModalOpen, () => setCustomModalOpen(false))
  const [customSettingCreated, setCustomSettingCreated] = useState(null)
  const [customLocForm, setCustomLocForm] = useState({
    name: '',
    atmosphere: 'Eerie and submerged',
    description: '',
    visualDetails: '',
    image: '/assets/backgrounds/mayoiga-estate-night.png',
  })
  const [generatingAi, setGeneratingAi] = useState(false)
  const [aiResponseInfo, setAiResponseInfo] = useState(null)

  // Story Cover Studio State (Generate / Upload / Default Setting)
  const [customCoverFile, setCustomCoverFile] = useState(null)
  const [customCoverPreview, setCustomCoverPreview] = useState(null)
  const [generatedCoverUrl, setGeneratedCoverUrl] = useState(null)
  const [coverStatus, setCoverStatus] = useState('default') // default | generating | generated | cached | fallback | uploaded | error
  const [coverError, setCoverError] = useState(null)

  useEffect(() => {
    return () => {
      if (customCoverPreview && customCoverPreview.startsWith('blob:')) {
        URL.revokeObjectURL(customCoverPreview)
      }
    }
  }, [customCoverPreview])

  async function handleGenerateStoryCover() {
    setCoverStatus('generating')
    setCoverError(null)
    try {
      const locationName = (selectedSetting.id === 'custom-location' && customSettingCreated?.title)
        ? customSettingCreated.title
        : (customSetting.trim() || selectedSetting.locationName || selectedSetting.title)
      const res = await aiApi.generateLocationImage({
        name: `${title.trim() || locationName} (${genre})`,
        atmosphere: `${tone}, ${season}`,
        description: premise.trim() || selectedSetting.description || `A ${genre} story set in ${locationName}.`,
        visual_details: `${genre} cover illustration, ${tone} mood, ${season} atmosphere, setting: ${locationName}`,
      })
      if (res?.success && res?.image_url) {
        if (customCoverPreview && customCoverPreview.startsWith('blob:')) {
          URL.revokeObjectURL(customCoverPreview)
        }
        setCustomCoverFile(null)
        setCustomCoverPreview(null)
        setGeneratedCoverUrl(res.image_url)
        setCoverStatus(res.image_status || (res.is_fallback ? 'fallback' : 'generated'))
      } else {
        setCoverStatus('error')
        setCoverError(res?.message || 'Cover generation failed. Using setting artwork.')
      }
    } catch (err) {
      setCoverStatus('error')
      setCoverError(err?.message || 'Cover generation unavailable right now.')
    }
  }

  function handleCoverFileSelect(event) {
    const file = event.target.files?.[0]
    if (!file) return
    const allowedTypes = ['image/png', 'image/jpeg', 'image/webp']
    if (!allowedTypes.includes(file.type)) {
      setCoverStatus('error')
      setCoverError('Unsupported image format. Please choose a PNG, JPEG, or WEBP image.')
      return
    }
    if (file.size > 5 * 1024 * 1024) {
      setCoverStatus('error')
      setCoverError('Image exceeds the 5MB upload limit.')
      return
    }
    if (customCoverPreview && customCoverPreview.startsWith('blob:')) {
      URL.revokeObjectURL(customCoverPreview)
    }
    const previewUrl = URL.createObjectURL(file)
    setCustomCoverFile(file)
    setCustomCoverPreview(previewUrl)
    setGeneratedCoverUrl(null)
    setCoverStatus('uploaded')
    setCoverError(null)
  }

  function handleResetCoverToSetting() {
    if (customCoverPreview && customCoverPreview.startsWith('blob:')) {
      URL.revokeObjectURL(customCoverPreview)
    }
    setCustomCoverFile(null)
    setCustomCoverPreview(null)
    setGeneratedCoverUrl(null)
    setCoverStatus('default')
    setCoverError(null)
  }

  async function handleGenerateAiImage() {
    if (!customLocForm.name.trim()) {
      showToast(t.ui.realmNameRequired, 'error')
      return
    }
    setGeneratingAi(true)
    setAiResponseInfo(null)

    try {
      const res = await aiApi.generateLocationImage({
        name: customLocForm.name.trim(),
        atmosphere: customLocForm.atmosphere.trim() || 'Mysterious and atmospheric',
        description: customLocForm.description.trim() || `An unexplored sanctuary in the mist.`,
        visual_details: customLocForm.visualDetails.trim() || null,
      })

      setAiResponseInfo(res)
      if (res.success && res.image_url) {
        setCustomLocForm((prev) => ({ ...prev, image: res.image_url }))
        showToast(t.ui.imageGenerated, 'success')
      } else if (res.missing_config) {
        showToast(t.ui.providerKey, 'error')
      } else {
        showToast(t.ui.generationFailed, 'error')
      }
    } catch (err) {
      setAiResponseInfo({
        success: false,
        message: t.ui.imageServiceUnavailable,
        missing_config: 'GEMINI_API_KEY or OPENAI_API_KEY in backend/.env',
        prompt_used: `Cinematic concept art of ${customLocForm.name.trim()}. Atmosphere: ${customLocForm.atmosphere.trim()}`,
      })
      showToast(t.ui.imageGenerationFailed, 'error')
    } finally {
      setGeneratingAi(false)
    }
  }

  function handleAcceptCustomLocation() {
    if (!customLocForm.name.trim()) {
      showToast(t.ui.realmRequired, 'error')
      return
    }
    const newCustomSetting = {
      id: 'custom-location',
      title: customLocForm.name.trim(),
      kanji: '創',
      locationName: customLocForm.name.trim(),
      image: customLocForm.image || '/assets/backgrounds/mayoiga-estate-night.png',
      description: customLocForm.description.trim() || `A custom sanctuary wrapped in ${customLocForm.atmosphere || 'a mysterious'} atmosphere.`,
      isCustom: true,
      atmosphere: customLocForm.atmosphere.trim(),
      visualDetails: customLocForm.visualDetails.trim(),
    }
    setCustomSettingCreated(newCustomSetting)
    setSelectedSetting(newCustomSetting)
    setCustomModalOpen(false)
    showToast(`"${newCustomSetting.title}" ${t.ui.activeRealmToast}`, 'success')
  }

  // Step navigation validations
  function goToNextStep() {
    if (currentStep === 1) {
      if (!title.trim()) {
        showToast(t.ui.chronicleRequired, 'error')
        return
      }
    }
    setCurrentStep((prev) => Math.min(4, prev + 1))
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  function goToPrevStep() {
    setCurrentStep((prev) => Math.max(1, prev - 1))
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  // ─────────────────────────────────────────────────────────────────────────
  // Localized seed templates — fixed translations for the initial story graph.
  // Keys: 'scenes' (array matching seedScenesData order), 'choices' (array
  // matching choiceLinks order), 'endings' (array matching endingConfigs order).
  // Internal structural fields (key, from, to, effects, conditions, is_ending,
  // scene_number, sort_order, etc.) are NEVER translated.
  // ─────────────────────────────────────────────────────────────────────────
  const STORY_SEED_TEMPLATES = {
    English: {
      scenes: [
        {
          location: 'The Secluded Sanctuary',
          mood: 'Atmospheric',
          content: `${season} mist descends heavily over the sanctuary. A single lantern flickers beneath the weathered cedar eaves, casting amber warmth onto rain-darkened boards. On a low table rests an unopened envelope sealed with crimson wax, inscribed with your name in delicate calligraphy. Somewhere beyond the garden, a temple bell rings once—its low chime reverberating through the mountain fog. This sanctuary seems to have anticipated your arrival.`,
          haiku: 'Mist gathers the past\nA lantern guards the silence\nFootsteps seek the truth',
        },
        {
          location: 'The Western Corridor',
          mood: 'Uneasy and nostalgic',
          content: 'The wooden floorboards whisper softly beneath your steps. A cracked timetable hangs beside a tarnished mirror, its silvered glass reflecting shadows that linger a second too long. Tucked behind the frame, you discover an old black-and-white photograph of someone whose eyes seem hauntingly familiar. On the reverse, written in still-damp ink: "Some thresholds unlock only when remembered." A narrow staircase descends toward the cellar, while a papered shoji screen opens toward the hearth chamber.',
          haiku: 'Beneath fading signs\nOld memories stir below\nThe dark holds its breath',
        },
        {
          location: 'The Hearth Chamber',
          mood: 'Intimate and veiled',
          content: 'Embers pulse with gentle warmth inside the sunken irori hearth. As you unfold the parchment beside the fire, the delicate script recounts a vow made here decades ago—a solemn promise to guard this sanctuary from those who would forget its purpose. A small brass key intricately carved in the shape of a crane slips from the envelope. Behind the sliding screens, an ancient lock mechanism awaits.',
          haiku: 'A letter unfolds\nThe past waits in the shadows\nOne key turns slowly',
        },
        {
          location: 'The Boundary Garden',
          mood: 'Quiet and contemplative',
          content: 'Cold night air carries the scent of pine needles, wet moss, and mountain earth. A stone lantern guides you along a winding gravel path beside a still reflection pond. At an arched bridge, a wooden signpost stands half-buried in fallen leaves. One route leads deeper into the secluded archives, while another climbs toward the moonlit observation veranda.',
          haiku: 'Rain on stone pathways\nWater mirrors quiet skies\nTwo paths wait ahead',
        },
        {
          location: 'The Shadowed Archive',
          mood: 'Suspenseful and revelatory',
          content: 'Stone steps descend into a quiet chamber carved directly into mountain bedrock. Shelves of hand-bound chronicles, ancestral lineage scrolls, and sealed lacquer chests line the walls. An open journal on a reading pedestal describes Mayoiga not as a wandering phantom, but as a liminal sanctuary granted to those who carry unresolved vows. A highlighted passage references your exact family crest.',
          haiku: 'Ink on ancient scrolls\nThe lineage of silence\nTruth awakens here',
        },
        {
          location: 'The Inner Sanctum',
          mood: 'Profound and resonant',
          content: 'You step into a grand hall of tatami and polished cedar beams. At the far alcove stands a ceremonial altar surrounded by unlit paper lanterns. Above it hangs a calligraphy scroll reading: "Yūgen—The subtle beauty of mysteries left unsolved." As your footsteps cross the central threshold, the lanterns begin to glow one by one with a warm, welcoming luminescence. You now hold the power to decide the fate of this sanctuary.',
          haiku: 'Lanterns bloom in dark\nA choice echoes in the hall\nDawn awaits your word',
        },
        {
          location: 'The Unveiled Dawn',
          mood: 'Serene and transcendent',
          content: 'The sliding paper screens glide open to the crisp morning air. Dawn breaks across the mountain ridge, scattering the fog into ribbons of gold. The distant temple bell tolls one final time—a clear, resonant note that settles deep in your chest. The mysteries of the sanctuary have not vanished; they have become part of who you are. Stepping past the threshold, you return to the world with a heart at peace.',
          haiku: 'Dawn touches the eaves\nA quiet truth finds its home\nThe bell tolls no more',
        },
        {
          location: 'The Timeless Sanctuary',
          mood: 'Mystical and eternal',
          content: 'The warmth of the irori hearth spreads throughout the ancient estate. Outside, the autumn mist thickens into an impenetrable silver veil, sealing off the noisy world beyond. The letters, the photographs, the quiet corridors—they are no longer remnants of a forgotten past, but companions for the days to come. Mayoiga has found its protector, and you have found your home.',
          haiku: 'Silver mists draw near\nThe hearth burns with steady warmth\nHome is found at last',
        },
        {
          location: 'Where the Mists Dissolve',
          mood: 'Melancholic and contemplative',
          content: 'You stand at the boundary torii gate as twilight yields to morning grey. Behind you, the lights of the sanctuary fade like embers into the mist. You hold the small brass crane key in your palm—tangible proof that this night was real. Some answers remain veiled in shadow, but the journey has indelibly changed you. Your journey ends here, but its echo remains yours.',
          haiku: 'Footsteps fade away\nA memory in the fog\nThe mountain stays still',
        },
      ],
      choices: [
        'Follow the distant temple bell deeper toward the western wing.',
        'Open the wax-sealed letter beside the glowing embers.',
        'Step out onto the mossy engawa and scout the misty grounds.',
        'Descend the narrow staircase into the shadowed cellar archives.',
        'Carry the old photograph toward the warmth of the hearth chamber.',
        'Search for where the brass crane key was forged in the lower archives.',
        'Take a bronze lantern out into the boundary gardens.',
        'Inspect the stone foundation and enter the lower archive entrance.',
        'Cross the arched bridge toward the glowing inner sanctum.',
        'Ascend into the inner sanctum to confront the core truth of Mayoiga.',
        'Return to the open air and ponder the weight of the family scrolls.',
        'Unseal the sanctuary boundary and return to the waking world with peace.',
        'Ignite the central keeper flame and accept your stewardship of Mayoiga.',
        'Leave an offering upon the altar and walk quietly into the dawn mist.',
      ],
      endings: [
        { name: 'The Unveiled Dawn', seal_text: 'Dawn of Remembrance' },
        { name: 'The Timeless Sanctuary', seal_text: 'Keeper of the Mist' },
        { name: 'Where the Mists Dissolve', seal_text: 'Echo in the Fog' },
      ],
    },

    Japanese: {
      scenes: [
        {
          location: '幽玄の社',
          mood: '霧に包まれた静謐',
          content: `${season}の霧が社の上に深く降り注ぐ。風雨に晒された杉の軒下で一つの提灯がゆらゆらと灯り、雨に濡れた縁側の板に琥珀色の温もりを投げかけている。低い卓の上には、緋色の封蝋で封じられた封筒が置かれ、繊細な書道であなたの名前が記されている。庭の向こうで、寺の鐘が一度鳴り響く——その低い音色が山の霧の中に広がっていく。この社は、あなたの訪問を予期していたかのようだ。`,
          haiku: '霧が過去を集める\n提灯が静寂を守る\n足音が真実を求める',
        },
        {
          location: '西の廊下',
          mood: '不安と郷愁',
          content: '木の床板があなたの足音の下で静かに軋む。錆びた鏡の横に割れた時刻表がかかっており、その銀色のガラスが一瞬長く留まる影を映し出している。額の裏に隠れていた古い白黒写真には、見覚えのある目をした人物が写っている。裏には、まだ乾いていないインクで「扉を開くのは、記憶を持つ者だけだ」と書かれている。狭い階段が地下の書庫へと続き、一方で和紙のついた障子は囲炉裏の間へと開いている。',
          haiku: '色褪せた標識の下\n古い記憶が揺れ動く\n闇が息を潜める',
        },
        {
          location: '囲炉裏の間',
          mood: '親密で秘めやかな',
          content: '沈んだ囲炉裏の中で炭が優しく燃えている。火の横で巻紙を開くと、繊細な筆跡が数十年前にここで交わされた誓いを語り始める——社の目的を忘れた者たちからこの聖域を守るという厳粛な誓い。封筒の中から、鶴の形に精緻に刻まれた小さな真鍮の鍵が滑り落ちてくる。引き戸の奥では、古い錠前の仕組みがあなたを待っている。',
          haiku: '手紙が開く\n過去は影の中に宿る\n一つの鍵がゆっくりと回る',
        },
        {
          location: '結界の庭',
          mood: '静寂と瞑想',
          content: '冷たい夜の空気が松の葉、湿ったコケ、山の土の匂いを運ぶ。石灯籠が静かな反射池のそばの蛇行した砂利道を照らしている。アーチ型の橋で、木の道標が落ち葉に半分埋もれて立っている。一方の道は人里離れた書庫の奥へ続き、もう一方は月明かりに照らされた展望台へと上っている。',
          haiku: '石の道に雨\n水が静かな空を映す\n二つの道が先で待つ',
        },
        {
          location: '影の書庫',
          mood: '緊張と啓示',
          content: '石段が山の岩盤に直接刻まれた静かな部屋へと降りていく。手製の年代記、先祖の系譜の巻物、封じられた漆の箱が壁沿いに並んでいる。読書台の上に開かれた日記には、迷い家が漂う幽霊ではなく、未解決の誓いを抱く者に与えられる境界の聖域として描かれている。強調された一節に、あなたの家紋が記されている。',
          haiku: '古い巻物の墨\n沈黙の系譜\n真実がここで目覚める',
        },
        {
          location: '奥の聖域',
          mood: '深遠と共鳴',
          content: '畳と磨かれた杉の梁の大広間に踏み込む。奥の床の間に、灯されていない和紙の提灯に囲まれた儀式の祭壇が立っている。その上に「幽玄——未解決の謎の微妙な美しさ」と書かれた書道の掛け軸がかかっている。あなたの足音が中央の敷居を越えると、提灯が一つずつ温かく歓迎するような光を放ち始める。あなたは今、この聖域の運命を決める力を持っている。',
          haiku: '提灯が闇の中で咲く\n選択が広間に響く\n夜明けがあなたの言葉を待つ',
        },
        {
          location: '明かされた夜明け',
          mood: '静穏と超越',
          content: '引き戸が澄んだ朝の空気へと音もなく滑り開く。夜明けが山の尾根を越え、霧を金色のリボンに散らしていく。遠くの寺の鐘が最後に一度鳴り響く——胸の奥深くに落ち着く澄んだ共鳴音。聖域の謎は消えたのではなく、あなた自身の一部になった。敷居を越えて、心に平和を持って世界へと戻っていく。',
          haiku: '夜明けが軒に触れる\n静かな真実が帰る場所を見つける\n鐘はもう鳴らない',
        },
        {
          location: '時を超えた社',
          mood: '神秘と永遠',
          content: '囲炉裏の温もりが古い屋敷全体に広がる。外では、秋の霧が厚みを増して銀色のベールとなり、騒がしい外の世界を閉ざしていく。手紙、写真、静かな廊下——それらはもはや忘れられた過去の遺物ではなく、これからの日々の伴侶となる。迷い家はその守り人を見つけ、あなたは我が家を見つけた。',
          haiku: '銀の霧が近づく\n囲炉裏は安定した温もりで燃える\n家がついに見つかった',
        },
        {
          location: '霧が溶ける場所',
          mood: '哀愁と瞑想',
          content: '薄暮が朝のグレーに変わる中、あなたは結界の鳥居のそばに立っている。背後では、社の灯りが霧の中に炭のように消えていく。あなたは手のひらに小さな真鍮の鶴の鍵を握りしめる——この夜が現実だったという確かな証拠。いくつかの答えは影に包まれたままだが、この旅はあなたを変えた。あなたの旅はここで終わるが、その余韻はあなたのものだ。',
          haiku: '足音が遠ざかる\n霧の中の記憶\n山は静かに佇む',
        },
      ],
      choices: [
        '遠くの寺の鐘の音を追って、西の棟の奥へと進む。',
        '燃える炭のそばで、蝋封じの手紙を開く。',
        '苔むした縁側に出て、霧の中の境内を探索する。',
        '狭い階段を降りて、影の地下書庫へと向かう。',
        '古い写真を携えて、囲炉裏の間の温もりへと向かう。',
        '真鍮の鶴の鍵がどこで作られたか、地下の書庫で調べる。',
        '銅の提灯を手に、結界の庭へと出る。',
        '石造りの基礎を調べ、地下書庫の入口へと入る。',
        'アーチ型の橋を渡り、輝く奥の聖域へと向かう。',
        '奥の聖域に昇り、迷い家の核心的な真実と向き合う。',
        '外の空気の中に戻り、家族の巻物の重みを思案する。',
        '社の結界を解き、心の平和とともに俗世へ帰る。',
        '中央の守り火を灯し、迷い家の守護者としての役割を受け入れる。',
        '祭壇に供物を捧げ、夜明けの霧の中に静かに歩み出る。',
      ],
      endings: [
        { name: '明かされた夜明け', seal_text: '追憶の夜明け' },
        { name: '時を超えた社', seal_text: '霧の守り人' },
        { name: '霧が溶ける場所', seal_text: '霧の中の残響' },
      ],
    },

    Hindi: {
      scenes: [
        {
          location: 'एकांत की शरणस्थली',
          mood: 'वातावरणीय और रहस्यमय',
          content: `${season} की धुंध शरणस्थली पर गहरी उतर आई है। एक लालटेन देवदार की छत के नीचे टिमटिमाती है, उसकी अम्बर रोशनी वर्षा-काली तख्तियों पर बिखर रही है। एक नीची मेज पर गहरे लाल मोम से बंद एक लिफाफा रखा है, जिस पर बारीक सुलेख में आपका नाम लिखा है। बगीचे से परे कहीं मंदिर की घंटी एक बार बजती है—उसकी गहरी ध्वनि पहाड़ की धुंध में गूँजती है। ऐसा लगता है जैसे इस शरणस्थली को आपके आगमन की पहले से उम्मीद थी।`,
          haiku: 'धुंध अतीत को बटोरती है\nलालटेन मौन की रखवाली करती है\nकदम सत्य को खोजते हैं',
        },
        {
          location: 'पश्चिमी दालान',
          mood: 'बेचैन और उदासीन',
          content: 'लकड़ी के फर्श के तख्ते आपके कदमों तले धीरे से चरमराते हैं। एक धुंधले दर्पण के बगल में एक टूटा हुआ समय-सारिणी लटकी है, जिसका चाँदी जैसा शीशा एक पल के लिए ज्यादा देर रुकती छाया को दर्शाता है। फ्रेम के पीछे छिपी एक पुरानी श्वेत-श्याम तस्वीर में किसी की आँखें अजीब तरह से जानी-पहचानी लगती हैं। पीठ पर अभी-अभी सूखी स्याही में लिखा है: "कुछ दरवाजे केवल स्मृति से ही खुलते हैं।" एक संकरी सीढ़ी तहखाने की ओर उतरती है, जबकि कागज चिपकी परदे वाली खिड़की अँगीठी के कमरे की ओर खुलती है।',
          haiku: 'मिटते संकेतों के नीचे\nपुरानी यादें नीचे हिलती हैं\nअंधेरा साँस रोके बैठा है',
        },
        {
          location: 'अँगीठी का कक्ष',
          mood: 'अंतरंग और रहस्यमय',
          content: 'धँसी हुई अँगीठी में अंगारे कोमल गर्मी के साथ धड़कते हैं। जैसे ही आप आग के पास बैठकर चर्मपत्र को खोलते हैं, उसकी नाजुक लिपि दशकों पहले यहाँ किए गए एक वचन का वर्णन करती है—उन लोगों से इस शरणस्थली की रक्षा करने का गंभीर वादा जो इसके उद्देश्य को भूल जाएँगे। लिफाफे से एक छोटी पीतल की चाबी निकलती है, जिस पर बारीकी से सारस का आकार उकेरा गया है। खिसकने वाले परदों के पीछे एक पुराना तालाबंदी का तंत्र आपका इंतजार कर रहा है।',
          haiku: 'एक पत्र खुलता है\nअतीत छाया में बैठा है\nएक चाबी धीरे-धीरे घूमती है',
        },
        {
          location: 'सीमा की बगिया',
          mood: 'शांत और विचारशील',
          content: 'ठंडी रात की हवा में देवदार की पत्तियों, गीले काई और पहाड़ की मिट्टी की सुगंध है। एक पत्थर की लालटेन एक शांत तालाब के किनारे घुमावदार बजरी की पगडंडी पर रोशनी करती है। एक धनुषाकार पुल पर, एक लकड़ी का मील-पत्थर गिरी हुई पत्तियों में आधा दबा खड़ा है। एक रास्ता एकांत अभिलेखागार की गहराई में जाता है, जबकि दूसरा चाँदनी में नहाई हुई अवलोकन छत की ओर चढ़ता है।',
          haiku: 'पत्थर के रास्तों पर बारिश\nपानी शांत आसमान को दर्शाता है\nदो रास्ते आगे इंतजार करते हैं',
        },
        {
          location: 'छाया का अभिलेखागार',
          mood: 'रोमांचकारी और रहस्योद्घाटन',
          content: 'पत्थर की सीढ़ियाँ सीधे पहाड़ की चट्टानों में तराशे गए एक शांत कक्ष में उतरती हैं। हाथ से जिल्दबंद इतिहास, पूर्वजों के वंश के पत्र और बंद लाखी संदूक दीवारों पर सजे हैं। एक पठन-मंच पर रखी खुली डायरी में मायोइगा को भटकने वाले प्रेत के रूप में नहीं, बल्कि उन लोगों को दी जाने वाली सीमावर्ती शरणस्थली के रूप में वर्णित किया गया है जो अनसुलझे वचन लेकर आते हैं। एक हाइलाइट किया गया अंश आपके सटीक पारिवारिक प्रतीक का उल्लेख करता है।',
          haiku: 'पुराने पत्रों पर स्याही\nमौन की वंशावली\nसत्य यहाँ जागता है',
        },
        {
          location: 'भीतरी देवस्थान',
          mood: 'गहन और गुंजायमान',
          content: 'आप तातामी और पॉलिश किए हुए देवदार की शहतीरों के एक विशाल हॉल में प्रवेश करते हैं। दूर के आले में एक औपचारिक वेदी खड़ी है, जो अनजले कागजी लालटेनों से घिरी है। उसके ऊपर एक सुलेख का पत्र लिखा है: "यूजेन—अनसुलझे रहस्यों की सूक्ष्म सुंदरता।" जैसे ही आपके कदम केंद्रीय देहलीज को पार करते हैं, लालटेनें एक-एक करके गर्म और स्वागत करने वाली रोशनी से जलने लगती हैं। अब आपके हाथों में इस शरणस्थली का भाग्य निर्धारित करने की शक्ति है।',
          haiku: 'अंधेरे में लालटेनें खिलती हैं\nएक विकल्प हॉल में गूँजता है\nभोर आपके शब्द का इंतजार करती है',
        },
        {
          location: 'उद्घाटित भोर',
          mood: 'शांत और अतिक्रामक',
          content: 'कागज की स्लाइडिंग स्क्रीनें ताजी सुबह की हवा में बिना आवाज के खिसकती हैं। भोर पहाड़ की चोटी पर फैलती है, धुंध को सोने की रिबन में बिखेरती है। दूर का मंदिर घंटा आखिरी बार बजता है—एक स्पष्ट, गुंजायमान नोट जो आपकी छाती में गहरे उतर जाता है। शरणस्थली के रहस्य गायब नहीं हुए; वे आपका हिस्सा बन गए हैं। देहलीज पार करते हुए, आप शांत मन से दुनिया में लौटते हैं।',
          haiku: 'भोर छत को छूती है\nएक शांत सत्य को घर मिलता है\nघंटा अब नहीं बजता',
        },
        {
          location: 'कालातीत शरणस्थली',
          mood: 'रहस्यमय और शाश्वत',
          content: 'अँगीठी की गर्मी पुरानी हवेली में फैल जाती है। बाहर, पतझड़ की धुंध एक अभेद्य चाँदी के आवरण में घनी होती जाती है, शोरगुल भरी दुनिया को बाहर बंद करती है। पत्र, तस्वीरें, शांत गलियारे—ये अब भूले हुए अतीत के अवशेष नहीं, बल्कि आने वाले दिनों के साथी हैं। मायोइगा को उसका रक्षक मिल गया, और आपको अपना घर मिल गया।',
          haiku: 'चाँदी की धुंध पास आती है\nअँगीठी स्थिर गर्मी से जलती है\nघर आखिरकार मिल गया',
        },
        {
          location: 'जहाँ धुंध घुलती है',
          mood: 'उदासीन और विचारशील',
          content: 'जैसे ही संधिकाल सुबह के धूसर में बदलता है, आप सीमा के तोरण द्वार के पास खड़े हैं। आपके पीछे, शरणस्थली की रोशनियाँ धुंध में अंगार की तरह बुझ जाती हैं। आप अपनी हथेली में छोटी पीतल की सारस की चाबी थामे हैं—यह रात वास्तविक थी, इसका ठोस प्रमाण। कुछ उत्तर छाया में ढके रहते हैं, लेकिन यात्रा ने आपको अमिट रूप से बदल दिया है। आपकी यात्रा यहीं समाप्त होती है, लेकिन इसकी गूँज आपकी ही रहेगी।',
          haiku: 'कदम दूर जाते हैं\nधुंध में एक याद\nपहाड़ शांत खड़ा है',
        },
      ],
      choices: [
        'दूर की मंदिर घंटी का पीछा करते हुए पश्चिमी भाग की ओर गहरे जाएँ।',
        'दहकते अंगारों के पास मोम-बंद पत्र खोलें।',
        'काई की चटाई वाली छत पर बाहर जाएँ और धुंधले मैदान की टोह लें।',
        'संकरी सीढ़ी उतरकर छायादार तहखाने के अभिलेखागार में जाएँ।',
        'पुरानी तस्वीर लेकर अँगीठी के कक्ष की गर्मी की ओर जाएँ।',
        'पीतल की सारस की चाबी कहाँ बनी थी, यह जानने के लिए निचले अभिलेखागार में खोजें।',
        'कांस्य लालटेन लेकर सीमा के बगीचे में बाहर जाएँ।',
        'पत्थर की नींव की जाँच करें और निचले अभिलेखागार के प्रवेश द्वार में प्रवेश करें।',
        'धनुषाकार पुल पार करके चमकते भीतरी देवस्थान की ओर जाएँ।',
        'भीतरी देवस्थान में चढ़कर मायोइगा की मूल सच्चाई का सामना करें।',
        'खुली हवा में वापस जाएँ और पारिवारिक पत्रों के बोझ पर विचार करें।',
        'शरणस्थली की सीमा खोलें और शांत मन से जागती दुनिया में लौटें।',
        'केंद्रीय रक्षक ज्वाला जलाएँ और मायोइगा के प्रबंधक की भूमिका स्वीकार करें।',
        'वेदी पर भेंट चढ़ाएँ और भोर की धुंध में चुपचाप चले जाएँ।',
      ],
      endings: [
        { name: 'उद्घाटित भोर', seal_text: 'स्मृति की भोर' },
        { name: 'कालातीत शरणस्थली', seal_text: 'धुंध का रखवाला' },
        { name: 'जहाँ धुंध घुलती है', seal_text: 'धुंध में गूँज' },
      ],
    },

    French: {
      scenes: [
        {
          location: 'Le Sanctuaire Isolé',
          mood: 'Atmosphérique',
          content: `Un brouillard de ${season} descend lourdement sur le sanctuaire. Une unique lanterne vacille sous les avant-toits de cèdre vieilli, projetant une douce lumière ambrée sur les planches assombries par la pluie. Sur une table basse repose une enveloppe non ouverte, scellée à la cire cramoisie, sur laquelle votre nom est inscrit en fine calligraphie. Quelque part au-delà du jardin, une cloche de temple sonne une fois—son timbre grave se répercutant à travers le brouillard de montagne. Ce sanctuaire semble avoir anticipé votre arrivée.`,
          haiku: 'Le brume rassemble le passé\nUne lanterne garde le silence\nDes pas cherchent la vérité',
        },
        {
          location: 'Le Couloir Occidental',
          mood: 'Inquiet et nostalgique',
          content: 'Les lattes du plancher en bois murmurent doucement sous vos pas. Un horaire fissuré est accroché à côté d\'un miroir terni, dont le verre argenté reflète des ombres qui s\'attardent un instant de trop. Glissée derrière le cadre, vous découvrez une vieille photographie en noir et blanc de quelqu\'un dont les yeux semblent étrangement familiers. Au verso, écrit à l\'encre encore fraîche : "Certains seuils ne s\'ouvrent qu\'au souvenir." Un étroit escalier descend vers la cave, tandis qu\'une cloison en papier s\'ouvre vers la chambre du foyer.',
          haiku: 'Sous les panneaux qui s\'effacent\nDe vieux souvenirs s\'agitent\nL\'obscurité retient son souffle',
        },
        {
          location: 'La Chambre du Foyer',
          mood: 'Intime et voilée',
          content: 'Des braises pulsent d\'une douce chaleur dans l\'irori en contrebas. En dépliant le parchemin près du feu, l\'écriture délicate raconte un vœu prononcé ici des décennies auparavant—une promesse solennelle de protéger ce sanctuaire de ceux qui oublieraient son but. Une petite clé en laiton, finement sculptée en forme de grue, glisse hors de l\'enveloppe. Derrière les cloisons coulissantes, un ancien mécanisme de serrure attend.',
          haiku: 'Une lettre se déplie\nLe passé attend dans l\'ombre\nUne clé tourne lentement',
        },
        {
          location: 'Le Jardin Délimité',
          mood: 'Calme et contemplatif',
          content: 'L\'air froid de la nuit porte le parfum des aiguilles de pin, de la mousse humide et de la terre de montagne. Une lanterne en pierre guide vos pas le long d\'un chemin de gravier sinueux bordant un étang aux eaux immobiles. Sur un pont en arche, un poteau de signalisation en bois se tient à moitié enfoui dans les feuilles tombées. Un chemin mène plus profondément dans les archives isolées, tandis qu\'un autre monte vers la véranda d\'observation baignée de clair de lune.',
          haiku: 'Pluie sur les chemins de pierre\nL\'eau reflète les cieux tranquilles\nDeux chemins attendent devant',
        },
        {
          location: 'Les Archives Ombrées',
          mood: 'Suspense et révélateur',
          content: 'Des marches de pierre descendent dans une chambre tranquille taillée directement dans la roche de montagne. Des étagères de chroniques reliées à la main, de parchemins généalogiques ancestraux et de coffres en laque scellés tapissent les murs. Un journal ouvert sur un pupitre décrit Mayoiga non comme un fantôme errant, mais comme un sanctuaire liminal accordé à ceux qui portent des vœux non résolus. Un passage surligné fait référence à votre blason familial exact.',
          haiku: 'Encre sur d\'anciens parchemins\nLa lignée du silence\nLa vérité s\'éveille ici',
        },
        {
          location: 'Le Sanctum Intérieur',
          mood: 'Profond et résonnant',
          content: 'Vous pénétrez dans un vaste salon de tatami et de poutres de cèdre poli. Dans l\'alcôve du fond se dresse un autel cérémoniel entouré de lanternes en papier non allumées. Au-dessus est suspendu un rouleau de calligraphie : "Yūgen—La beauté subtile des mystères laissés sans réponse." À mesure que vos pas franchissent le seuil central, les lanternes commencent à s\'illuminer une à une d\'une lueur chaude et accueillante. Vous tenez maintenant le pouvoir de décider du sort de ce sanctuaire.',
          haiku: 'Les lanternes fleurissent dans l\'obscurité\nUn choix résonne dans la salle\nL\'aube attend votre parole',
        },
        {
          location: 'L\'Aube Révélée',
          mood: 'Serein et transcendant',
          content: 'Les cloisons en papier coulissantes s\'ouvrent silencieusement sur l\'air frais du matin. L\'aube se lève sur la crête de la montagne, dispersant le brouillard en rubans d\'or. La cloche du temple lointain sonne une dernière fois—une note claire et résonnante qui se pose profondément dans votre poitrine. Les mystères du sanctuaire n\'ont pas disparu ; ils sont devenus une partie de qui vous êtes. En franchissant le seuil, vous retournez dans le monde avec un cœur en paix.',
          haiku: 'L\'aube touche les avant-toits\nUne vérité calme trouve sa demeure\nLa cloche ne sonne plus',
        },
        {
          location: 'Le Sanctuaire Intemporel',
          mood: 'Mystique et éternel',
          content: 'La chaleur de l\'irori se répand dans tout le domaine ancien. Dehors, le brouillard d\'automne s\'épaissit en un voile d\'argent impénétrable, isolant le monde bruyant au-delà. Les lettres, les photographies, les couloirs silencieux—ils ne sont plus des vestiges d\'un passé oublié, mais des compagnons pour les jours à venir. Mayoiga a trouvé son protecteur, et vous avez trouvé votre foyer.',
          haiku: 'Les brumes d\'argent approchent\nLe foyer brûle d\'une chaleur constante\nLe foyer est enfin trouvé',
        },
        {
          location: 'Là Où Les Brumes Se Dissolvent',
          mood: 'Mélancolique et contemplatif',
          content: 'Vous vous tenez à la porte torii de la frontière alors que le crépuscule cède au gris du matin. Derrière vous, les lumières du sanctuaire s\'estompent comme des braises dans la brume. Vous tenez la petite clé de grue en laiton dans votre paume—preuve tangible que cette nuit était réelle. Certaines réponses demeurent voilées dans l\'ombre, mais le voyage vous a changé de manière indélébile. Votre voyage se termine ici, mais son écho vous appartient.',
          haiku: 'Les pas s\'effacent au loin\nUn souvenir dans le brouillard\nLa montagne reste immobile',
        },
      ],
      choices: [
        'Suivre la cloche du temple lointain vers l\'aile occidentale.',
        'Ouvrir la lettre scellée à la cire près des braises rougeoyantes.',
        'Sortir sur l\'engawa moussu pour explorer les lieux dans la brume.',
        'Descendre l\'escalier étroit vers les archives souterraines ombrées.',
        'Porter la vieille photographie vers la chaleur de la chambre du foyer.',
        'Chercher où la clé de grue en laiton a été forgée dans les archives inférieures.',
        'Emmener une lanterne en bronze dans les jardins délimités.',
        'Inspecter les fondations en pierre et entrer dans l\'entrée des archives inférieures.',
        'Traverser le pont en arche vers le sanctum intérieur lumineux.',
        'Monter dans le sanctum intérieur pour affronter la vérité centrale de Mayoiga.',
        'Retourner à l\'air libre et méditer sur le poids des rouleaux familiaux.',
        'Briser les limites du sanctuaire et retourner dans le monde éveillé en paix.',
        'Allumer la flamme gardienne centrale et accepter votre intendance de Mayoiga.',
        'Déposer une offrande sur l\'autel et marcher tranquillement dans la brume de l\'aube.',
      ],
      endings: [
        { name: "L'Aube Révélée", seal_text: 'Aube du Souvenir' },
        { name: 'Le Sanctuaire Intemporel', seal_text: 'Gardien de la Brume' },
        { name: 'Là Où Les Brumes Se Dissolvent', seal_text: 'Écho dans le Brouillard' },
      ],
    },
  }

  // Final submission and seed story engine initialization
  async function handleManifestStory() {
    if (!title.trim()) {
      showToast(t.ui.titleRequired, 'error')
      setCurrentStep(1)
      return
    }

    setSubmitting(true)
    let createdStory = null

    // Determine location name based on selected setting
    const locationName = (selectedSetting.id === 'custom-location' && customSettingCreated?.title)
      ? customSettingCreated.title
      : (customSetting.trim() || selectedSetting.locationName)
    const themeText = (
      premise.trim() ||
      (selectedSetting.id === 'custom-location' && customSettingCreated
        ? `${customSettingCreated.title}. ${customSettingCreated.description}`
        : `${selectedSetting.title}. ${selectedSetting.description}`)
    ).slice(0, 100)
    const settingDescription = selectedSetting.description || ''
    const imageDescription = [
      selectedSetting.title,
      settingDescription,
      selectedSetting.atmosphere,
      selectedSetting.visualDetails,
    ].filter(Boolean).join('. ')
    const suspenseLevel = ['Suspenseful', 'Unsettling', 'Eerie'].includes(tone)
      ? 'high'
      : ['Quiet', 'Dreamlike'].includes(tone)
        ? 'low'
        : 'medium'

    try {
      // Determine cover image: use AI-generated URL for custom location if available
      // Always persist cover image: use AI-generated URL for custom locations,
      // or fall back to the selected curated setting image path.
      const coverImageUrl = generatedCoverUrl
        ? generatedCoverUrl
        : (
          selectedSetting.id === 'custom-location' &&
          aiResponseInfo?.success &&
          aiResponseInfo?.image_url &&
          !aiResponseInfo.image_url.startsWith('/assets/')
        )
          ? aiResponseInfo.image_url
          : selectedSetting.image || null

      createdStory = await storiesApi.create({
        title: title.trim(),
        genre,
        theme: themeText,
        tone,
        season,
        length,
        story_language: storyLanguage,
        cover_image_url: coverImageUrl,
        generation_brief: {
          premise: premise.trim() || null,
          setting_name: locationName,
          setting_description: settingDescription,
          atmosphere: selectedSetting.atmosphere || null,
          visual_details: selectedSetting.visualDetails || null,
          image_description: imageDescription,
          suspense_level: suspenseLevel,
        },
      })

      if (customCoverFile && createdStory?.id) {
        try {
          await storiesApi.uploadCover(createdStory.id, customCoverFile)
        } catch (uploadErr) {
          showToast(uploadErr?.message || 'Story created, but custom cover upload failed.', 'error')
        }
      }

      // Generate rich branching narrative graph customized for chosen parameters
      const loc = locationName || 'The Secluded Sanctuary'
      const storyTitle = title.trim()

      // Pick the localized template (falls back to English for unsupported languages)
      const langTemplate = STORY_SEED_TEMPLATES[storyLanguage] || STORY_SEED_TEMPLATES.English
      const st = langTemplate.scenes  // 9-element scene array
      const ch = langTemplate.choices // 14-element choice-text array
      const en = langTemplate.endings // 3-element endings array

      const seedScenesData = [
        {
          key: 'start',
          scene_number: 1,
          location: st[0].location || loc,
          mood: `${tone} and atmospheric`.slice(0, 50),
          content: st[0].content,
          haiku: st[0].haiku,
          is_ending: false,
        },
        {
          key: 'west_wing',
          scene_number: 2,
          location: st[1].location,
          mood: st[1].mood,
          content: st[1].content,
          haiku: st[1].haiku,
          is_ending: false,
        },
        {
          key: 'hearth_room',
          scene_number: 3,
          location: st[2].location,
          mood: st[2].mood,
          content: st[2].content,
          haiku: st[2].haiku,
          is_ending: false,
        },
        {
          key: 'perimeter_garden',
          scene_number: 4,
          location: st[3].location,
          mood: st[3].mood,
          content: st[3].content,
          haiku: st[3].haiku,
          is_ending: false,
        },
        {
          key: 'cellar_archive',
          scene_number: 5,
          location: st[4].location,
          mood: st[4].mood,
          content: st[4].content,
          haiku: st[4].haiku,
          is_ending: false,
        },
        {
          key: 'inner_sanctum',
          scene_number: 6,
          location: st[5].location,
          mood: st[5].mood,
          content: st[5].content,
          haiku: st[5].haiku,
          is_ending: false,
        },
        {
          key: 'ending_truth',
          scene_number: 7,
          location: st[6].location,
          mood: st[6].mood,
          content: st[6].content,
          haiku: st[6].haiku,
          is_ending: true,
        },
        {
          key: 'ending_eternal',
          scene_number: 8,
          location: st[7].location,
          mood: st[7].mood,
          content: st[7].content,
          haiku: st[7].haiku,
          is_ending: true,
        },
        {
          key: 'ending_twilight',
          scene_number: 9,
          location: st[8].location,
          mood: st[8].mood,
          content: st[8].content,
          haiku: st[8].haiku,
          is_ending: true,
        },
      ]


      // 1. Create all scenes in database and map key -> scene ID
      const sceneIdMap = {}
      for (const sceneData of seedScenesData) {
        const { key, ...payload } = sceneData
        const created = await scenesApi.create(createdStory.id, payload)
        sceneIdMap[key] = created.id
      }

      // 2. Define rich multi-branching choices with meaningful progression
      const choiceLinks = [
        // Scene 1: 3 distinct choices
        {
          from: 'start',
          to: 'west_wing',
          text: ch[0],
          effects: { yugen_meter: 5 },
          order: 0,
        },
        {
          from: 'start',
          to: 'hearth_room',
          text: ch[1],
          effects: { yugen_meter: -5 },
          order: 1,
        },
        {
          from: 'start',
          to: 'perimeter_garden',
          text: ch[2],
          effects: { yugen_meter: 10 },
          order: 2,
        },

        // Scene 2 (west_wing): 2 choices
        {
          from: 'west_wing',
          to: 'cellar_archive',
          text: ch[3],
          effects: { yugen_meter: 5 },
          order: 0,
        },
        {
          from: 'west_wing',
          to: 'hearth_room',
          text: ch[4],
          effects: { yugen_meter: -5 },
          order: 1,
        },

        // Scene 3 (hearth_room): 2 choices
        {
          from: 'hearth_room',
          to: 'cellar_archive',
          text: ch[5],
          effects: { yugen_meter: 0 },
          order: 0,
        },
        {
          from: 'hearth_room',
          to: 'perimeter_garden',
          text: ch[6],
          effects: { yugen_meter: 5 },
          order: 1,
        },

        // Scene 4 (perimeter_garden): 2 choices
        {
          from: 'perimeter_garden',
          to: 'cellar_archive',
          text: ch[7],
          effects: { yugen_meter: -5 },
          order: 0,
        },
        {
          from: 'perimeter_garden',
          to: 'inner_sanctum',
          text: ch[8],
          effects: { yugen_meter: 10 },
          order: 1,
        },

        // Scene 5 (cellar_archive): 2 choices
        {
          from: 'cellar_archive',
          to: 'inner_sanctum',
          text: ch[9],
          effects: { hidden_truth_discovered: true, yugen_meter: -15 },
          order: 0,
        },
        {
          from: 'cellar_archive',
          to: 'perimeter_garden',
          text: ch[10],
          effects: { yugen_meter: 5 },
          order: 1,
        },

        // Scene 6 (inner_sanctum): 3 climax choices leading to genuine endings
        {
          from: 'inner_sanctum',
          to: 'ending_truth',
          text: ch[11],
          effects: { hidden_unveiled_dawn: true, hidden_truth_discovered: true, yugen_meter: -30 },
          order: 0,
        },
        {
          from: 'inner_sanctum',
          to: 'ending_eternal',
          text: ch[12],
          effects: { hidden_sanctuary_accepted: true, yugen_meter: 30 },
          order: 1,
        },
        {
          from: 'inner_sanctum',
          to: 'ending_twilight',
          text: ch[13],
          effects: { hidden_journey_concluded: true, yugen_meter: 0 },
          order: 2,
        },
      ]

      // 3. Create all choices linking the graph
      for (const link of choiceLinks) {
        await choicesApi.create(createdStory.id, sceneIdMap[link.from], {
          choice_text: link.text,
          effects: link.effects || {},
          condition: null,
          allow_loop: false,
          sort_order: link.order,
          next_scene_id: sceneIdMap[link.to],
        })
      }

      // 4. Register formal story endings
      const endingConfigs = [
        {
          name: en[0].name,
          conditions: { unveiled_dawn: true },
          seal_text: en[0].seal_text,
        },
        {
          name: en[1].name,
          conditions: { sanctuary_accepted: true },
          seal_text: en[1].seal_text,
        },
        {
          name: en[2].name,
          conditions: { journey_concluded: true },
          seal_text: en[2].seal_text,
        },
      ]

      // 5. Seed setting-appropriate story cast if not already present
      try {
        const existingChars = await charactersApi.list(createdStory.id).catch(() => [])
        if (!existingChars || existingChars.length === 0) {
          const settingId = selectedSetting.id
          let settingCharacters = []

          if (settingId === 'mountain-shrine') {
            settingCharacters = [
              {
                name: 'Chiyo',
                role: 'The Shrine Guardian',
                age: 22,
                background: 'A solemn maiden who tends to the rain-soaked torii gate and weathered stone altars.',
                visual_description: 'Rain-dampened vermilion and white shrine robes, braided obsidian hair, holding an unlit bronze ceremonial bell.',
                visual_prompt_anchor: 'Shrine maiden in vermilion hakama, cedar forest background with mossy stone lantern',
                goals: ['Keep the sacred barrier intact', 'Interpret the whispers in the rainfall'],
                fears: ['The bell tolling without hands', 'Forgetting the forgotten deity\'s true name'],
                secrets: ['She left the mountain five years ago but woke up back at the shrine gates with no memory of returning.'],
              },
              {
                name: 'Kaito',
                role: 'The Seeking Pilgrim',
                age: 28,
                background: 'A solitary traveler carrying a soaked bamboo hat and a tarnished heirloom amulet.',
                visual_description: 'Worn indigo traveling coat, mud-flecked straw sandals, carrying a cloth-wrapped wooden staff.',
                visual_prompt_anchor: 'Pilgrim traveler in indigo haori, weathered cedar trees and rain mist',
                goals: ['Find the hidden mountain shrine before sunset', 'Uncover the vow recorded in his family journal'],
                fears: ['Running out of oil before reaching shelter', 'Dying unknown on the mountain trail'],
                secrets: ['The amulet he carries is cold to the touch and hums when thunder echoes.'],
              },
            ]
          } else if (settingId === 'silent-station') {
            settingCharacters = [
              {
                name: 'The Stationmaster',
                role: 'Keeper of Departures',
                age: 64,
                background: 'An elderly attendant who has maintained the deserted platform timetable for over thirty years.',
                visual_description: 'Faded navy Showa-era railway uniform, brass buttons worn smooth, holding a pocket watch with stopped hands.',
                visual_prompt_anchor: 'Elderly railway attendant in vintage uniform, fog-covered train platform with vintage lantern',
                goals: ['Announce every scheduled arrival faithfully', 'Ensure no passenger steps onto the phantom tracks'],
                fears: ['The final train stopping and nobody boarding', 'Hearing footsteps from the abandoned tunnel'],
                secrets: ['He no longer remembers which station this was before the mountain claimed the line.'],
              },
              {
                name: 'Minato',
                role: 'The Delayed Traveler',
                age: 19,
                background: 'A quiet youth sitting on a weathered wooden bench, clutching an undated return ticket.',
                visual_description: 'Dark wool school coat, frayed scarf against the winter chill, watchful amber eyes.',
                visual_prompt_anchor: 'Young passenger in dark coat, steam and fog on desolate wooden platform bench',
                goals: ['Catch the train to the southern terminal', 'Deliver an unread letter to someone who may no longer exist'],
                fears: ['Looking down at the ticket and finding the ink faded', 'The station lanterns extinguishing simultaneously'],
                secrets: ['The date printed on his ticket matches the night thirty years ago when the railway ceased operations.'],
              },
            ]
          } else if (settingId === 'forgotten-village') {
            settingCharacters = [
              {
                name: 'Sachi',
                role: 'The Village Weaver',
                age: 24,
                background: 'An artisan weaving silent cloth at a midnight wooden loom beneath empty eaves.',
                visual_description: 'Deep navy kasuri kimono, hair pinned with polished boxwood, hands dyed with faint indigo stains.',
                visual_prompt_anchor: 'Japanese weaver in traditional kasuri kimono, dark wooden machiya interior with thread spools',
                goals: ['Finish the ceremonial shroud before the mountain fog rises', 'Keep the loom shuttle moving rhythmic and steady'],
                fears: ['A thread snapping during the third chime', 'Seeing an unfamiliar face in the garden reflection pond'],
                secrets: ['The silk she weaves is spun from spiderwebs gathered from Mayoiga’s forbidden attic.'],
              },
              {
                name: 'Jin',
                role: 'The Night Watchman',
                age: 38,
                background: 'Patrols the dark alleyways and cobblestones, striking two wooden clappers to mark the hours.',
                visual_description: 'Heavy padded winter coat, straw rain cape, carrying a paper lantern that casts bird-shaped silhouettes.',
                visual_prompt_anchor: 'Village watchman in straw cape holding amber paper lantern, misty cobblestone alley',
                goals: ['Ensure every shoji door remains bolted until dawn', 'Track any footprints that do not belong to the living'],
                fears: ['An echo answering his clappers from behind him', 'Finding a lantern lit in an abandoned house'],
                secrets: ['He has not seen a sunrise in three years, yet he never grows tired.'],
              },
            ]
          } else if (settingId === 'bamboo-grove') {
            settingCharacters = [
              {
                name: 'Takeo',
                role: 'The Forest Hermit',
                age: 52,
                background: 'A stoic carver who lives among towering bamboo stalks, whittling protective talismans.',
                visual_description: 'Simple linen work tunic, weathered calloused hands, small carving chisel tucked into his sash.',
                visual_prompt_anchor: 'Hermit woodcarver in linen tunic, green bamboo forest filtered with ethereal sunbeams',
                goals: ['Carve seven talismans before the wind shifts', 'Protect the boundary stones from being overturned'],
                fears: ['The bamboo stalks whispering in human voices', 'Waking up to find his talismans split in two'],
                secrets: ['Each charm he carves holds the name of a traveler who entered the grove and never returned.'],
              },
              {
                name: 'Shiori',
                role: 'The Masked Maiden',
                age: 20,
                background: 'A graceful spirit-like figure wearing an antique porcelain kitsune mask.',
                visual_description: 'White and pale green silk kimono patterned with autumn bamboo leaves, porcelain fox mask tilted to the side.',
                visual_prompt_anchor: 'Mysterious maiden with antique kitsune mask, ethereal moonlit bamboo grove',
                goals: ['Guide lost souls away from the cliff edge', 'Find the companion who gave her the porcelain mask'],
                fears: ['Removing the mask and having no face beneath', 'The sound of dogs barking in the distance'],
                secrets: ['She cannot speak her own name unless someone asks her in the middle of a thunderstorm.'],
              },
            ]
          } else {
            // Default: Mayoiga Manor / Custom Location
            settingCharacters = [
              {
                name: 'Ren',
                role: 'The Quiet Caretaker',
                age: 25,
                background: `The silent steward of ${loc}, attending to paper lanterns and cedar corridors without asking for gratitude.`,
                visual_description: 'Dark grey formal haori over simple black kimono, tidy topknot, ink-stained fingertips, amber eyes.',
                visual_prompt_anchor: 'Solemn youth in dark haori holding brass lantern, traditional Japanese tatami hallway background',
                goals: ['Keep the hearth fire burning throughout the night', 'Ensure guests feel welcome without knowing why'],
                fears: ['The oil in the irori running completely dry', 'A visitor attempting to break the sealed attic latch'],
                secrets: ['He is bound to the estate by a promise made long before the current era.'],
              },
              {
                name: 'Aoi',
                role: 'The Wandering Archivist',
                age: 23,
                background: `An inquisitive chronicler who arrived at ${loc} years ago carrying missing lineage records.`,
                visual_description: 'Layered indigo and cream kimono, spectacles resting on a silk cord, holding a leather-bound chronicle.',
                visual_prompt_anchor: 'Studious archivist with spectacles and indigo kimono, paper scroll archive background',
                goals: ['Complete the genealogy of Mayoiga\'s visitors', 'Discover the fate of the last family who lived here'],
                fears: ['Ink fading from the scrolls overnight', 'Discovering her own name written in the book of the deceased'],
                secrets: ['She suspects the protagonist was chosen by the estate long before this night began.'],
              },
            ]
          }

          for (const charData of settingCharacters) {
            try {
              await charactersApi.create(createdStory.id, charData)
            } catch {
              // Non-blocking
            }
          }
        }
      } catch {
        // Non-blocking: character seeding shouldn't block story manifestation
      }

      await stateApi.get(createdStory.id)
      showToast(t.ui.chronicleCreated, 'success')
      navigate(`/stories/${createdStory.id}`, { replace: true })
    } catch (error) {
      if (createdStory?.id) {
        await storiesApi.delete(createdStory.id).catch(() => {})
      }
      showToast(
        createdStory
          ? t.ui.initialSetupFailed.replace('{error}', t.ui.storyCreationFailed)
          : t.ui.storyCreationFailed,
        'error'
      )
    } finally {
      setSubmitting(false)
    }
  }

  const selectedSettingCopy = t.createOptions.settings[selectedSetting.id]
  const selectedSettingTitle = selectedSetting.isCustom
    ? selectedSetting.title
    : selectedSettingCopy?.title || selectedSetting.title
  const selectedSettingLocation = selectedSetting.isCustom
    ? selectedSetting.locationName
    : selectedSettingCopy?.location || selectedSetting.locationName
  const selectedSettingDescription = selectedSetting.isCustom
    ? selectedSetting.description
    : selectedSettingCopy?.description || selectedSetting.description

  return (
    <div className="create-story-page min-h-screen bg-[#101317] text-[#F1EEE8] font-sans selection:bg-[#A33B42] selection:text-white">
      {/* ─────────────────────────────────────────────────────────────
          1. HEADER WITH MINIMAL NAVIGATION & PROGRESS INDICATOR
      ───────────────────────────────────────────────────────────── */}
      <header className="sticky top-0 z-40 border-b border-white/[0.08] bg-[#101317]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
          <Link
            to="/dashboard"
            className="group flex items-center gap-2.5 text-xs text-[#858A8D] hover:text-[#C4AD88] transition"
          >
            <span className="flex h-7 w-7 items-center justify-center rounded border border-white/10 bg-[#1B2228] text-sm group-hover:border-[#C4AD88] transition">
              ←
            </span>
            <span className="hidden sm:inline font-medium">{t.dashboard.chronicleLibrary}</span>
          </Link>

          {/* Center Brand Title */}
          <div className="flex items-center gap-2.5">
            <div className="flex h-7 w-7 items-center justify-center rounded border border-[#C4AD88]/30 bg-[#1B2228] text-[#C4AD88]">
              <svg className="h-4 w-4 text-[#A33B42]" viewBox="0 0 24 24" fill="currentColor">
                <path d="M2 5h20v2H2V5zm3 3h14v2H5V8zm2 3h2v11H7V11zm8 0h2v11h-2V11zM1 3h22v2H1V3z" />
              </svg>
            </div>
            <span className="font-cinematic text-lg font-bold tracking-widest text-[#F1EEE8]">
              {t.create.manifestChronicle}
            </span>
          </div>

          <span className="text-[11px] font-mono text-[#C4AD88]">
            {t.create.step} 0{currentStep} {t.create.of} 04
          </span>
        </div>

        {/* Step Progress Line */}
        <div className="h-0.5 w-full bg-white/5">
          <div
            className="h-full bg-gradient-to-r from-[#A33B42] to-[#C4AD88] transition-all duration-500"
            style={{ width: `${(currentStep / 4) * 100}%` }}
          />
        </div>
      </header>

      {/* ─────────────────────────────────────────────────────────────
          2. HERO BANNER (COMPACT & CINEMATIC)
      ───────────────────────────────────────────────────────────── */}
      <section className="relative overflow-hidden border-b border-white/[0.08] py-8 sm:py-12 px-6 text-center">
        <div
          className="absolute inset-0 bg-cover bg-center bg-no-repeat opacity-35 filter brightness-95 contrast-125 transition-all duration-700"
          style={{ backgroundImage: `url('${selectedSetting.image}')` }}
        />
        <div className="absolute inset-0 bg-gradient-to-b from-[#101317]/70 via-[#101317]/90 to-[#101317]" />

        <div className="relative z-10 mx-auto max-w-2xl">
          <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-[#C4AD88]/30 bg-[#1B2228]/80 px-3 py-0.5 text-[11px] font-mono text-[#C4AD88]">
            <span>幽玄 · 世界創世</span>
            <span>· {t.create.worldWeaver}</span>
          </div>
          <h1 className="font-cinematic text-3xl sm:text-5xl font-semibold tracking-wide text-[#F1EEE8]">
            {t.create.heroTitle}
          </h1>
          <p className="mt-2.5 font-cinematic text-base sm:text-lg italic text-[#D7DCE0]">
            {t.create.heroQuote}
          </p>
        </div>
      </section>

      {/* ─────────────────────────────────────────────────────────────
          3. MAIN STEP WIZARD CONTAINER
      ───────────────────────────────────────────────────────────── */}
      <main className="mx-auto max-w-4xl px-6 py-10 pb-28">
        {/* Step Tabs Indicator */}
        <div className="mb-10 flex items-center justify-between border-b border-white/[0.08] pb-4 overflow-x-auto text-xs">
          {[
            { num: 1, title: t.create.step1 },
            { num: 2, title: t.create.step2 },
            { num: 3, title: t.create.step3 },
            { num: 4, title: t.create.step4 },
          ].map((s) => (
            <button
              key={s.num}
              onClick={() => s.num < currentStep && setCurrentStep(s.num)}
              className={`flex items-center gap-2 transition ${
                currentStep === s.num
                  ? 'text-[#C4AD88] font-semibold'
                  : s.num < currentStep
                  ? 'text-[#858A8D] hover:text-[#D7DCE0]'
                  : 'text-white/20 cursor-not-allowed'
              }`}
            >
              <span
                className={`flex h-5 w-5 items-center justify-center rounded-full text-[10px] font-mono ${
                  currentStep === s.num
                    ? 'bg-[#C4AD88] text-[#101317]'
                    : s.num < currentStep
                    ? 'bg-white/10 text-[#C4AD88]'
                    : 'bg-white/5 text-[#858A8D]'
                }`}
              >
                {s.num}
              </span>
              <span className="whitespace-nowrap">{s.title}</span>
            </button>
          ))}
        </div>

        {/* ─────────────────────────────────────────────────────────
            STEP 1: THE WORLD (Title, Premise, Selectable Environments)
        ───────────────────────────────────────────────────────── */}
        {currentStep === 1 && (
          <div className="space-y-8 animate-fadeIn">
            <div>
              <span className="text-[10px] uppercase font-mono tracking-widest text-[#C4AD88]">{t.create.phase1}</span>
              <h2 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] mt-1">
                {t.create.worldHeading}
              </h2>
              <p className="text-xs text-[#858A8D] mt-1">
                {t.create.worldDescription}
              </p>
            </div>

            {/* Title & Premise Inputs */}
            <div className="space-y-5 rounded-2xl border border-white/10 bg-[#171C21] p-6 sm:p-8">
              <div>
                <label htmlFor="title" className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono mb-2">
                  {t.create.storyTitleLabel} <span className="text-[#A33B42]">*</span>
                </label>
                <input
                  id="title"
                  type="text"
                  required
                  maxLength={200}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t.ui.storyTitlePlaceholder}
                  className="w-full rounded-xl border border-white/10 bg-[#101317] px-4 py-3.5 text-base sm:text-lg font-cinematic text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition"
                />
              </div>

              <div>
                <label htmlFor="premise" className="block text-xs uppercase tracking-wider text-[#858A8D] font-mono mb-2">
                  {t.create.premiseOptional}
                </label>
                <textarea
                  id="premise"
                  rows={2}
                  maxLength={100}
                  value={premise}
                  onChange={(e) => setPremise(e.target.value)}
                  placeholder={t.ui.premisePlaceholder}
                  className="w-full rounded-xl border border-white/10 bg-[#101317] px-4 py-3 text-xs sm:text-sm text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition resize-none"
                />
                <span className="text-[10px] text-[#858A8D] font-mono text-right block mt-1">
                  {premise.length}/100 {t.create.characters}
                </span>
              </div>
            </div>

            {/* Selectable Setting Cards with ACTUAL images */}
            <div>
              <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono mb-4">
                {t.create.environmentSetting}
              </label>

              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {settingOptions.map((set) => {
                  const isSelected = selectedSetting.id === set.id
                  return (
                    <button
                      key={set.id}
                      type="button"
                      onClick={() => setSelectedSetting(set)}
                      className={`group relative flex flex-col justify-between overflow-hidden rounded-xl border text-left transition-all ${
                        isSelected
                          ? 'border-[#C4AD88] bg-[#1B2228] shadow-[0_0_20px_rgba(196,173,136,0.3)] ring-1 ring-[#C4AD88]'
                          : 'border-white/10 bg-[#171C21] hover:border-white/20'
                      }`}
                    >
                      {/* Image Header */}
                      <div className="relative h-32 w-full overflow-hidden bg-[#101317]">
                        <img
                          src={set.image}
                          alt={t.createOptions.settings[set.id]?.title || set.title}
                          className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-105"
                        />
                        <div className="absolute inset-0 bg-gradient-to-t from-[#171C21] via-transparent to-black/30" />
                        <span className="absolute top-2.5 right-2.5 rounded bg-black/60 px-2 py-0.5 font-cinematic text-xs text-[#C4AD88] backdrop-blur-sm">
                          {set.kanji}
                        </span>
                      </div>

                      {/* Card Content */}
                      <div className="p-4 flex-1 flex flex-col justify-between">
                        <div>
                          <h4 className="font-cinematic text-lg font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition">
                            {t.createOptions.settings[set.id]?.title || set.title}
                          </h4>
                          <p className="mt-1 text-[11px] text-[#858A8D] line-clamp-2 leading-relaxed">
                            {t.createOptions.settings[set.id]?.description || set.description}
                          </p>
                        </div>

                        <div className="mt-3 pt-2.5 border-t border-white/5 flex items-center justify-between text-[10px] font-mono">
                          <span className="text-[#C4AD88]">{t.createOptions.settings[set.id]?.location || set.locationName}</span>
                          {isSelected &&                           <span className="text-[#A33B42] font-semibold">{t.ui.selected} ✓</span>}
                        </div>
                      </div>
                    </button>
                  )
                })}

                {/* 7th Card: Custom Location */}
                <div
                  className={`group relative flex flex-col justify-between overflow-hidden rounded-xl border text-left transition-all ${
                    selectedSetting.id === 'custom-location'
                      ? 'border-[#C4AD88] bg-[#1B2228] shadow-[0_0_20px_rgba(196,173,136,0.3)] ring-1 ring-[#C4AD88]'
                      : 'border-white/10 bg-[#171C21] hover:border-white/20'
                  }`}
                >
                  {customSettingCreated ? (
                    <>
                      <div
                        onClick={() => setSelectedSetting(customSettingCreated)}
                        className="cursor-pointer relative h-32 w-full overflow-hidden bg-[#101317]"
                      >
                        <img
                          src={customSettingCreated.image}
                          alt={customSettingCreated.title}
                          className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-105"
                        />
                        <div className="absolute inset-0 bg-gradient-to-t from-[#171C21] via-transparent to-black/30" />
                        <span className="absolute top-2.5 right-2.5 rounded bg-black/60 px-2 py-0.5 font-cinematic text-xs text-[#C4AD88] backdrop-blur-sm">
                          創 · {t.create.custom}
                        </span>
                      </div>

                      <div className="p-4 flex-1 flex flex-col justify-between">
                        <div
                          onClick={() => setSelectedSetting(customSettingCreated)}
                          className="cursor-pointer"
                        >
                          <div className="flex items-center justify-between">
                            <h4 className="font-cinematic text-lg font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition">
                              {customSettingCreated.title}
                            </h4>
                            <span className="text-[10px] uppercase font-mono px-1.5 py-0.5 rounded bg-[#A33B42]/20 text-[#C4AD88] border border-[#A33B42]/30">
                              {t.create.original}
                            </span>
                          </div>
                          <p className="mt-1 text-[11px] text-[#858A8D] line-clamp-2 leading-relaxed">
                            {customSettingCreated.description}
                          </p>
                        </div>

                        <div className="mt-3 pt-2.5 border-t border-white/5 flex items-center justify-between text-[10px] font-mono">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              setCustomModalOpen(true)
                            }}
                            className="text-[#C4AD88] hover:text-white underline transition"
                          >
                            ✎ {t.create.editRegenerate}
                          </button>
                          {selectedSetting.id === 'custom-location' && (
                            <span className="text-[#A33B42] font-semibold">{t.ui.selected} ✓</span>
                          )}
                        </div>
                      </div>
                    </>
                  ) : (
                    <div
                      onClick={() => setCustomModalOpen(true)}
                      className="flex-1 flex flex-col justify-between p-5 cursor-pointer hover:bg-white/[0.02] transition"
                    >
                      <div className="flex items-center justify-between mb-3">
                        <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-dashed border-[#C4AD88]/50 bg-[#101317] text-[#C4AD88] group-hover:scale-105 transition-transform">
                          <span className="font-cinematic text-lg">創</span>
                        </div>
                        <span className="text-[10px] font-mono text-[#C4AD88] border border-[#C4AD88]/30 px-2 py-0.5 rounded bg-[#101317]">
                          {t.create.customRealm}
                        </span>
                      </div>

                      <div className="my-auto py-2">
                        <h4 className="font-cinematic text-lg font-semibold text-[#F1EEE8] group-hover:text-[#C4AD88] transition">
                          {t.create.customLocation}
                        </h4>
                        <p className="mt-1.5 text-[11px] text-[#858A8D] leading-relaxed">
                          {t.create.customLocationDescription}
                        </p>
                      </div>

                      <div className="mt-4 pt-3 border-t border-dashed border-white/10 flex items-center justify-between">
                        <span className="text-[11px] font-mono text-[#C4AD88] group-hover:underline flex items-center gap-1">
                          <span>{t.create.forgeRealm}</span>
                          <span>→</span>
                        </span>
                        <span className="text-[10px] text-[#858A8D] font-mono">{t.create.aiGenerated}</span>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ─────────────────────────────────────────────────────────
            STEP 2: THE NATURE OF THE STORY (Genre, Tone, Season)
        ───────────────────────────────────────────────────────── */}
        {currentStep === 2 && (
          <div className="space-y-8 animate-fadeIn">
            <div>
              <span className="text-[10px] uppercase font-mono tracking-widest text-[#C4AD88]">{t.create.phase2}</span>
              <h2 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] mt-1">
                {t.create.soulHeading}
              </h2>
              <p className="text-xs text-[#858A8D] mt-1">
                {t.create.soulDescription}
              </p>
            </div>

            {/* Genre Grid */}
            <div>
              <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono mb-3">
                {t.create.genreFrequency}
              </label>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {genreOptions.map((g) => {
                  const isSelected = genre === g.id
                  return (
                    <button
                      key={g.id}
                      type="button"
                      onClick={() => setGenre(g.id)}
                      className={`rounded-xl border p-4 text-left transition ${
                        isSelected
                          ? 'border-[#A33B42] bg-[#1B2228] shadow-[0_0_20px_rgba(163,59,66,0.3)] ring-1 ring-[#A33B42]'
                          : 'border-white/10 bg-[#171C21] hover:border-white/20'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-cinematic text-lg font-semibold text-[#F1EEE8]">{t.createOptions.genreNames[g.id] || g.id}</span>
                        <span className="font-cinematic text-sm text-[#C4AD88]">{g.kanji}</span>
                      </div>
                      <p className="mt-1 text-[11px] text-[#858A8D] leading-relaxed">
                        {t.createOptions.genres[g.id] || g.description}
                      </p>
                    </button>
                  )
                })}

              </div>
            </div>

            {/* Tone & Season Selections */}
            <div className="grid gap-6 sm:grid-cols-2 rounded-2xl border border-white/10 bg-[#171C21] p-6 sm:p-8">
              {/* Tone Selection */}
              <div>
                <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono mb-3">
                  {t.create.dominantTone}
                </label>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  {toneOptions.map((toneOption) => (
                    <button
                      key={toneOption}
                      type="button"
                      onClick={() => setTone(toneOption)}
                      className={`rounded-lg border px-3 py-2 text-left transition ${
                        tone === toneOption
                          ? 'border-[#C4AD88] bg-[#C4AD88]/15 text-[#C4AD88] font-medium'
                          : 'border-white/5 bg-[#101317] text-[#858A8D] hover:text-[#D7DCE0]'
                      }`}
                    >
                      {t.createOptions.tones[toneOption] || toneOption}
                    </button>
                  ))}
                </div>
              </div>

              {/* Season Selection */}
              <div>
                <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono mb-3">
                  {t.create.seasonEstate}
                </label>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  {seasonOptions.map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setSeason(s)}
                      className={`rounded-lg border px-3 py-2 text-left transition ${
                        season === s
                          ? 'border-[#A33B42] bg-[#A33B42]/20 text-[#F1EEE8] font-medium'
                          : 'border-white/5 bg-[#101317] text-[#858A8D] hover:text-[#D7DCE0]'
                      }`}
                    >
                      {t.createOptions.seasons[s] || s}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ─────────────────────────────────────────────────────────
            STEP 3: THE EXPERIENCE (Story Language & Story Length)
        ───────────────────────────────────────────────────────── */}
        {currentStep === 3 && (
          <div className="space-y-8 animate-fadeIn">
            <div>
              <span className="text-[10px] uppercase font-mono tracking-widest text-[#C4AD88]">{t.create.phase3}</span>
              <h2 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] mt-1">
                {t.create.experienceHeading}
              </h2>
              <p className="text-xs text-[#858A8D] mt-1">
                {t.create.languageDescription}
              </p>
            </div>

            {/* Story Language Selection */}
            <div className="rounded-2xl border border-white/10 bg-[#171C21] p-6 sm:p-8 space-y-4">
              <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono">
                {t.create.languageLabel}
              </label>
              <div className="grid gap-3 sm:grid-cols-4">
                {languageOptions.map((l) => {
                  const isSelected = storyLanguage === l.code
                  return (
                    <button
                      key={l.code}
                      type="button"
                      onClick={() => {
                        setStoryLanguage(l.code)
                      }}
                      className={`rounded-xl border p-4 text-left transition ${
                        isSelected
                          ? 'border-[#C4AD88] bg-[#1B2228] shadow-[0_0_15px_rgba(196,173,136,0.3)] ring-1 ring-[#C4AD88]'
                          : 'border-white/5 bg-[#101317] text-[#858A8D] hover:text-[#D7DCE0]'
                      }`}
                    >
                      <span className="text-sm font-semibold text-[#F1EEE8] block">{l.label}</span>
                      <span className="text-xs font-mono text-[#C4AD88] block mt-0.5">{l.native}</span>
                    </button>
                  )
                })}

              </div>
            </div>

            {/* Story Length Selection */}
            <div className="space-y-4">
              <label className="block text-xs uppercase tracking-wider text-[#C4AD88] font-mono">
                {t.create.manuscriptScope}
              </label>
              <div className="grid gap-4 sm:grid-cols-3">
                {lengthOptions.map((len) => {
                  const isSelected = length === len.id
                  return (
                    <button
                      key={len.id}
                      type="button"
                      onClick={() => setLength(len.id)}
                      className={`rounded-2xl border p-5 text-left transition ${
                        isSelected
                          ? 'border-[#A33B42] bg-[#1B2228] shadow-[0_0_20px_rgba(163,59,66,0.3)] ring-1 ring-[#A33B42]'
                          : 'border-white/10 bg-[#171C21] hover:border-white/20'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-cinematic text-xl font-semibold text-[#F1EEE8]">{t.createOptions.lengths[len.id]?.label || len.label}</span>
                        <span className="rounded bg-white/5 px-2 py-0.5 text-[10px] font-mono text-[#C4AD88]">
                          {t.createOptions.lengths[len.id]?.chapters || len.chapters}
                        </span>
                      </div>
                      <p className="mt-2 text-xs text-[#858A8D] leading-relaxed">
                        {t.createOptions.lengths[len.id]?.description || len.desc}
                      </p>
                    </button>
                  )
                })}

              </div>
            </div>
          </div>
        )}

        {/* ─────────────────────────────────────────────────────────
            STEP 4: REVIEW & BEGIN ("Enter This World")
        ───────────────────────────────────────────────────────── */}
        {currentStep === 4 && (
          <div className="space-y-8 animate-fadeIn">
            <div>
              <span className="text-[10px] uppercase font-mono tracking-widest text-[#C4AD88]">{t.create.phase4}</span>
              <h2 className="font-cinematic text-3xl font-semibold text-[#F1EEE8] mt-1">
                {t.create.reviewHeading}
              </h2>
              <p className="text-xs text-[#858A8D] mt-1">
                {t.create.reviewDescription}
              </p>
            </div>

            {/* Featured Preview Card */}
            <div className="overflow-hidden rounded-2xl border border-[#C4AD88]/40 bg-[#171C21] shadow-2xl">
              <div className="relative h-64 w-full overflow-hidden bg-[#101317]">
                <img
                  src={customCoverPreview || generatedCoverUrl || selectedSetting.image}
                  alt={selectedSettingTitle}
                  className="h-full w-full object-cover"
                />
                <div className="absolute inset-0 bg-gradient-to-t from-[#171C21] via-transparent to-black/40" />

                <div className="absolute top-4 left-4 flex items-center gap-2">
                  <span className="rounded-full bg-[#A33B42] px-3 py-0.5 text-xs font-semibold text-white">
                    {t.createOptions.genreNames[genre] || genre}
                  </span>
                  <span className="rounded-md border border-white/20 bg-black/60 px-2 py-0.5 font-cinematic text-xs text-[#C4AD88] backdrop-blur-sm">
                    {selectedSetting.kanji}
                  </span>
                  <span className="rounded-full border border-white/15 bg-black/65 px-2.5 py-0.5 text-[10px] font-mono uppercase tracking-wider text-[#D9C9A8] backdrop-blur-sm">
                    Cover: {coverStatus}
                  </span>
                </div>

                <div className="absolute bottom-4 left-6 right-6">
                  <span className="text-[10px] uppercase font-mono tracking-wider text-[#C4AD88]">
                    {t.createOptions.seasons[season] || season} · {t.createOptions.tones[tone] || tone} {t.create.atmosphere} · {selectedSettingLocation}
                  </span>
                  <h3 className="font-cinematic text-3xl sm:text-4xl font-semibold text-[#F1EEE8] mt-1">
                    {title || t.create.untitledChronicle}
                  </h3>
                </div>
              </div>

              {/* Cover Artwork Studio Controls */}
              <div className="border-b border-white/[0.08] bg-[#12161C] px-6 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <p className="text-[10px] uppercase font-mono tracking-widest text-[#C4AD88]">
                      Cover Artwork
                    </p>
                    <p className="text-xs text-[#858A8D]">
                      Use your realm artwork, generate a story-specific cover, or upload a PNG/JPEG/WEBP (max 5MB).
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={handleGenerateStoryCover}
                      disabled={coverStatus === 'generating' || submitting}
                      className="rounded-lg border border-[#C4AD88]/40 bg-[#C4AD88]/15 px-3.5 py-1.5 text-xs font-medium text-[#F1EEE8] hover:bg-[#C4AD88]/25 transition disabled:opacity-50"
                    >
                      {coverStatus === 'generating' ? 'Generating Cover...' : 'Generate AI Cover'}
                    </button>

                    <label className="cursor-pointer rounded-lg border border-white/15 bg-white/[0.04] px-3.5 py-1.5 text-xs font-medium text-[#D7DCE0] hover:border-[#C4AD88]/40 hover:text-white transition">
                      <span>Upload Cover</span>
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp"
                        onChange={handleCoverFileSelect}
                        className="sr-only"
                        aria-label="Upload custom story cover"
                      />
                    </label>

                    {(customCoverPreview || generatedCoverUrl) && (
                      <button
                        type="button"
                        onClick={handleResetCoverToSetting}
                        className="rounded-lg border border-white/10 px-3 py-1.5 text-xs text-[#858A8D] hover:text-white transition"
                      >
                        Use Setting Art
                      </button>
                    )}
                  </div>
                </div>

                {coverError && (
                  <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-amber-400/30 bg-amber-950/30 px-3.5 py-2 text-xs text-amber-200">
                    <span>{coverError}</span>
                    <button
                      type="button"
                      onClick={handleGenerateStoryCover}
                      className="shrink-0 rounded border border-amber-300/40 bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium hover:bg-amber-500/30"
                    >
                      Retry
                    </button>
                  </div>
                )}
              </div>

              <div className="p-6 sm:p-8 space-y-6">
                <div>
                  <span className="text-[10px] uppercase font-mono tracking-wider text-[#858A8D] block mb-1">
                    {t.create.engravedPremise}
                  </span>
                  <p className="font-cinematic text-lg italic text-[#D7DCE0] leading-relaxed">
                    “{premise.trim() || selectedSetting.description}”
                  </p>
                </div>

                {/* Grid Metadata */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs border-t border-white/10 pt-5">
                  <div className="p-3 rounded-lg bg-[#101317] border border-white/5">
                    <span className="text-[#858A8D] block text-[10px] font-mono">{t.create.setting}</span>
                    <span className="text-[#F1EEE8] font-medium mt-0.5 block">{selectedSettingTitle}</span>
                  </div>
                  <div className="p-3 rounded-lg bg-[#101317] border border-white/5">
                    <span className="text-[#858A8D] block text-[10px] font-mono">{t.create.genreLabel}</span>
                    <span className="text-[#F1EEE8] font-medium mt-0.5 block">{t.createOptions.genreNames[genre] || genre}</span>
                  </div>
                  <div className="p-3 rounded-lg bg-[#101317] border border-white/5">
                    <span className="text-[#858A8D] block text-[10px] font-mono">{t.create.script}</span>
                    <span className="text-[#C4AD88] font-medium mt-0.5 block">{storyLanguage}</span>
                  </div>
                  <div className="p-3 rounded-lg bg-[#101317] border border-white/5">
                    <span className="text-[#858A8D] block text-[10px] font-mono">{t.create.scope}</span>
                    <span className="text-[#F1EEE8] font-medium mt-0.5 block">{t.createOptions.lengths[length]?.label || length}</span>
                  </div>
                </div>
              </div>
            </div>

            {/* Submission CTA */}
            <div className="text-center pt-4">
              <button
                type="button"
                disabled={submitting}
                onClick={handleManifestStory}
                className="w-full sm:w-auto inline-flex items-center justify-center gap-3 rounded-xl border border-[#A33B42] bg-[#A33B42] px-10 py-4 text-base font-semibold text-[#F1EEE8] shadow-2xl hover:bg-[#702B34] transition hover:shadow-[0_0_30px_rgba(163,59,66,0.6)] disabled:opacity-50"
              >
                <span>{submitting ? t.create.manifesting : t.create.manifest}</span>
                <span className="text-[#C4AD88]">→</span>
              </button>
              <p className="text-[11px] text-[#858A8D] font-mono mt-3">
                {t.create.crossingNote}
              </p>
            </div>
          </div>
        )}

        {/* ─────────────────────────────────────────────────────────────
            4. FIXED/BOTTOM STEP WIZARD ACTIONS
        ───────────────────────────────────────────────────────────── */}
        <div className="mt-12 flex items-center justify-between border-t border-white/10 pt-6">
          {currentStep > 1 ? (
            <button
              type="button"
              onClick={goToPrevStep}
              className="flex items-center gap-2 rounded-lg border border-white/10 px-5 py-2.5 text-xs font-medium text-[#858A8D] hover:text-white transition"
            >
              <span>←</span>
              <span>{t.create.back}</span>
            </button>
          ) : (
            <Link
              to="/dashboard"
              className="flex items-center gap-2 text-xs text-[#858A8D] hover:text-white transition"
            >
              {t.create.backToDashboard}
            </Link>
          )}

          {currentStep < 4 && (
            <button
              type="button"
              onClick={goToNextStep}
              className="flex items-center gap-2 rounded-lg border border-[#A33B42] bg-[#A33B42] px-7 py-2.5 text-xs font-semibold text-[#F1EEE8] hover:bg-[#702B34] transition shadow-[0_0_15px_rgba(163,59,66,0.4)]"
            >
              <span>{t.create.next}</span>
              <span>→</span>
            </button>
          )}
        </div>
      </main>
      {/* ─────────────────────────────────────────────────────────────
          5. CUSTOM LOCATION CREATOR & AI IMAGE GENERATION MODAL
      ───────────────────────────────────────────────────────────── */}
      {customModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/85 backdrop-blur-md overflow-y-auto">
          <div
            ref={customModalRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="custom-location-title"
            tabIndex={-1}
            className="story-modal-panel relative w-full max-w-2xl rounded-2xl border border-[#C4AD88]/30 bg-[#14191E] p-6 sm:p-8 text-[#F1EEE8] shadow-2xl space-y-6 my-8 animate-fadeIn max-h-[90vh] overflow-y-auto"
          >
            {/* Modal Header */}
            <div className="flex items-start justify-between border-b border-white/10 pb-4">
              <div>
                <div className="flex items-center gap-2 text-xs font-mono text-[#C4AD88]">
                  <span className="rounded bg-[#1B2228] px-2 py-0.5 border border-[#C4AD88]/30 font-cinematic">創世 · {t.create.genesis}</span>
                  <span>{t.create.worldWeaver}</span>
                </div>
                <h3 id="custom-location-title" className="font-cinematic text-2xl font-semibold text-[#F1EEE8] mt-1">
                  {t.create.forgeSanctuary}
                </h3>
                <p className="text-xs text-[#858A8D] mt-0.5">
                  {t.create.forgeDescription}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCustomModalOpen(false)}
                className="rounded-lg border border-white/10 p-2 text-[#858A8D] hover:text-white hover:border-white/30 transition"
                aria-label={t.ui.close}
              >
                ✕
              </button>
            </div>

            {/* Form Fields */}
            <div className="space-y-4 text-xs">
              <div>
                <label className="block text-[11px] uppercase tracking-wider text-[#C4AD88] font-mono mb-1.5">
                  {t.create.locationName} <span className="text-[#A33B42]">*</span>
                </label>
                <input
                  type="text"
                  required
                  placeholder={t.ui.realmNamePlaceholder}
                  value={customLocForm.name}
                  onChange={(e) => setCustomLocForm((prev) => ({ ...prev, name: e.target.value }))}
                  className="w-full rounded-xl border border-white/10 bg-[#101317] px-4 py-2.5 text-sm font-cinematic text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-[11px] uppercase tracking-wider text-[#C4AD88] font-mono mb-1.5">
                    {t.create.atmosphereMood}
                  </label>
                  <input
                    type="text"
                    placeholder={t.ui.moodPlaceholder}
                    value={customLocForm.atmosphere}
                    onChange={(e) => setCustomLocForm((prev) => ({ ...prev, atmosphere: e.target.value }))}
                    className="w-full rounded-xl border border-white/10 bg-[#101317] px-3.5 py-2 text-xs text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition"
                  />
                </div>
                <div>
                  <label className="block text-[11px] uppercase tracking-wider text-[#858A8D] font-mono mb-1.5">
                    {t.create.visualCues}
                  </label>
                  <input
                    type="text"
                    placeholder={t.ui.detailsPlaceholder}
                    value={customLocForm.visualDetails}
                    onChange={(e) => setCustomLocForm((prev) => ({ ...prev, visualDetails: e.target.value }))}
                    className="w-full rounded-xl border border-white/10 bg-[#101317] px-3.5 py-2 text-xs text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[11px] uppercase tracking-wider text-[#858A8D] font-mono mb-1.5">
                  {t.create.loreDescription}
                </label>
                <textarea
                  rows={2}
                  placeholder={t.ui.settingPlaceholder}
                  value={customLocForm.description}
                  onChange={(e) => setCustomLocForm((prev) => ({ ...prev, description: e.target.value }))}
                  className="w-full rounded-xl border border-white/10 bg-[#101317] px-3.5 py-2 text-xs text-[#F1EEE8] placeholder-[#858A8D] outline-none focus:border-[#C4AD88]/60 transition resize-none"
                />
              </div>
            </div>

            {/* AI Image Generation Section */}
            <div className="rounded-xl border border-white/10 bg-[#101317] p-4 sm:p-5 space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-white/5 pb-3">
                <div>
                  <span className="text-[10px] font-mono uppercase tracking-wider text-[#C4AD88] block">
                    {t.create.visualManifestation}
                  </span>
                  <h4 className="font-cinematic text-sm font-semibold text-[#F1EEE8]">
                    {t.create.conceptImagery}
                  </h4>
                </div>
                <button
                  type="button"
                  disabled={generatingAi}
                  onClick={handleGenerateAiImage}
                  className="inline-flex items-center gap-2 rounded-lg border border-[#A33B42] bg-[#A33B42] px-4 py-2 text-xs font-semibold text-[#F1EEE8] hover:bg-[#702B34] transition disabled:opacity-50 shadow-[0_0_15px_rgba(163,59,66,0.4)]"
                >
                  {generatingAi ? (
                    <>
                      <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-white border-t-transparent" />
                      <span>{t.create.weavingArtwork}</span>
                    </>
                  ) : (
                    <>
                      <span>{t.create.generateAI}</span>
                    </>
                  )}
                </button>
              </div>

              {/* Live Preview Container */}
              <div className="relative h-48 w-full overflow-hidden rounded-lg border border-white/10 bg-[#171C21]">
                {customLocForm.image ? (
                  <img
                    src={customLocForm.image}
                    alt={customLocForm.name || t.create.customLocation}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <div className="flex h-full w-full items-center justify-center text-xs text-[#858A8D]">
                    {t.create.noImage}
                  </div>
                )}
                <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-black/20" />
                <div className="absolute bottom-3 left-3 right-3 flex items-end justify-between">
                  <div>
                    <span className="text-[10px] font-mono text-[#C4AD88] uppercase block">
                      {t.create.activeEnvironmentArt}
                    </span>
                    <span className="font-cinematic text-sm text-[#F1EEE8] font-medium">
                      {customLocForm.name.trim() || t.create.untitledChronicle}
                    </span>
                  </div>
                  {aiResponseInfo?.success && (
                    aiResponseInfo.is_fallback ? (
                      <span className="rounded bg-amber-950/80 border border-amber-500/40 px-2 py-0.5 text-[10px] font-mono text-amber-300">
                        {t.create.curatedArtwork} ({aiResponseInfo.quota_exhausted ? t.create.quotaExhausted : t.create.fallback})
                      </span>
                    ) : (
                      <span className="rounded bg-emerald-950/80 border border-emerald-500/40 px-2 py-0.5 text-[10px] font-mono text-emerald-400">
                        ✓ {aiResponseInfo.source_type === 'cached' ? t.create.cachedAIArt : t.create.aiGenerated} ({aiResponseInfo.provider})
                      </span>
                    )
                  )}
                </div>
              </div>

              {/* Informative Alert for Missing Provider API Configuration */}
              {aiResponseInfo?.missing_config && (
                <div className="rounded-lg border border-[#A33B42]/50 bg-[#1B1517] p-3.5 text-xs text-[#D7DCE0] space-y-2">
                  <div className="flex items-center gap-2 text-[#C4AD88] font-semibold">
                    <span>⚠️</span>
                    <span>{t.create.aiConfigTitle}</span>
                  </div>
                  <p className="text-[11px] text-[#858A8D] leading-relaxed">
                    {t.create.aiConfigBody} <code className="bg-black/50 px-1 py-0.5 rounded text-[#C4AD88]">GEMINI_API_KEY</code> · <code className="bg-black/50 px-1 py-0.5 rounded text-[#C4AD88]">OPENAI_API_KEY</code> · <code className="bg-black/50 px-1 py-0.5 rounded text-[#C4AD88]">backend/.env</code>.
                  </p>
                  <div className="rounded bg-black/60 p-2.5 font-mono text-[10px] text-[#858A8D] space-y-1">
                    <div className="text-[#C4AD88]">{t.create.preparedPrompt}</div>
                    <div className="text-white/80 italic">"{aiResponseInfo.prompt_used}"</div>
                  </div>
                  <p className="text-[10px] text-[#858A8D]">
                    {t.create.aiConfigInstructions}
                  </p>
                </div>
              )}

              {/* Curated Fallback Selection */}
              <div>
                <span className="text-[10px] font-mono uppercase tracking-wider text-[#858A8D] block mb-2">
                  {t.create.curatedAnchors}
                </span>
                <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
                  {curatedAtmospheres.map((atm) => {
                    const isCurrent = customLocForm.image === atm.image
                    return (
                      <button
                        key={atm.id}
                        type="button"
                        onClick={() => {
                          setCustomLocForm((prev) => ({ ...prev, image: atm.image }))
                          setAiResponseInfo(null)
                        }}
                        className={`group relative h-16 rounded-md overflow-hidden border transition ${
                          isCurrent
                            ? 'border-[#C4AD88] ring-1 ring-[#C4AD88]'
                            : 'border-white/10 hover:border-white/30 opacity-70 hover:opacity-100'
                        }`}
                        title={t.createOptions.artwork[atm.id] || atm.name}
                      >
                        <img src={atm.image} alt={t.createOptions.artwork[atm.id] || atm.name} className="h-full w-full object-cover" />
                        <div className="absolute inset-0 bg-black/40 group-hover:bg-transparent transition" />
                        <span className="absolute bottom-1 left-1 right-1 text-[8px] font-mono text-white truncate text-center bg-black/70 px-1 rounded">
                          {t.createOptions.artwork[atm.id] || atm.name}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>

            {/* Modal Actions */}
            <div className="flex items-center justify-end gap-3 border-t border-white/10 pt-4">
              <button
                type="button"
                onClick={() => setCustomModalOpen(false)}
                className="rounded-lg border border-white/10 px-4 py-2 text-xs font-medium text-[#858A8D] hover:text-white transition"
              >
                {t.create.cancel}
              </button>
              <button
                type="button"
                onClick={handleAcceptCustomLocation}
                className="rounded-lg border border-[#C4AD88] bg-[#C4AD88] px-6 py-2 text-xs font-semibold text-[#101317] hover:bg-[#d6c29e] transition shadow-[0_0_15px_rgba(196,173,136,0.3)]"
              >
                {t.create.acceptRealm}
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  )
}
