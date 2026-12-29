"""Centralized story-graph initialization builder for Yugen Mayoiga.

Generates distinct, setting-consistent scenes, branching choices, endings, and
cast members from user-selected story parameters (title, premise, genre, theme,
setting, tone, season, length, and story_language).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.app.ai.language_guard import (
    is_untranslated_english_prose,
    localize_character_name,
    localize_genre,
    localize_location_name,
    localize_mood,
    localize_season,
    localize_setting_description,
)
from backend.app.models.story import Story
from backend.app.schemas.character import CharacterCreate
from backend.app.schemas.choice import ChoiceCreate
from backend.app.schemas.scene import SceneCreate
from backend.app.schemas.story import (
    MysteryTruthPlan,
    StoryGenerationBrief,
    StoryNarrativePlan,
)
from backend.app.services.character_service import create_character, list_characters
from backend.app.services.choice_service import create_choice
from backend.app.services.ending_engine import create_ending, list_story_endings
from backend.app.services.scene_service import create_scene, list_scenes
from backend.app.services.state_service import get_or_create_story_state
from backend.app.services.world_state_engine import (
    STORY_GENERATION_BRIEF_KEY,
    get_world_var,
    set_world_var,
)

# Setting-specific sub-locations: (hub/start, branch_a, branch_b, branch_c, deep_node, climax)
_SETTING_SUBLOCATIONS: dict[str, tuple[str, str, str, str, str, str]] = {
    "mountain-shrine": (
        "Rain-Soaked Shrine Courtyard",
        "Mossy Torii Path",
        "Cedar Bell Tower",
        "Weathered Offering Hall",
        "Underground Purification Spring",
        "Inner Shrine Sanctum",
    ),
    "silent-station": (
        "Silent Station Platform",
        "Abandoned Ticket Office",
        "Old Signal Box",
        "Fogbound Footbridge",
        "Subterranean Track Tunnel",
        "Midnight Terminal Car",
    ),
    "forgotten-village": (
        "Midnight Village Square",
        "Weaver's Machiya",
        "Watchman's Alley",
        "Stone Well Courtyard",
        "Sealed Rice Granary",
        "Village Elder's Hall",
    ),
    "bamboo-grove": (
        "Moonlit Bamboo Clearing",
        "Hermit's Carving Hut",
        "Boundary Stone Path",
        "Whispering Ravine",
        "Sunken Lantern Hollow",
        "Forest Mist Altar",
    ),
    "mayoiga-estate": (
        "Mountain Manor Gate",
        "Western Cedar Corridor",
        "Irori Hearth Room",
        "Perimeter Stone Garden",
        "Cellar Scroll Archive",
        "Inner Estate Sanctum",
    ),
    "moonlit-corridor": (
        "Moonlit Engawa Veranda",
        "Shoji Gallery",
        "Lantern Tea Room",
        "Reflection Pond Deck",
        "Hidden Attic Stair",
        "Moonlight Pavilion",
    ),
}

_SETTING_CASTS: dict[str, list[dict[str, Any]]] = {
    "mountain-shrine": [
        {
            "name": "Chiyo",
            "role": "The Shrine Guardian",
            "age": 22,
            "background": "A solemn maiden who tends to the rain-soaked torii gate and weathered stone altars.",
            "visual_description": "Rain-dampened vermilion and white shrine robes, braided obsidian hair, holding an unlit bronze ceremonial bell.",
            "visual_prompt_anchor": "Shrine maiden in vermilion hakama, cedar forest background with mossy stone lantern",
            "goals": ["Keep the sacred barrier intact", "Interpret the whispers in the rainfall"],
            "fears": ["The bell tolling without hands", "Forgetting the forgotten deity's true name"],
            "secrets": ["She left the mountain five years ago but woke up back at the shrine gates with no memory of returning."],
        },
        {
            "name": "Kaito",
            "role": "The Seeking Pilgrim",
            "age": 28,
            "background": "A solitary traveler carrying a soaked bamboo hat and a tarnished heirloom amulet.",
            "visual_description": "Worn indigo traveling coat, mud-flecked straw sandals, carrying a cloth-wrapped wooden staff.",
            "visual_prompt_anchor": "Pilgrim traveler in indigo haori, weathered cedar trees and rain mist",
            "goals": ["Find the hidden mountain shrine before sunset", "Uncover the vow recorded in his family journal"],
            "fears": ["Running out of oil before reaching shelter", "Dying unknown on the mountain trail"],
            "secrets": ["The amulet he carries is cold to the touch and hums when thunder echoes."],
        },
    ],
    "silent-station": [
        {
            "name": "The Stationmaster",
            "role": "Keeper of Departures",
            "age": 64,
            "background": "An elderly attendant who has maintained the deserted platform timetable for over thirty years.",
            "visual_description": "Faded navy Showa-era railway uniform, brass buttons worn smooth, holding a pocket watch with stopped hands.",
            "visual_prompt_anchor": "Elderly railway attendant in vintage uniform, fog-covered train platform with vintage lantern",
            "goals": ["Announce every scheduled arrival faithfully", "Ensure no passenger steps onto the phantom tracks"],
            "fears": ["The final train stopping and nobody boarding", "Hearing footsteps from the abandoned tunnel"],
            "secrets": ["He no longer remembers which station this was before the mountain claimed the line."],
        },
        {
            "name": "Minato",
            "role": "The Delayed Traveler",
            "age": 19,
            "background": "A quiet youth sitting on a weathered wooden bench, clutching an undated return ticket.",
            "visual_description": "Dark wool school coat, frayed scarf against the winter chill, watchful amber eyes.",
            "visual_prompt_anchor": "Young passenger in dark coat, steam and fog on desolate wooden platform bench",
            "goals": ["Catch the train to the southern terminal", "Deliver an unread letter to someone who may no longer exist"],
            "fears": ["Looking down at the ticket and finding the ink faded", "The station lanterns extinguishing simultaneously"],
            "secrets": ["The date printed on his ticket matches the night thirty years ago when the railway ceased operations."],
        },
    ],
    "forgotten-village": [
        {
            "name": "Sachi",
            "role": "The Village Weaver",
            "age": 24,
            "background": "An artisan weaving silent cloth at a midnight wooden loom beneath empty eaves.",
            "visual_description": "Deep navy kasuri kimono, hair pinned with polished boxwood, hands dyed with faint indigo stains.",
            "visual_prompt_anchor": "Japanese weaver in traditional kasuri kimono, dark wooden machiya interior with thread spools",
            "goals": ["Finish the ceremonial shroud before the mountain fog rises", "Keep the loom shuttle moving rhythmic and steady"],
            "fears": ["A thread snapping during the third chime", "Seeing an unfamiliar face in the garden reflection pond"],
            "secrets": ["The silk she weaves is spun from spiderwebs gathered from the forbidden attic."],
        },
        {
            "name": "Jin",
            "role": "The Night Watchman",
            "age": 38,
            "background": "Patrols the dark alleyways and cobblestones, striking two wooden clappers to mark the hours.",
            "visual_description": "Heavy padded winter coat, straw rain cape, carrying a paper lantern that casts bird-shaped silhouettes.",
            "visual_prompt_anchor": "Village watchman in straw cape holding amber paper lantern, misty cobblestone alley",
            "goals": ["Ensure every shoji door remains bolted until dawn", "Track any footprints that do not belong to the living"],
            "fears": ["An echo answering his clappers from behind him", "Finding a lantern lit in an abandoned house"],
            "secrets": ["He has not seen a sunrise in three years, yet he never grows tired."],
        },
    ],
    "bamboo-grove": [
        {
            "name": "Takeo",
            "role": "The Forest Hermit",
            "age": 52,
            "background": "A stoic carver who lives among towering bamboo stalks, whittling protective talismans.",
            "visual_description": "Simple linen work tunic, weathered calloused hands, small carving chisel tucked into his sash.",
            "visual_prompt_anchor": "Hermit woodcarver in linen tunic, green bamboo forest filtered with ethereal sunbeams",
            "goals": ["Carve seven talismans before the wind shifts", "Protect the boundary stones from being overturned"],
            "fears": ["The bamboo stalks whispering in human voices", "Waking up to find his talismans split in two"],
            "secrets": ["Each charm he carves holds the name of a traveler who entered the grove and never returned."],
        },
        {
            "name": "Shiori",
            "role": "The Masked Maiden",
            "age": 20,
            "background": "A graceful spirit-like figure wearing an antique porcelain kitsune mask.",
            "visual_description": "White and pale green silk kimono patterned with autumn bamboo leaves, porcelain fox mask tilted to the side.",
            "visual_prompt_anchor": "Mysterious maiden with antique kitsune mask, ethereal moonlit bamboo grove",
            "goals": ["Guide lost souls away from the cliff edge", "Find the companion who gave her the porcelain mask"],
            "fears": ["Removing the mask and having no face beneath", "The sound of dogs barking in the distance"],
            "secrets": ["She cannot speak her own name unless someone asks her in the middle of a thunderstorm."],
        },
    ],
}

_GENRE_STAKES: dict[str, dict[str, str]] = {
    "mystery": {
        "en": "Every clue points to a deliberate concealment.",
        "ja": "すべての手がかりは、意図的に隠された真実を指し示している。",
        "hi": "हर सुराग किसी सोचे-समझे रहस्य की ओर इशारा करता है।",
        "fr": "Chaque indice mène vers une vérité délibérément dissimulée.",
        "climax_a_en": "Uncover the hidden truth",
        "climax_a_hi": "छिपे हुए सत्य को उजागर करें",
        "climax_a_ja": "隠された真実を暴く",
        "climax_a_fr": "Révéler la vérité dissimulée",
        "climax_b_en": "Seal the record forever",
        "climax_b_hi": "इस रहस्य को सदा के लिए बंद कर दें",
        "climax_b_ja": "記録を永遠に封印する",
        "climax_b_fr": "Sceller le secret à jamais",
        "climax_c_en": "Walk away with partial answers",
        "climax_c_hi": "अधूरे उत्तरों के साथ लौट जाएँ",
        "climax_c_ja": "不完全な答えを抱えたまま立ち去る",
        "climax_c_fr": "Partir avec des réponses partielles",
    },
    "psychological thriller": {
        "en": "Doubt twists every recollection and motive.",
        "ja": "疑念が記憶と動機の一つひとつを静かに歪めていく。",
        "hi": "संदेह हर याद और इरादे को भीतर से मोड़ देता है।",
        "fr": "Le doute déforme chaque souvenir et chaque intention.",
        "climax_a_en": "Confront the unreliable memory",
        "climax_a_hi": "अविश्वसनीय स्मृति का सामना करें",
        "climax_a_ja": "不確かな記憶と向き合う",
        "climax_a_fr": "Affronter le souvenir incertain",
        "climax_b_en": "Surrender to the shared illusion",
        "climax_b_hi": "साझा भ्रम के आगे समर्पण करें",
        "climax_b_ja": "共有された幻想に身を委ねる",
        "climax_b_fr": "Céder à l'illusion partagée",
        "climax_c_en": "Break free before trust collapses",
        "climax_c_hi": "विश्वास टूटने से पहले बाहर निकलें",
        "climax_c_ja": "信頼が崩れる前に抜け出す",
        "climax_c_fr": "S'échapper avant que la confiance ne s'effondre",
    },
    "dark fantasy": {
        "en": "Ancient bargains hum beneath the mist.",
        "ja": "霧の奥では古の契約が今も微かに脈打っている。",
        "hi": "धुंध के नीचे प्राचीन अनुबंधों की गूँज अभी भी जीवित है।",
        "fr": "D'anciens pactes vibrent encore sous la brume.",
        "climax_a_en": "Break the ancient pact",
        "climax_a_hi": "प्राचीन अनुबंध को तोड़ दें",
        "climax_a_ja": "古の契約を断ち切る",
        "climax_a_fr": "Briser l'ancien pacte",
        "climax_b_en": "Claim the sanctuary's covenant",
        "climax_b_hi": "आश्रय के विधान को स्वीकार करें",
        "climax_b_ja": "聖域の盟約を受け入れる",
        "climax_b_fr": "Revendiquer le pacte du sanctuaire",
        "climax_c_en": "Leave the threshold unbound",
        "climax_c_hi": "बिना बंधन के सीमा पार लौट जाएँ",
        "climax_c_ja": "縛られぬまま境界を後にする",
        "climax_c_fr": "Quitter le seuil sans s'engager",
    },
    "horror": {
        "en": "Something unseen watches from the threshold.",
        "ja": "名もなき気配が闇の向こうからあなたの歩みを見つめている。",
        "hi": "अंधेरे की सीमा के पार कोई अनदेखी उपस्थिति आपको देख रही है।",
        "fr": "Une présence invisible observe depuis le seuil.",
        "climax_a_en": "Banish what lingers in the dark",
        "climax_a_hi": "अंधेरे में छिपी शक्ति को दूर भगाएँ",
        "climax_a_ja": "闇に潜むものを退ける",
        "climax_a_fr": "Bannir ce qui rôde dans l'ombre",
        "climax_b_en": "Accept the sanctuary's embrace",
        "climax_b_hi": "आश्रय की छाया को स्वीकार करें",
        "climax_b_ja": "聖域の抱擁を受け入れる",
        "climax_b_fr": "Accepter l'étreinte du sanctuaire",
        "climax_c_en": "Flee into the night mist",
        "climax_c_hi": "रात की धुंध में भाग निकलें",
        "climax_c_ja": "夜の霧へと逃げ出す",
        "climax_c_fr": "Fuir dans la brume nocturne",
    },
    "romance": {
        "en": "Unspoken promises bind past and present.",
        "ja": "語られぬ約束が、過ぎた日々と今を静かに結びつけている。",
        "hi": "अनकहे वादे बीते समय और वर्तमान को एक सूत्र में बाँधते हैं।",
        "fr": "Des promesses tues relient le passé au présent.",
        "climax_a_en": "Confess the forgotten vow",
        "climax_a_hi": "भूले हुए वचन को स्वीकार करें",
        "climax_a_ja": "忘れられた誓いを打ち明ける",
        "climax_a_fr": "Avouer le serment oublié",
        "climax_b_en": "Stay together within the sanctuary",
        "climax_b_hi": "आश्रय के भीतर साथ बने रहें",
        "climax_b_ja": "聖域の中で共に留まる",
        "climax_b_fr": "Rester ensemble dans le sanctuaire",
        "climax_c_en": "Part gently at dawn",
        "climax_c_hi": "भोर होने पर शांत मन से विदा लें",
        "climax_c_ja": "夜明けに静かに別れを告げる",
        "climax_c_fr": "Se séparer doucement à l'aube",
    },
    "adventure": {
        "en": "Uncharted passages demand courage and resolve.",
        "ja": "未踏の道筋が、あなたの勇気と決断を試している。",
        "hi": "अनजाने रास्ते आपके साहस और संकल्प की परीक्षा लेते हैं।",
        "fr": "Des passages inexplorés mettent votre résolution à l'épreuve.",
        "climax_a_en": "Claim the expedition's discovery",
        "climax_a_hi": "अभियान की खोज को अपने नाम करें",
        "climax_a_ja": "探索の成果を手にする",
        "climax_a_fr": "Revendiquer la découverte de l'expédition",
        "climax_b_en": "Guard the hidden realm",
        "climax_b_hi": "गुप्त लोक की रक्षा करें",
        "climax_b_ja": "隠された領域を守り抜く",
        "climax_b_fr": "Veiller sur le royaume caché",
        "climax_c_en": "Return beyond the ridge",
        "climax_c_hi": "पहाड़ी शिखर के उस पार लौट जाएँ",
        "climax_c_ja": "尾根の向こうへ帰還する",
        "climax_c_fr": "Revenir au-delà de la crête",
    },
}

_LANG_KEY = {
    "english": "en",
    "japanese": "ja",
    "hindi": "hi",
    "french": "fr",
}

_HAIKU_BY_LANG = {
    "en": "Mist holds the title\nFootsteps weigh the chosen path\nDawn awaits your word",
    "ja": "霧の奥\n選んだ道が\n夜明け呼ぶ",
    "hi": "धुंध के पार\nकदमों ने चुना पथ\nभोर प्रतीक्षारत",
    "fr": "Sous la brume pâle\nChaque pas trace un destin\nL'aube attend son mot",
}


def _resolve_sublocations(
    setting_id: str | None,
    setting_name: str,
    story_language: str = "English",
) -> tuple[str, str, str, str, str, str]:
    if setting_id and setting_id in _SETTING_SUBLOCATIONS:
        raw_tuple = _SETTING_SUBLOCATIONS[setting_id]
    else:
        base = (setting_name or "Sanctuary").strip()
        raw_tuple = (
            base,
            f"{base} — Outer Threshold",
            f"{base} — Quiet Hearth",
            f"{base} — Perimeter Grounds",
            f"{base} — Hidden Archive",
            f"{base} — Inner Heart",
        )
    return tuple(localize_location_name(loc, story_language) for loc in raw_tuple)  # type: ignore[return-value]


def _resolve_cast(setting_id: str | None, setting_name: str) -> list[dict[str, Any]]:
    if setting_id and setting_id in _SETTING_CASTS:
        return _SETTING_CASTS[setting_id]
    loc = setting_name or "the sanctuary"
    return [
        {
            "name": "Ren",
            "role": "The Quiet Caretaker",
            "age": 25,
            "background": f"The silent steward of {loc}, tending lanterns and thresholds without asking for gratitude.",
            "visual_description": "Dark grey formal haori over simple black kimono, tidy topknot, ink-stained fingertips.",
            "visual_prompt_anchor": "Solemn youth in dark haori holding brass lantern",
            "goals": [f"Preserve the fragile order of {loc}", "Learn why the newcomer arrived"],
            "fears": ["The threshold failing before dawn", "A sealed memory resurfacing"],
            "secrets": [f"Bound to {loc} by a forgotten vow."],
        },
        {
            "name": "Aoi",
            "role": "The Wandering Archivist",
            "age": 23,
            "background": f"An inquisitive chronicler who reached {loc} carrying missing lineage records.",
            "visual_description": "Layered indigo and cream kimono, spectacles on a silk cord, leather-bound chronicle.",
            "visual_prompt_anchor": "Studious archivist with spectacles and indigo kimono",
            "goals": ["Record the true history of this place", "Protect the remaining fragments"],
            "fears": ["Ink fading from the ledger overnight", "Missing the pivotal clue"],
            "secrets": ["Suspects the protagonist's arrival was foretold."],
        },
    ]


_GENRE_ARCS: dict[str, dict[str, dict[str, str]]] = {
    "mystery": {
        "en": {
            "conflict": "Someone altered the records here before you arrived, hiding what really happened.",
            "discovery": "A dated ledger entry and a torn witness note prove the disappearance was staged.",
            "climax": "The final pieces lock together: the person guarding the archive knew the truth all along.",
            "ending_a": "You expose the hidden truth in full, breaking the silence and freeing everyone bound to the lie.",
            "ending_b": "You seal the ledger forever to protect those involved, leaving the world to believe the cover story.",
            "ending_c": "You depart with only fragments of the answer, knowing the full truth will remain buried.",
        },
        "hi": {
            "conflict": "आपके आने से पहले यहाँ के अभिलेख बदल दिए गए हैं ताकि असली घटना छिपी रहे।",
            "discovery": "तारीख़ लिखी एक पुरानी बही और फटा हुआ गवाह-पत्र साबित करते हैं कि यह घटना जानबूझकर रची गई थी।",
            "climax": "सारे सुराग आपस में जुड़ जाते हैं: अभिलेखों की रखवाली करने वाला व्यक्ति शुरू से सच जानता था।",
            "ending_a": "आप पूरा सच सबके सामने उजागर कर देते हैं, जिससे वर्षों की चुप्पी टूटती है और सच से बँधे लोग मुक्त होते हैं।",
            "ending_b": "आप जुड़े लोगों की रक्षा के लिए बही को सदा के लिए बंद कर देते हैं, और असली सच्चाई गुप्त ही रहती है।",
            "ending_c": "आप अधूरे उत्तरों के साथ वहाँ से लौट जाते हैं, यह जानते हुए कि पूरा सत्य अब भी दफ़न रहेगा।",
        },
        "ja": {
            "conflict": "あなたが訪れる前に記録が書き換えられており、本当の出来事が意図的に隠されている。",
            "discovery": "日付入りの台帳と破れた証言メモが、失踪が仕組まれたものだったと証明する。",
            "climax": "すべての手がかりが一つに繋がる——記録を守っていた者こそが最初から真相を知っていたのだ。",
            "ending_a": "あなたは隠された真実をすべて明るみに出し、長い沈黙と偽りの束縛を断ち切った。",
            "ending_b": "あなたは関係者を守るために記録を永遠に封印し、表向きの物語だけを残す道を選んだ。",
            "ending_c": "あなたは断片的な答えだけを手にして立ち去り、完全な真相は霧の奥に留まった。",
        },
        "fr": {
            "conflict": "Quelqu'un a falsifié les archives avant votre arrivée pour dissimuler ce qui s'est réellement passé.",
            "discovery": "Un registre daté et une note déchirée prouvent que la disparition a été mise en scène.",
            "climax": "Les indices s'assemblent enfin : la personne qui veillait sur ces lieux connaissait la vérité depuis le début.",
            "ending_a": "Vous révélez toute la vérité au grand jour, brisant le silence et libérant ceux qui étaient liés au mensonge.",
            "ending_b": "Vous scellez le registre à jamais pour protéger les survivants, laissant le secret intact.",
            "ending_c": "Vous repartez avec des réponses incomplètes, conscient que la vérité entière restera enfouie.",
        },
    },
    "dark fantasy": {
        "en": {
            "conflict": "An ancient bargain binds this place and its guardians, demanding a price before dawn.",
            "discovery": "Carved boundary seals reveal that the guardian is trapped by a vow made to save someone long ago.",
            "climax": "At the heart of the realm, the pact awakens and forces you to decide who bears its cost.",
            "ending_a": "You shatter the ancient pact at its source, releasing the bound spirits as the mist finally lifts.",
            "ending_b": "You accept the sanctuary's covenant yourself, preserving the fragile haven at the cost of remaining behind.",
            "ending_c": "You step back across the threshold unbound, leaving the pact unbroken until another traveler arrives.",
        },
        "hi": {
            "conflict": "एक प्राचीन अनुबंध ने इस स्थान और इसके रक्षकों को बाँध रखा है, जो भोर से पहले अपना मूल्य माँगता है।",
            "discovery": "पत्थर पर खुदी मुद्राएँ बताती हैं कि रक्षक किसी पुराने वचन के कारण यहाँ कैद है।",
            "climax": "इस लोक के केंद्र में प्राचीन अनुबंध जाग उठता है और आपसे अंतिम मूल्य तय करने को कहता है।",
            "ending_a": "आप प्राचीन अनुबंध को जड़ से तोड़ देते हैं; धुंध छँटती है और बंधी हुई आत्माएँ मुक्त हो जाती हैं।",
            "ending_b": "आप स्वयं इस आश्रय का विधान स्वीकार कर लेते हैं, ताकि यह स्थान सुरक्षित रहे भले ही आपको यहीं रुकना पड़े।",
            "ending_c": "आप बिना किसी बंधन के सीमा पार लौट जाते हैं, और अनुबंध अगले यात्री की प्रतीक्षा में अधूरा रह जाता है।",
        },
        "ja": {
            "conflict": "古い契約がこの地と守り手を縛りつけており、夜明け前に代償を求めている。",
            "discovery": "刻まれた境界の印から、守り手が誰かを救うための誓いに囚われていることが明らかになる。",
            "climax": "領域の中心で古の契約が目を覚まし、誰がその代償を背負うのか決断を迫る。",
            "ending_a": "あなたは契約の根源を断ち切り、霧が晴れるとともに縛られていた魂を解放した。",
            "ending_b": "あなたは聖域の盟約を自ら引き受け、この隠れ家を守るために留まる道を選んだ。",
            "ending_c": "あなたは契約を結ばぬまま境界を越えて戻り、聖域の定めは次の旅人へ委ねられた。",
        },
        "fr": {
            "conflict": "Un pacte ancien retient ce lieu et ses gardiens captifs, exigeant un tribut avant l'aube.",
            "discovery": "Des sceaux gravés révèlent que le gardien est prisonnier d'un serment prêté jadis pour sauver un être cher.",
            "climax": "Au cœur du domaine, le pacte s'éveille et vous oblige à choisir qui en paiera le prix.",
            "ending_a": "Vous brisez le pacte à sa source : la brume se dissipe et les âmes liées retrouvent enfin leur liberté.",
            "ending_b": "Vous reprenez le serment du sanctuaire à votre compte, préservant ce refuge au prix de votre départ.",
            "ending_c": "Vous retraversez le seuil sans vous lier, laissant le pacte intact jusqu'au prochain voyageur.",
        },
    },
}


def _build_title_driven_premise(
    *,
    title: str,
    genre: str,
    setting_name: str,
    lang_code: str,
) -> str:
    """Synthesize a clear, title-driven central premise when the user left premise blank."""
    clean_title = (title or "").strip()
    loc = localize_location_name(setting_name, {"en": "English", "hi": "Hindi", "ja": "Japanese", "fr": "French"}.get(lang_code, "English"))
    g_low = (genre or "Mystery").strip().lower()
    if lang_code == "hi":
        return f"'{clean_title}' की असली घटना और उसके पीछे छिपे कारणों की खोज {loc} से शुरू होती है।"
    if lang_code == "ja":
        return f"『{clean_title}』がなぜ起きたのか、その真相と関係者の動機を{loc}から解き明かしていく。"
    if lang_code == "fr":
        return f"Tout part de « {clean_title} » : comprendre ce qui s'est réellement produit et qui est impliqué depuis {loc}."
    if g_low in ("romance",):
        return f"Everything revolves around '{clean_title}'—a personal bond and unspoken truth beginning at {loc}."
    return (
        f"The story centers on '{clean_title}': uncovering why it happened, who is involved, "
        f"and what truth awaits beyond {loc}."
    )


def _get_genre_arc(genre: str, lang_code: str) -> dict[str, str]:
    key = (genre or "mystery").strip().lower()
    if key in _GENRE_ARCS:
        return _GENRE_ARCS[key].get(lang_code, _GENRE_ARCS[key]["en"])
    # Map psychological thriller / horror -> dark fantasy or mystery arc cleanly
    fallback_key = "mystery" if key in ("psychological thriller", "adventure") else "dark fantasy"
    return _GENRE_ARCS[fallback_key].get(lang_code, _GENRE_ARCS[fallback_key]["en"])


def _is_mystery_driven(genre: str, title: str, premise: str) -> bool:
    g_low = (genre or "").strip().lower()
    if g_low in ("mystery", "psychological thriller", "horror", "dark fantasy"):
        return True
    combined = f"{title} {premise}".lower()
    return any(
        kw in combined
        for kw in (
            "mystery", "secret", "missing", "disappear", "never arrived",
            "murder", "clue", "truth", "hidden", "vanish", "unsolved",
            "रहस्य", "लापता", "सच", "謎", "秘密", "失踪", "mystère", "disparu",
        )
    )


def _build_narrative_plan(
    *,
    title: str,
    genre: str,
    tone: str,
    premise: str,
    setting_name: str,
    loc_a: str,
    loc_b: str,
    loc_deep: str,
    loc_climax: str,
    cast: list[Any],
    story_language: str,
    lang_code: str,
) -> StoryNarrativePlan:
    """Build a persistent story outline and (for mysteries) consistent underlying truth."""
    lead_name = localize_character_name(cast[0].name, story_language) if cast else "the keeper"
    second_name = localize_character_name(cast[1].name, story_language) if len(cast) > 1 else lead_name
    lead_secret = (cast[0].secrets[0] if cast and getattr(cast[0], "secrets", None) else "") or "a concealed past decision"
    lead_goal = (cast[0].goals[0] if cast and getattr(cast[0], "goals", None) else "") or "protect what remains"
    second_fear = (cast[1].fears[0] if len(cast) > 1 and getattr(cast[1], "fears", None) else "") or "the truth coming out too late"

    mystery_mode = _is_mystery_driven(genre, title, premise)
    g_low = (genre or "mystery").strip().lower()

    if lang_code == "hi":
        concept = f"'{title}' — {premise}"
        conflict = (
            f"{setting_name} में '{title}' से जुड़ा सच दबाया गया है, और {lead_name} व {second_name} के इरादे आपस में टकराते हैं।"
            if mystery_mode
            else f"{setting_name} में '{title}' के बीच {lead_name} और {second_name} को अपने सबसे कठिन भावनात्मक निर्णय का सामना करना है।"
        )
        objective = f"'{title}' के पीछे की सच्चाई, पात्रों के वास्तविक इरादों और अंतिम परिणाम को समझना।"
        motivations = [
            f"{lead_name}: {lead_goal} (छिपा दबाव: {lead_secret})",
            f"{second_name}: {second_fear} से बचना और सही मार्ग चुनना",
        ]
        developments = [
            f"{loc_a} में '{title}' से जुड़ा पहला ठोस प्रमाण और परस्पर विरोधी संकेत मिलते हैं।",
            f"{loc_b} में {second_name} के साथ संवाद से अधूरा सच और पुराना तनाव उभरता है।",
            f"{loc_deep} में मुख्य कारण और जिम्मेदार निर्णय का सीधा प्रमाण सामने आता है।",
        ]
        discoveries = [
            f"{loc_a} का बदला हुआ विवरण समय-रेखा की असंगति दिखाता है।",
            f"{loc_deep} में सुरक्षित प्रमाण बताता है कि यह घटना संयोग नहीं थी।",
        ]
        climax_goal = f"{loc_climax} में {lead_name} और {second_name} के सामने '{title}' का निर्णायक सत्य और परिणाम तय करना।"
        resolution_goal = f"'{title}' के मुख्य संघर्ष को स्पष्ट करना और हर पात्र की अंतिम स्थिति दिखाना।"
        fates = f"{lead_name} अपने निर्णय के परिणाम को स्वीकार करते हैं, जबकि {second_name} नई शुरुआत या भारी सत्य के साथ आगे बढ़ते हैं।"
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"'{title}' वास्तव में क्यों हुआ और {setting_name} में किसे क्या छिपाना पड़ा?",
                actual_truth=f"{lead_name} ने {second_name} को बचाने और पुराने नुकसान को रोकने के लिए '{title}' से जुड़े अभिलेख और मार्ग बदल दिए थे।",
                underlying_cause=f"अतीत के एक अधूरे वादे और {second_fear} के डर ने {lead_name} को सच्चाई छिपाने पर मजबूर किया।",
                responsible_character_or_force=lead_name,
                motive=f"{lead_goal} तथा {second_name} को अतीत के परिणामों से बचाना।",
                important_clues=[
                    f"{loc_a} में मिला बदला हुआ अभिलेख और समय का अंतर",
                    f"{loc_b} में {second_name} का अधूरा बयान और संकोच",
                    f"{loc_deep} में छिपाया गया मूल दस्तावेज़ और निशान",
                ],
                clue_revelations=[
                    "पहला सुराग दिखाता है कि घटना बाहर से जितनी स्वाभाविक दिखती है, वैसी नहीं थी।",
                    "दूसरा सुराग {lead_name} के उद्देश्य और व्यक्तिगत दबाव को घटना से जोड़ता है।",
                ],
                final_revelation=f"'{title}' का पूरा सच सामने आता है: {lead_name} ने ही समय पर हस्तक्षेप कर साक्ष्य छिपाए थे ताकि {second_name} पर संकट न आए।",
                resolution_consequences=f"सच खुलने पर {lead_name} को अपने छिपाए निर्णय की जिम्मेदारी लेनी पड़ती है और {second_name} को अतीत से मुक्ति मिलती है।",
            )
    elif lang_code == "ja":
        concept = f"『{title}』——{premise}"
        conflict = (
            f"{setting_name}で起きた『{title}』の背後には隠された事情があり、{lead_name}と{second_name}の思惑が交錯している。"
            if mystery_mode
            else f"{setting_name}を舞台に、{lead_name}と{second_name}は『{title}』を通じて避けられない選択と感情に向き合う。"
        )
        objective = f"『{title}』の核心にある事情と登場人物たちの本当の動機を見極め、決着へ導くこと。"
        motivations = [
            f"{lead_name}: {lead_goal}（秘めた事情: {lead_secret}）",
            f"{second_name}: {second_fear}を恐れつつ、真実の行方を見極めようとしている",
        ]
        developments = [
            f"{loc_a}で『{title}』に直結する具体的な痕跡と矛盾が見つかる。",
            f"{loc_b}での{second_name}との対話から、過去のすれ違いと隠された動機が浮かぶ。",
            f"{loc_deep}で出来事の本当の原因と責任の所在が明らかになる。",
        ]
        discoveries = [
            f"{loc_a}に残された時刻の食い違いが意図的な工作を示す。",
            f"{loc_deep}の記録が『{title}』の引き金となった決断を裏付ける。",
        ]
        climax_goal = f"{loc_climax}で{lead_name}と{second_name}の対峙を通じて『{title}』の真相と結末を決める。"
        resolution_goal = f"『{title}』の核心を明確に解き明かし、人物たちのその後を描く。"
        fates = f"{lead_name}は自らの選択の結果を引き受け、{second_name}もそれぞれの未来へ踏み出す。"
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"『{title}』はなぜ起き、{setting_name}で誰が何を隠していたのか？",
                actual_truth=f"{lead_name}が{second_name}を守るために『{title}』に関わる記録と痕跡を意図的に書き換えていた。",
                underlying_cause=f"過去の約束と「{second_fear}」という恐れが、真相を伏せる決断を生んだ。",
                responsible_character_or_force=lead_name,
                motive=f"{lead_goal}のため、そして{second_name}に同じ過ちを背負わせないため。",
                important_clues=[
                    f"{loc_a}で見つかった書き換えの痕跡と不自然な時刻",
                    f"{loc_b}で{second_name}が口ごもった過去の証言",
                    f"{loc_deep}に保管されていた本来の記録",
                ],
                clue_revelations=[
                    "最初の手がかりから、誰かが意図的に真実を遠ざけたことが分かる。",
                    f"深部の記録により、{lead_name}の動機が単なる悪意ではなく保護のためだったと判明する。",
                ],
                final_revelation=f"『{title}』の真相が完全に明らかになる——{lead_name}こそが記録を改めた張本人であり、すべては{second_name}を守るための選択だった。",
                resolution_consequences=f"真実が語られたことで、{lead_name}は過去の責任と向き合い、{second_name}は長い疑念から解き放たれる。",
            )
    elif lang_code == "fr":
        concept = f"« {title} » — {premise}"
        conflict = (
            f"À {setting_name}, la vérité derrière « {title} » a été dissimulée tandis que {lead_name} et {second_name} poursuivent des objectifs opposés."
            if mystery_mode
            else f"À {setting_name}, « {title} » confronte {lead_name} et {second_name} à un choix émotionnel décisif."
        )
        objective = f"Comprendre ce qui s'est réellement joué dans « {title} » et en assumer les conséquences."
        motivations = [
            f"{lead_name} : {lead_goal} (secret : {lead_secret})",
            f"{second_name} : surmonter sa crainte ({second_fear}) et découvrir ce qui a changé",
        ]
        developments = [
            f"À {loc_a}, un premier indice matériel contredit le récit officiel de « {title} ».",
            f"À {loc_b}, l'échange avec {second_name} révèle des non-dits et une tension ancienne.",
            f"À {loc_deep}, la cause véritable derrière « {title} » et la responsabilité apparaissent clairement.",
        ]
        discoveries = [
            f"La chronologie altérée à {loc_a} prouve une intervention délibérée.",
            f"Les archives conservées à {loc_deep} relient directement {lead_name} à l'événement.",
        ]
        climax_goal = f"À {loc_climax}, confronter {lead_name} et {second_name} pour résoudre « {title} »."
        resolution_goal = f"Expliquer clairement l'issue de « {title} » et le destin de chaque personnage."
        fates = f"{lead_name} assume la portée de ses actes tandis que {second_name} choisit comment reconstruire l'avenir."
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"Que s'est-il réellement passé dans « {title} » et qui a dissimulé la vérité à {setting_name} ?",
                actual_truth=f"{lead_name} a volontairement modifié les traces de « {title} » afin de protéger {second_name} des répercussions du passé.",
                underlying_cause=f"Une promesse ancienne et la peur liée à « {second_fear} » ont poussé {lead_name} au silence.",
                responsible_character_or_force=lead_name,
                motive=f"Accomplir son but ({lead_goal}) tout en épargnant {second_name}.",
                important_clues=[
                    f"L'anomalie matérielle relevée à {loc_a}",
                    f"Les hésitations révélatrices de {second_name} à {loc_b}",
                    f"Le document original dissimulé à {loc_deep}",
                ],
                clue_revelations=[
                    "Le premier indice démontre que la disparition ou l'incident n'a rien d'accidentel.",
                    f"Les preuves réunies à {loc_deep} établissent le rôle central et le mobile protecteur de {lead_name}.",
                ],
                final_revelation=f"La vérité sur « {title} » éclate : {lead_name} a orchestré la dissimulation pour mettre {second_name} à l'abri d'une faute passée.",
                resolution_consequences=f"Une fois le secret révélé, {lead_name} répond de son choix et {second_name} est libéré du doute qui pesait sur {setting_name}.",
            )
    else:
        concept = f"'{title}' — {premise}"
        if g_low == "romance":
            conflict = f"An unspoken rift keeps {lead_name} and {second_name} apart at {setting_name} just as '{title}' forces long-buried feelings into the open."
            objective = f"Bridge the distance between {lead_name} and {second_name} and resolve what '{title}' means for both of them."
        elif g_low == "adventure":
            conflict = f"Reaching the heart of '{title}' beyond {setting_name} demands overcoming shifting terrain, scarce trust, and {lead_name}'s hidden agenda."
            objective = f"Navigate the obstacles surrounding '{title}', earn allies' trust, and claim what lies at {loc_climax}."
        elif g_low == "drama":
            conflict = f"'{title}' exposes a moral fault line between {lead_name} and {second_name} at {setting_name}, where every loyalty carries a personal cost."
            objective = f"Confront the human cost behind '{title}' and decide who bears responsibility."
        elif g_low == "dark fantasy":
            conflict = f"An ancient bargain binds {setting_name} and '{title}', forcing {lead_name} and {second_name} to confront a hidden price before dawn."
            objective = f"Uncover who forged the pact behind '{title}', why it was concealed, and how to break or claim it at {loc_climax}."
        else:
            conflict = f"Someone at {setting_name} altered events around '{title}', leaving {lead_name} and {second_name} caught between conflicting accounts and a hidden truth."
            objective = f"Uncover what actually happened in '{title}', why it was concealed, and what must be done at {loc_climax}."

        motivations = [
            f"{lead_name}: Driven to {lead_goal.lower()} while hiding '{lead_secret.lower()}'",
            f"{second_name}: Haunted by {second_fear.lower()} and torn between loyalty and honesty",
        ]
        developments = [
            f"At {loc_a}, concrete evidence tied to '{title}' contradicts the initial account and raises the stakes.",
            f"At {loc_b}, {second_name} reveals conflicting motives and a personal stake in '{title}'.",
            f"At {loc_deep}, the underlying cause behind '{title}' surfaces, forcing a confrontation with {lead_name}.",
        ]
        discoveries = [
            f"The physical discrepancy at {loc_a} proves '{title}' was shaped by deliberate human choices.",
            f"The hidden record at {loc_deep} links {lead_name}'s secret directly to {second_name}'s fate.",
        ]
        climax_goal = f"At {loc_climax}, confront {lead_name} and {second_name} with the full truth of '{title}' and decide the final outcome."
        resolution_goal = f"Resolve '{title}' completely, showing what happened, why it mattered, and where {lead_name} and {second_name} stand afterward."
        fates = f"{lead_name} faces the consequence of their choices, while {second_name} steps into a changed future."
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"What actually happened in '{title}', why was it hidden at {setting_name}, and who was responsible?",
                actual_truth=f"{lead_name} deliberately altered the records and path surrounding '{title}' to shield {second_name} from the fallout of a past mistake.",
                underlying_cause=f"A prior promise and fear of '{second_fear.lower()}' pushed {lead_name} to stage the concealment before you arrived.",
                responsible_character_or_force=lead_name,
                motive=f"To {lead_goal.lower()} and keep {second_name} safe from ruin.",
                important_clues=[
                    f"The altered timeline and physical mark left at {loc_a}",
                    f"{second_name}'s guarded testimony and hesitation at {loc_b}",
                    f"The original unedited record concealed inside {loc_deep}",
                ],
                clue_revelations=[
                    f"The clue at {loc_a} proves '{title}' was not an accident or mere superstition.",
                    f"Connecting {second_name}'s testimony with {loc_deep} reveals {lead_name} acted out of fierce protection rather than malice.",
                ],
                final_revelation=f"The full truth of '{title}' is laid bare: {lead_name} staged the concealment at {setting_name} to protect {second_name} from an old reckoning.",
                resolution_consequences=f"With the truth exposed, {lead_name} accepts accountability and {second_name} is finally freed from the shadow of '{title}'.",
            )

    return StoryNarrativePlan(
        central_concept=concept[:400],
        main_conflict=conflict[:400],
        protagonist_objective=objective[:300],
        character_motivations=motivations,
        important_relationships=f"{lead_name} and {second_name} share a strained bond shaped by secrecy and mutual stakes.",
        major_developments=developments,
        important_discoveries=discoveries,
        climax_goal=climax_goal[:400],
        resolution_goal=resolution_goal[:400],
        character_fates=fates[:400],
        mystery_truth=mystery_truth,
    )


def _format_scene_content(
    *,
    lang_code: str,
    story_language: str,
    title: str,
    genre: str,
    tone: str,
    season: str,
    premise: str,
    setting_name: str,
    setting_desc: str,
    sub_loc: str,
    genre_stake: str,
    cast_names: str,
    phase: str,
    narrative_plan: StoryNarrativePlan | None = None,
) -> str:
    loc_genre = localize_genre(genre, story_language)
    loc_season = localize_season(season, story_language)
    loc_tone = localize_mood(tone, story_language)
    loc_setting_desc = localize_setting_description(setting_name, setting_desc, story_language)
    arc = _get_genre_arc(genre, lang_code)

    clean_premise = (premise or "").strip()
    if lang_code != "en" and is_untranslated_english_prose(clean_premise):
        clean_premise = ""

    premise_clause = clean_premise or loc_setting_desc or (
        f"A {tone.lower()} {genre.lower()} unfolds at {setting_name}." if lang_code == "en" else ""
    )
    _STAGE_PROGRESSION = {
        "en": {
            "branch_a": (
                f"At {sub_loc}, physical evidence tied to '{title}' comes to light—a dated ledger entry, "
                f"smudged ink, and a torn note that contradict the official account. {arc['discovery']}"
            ),
            "branch_b": (
                f"Speaking with {cast_names} at {sub_loc} uncovers conflicting motives behind '{title}': "
                "each remembers the turning point differently, and someone is withholding a crucial detail."
            ),
            "branch_c": (
                f"Along {sub_loc}, fresh tracks, a discarded keepsake, and overlooked warnings widen the scope "
                f"of '{title}', pointing toward where the real trail leads."
            ),
            "deep": (
                f"Deeper inside {sub_loc}, you uncover the hidden cause behind '{title}'. What looked like an "
                "accident or coincidence was deliberate—raising the stakes before the final confrontation."
            ),
            "outer": (
                f"Beyond the main grounds at {sub_loc}, you trace the outside consequence of '{title}' and "
                "learn what the people involved tried to keep hidden before returning for the reckoning."
            ),
        },
        "hi": {
            "branch_a": f"{sub_loc} में '{title}' से जुड़ा ठोस प्रमाण सामने आता है। {arc['discovery']}",
            "branch_b": f"{sub_loc} में {cast_names} से बातचीत '{title}' के पीछे छिपे अलग-अलग इरादों को उजागर करती है।",
            "branch_c": f"{sub_loc} के किनारे मिले नए निशान और अनदेखी चेतावनियाँ '{title}' के दायरे को और स्पष्ट करती हैं।",
            "deep": f"{sub_loc} के भीतर उतरते ही '{title}' का असली कारण सामने आ जाता है, जिससे अंतिम टकराव का दबाव बढ़ जाता है।",
            "outer": f"बाहरी सीमा पर {sub_loc} तक पहुँचकर आप '{title}' के व्यापक परिणाम को समझते हैं और निर्णायक मोड़ की ओर बढ़ते हैं।",
        },
        "ja": {
            "branch_a": f"{sub_loc}では『{title}』に直結する具体的な手がかりが見つかる。{arc['discovery']}",
            "branch_b": f"{sub_loc}で{cast_names}と言葉を交わすうち、『{title}』に隠されたそれぞれの動機が浮かび上がる。",
            "branch_c": f"{sub_loc}の周囲に残された痕跡と警告が、『{title}』の全体像をさらに広げていく。",
            "deep": f"{sub_loc}の深部で『{title}』を引き起こした核心の事情が明らかになり、決着への緊張が一気に高まる。",
            "outer": f"外縁の{sub_loc}まで辿り着いたことで、『{title}』がもたらした波紋の広がりが明確になる。",
        },
        "fr": {
            "branch_a": f"À {sub_loc}, une preuve concrète liée à « {title} » apparaît enfin. {arc['discovery']}",
            "branch_b": f"À {sub_loc}, l'échange avec {cast_names} révèle des motivations contradictoires autour de « {title} ».",
            "branch_c": f"Le long de {sub_loc}, des traces récentes et des avertissements négligés élargissent l'énigme de « {title} ».",
            "deep": f"Au plus profond de {sub_loc}, la cause réelle de « {title} » se dévoile avant l'affrontement décisif.",
            "outer": f"Au-delà de l'enceinte, à {sub_loc}, vous mesurez l'ampleur extérieure de « {title} » avant le dénouement.",
        },
    }

    mystery = narrative_plan.mystery_truth if narrative_plan else None
    plan_climax = narrative_plan.climax_goal if narrative_plan else arc["climax"]
    plan_fates = narrative_plan.character_fates if narrative_plan else ""
    ending_a_detail = (
        f"{arc['ending_a']} {mystery.final_revelation} {mystery.resolution_consequences}".strip()
        if mystery is not None
        else (
            f"{arc['ending_a']} {narrative_plan.resolution_goal} {plan_fates}".strip()
            if narrative_plan is not None
            else arc["ending_a"]
        )
    )
    ending_b_detail = (
        f"{mystery.actual_truth} {arc['ending_b']} {plan_fates}".strip()
        if mystery is not None
        else (
            f"{arc['ending_b']} {plan_fates}".strip()
            if narrative_plan is not None
            else arc["ending_b"]
        )
    )

    if lang_code == "ja":
        if phase == "start":
            conflict_line = narrative_plan.main_conflict if narrative_plan else arc["conflict"]
            return (
                f"『{title}』——{loc_season}の気配を帯びた{sub_loc}。{premise_clause} "
                f"{conflict_line} {cast_names}が静かにこの場の空気を見守っている。"
            )
        if phase == "climax":
            return (
                f"{sub_loc}の奥で、{title}の核心が姿を現す。{plan_climax} "
                f"最後の決断が物語の結末を定める。"
            )
        if phase == "ending_a":
            return f"{sub_loc}にて『{title}』は決着を迎えた。{ending_a_detail}"
        if phase == "ending_b":
            return f"{sub_loc}にて『{title}』は静かな幕引きを迎えた。{ending_b_detail}"
        if phase == "ending_c":
            return f"{sub_loc}にて『{title}』の旅路は終わりを告げた。{arc['ending_c']} {plan_fates}".strip()
        return _STAGE_PROGRESSION["ja"].get(phase, _STAGE_PROGRESSION["ja"]["branch_a"])

    if lang_code == "hi":
        if phase == "start":
            conflict_line = narrative_plan.main_conflict if narrative_plan else arc["conflict"]
            return (
                f"'{title}' — {loc_season} की धुंध में डूबा {sub_loc}। {premise_clause} "
                f"{conflict_line} {cast_names} पास ही स्थिति पर नज़र रखे हुए हैं।"
            )
        if phase == "climax":
            return (
                f"{sub_loc} के भीतर '{title}' का सबसे निर्णायक सत्य सामने आता है। "
                f"{plan_climax} आपका अगला निर्णय ही इस कहानी का अंत तय करेगा।"
            )
        if phase == "ending_a":
            return f"{sub_loc} में '{title}' अपने निर्णायक अंत तक पहुँचा। {ending_a_detail}"
        if phase == "ending_b":
            return f"{sub_loc} में '{title}' की कहानी पूर्ण हुई। {ending_b_detail}"
        if phase == "ending_c":
            return f"{sub_loc} में '{title}' की यात्रा समाप्त हुई। {arc['ending_c']} {plan_fates}".strip()
        return _STAGE_PROGRESSION["hi"].get(phase, _STAGE_PROGRESSION["hi"]["branch_a"])

    if lang_code == "fr":
        if phase == "start":
            conflict_line = narrative_plan.main_conflict if narrative_plan else arc["conflict"]
            return (
                f"« {title} » — {sub_loc} sous une atmosphère de {loc_season.lower()}. {premise_clause} "
                f"{conflict_line} {cast_names} observent les lieux avec attention."
            )
        if phase == "climax":
            return (
                f"Au cœur de {sub_loc}, l'enjeu central de « {title} » se révèle enfin. "
                f"{plan_climax} Votre choix décidera de l'issue du récit."
            )
        if phase == "ending_a":
            return f"À {sub_loc}, « {title} » trouve son dénouement. {ending_a_detail}"
        if phase == "ending_b":
            return f"À {sub_loc}, « {title} » s'achève. {ending_b_detail}"
        if phase == "ending_c":
            return f"À {sub_loc}, le voyage de « {title} » prend fin. {arc['ending_c']} {plan_fates}".strip()
        return _STAGE_PROGRESSION["fr"].get(phase, _STAGE_PROGRESSION["fr"]["branch_a"])

    # English default
    if phase == "start":
        conflict_text = narrative_plan.main_conflict if narrative_plan else arc["conflict"]
        conflict_lower = conflict_text[:1].lower() + conflict_text[1:] if conflict_text else ""
        return (
            f"{title} opens at {sub_loc} during a {tone.lower()} {season.lower()} hour. "
            f"{premise_clause} Centered on '{title}', {conflict_lower} {cast_names} stand near the threshold."
        )
    if phase == "climax":
        return (
            f"Inside {sub_loc}, the central conflict behind '{title}' converges. "
            f"{plan_climax} Your final decision will determine the fate of {cast_names} and seal how this {loc_genre.lower()} concludes."
        )
    if phase == "ending_a":
        return f"At {sub_loc}, '{title}' reaches its decisive resolution. {ending_a_detail}"
    if phase == "ending_b":
        return f"At {sub_loc}, '{title}' comes to a close. {ending_b_detail}"
    if phase == "ending_c":
        return f"At {sub_loc}, '{title}' concludes. {arc['ending_c']} {plan_fates}".strip()
    return _STAGE_PROGRESSION["en"].get(phase, _STAGE_PROGRESSION["en"]["branch_a"])


_CHOICE_VERBS: dict[str, dict[str, str]] = {
    "investigate": {
        "en": "Investigate",
        "hi": "की जाँच करें",
        "ja": "を調べる",
        "fr": "Examiner",
    },
    "counsel": {
        "en": "Seek counsel at",
        "hi": "पर साथियों से संवाद करें",
        "ja": "で仲間の話を聞く",
        "fr": "Consulter les compagnons à",
    },
    "survey": {
        "en": "Survey the perimeter at",
        "hi": "के आसपास का निरीक्षण करें",
        "ja": "の周囲を見回る",
        "fr": "Inspecter les abords de",
    },
    "descend": {
        "en": "Descend with your clue to",
        "hi": "के निचले मार्ग की ओर उतरें",
        "ja": "の奥へ降りる",
        "fr": "Descendre vers",
    },
    "trail": {
        "en": "Follow the urgent trail to",
        "hi": "के मुख्य मार्ग की ओर बढ़ें",
        "ja": "の核心へ向かう",
        "fr": "Suivre la piste vers",
    },
    "lead": {
        "en": "Follow the hidden lead to",
        "hi": "के गुप्त संकेत का पीछा करें",
        "ja": "の隠された手がかりを追う",
        "fr": "Suivre l'indice caché vers",
    },
    "heart": {
        "en": "Press into the heart at",
        "hi": "के भीतरी केंद्र में प्रवेश करें",
        "ja": "の中心へ踏み込む",
        "fr": "Pénétrer au cœur de",
    },
    "passage": {
        "en": "Enter the lower passage at",
        "hi": "के निचले गलियारे में प्रवेश करें",
        "ja": "の下層通路へ入る",
        "fr": "Emprunter le passage inférieur vers",
    },
    "unlock": {
        "en": "Unlock the final chamber at",
        "hi": "के अंतिम कक्ष का द्वार खोलें",
        "ja": "の最奥の扉を開く",
        "fr": "Ouvrir la chambre finale à",
    },
    "confront": {
        "en": "Confront the core mystery at",
        "hi": "पर मुख्य रहस्य का सामना करें",
        "ja": "で核心と対峙する",
        "fr": "Affronter le mystère central à",
    },
    "carry": {
        "en": "Carry your findings forward to",
        "hi": "की ओर अपने निष्कर्ष लेकर बढ़ें",
        "ja": "へ手がかりを持って進む",
        "fr": "Poursuivre avec vos découvertes vers",
    },
}


def _choice_label(lang_code: str, action_key: str, target_loc: str, genre: str) -> str:
    verb_map = _CHOICE_VERBS.get(action_key, _CHOICE_VERBS["investigate"])
    verb = verb_map.get(lang_code, verb_map["en"])
    if lang_code in ("hi", "ja"):
        return f"{target_loc} {verb}".strip()
    return f"{verb} {target_loc}".strip()


def initialize_story_graph(
    db: Session,
    story: Story,
    *,
    setting_id: str | None = None,
) -> dict[str, Any]:
    """Build and persist a story-specific branching graph for a newly created story.

    Idempotent: if scenes already exist for the story, returns existing counts.
    """
    existing_scenes = list_scenes(db, story.id)
    if existing_scenes:
        state = get_or_create_story_state(db, story.id, fallback_scene_id=existing_scenes[0].id)
        return {
            "story_id": story.id,
            "first_scene_id": state.current_scene_id,
            "scenes_created": 0,
            "choices_created": 0,
            "characters_created": 0,
            "endings_created": 0,
        }

    raw_brief = get_world_var(db, story.id, STORY_GENERATION_BRIEF_KEY)
    brief = StoryGenerationBrief.model_validate(raw_brief) if raw_brief is not None else None

    lang_code = _LANG_KEY.get((story.story_language or "English").strip().lower(), "en")
    setting_name = (brief.setting_name if brief and brief.setting_name else None) or "The Secluded Sanctuary"
    setting_desc = (brief.setting_description if brief else "") or ""
    explicit_premise = (brief.premise if brief and brief.premise else None) or ""
    if not explicit_premise:
        synthesized_premise = _build_title_driven_premise(
            title=story.title,
            genre=story.genre,
            setting_name=setting_name,
            lang_code=lang_code,
        )
        if brief is not None:
            brief = brief.model_copy(update={"premise": synthesized_premise})
            set_world_var(
                db,
                story.id,
                STORY_GENERATION_BRIEF_KEY,
                brief.model_dump(exclude_none=True),
            )
        premise = synthesized_premise
    else:
        premise = explicit_premise
    genre_key = (story.genre or "Mystery").strip().lower()
    stakes = _GENRE_STAKES.get(genre_key, _GENRE_STAKES["mystery"])
    genre_stake = stakes.get(lang_code, stakes["en"])
    climax_a = stakes.get(f"climax_a_{lang_code}", stakes["climax_a_en"])
    climax_b = stakes.get(f"climax_b_{lang_code}", stakes["climax_b_en"])
    climax_c = stakes.get(f"climax_c_{lang_code}", stakes["climax_c_en"])
    haiku = _HAIKU_BY_LANG.get(lang_code, _HAIKU_BY_LANG["en"])

    # 1. Seed setting-consistent characters first so scenes can bind character_ids
    existing_chars = list_characters(db, story.id)
    created_chars_count = 0
    if not existing_chars:
        for char_payload in _resolve_cast(setting_id, setting_name):
            create_character(db, story.id, CharacterCreate(**char_payload))
            created_chars_count += 1
        existing_chars = list_characters(db, story.id)

    char_ids = [c.id for c in existing_chars]
    cast_names = ", ".join(
        localize_character_name(c.name, story.story_language) for c in existing_chars
    ) or localize_location_name("The Secluded Sanctuary", story.story_language)

    # 2. Resolve localized sub-locations and graph topology by story.length
    loc_start, loc_a, loc_b, loc_c, loc_deep, loc_climax = _resolve_sublocations(
        setting_id, setting_name, story.story_language
    )

    narrative_plan = (
        brief.narrative_plan
        if brief is not None and brief.narrative_plan is not None
        else _build_narrative_plan(
            title=story.title,
            genre=story.genre,
            tone=story.tone,
            premise=premise,
            setting_name=setting_name,
            loc_a=loc_a,
            loc_b=loc_b,
            loc_deep=loc_deep,
            loc_climax=loc_climax,
            cast=existing_chars,
            story_language=story.story_language,
            lang_code=lang_code,
        )
    )
    if brief is not None and brief.narrative_plan is None:
        brief = brief.model_copy(update={"narrative_plan": narrative_plan})
        set_world_var(
            db,
            story.id,
            STORY_GENERATION_BRIEF_KEY,
            brief.model_dump(exclude_none=True),
        )
    elif brief is None:
        brief = StoryGenerationBrief(
            premise=premise,
            setting_name=setting_name,
            setting_description=setting_desc,
            narrative_plan=narrative_plan,
        )
        set_world_var(
            db,
            story.id,
            STORY_GENERATION_BRIEF_KEY,
            brief.model_dump(exclude_none=True),
        )

    length = (story.length or "medium").strip().lower()
    beyond_loc = localize_location_name(
        f"{setting_name} — Outer Road" if lang_code == "en" else f"{setting_name} — Hidden Archive",
        story.story_language,
    )
    if length == "short":
        # Short: 5 scenes, 4 choices (minimum 3 turns: start -> branch_a -> climax -> ending)
        scene_specs = [
            ("start", loc_start, story.tone, False, char_ids),
            ("branch_a", loc_a, "Tense", False, char_ids[:1]),
            ("climax", loc_climax, story.tone, False, char_ids),
            ("ending_a", loc_climax, "Resolved", True, char_ids),
            ("ending_b", loc_start, "Bittersweet", True, char_ids[:1]),
        ]
        choice_specs = [
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre), {"yugen_meter": 5}, 0),
            ("branch_a", "climax", _choice_label(lang_code, "carry", loc_climax, story.genre), {"hidden_truth_discovered": True, "yugen_meter": 5}, 0),
            ("climax", "ending_a", climax_a, {"hidden_truth_unveiled": True, "yugen_meter": -20}, 0),
            ("climax", "ending_b", climax_b, {"hidden_sanctuary_bound": True, "yugen_meter": 20}, 1),
        ]
        ending_specs = [
            (f"{story.title}: {climax_a}", {"truth_unveiled": True}, climax_a),
            (f"{story.title}: {climax_b}", {"sanctuary_bound": True}, climax_b),
        ]
    elif length == "long":
        # Long: 10 scenes, 12 choices (minimum 4-5 turns: start -> branch -> deep -> outer -> climax -> ending)
        scene_specs = [
            ("start", loc_start, story.tone, False, char_ids),
            ("branch_a", loc_a, "Uneasy", False, char_ids[:1]),
            ("branch_b", loc_b, "Reflective", False, char_ids[1:2] or char_ids),
            ("branch_c", loc_c, "Misty", False, char_ids[:1]),
            ("deep", loc_deep, "Submerged", False, char_ids),
            ("outer", beyond_loc, "Tense", False, char_ids),
            ("climax", loc_climax, story.tone, False, char_ids),
            ("ending_a", loc_climax, "Revealed", True, char_ids),
            ("ending_b", loc_b, "Eternal", True, char_ids),
            ("ending_c", loc_start, "Twilight", True, char_ids[:1]),
        ]
        choice_specs = [
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre), {"yugen_meter": 5}, 0),
            ("start", "branch_b", _choice_label(lang_code, "counsel", loc_b, story.genre), {"yugen_meter": -5}, 1),
            ("start", "branch_c", _choice_label(lang_code, "survey", loc_c, story.genre), {"yugen_meter": 10}, 2),
            ("branch_a", "deep", _choice_label(lang_code, "descend", loc_deep, story.genre), {"yugen_meter": 5}, 0),
            ("branch_b", "deep", _choice_label(lang_code, "lead", loc_deep, story.genre), {"yugen_meter": 0}, 0),
            ("branch_c", "deep", _choice_label(lang_code, "passage", loc_deep, story.genre), {"yugen_meter": -5}, 0),
            ("deep", "outer", _choice_label(lang_code, "trail", beyond_loc, story.genre), {"hidden_truth_discovered": True, "yugen_meter": -10}, 0),
            ("deep", "climax", _choice_label(lang_code, "unlock", loc_climax, story.genre), {"hidden_truth_discovered": True, "yugen_meter": -15}, 1),
            ("outer", "climax", _choice_label(lang_code, "confront", loc_climax, story.genre), {"yugen_meter": 10}, 0),
            ("climax", "ending_a", climax_a, {"hidden_truth_unveiled": True, "yugen_meter": -30}, 0),
            ("climax", "ending_b", climax_b, {"hidden_sanctuary_bound": True, "yugen_meter": 30}, 1),
            ("climax", "ending_c", climax_c, {"hidden_journey_concluded": True, "yugen_meter": 0}, 2),
        ]
        ending_specs = [
            (f"{story.title}: {climax_a}", {"truth_unveiled": True}, climax_a),
            (f"{story.title}: {climax_b}", {"sanctuary_bound": True}, climax_b),
            (f"{story.title}: {climax_c}", {"journey_concluded": True}, climax_c),
        ]
    else:
        # Medium (default): 8 scenes (5 playable + 3 endings), 9 choices (minimum 4 turns)
        scene_specs = [
            ("start", loc_start, story.tone, False, char_ids),
            ("branch_a", loc_a, "Uneasy", False, char_ids[:1]),
            ("branch_b", loc_b, "Reflective", False, char_ids[1:2] or char_ids),
            ("deep", loc_deep, "Submerged", False, char_ids),
            ("climax", loc_climax, story.tone, False, char_ids),
            ("ending_a", loc_climax, "Revealed", True, char_ids),
            ("ending_b", loc_b, "Eternal", True, char_ids),
            ("ending_c", loc_start, "Twilight", True, char_ids[:1]),
        ]
        choice_specs = [
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre), {"yugen_meter": 5}, 0),
            ("start", "branch_b", _choice_label(lang_code, "counsel", loc_b, story.genre), {"yugen_meter": -5}, 1),
            ("branch_a", "deep", _choice_label(lang_code, "descend", loc_deep, story.genre), {"yugen_meter": 5}, 0),
            ("branch_b", "deep", _choice_label(lang_code, "lead", loc_deep, story.genre), {"yugen_meter": 0}, 0),
            ("deep", "climax", _choice_label(lang_code, "heart", loc_climax, story.genre), {"hidden_truth_discovered": True, "yugen_meter": -10}, 0),
            ("deep", "climax", _choice_label(lang_code, "confront", loc_climax, story.genre), {"yugen_meter": 10}, 1),
            ("climax", "ending_a", climax_a, {"hidden_truth_unveiled": True, "yugen_meter": -25}, 0),
            ("climax", "ending_b", climax_b, {"hidden_sanctuary_bound": True, "yugen_meter": 25}, 1),
            ("climax", "ending_c", climax_c, {"hidden_journey_concluded": True, "yugen_meter": 0}, 2),
        ]
        ending_specs = [
            (f"{story.title}: {climax_a}", {"truth_unveiled": True}, climax_a),
            (f"{story.title}: {climax_b}", {"sanctuary_bound": True}, climax_b),
            (f"{story.title}: {climax_c}", {"journey_concluded": True}, climax_c),
        ]

    # 3. Persist scenes
    scene_id_map: dict[str, int] = {}
    for idx, (key, s_loc, s_mood, is_ending, s_chars) in enumerate(scene_specs, start=1):
        localized_mood = localize_mood(s_mood, story.story_language)
        content = _format_scene_content(
            lang_code=lang_code,
            story_language=story.story_language,
            title=story.title,
            genre=story.genre,
            tone=story.tone,
            season=story.season,
            premise=premise,
            setting_name=setting_name,
            setting_desc=setting_desc,
            sub_loc=s_loc,
            genre_stake=genre_stake,
            cast_names=cast_names,
            phase=key,
            narrative_plan=narrative_plan,
        )
        created = create_scene(
            db,
            story.id,
            SceneCreate(
                scene_number=idx,
                location=s_loc[:100],
                mood=localized_mood[:50],
                content=content,
                haiku=haiku,
                scene_image_url=story.cover_image_url,
                is_ending=is_ending,
                character_ids=s_chars,
            ),
        )
        scene_id_map[key] = created.id

    # 4. Persist choices
    choices_created = 0
    for from_key, to_key, text, effects, order in choice_specs:
        create_choice(
            db,
            story.id,
            scene_id_map[from_key],
            ChoiceCreate(
                choice_text=text,
                effects=effects,
                allow_loop=False,
                sort_order=order,
                next_scene_id=scene_id_map[to_key],
            ),
        )
        choices_created += 1

    # 5. Persist formal endings if not already present
    existing_endings = list_story_endings(db, story.id)
    endings_created = 0
    if not existing_endings:
        for name, conditions, seal_text in ending_specs:
            create_ending(
                db,
                story_id=story.id,
                name=name[:120],
                conditions=conditions,
                seal_text=seal_text[:200],
            )
            endings_created += 1

    # 6. Ensure StoryState points to Scene 1
    first_scene_id = scene_id_map["start"]
    get_or_create_story_state(db, story.id, fallback_scene_id=first_scene_id)

    return {
        "story_id": story.id,
        "first_scene_id": first_scene_id,
        "scenes_created": len(scene_id_map),
        "choices_created": choices_created,
        "characters_created": created_chars_count,
        "endings_created": endings_created,
    }
