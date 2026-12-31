"""Centralized story-graph initialization builder for Yugen Mayoiga.

Generates distinct, setting-consistent scenes, branching choices, endings, and
cast members from user-selected story parameters (title, premise, genre, theme,
setting, tone, season, length, and story_language).
"""

from __future__ import annotations

import hashlib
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
    *,
    repeat_index: int = 0,
    archetype: str = "",
) -> tuple[str, str, str, str, str, str]:
    if setting_id and setting_id in _SETTING_SUBLOCATIONS:
        raw_list = list(_SETTING_SUBLOCATIONS[setting_id])
    else:
        base = (setting_name or "Sanctuary").strip()
        raw_list = [
            base,
            f"{base} — Outer Threshold",
            f"{base} — Quiet Hearth",
            f"{base} — Perimeter Grounds",
            f"{base} — Hidden Archive",
            f"{base} — Inner Heart",
        ]
    # Allow story-specific expansion beyond the initial setting on repeats or varied archetypes
    expansion_pool = (
        "North Switchyard",
        "Valley Overlook",
        "River Ferry Landing",
        "Clocktower Square",
        "Cliffside Ruin",
    )
    if repeat_index > 0 or archetype in ("uncharted_expedition", "forgotten_myth"):
        ext_idx = (repeat_index + len(archetype)) % len(expansion_pool)
        raw_list[3] = expansion_pool[ext_idx]
    return tuple(localize_location_name(loc, story_language) for loc in raw_list)  # type: ignore[return-value]


_CONCEPT_CAST_POOLS: dict[str, list[list[dict[str, Any]]]] = {
    "missing_vanishing": [
        [
            {
                "name": "Haruka Sato",
                "role": "Night-Shift Ticket Clerk",
                "age": 31,
                "background": "A meticulous clerk at {loc} who logged the final passenger roster before the disappearance.",
                "visual_description": "Pressed charcoal cardigan over a railway blouse, brass key-ring at her waist, ink-stained ledger.",
                "visual_prompt_anchor": "Night ticket clerk behind frosted glass counter in moody mist",
                "goals": ["Account for every passenger who crossed {loc}", "Keep the unrecorded boarding hidden until dawn"],
                "fears": ["The missing passenger's real name appearing on the morning wire", "Being blamed for the vanished manifest"],
                "secrets": ["She issued a blank platform pass to a traveler using a false name."],
            },
            {
                "name": "Dr. Kenji Mori",
                "role": "Traveling Physician",
                "age": 44,
                "background": "A quiet doctor stranded at {loc} who claims he barely knew the missing passenger.",
                "visual_description": "Heavy wool overcoat, silver-rimmed glasses fogged by winter air, worn leather medical satchel.",
                "visual_prompt_anchor": "Physician in wool coat holding leather satchel on misty platform",
                "goals": ["Recover the sealed medical case left behind at {loc}", "Verify whether the missing passenger survived"],
                "fears": ["Anyone opening the inside pocket of the abandoned luggage", "The inquiry linking his clinic to {loc}"],
                "secrets": ["He treated the missing passenger under an alias three nights earlier."],
            },
        ],
        [
            {
                "name": "Clara Vance",
                "role": "Archival Investigator",
                "age": 36,
                "background": "An insurance investigator sent to {loc} after a traveler vanished without a trace.",
                "visual_description": "Tailored slate trench coat, leather notebook, calm appraising gaze.",
                "visual_prompt_anchor": "Investigator in trench coat examining timetable board in fog",
                "goals": ["Reconstruct the exact minute the traveler vanished from {loc}", "Expose who altered the departure log"],
                "fears": ["Missing the single witness before they leave {loc}", "Confronting a cover-up with no physical proof"],
                "secrets": ["Her own sister disappeared on this same route seven winters ago."],
            },
            {
                "name": "Tetsuo Hayashi",
                "role": "Signal Maintenance Chief",
                "age": 55,
                "background": "A veteran technician who knows every blind spot and switching lever around {loc}.",
                "visual_description": "Oil-spotted canvas work jacket, heavy boots, brass signal lantern.",
                "visual_prompt_anchor": "Signal technician holding brass lantern beside iron track switch",
                "goals": ["Keep the outer siding sealed from curious eyes", "Protect the younger crew from an old inquiry"],
                "fears": ["Someone throwing the north switch before dawn", "The rusted siding gates being forced open"],
                "secrets": ["He personally oiled the disused siding two hours before the vanishing."],
            },
        ],
    ],
    "sabotage_conspiracy": [
        [
            {
                "name": "Nadia Kurosawa",
                "role": "Night Signal Dispatcher",
                "age": 29,
                "background": "Controls the relay board at {loc}, though her logbook entries contradict what the crew remembers.",
                "visual_description": "Crisp navy uniform jacket, sharp eyes, trembling fingers resting near the telegraph key.",
                "visual_prompt_anchor": "Dispatcher beside vintage relay switchboard in dim amber light",
                "goals": ["Prove her memory of the 11:40 signal is real", "Find out who rewired the relay panel at {loc}"],
                "fears": ["Losing her grip on which timeline actually happened", "Being framed for the tampered signal"],
                "secrets": ["She blacked out for twenty minutes during the storm and woke holding a spare key."],
            },
            {
                "name": "Sora Takahashi",
                "role": "Relief Conductor",
                "age": 34,
                "background": "Arrived at {loc} insisting the scheduled run never took place, despite fresh soot on his cuffs.",
                "visual_description": "Weathered conductor cap, soot-smudged wool coat, guarded posture.",
                "visual_prompt_anchor": "Conductor in winter uniform standing under flickering platform lamp",
                "goals": ["Prevent Nadia from unlocking the sealed dispatch cabinet", "Clear his name before the morning audit"],
                "fears": ["Conflicting witness statements collapsing his alibi", "The debt collector learning he was at {loc}"],
                "secrets": ["He was coerced into swapping the dispatch seal to cover a gambling debt."],
            },
        ],
        [
            {
                "name": "Julian Mercer",
                "role": "Clockmaker & Witness",
                "age": 48,
                "background": "A craftsman summoned to {loc} to repair the tower timepiece that stopped at the exact hour of the crime.",
                "visual_description": "Brass loupe tucked in waistcoat pocket, dark coat, quiet calculating expression.",
                "visual_prompt_anchor": "Clockmaker inspecting stopped station clock in misty light",
                "goals": ["Prove the mechanism at {loc} was jammed deliberately", "Protect his apprentice from suspicion"],
                "fears": ["The forged alibi holding up under scrutiny", "Being silenced before the mechanism is examined"],
                "secrets": ["The bent escapement wheel came from his own workshop."],
            },
            {
                "name": "Airi Fujimoto",
                "role": "Night Telegrapher",
                "age": 26,
                "background": "Transmits dispatches from {loc} and overheard a heated argument just before the line went dead.",
                "visual_description": "Wool shawl over dark blouse, pencil tucked behind her ear, watchful gaze.",
                "visual_prompt_anchor": "Young telegrapher beside brass key and paper tape in dim room",
                "goals": ["Recover the torn telegraph strip from {loc}", "Expose who cut the outer wire"],
                "fears": ["The blackmailer discovering she kept a copy of the message", "Trusting the wrong person in {loc}"],
                "secrets": ["She deliberately delayed sending the distress wire by ten minutes."],
            },
        ],
    ],
    "haunted_reckoning": [
        [
            {
                "name": "Daichi Kuroda",
                "role": "Trackside Watchman",
                "age": 58,
                "background": "Walks the perimeter of {loc} with a salt-rimmed lantern, refusing to look directly into arriving windows.",
                "visual_description": "Thick rain-slicker, scarred knuckles, iron-bound lantern glowing pale amber.",
                "visual_prompt_anchor": "Weather-beaten watchman holding salt lantern in swirling mist",
                "goals": ["Keep the doors of {loc} bolted until first light", "Prevent anyone from answering the knocking outside"],
                "fears": ["Recognizing a face among the passengers who should not exist", "The lantern oil running dry before dawn"],
                "secrets": ["He sealed the lower passage years ago knowing someone was still trapped inside."],
            },
            {
                "name": "Mina Ashida",
                "role": "Stranded Passenger",
                "age": 24,
                "background": "Fled into {loc} when the fog thickened, yet her name already appears on an old memorial plaque.",
                "visual_description": "Damp ivory coat, pale composed face, clutching a cracked wristwatch.",
                "visual_prompt_anchor": "Young woman in pale coat standing beneath dripping eaves at night",
                "goals": ["Learn why her own name is carved at {loc}", "Escape before the midnight bell finishes tolling"],
                "fears": ["Discovering she never survived the night she remembers", "Being left behind in the dark"],
                "secrets": ["She recognizes the voice calling from the mist."],
            },
        ],
    ],
    "forgotten_myth": [
        [
            {
                "name": "Tamaki",
                "role": "Oathkeeper of the Seal",
                "age": 41,
                "background": "Sworn guardian of {loc}, carrying the fractured crest of a kingdom struck from every map.",
                "visual_description": "Weathered brocade haori, iron seal pendant, steady unblinking eyes.",
                "visual_prompt_anchor": "Solemn guardian in dark brocade holding ancient iron seal",
                "goals": ["Prevent the forgotten covenant at {loc} from shattering violently", "Test whether the newcomer is worthy of the truth"],
                "fears": ["The royal oath consuming the last living heirs", "The barrier failing before the solstice"],
                "secrets": ["She is the last survivor of the royal household that forged the pact."],
            },
            {
                "name": "Ryo",
                "role": "Exiled Chronicler",
                "age": 27,
                "background": "Returned to {loc} with forbidden fragments of the kingdom's final decree.",
                "visual_description": "Travel-stained cloak, bound parchment scroll case, restless gaze.",
                "visual_prompt_anchor": "Exiled scholar holding ancient scroll case in misty ruins",
                "goals": ["Restore the true history erased from {loc}", "Free Tamaki from the inherited curse"],
                "fears": ["The chronicle burning before it is read", "Repeating the founder's fatal bargain"],
                "secrets": ["His family authored the decree that sealed the kingdom away."],
            },
        ],
    ],
    "estranged_reunion": [
        [
            {
                "name": "Mei Lin",
                "role": "Returning Violinist",
                "age": 28,
                "background": "Came back to {loc} after years abroad, carrying an unopened letter and an old regret.",
                "visual_description": "Warm camel coat, violin case at her side, wistful guarded expression.",
                "visual_prompt_anchor": "Woman in winter coat with violin case under warm lantern light",
                "goals": ["Say what was left unspoken before leaving {loc}", "Learn whether Julian ever received her letter"],
                "fears": ["Hearing that ten years of silence meant nothing", "Walking away with the same regret"],
                "secrets": ["She kept a return ticket dated the day after she left."],
            },
            {
                "name": "Julian Reed",
                "role": "Harbor Cartographer",
                "age": 30,
                "background": "Remained near {loc} sketching changing tides and waiting without admitting why.",
                "visual_description": "Rolled linen sleeves under tweed jacket, charcoal-smudged fingers, quiet smile.",
                "visual_prompt_anchor": "Cartographer holding rolled maps beside twilight lantern",
                "goals": ["Protect his pride until he knows why Mei returned", "Show her the map he drew of their old promises"],
                "fears": ["Being left behind a second time", "Admitting he waited every season at {loc}"],
                "secrets": ["He still keeps the matching keepsake inside his coat pocket."],
            },
        ],
    ],
    "uncharted_expedition": [
        [
            {
                "name": "Taro Hayashi",
                "role": "Lead Surveyor",
                "age": 39,
                "background": "Guided the expedition to {loc} using a torn family chart nobody else believed was real.",
                "visual_description": "Canvas field jacket, brass compass, weathered topographic map.",
                "visual_prompt_anchor": "Explorer with brass compass and map in misty mountain pass",
                "goals": ["Reach the hidden threshold beyond {loc}", "Vindicate his grandfather's discredited journal"],
                "fears": ["Losing the crew to shifting terrain", "Returning empty-handed again"],
                "secrets": ["He hid the final page of the map so no rival could claim it first."],
            },
            {
                "name": "Elena Rostova",
                "role": "Field Botanist",
                "age": 33,
                "background": "Joined the trek at {loc} to document rare flora—and quietly ensure the sanctuary is not plundered.",
                "visual_description": "Olive parka, specimen satchel, sharp observant eyes.",
                "visual_prompt_anchor": "Scientist with specimen satchel examining moss in mountain fog",
                "goals": ["Protect the fragile ecosystem beyond {loc}", "Keep Taro's ambition from endangering the team"],
                "fears": ["The sanctuary being stripped once its location is published", "An avalanche cutting off the return ridge"],
                "secrets": ["She was sent to report whether the site should be sealed permanently."],
            },
        ],
    ],
}


def _resolve_cast(
    setting_id: str | None,
    setting_name: str,
    *,
    title: str = "",
    premise: str = "",
    genre: str = "",
    theme: str = "",
    archetype: str = "",
    repeat_index: int = 0,
) -> list[dict[str, Any]]:
    loc = setting_name or "the sanctuary"
    if title or premise or genre or archetype:
        pool_key = archetype
        if pool_key == "ancient_pact":
            pool_key = "forgotten_myth"
        elif pool_key == "estranged_secret":
            pool_key = "estranged_reunion"
        elif pool_key == "moral_reckoning":
            pool_key = "sabotage_conspiracy"
        pool = _CONCEPT_CAST_POOLS.get(pool_key)
        if pool:
            digest = hashlib.sha256(
                f"{title.strip().lower()}|{premise.strip().lower()}|{genre.strip().lower()}|{theme.strip().lower()}|{archetype}".encode("utf-8")
            ).digest()
            chosen = pool[(digest[0] + repeat_index) % len(pool)]
            result: list[dict[str, Any]] = []
            for ch in chosen:
                entry = dict(ch)
                entry["background"] = entry["background"].format(loc=loc)
                entry["goals"] = [g.format(loc=loc) for g in entry["goals"]]
                entry["fears"] = [f.format(loc=loc) for f in entry["fears"]]
                entry["secrets"] = [s.format(loc=loc) for s in entry["secrets"]]
                result.append(entry)
            return result

    if setting_id and setting_id in _SETTING_CASTS:
        return _SETTING_CASTS[setting_id]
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
    "horror": {
        "en": {
            "conflict": "Something relentless has followed the cast here, turning shelter into a narrowing trap.",
            "discovery": "Scratch marks and survivor warnings prove the threat is drawn by an unkept promise.",
            "climax": "In the darkest chamber, the entity closes in and forces a desperate stand.",
            "ending_a": "You sever what tethered the horror to this place and escape into the cold dawn.",
            "ending_b": "You take the burden upon yourself so the others can flee before the doors seal.",
            "ending_c": "You slip out through the mist alone, uncertain whether the presence stayed behind.",
        },
        "hi": {
            "conflict": "कोई अनदेखी शक्ति यहाँ आश्रय लेने वालों का पीछा कर रही है और बाहर निकलने के रास्ते बंद हो रहे हैं।",
            "discovery": "दीवारों पर बने निशान और पुरानी चेतावनियाँ बताती हैं कि यह खतरा एक टूटे वचन से जुड़ा है।",
            "climax": "सबसे अंधेरे कक्ष में वह उपस्थिति सामने आती है और अंतिम संघर्ष शुरू होता है।",
            "ending_a": "आप उस भयावह बंधन को तोड़ देते हैं और भोर से पहले बाहर निकल आते हैं।",
            "ending_b": "बाकी लोगों को बचाने के लिए आप स्वयं खतरे के सामने रुक जाते हैं।",
            "ending_c": "आप धुंध के बीच अकेले बच निकलते हैं, पर अनिश्चय साथ बना रहता है।",
        },
        "ja": {
            "conflict": "名状しがたい脅威が避難場所を追い詰め、逃げ道が静かに閉ざされていく。",
            "discovery": "残された爪痕と警告が、怪異が果たされなかった約束に引き寄せられていると示す。",
            "climax": "最奥の暗闇で脅威が姿を現し、生き残りを懸けた決断を迫る。",
            "ending_a": "あなたは恐怖の楔を断ち切り、冷たい夜明けへと生還した。",
            "ending_b": "仲間を逃がすため、あなたは自ら代償を引き受けて扉の向こうに留まった。",
            "ending_c": "あなたは霧の中へ辛うじて逃げ延びたが、気配が消えた確証はない。",
        },
        "fr": {
            "conflict": "Une menace implacable encercle ce refuge et referme chaque issue une à une.",
            "discovery": "Des traces de griffes et des avertissements révèlent que l'entité répond à une promesse rompue.",
            "climax": "Dans la salle la plus sombre, la présence se dresse et impose un choix désespéré.",
            "ending_a": "Vous brisez l'attache de la créature et regagnez l'aube sain et sauf.",
            "ending_b": "Vous retenez la menace pour permettre aux autres de fuir avant la fermeture des portes.",
            "ending_c": "Vous fuyez seul dans la brume, sans certitude que l'ombre soit restée derrière.",
        },
    },
    "psychological thriller": {
        "en": {
            "conflict": "Conflicting memories and quiet manipulation turn every ally into a suspect.",
            "discovery": "A contradiction in alibis proves someone has been staging the crisis from within.",
            "climax": "Face to face with the orchestrator, every carefully planted doubt collapses at once.",
            "ending_a": "You dismantle the deception in full, forcing the truth out despite the personal fallout.",
            "ending_b": "You play along with the fabricated story to protect fragile trust from shattering completely.",
            "ending_c": "You walk out before the mind game tightens further, leaving unanswered doubts behind.",
        },
        "hi": {
            "conflict": "परस्पर विरोधी यादें और गुपचुप हेरफेर हर साथी को संदिग्ध बना देते हैं।",
            "discovery": "बयानों का अंतर साबित करता है कि भीतर से ही किसी ने यह संकट रचा है।",
            "climax": "मुख्य सूत्रधार के सामने आते ही हर भ्रम और संदेह एक साथ टूट जाता है।",
            "ending_a": "आप पूरे छल को उजागर कर देते हैं, चाहे इसका व्यक्तिगत मूल्य कुछ भी हो।",
            "ending_b": "आप टूटे भरोसे को बचाने के लिए गढ़ी हुई कहानी को ही स्वीकार कर लेते हैं।",
            "ending_c": "आप इस मानसिक जाल के और कसने से पहले ही बाहर निकल जाते हैं।",
        },
        "ja": {
            "conflict": "食い違う記憶と静かな誘導が、味方だったはずの人物すべてを疑わしく見せる。",
            "discovery": "証言の矛盾から、内側の誰かが意図的に危機を演出していたことが判明する。",
            "climax": "黒幕と向き合った瞬間、張り巡らされていた偽りの前提が一気に崩れ落ちる。",
            "ending_a": "あなたは欺瞞を完全に暴き出し、痛みを伴う真実を選び取った。",
            "ending_b": "壊れかけた信頼を守るため、あなたは作られた物語を受け入れる道を選んだ。",
            "ending_c": "心理的な罠が閉じる前に、あなたは疑念を残したままその場を離れた。",
        },
        "fr": {
            "conflict": "Des souvenirs contradictoires et de subtiles manipulations rendent chaque allié suspect.",
            "discovery": "Une faille dans les alibis prouve que quelqu'un orchestre la crise de l'intérieur.",
            "climax": "Face à l'instigateur, chaque doute soigneusement entretenu s'effondre d'un coup.",
            "ending_a": "Vous dévoilez toute la manipulation, quelles qu'en soient les conséquences humaines.",
            "ending_b": "Vous acceptez la version officielle pour éviter une rupture irréversible.",
            "ending_c": "Vous partez avant que l'emprise ne se referme, laissant le doute en suspens.",
        },
    },
    "romance": {
        "en": {
            "conflict": "An unspoken rift and years of hesitation stand between two people who still care deeply.",
            "discovery": "An unsent letter and a shared memory prove neither ever stopped waiting for the other.",
            "climax": "With the hour slipping away, both must finally admit what they truly feel.",
            "ending_a": "You speak the long-held truth aloud, healing the rift and choosing a shared future.",
            "ending_b": "You honor the bond quietly here, letting tenderness outlast old regrets.",
            "ending_c": "You part with honesty and grace, carrying closure rather than resentment.",
        },
        "hi": {
            "conflict": "अनकहे शब्द और वर्षों की झिझक दो दिलों के बीच एक खामोश दूरी बनाए हुए हैं।",
            "discovery": "एक अनभेजा पत्र और पुरानी याद बताती है कि दोनों ने कभी उम्मीद नहीं छोड़ी थी।",
            "climax": "समय फिसलने से पहले दोनों को अपनी सच्ची भावनाएँ स्वीकार करनी होंगी।",
            "ending_a": "आप मन की बात खुलकर कह देते हैं, जिससे पुरानी दूरी मिटती है और नया साथ शुरू होता है।",
            "ending_b": "आप शांत भाव से इस रिश्ते के स्नेह को यहीं संजोकर रखते हैं।",
            "ending_c": "आप ईमानदारी और सम्मान के साथ विदा लेते हैं, जहाँ कड़वाहट नहीं बल्कि सुकून है।",
        },
        "ja": {
            "conflict": "言葉にできなかった想いと長い迷いが、大切な二人の間に静かな距離を生んでいる。",
            "discovery": "出されなかった手紙と共有された記憶が、互いに想い続けていた証となる。",
            "climax": "別れの刻が迫る中、二人はついに本心を打ち明ける時を迎える。",
            "ending_a": "あなたは長い沈黙を破って想いを伝え、共に歩む未来を選び取った。",
            "ending_b": "あなたはこの場所での絆を大切に抱き、静かな温もりの中に留まった。",
            "ending_c": "あなたは誠実な言葉を残して旅立ち、後悔のない別れを迎えた。",
        },
        "fr": {
            "conflict": "Des non-dits et des années d'hésitation séparent encore deux cœurs pourtant attachés.",
            "discovery": "Une lettre jamais envoyée prouve que ni l'un ni l'autre n'a vraiment tourné la page.",
            "climax": "Alors que l'heure tourne, chacun doit enfin avouer ce qu'il ressent.",
            "ending_a": "Vous exprimez la vérité si longtemps retenue et choisissez un avenir commun.",
            "ending_b": "Vous préservez ce lien avec douceur ici, au-delà des anciens regrets.",
            "ending_c": "Vous vous séparez avec sincérité et apaisement, sans amertume.",
        },
    },
    "adventure": {
        "en": {
            "conflict": "Shifting terrain and competing ambitions block the way to a long-sought discovery.",
            "discovery": "Waymarkers and field notes reveal a forgotten route that changes the expedition's stakes.",
            "climax": "At the farthest threshold, you must decide what the expedition was really worth.",
            "ending_a": "You secure the discovery and bring its true story safely back to the world.",
            "ending_b": "You choose to protect the uncharted realm from exploitation, keeping its secret safe.",
            "ending_c": "You turn back with hard-won wisdom, wiser than when the trek began.",
        },
        "hi": {
            "conflict": "बदलते रास्ते और परस्पर विरोधी इरादे एक बड़ी खोज तक पहुँचने की राह रोकते हैं।",
            "discovery": "पुराने नक्शे और यात्री नोट्स एक भूले हुए मार्ग को उजागर करते हैं।",
            "climax": "सबसे दूरस्थ सीमा पर पहुँचकर आपको तय करना है कि इस अभियान का असली मूल्य क्या है।",
            "ending_a": "आप इस खोज को सुरक्षित बाहर ले आते हैं और इसकी सच्ची कहानी दुनिया तक पहुँचाते हैं।",
            "ending_b": "आप इस अनछुए स्थान को लालच से बचाने के लिए इसे गुप्त रखने का निर्णय लेते हैं।",
            "ending_c": "आप कठिनाइयों से मिले अनुभव के साथ सुरक्षित लौट आते हैं।",
        },
        "ja": {
            "conflict": "険しい道のりと異なる思惑が、求め続けてきた発見への歩みを阻む。",
            "discovery": "古い道標と調査記録が、遠征の意味を覆す未知の経路を示す。",
            "climax": "最果ての境界で、この旅で何を守り何を掴むのかが決まる。",
            "ending_a": "あなたは確かな発見を持ち帰り、その真実を世界へ伝えた。",
            "ending_b": "あなたは未知の地を争いから守るため、場所の秘密を伏せる道を選んだ。",
            "ending_c": "あなたは得難い経験を胸に、尾根の向こうへと帰還した。",
        },
        "fr": {
            "conflict": "Un terrain mouvant et des ambitions rivales barrent la route vers la découverte tant cherchée.",
            "discovery": "Des bornes anciennes et des carnets révèlent un passage oublié qui relance l'expédition.",
            "climax": "Au seuil ultime, il vous faut décider ce qui compte vraiment au terme du périple.",
            "ending_a": "Vous rapportez la découverte au grand jour et en partagez la véritable histoire.",
            "ending_b": "Vous protégez ce lieu intact contre toute convoitise en préservant son secret.",
            "ending_c": "Vous rebroussez chemin grandi par l'épreuve, riche d'une sagesse nouvelle.",
        },
    },
    "drama": {
        "en": {
            "conflict": "A painful family or moral debt forces everyone present to choose between loyalty and truth.",
            "discovery": "Private sacrifices come to light, showing why each character made impossible choices.",
            "climax": "In an honest reckoning, buried resentments can no longer be avoided.",
            "ending_a": "You bring the truth into the open, allowing forgiveness and accountability to begin.",
            "ending_b": "You shoulder the quiet compromise to keep fragile peace intact.",
            "ending_c": "You step away with clear eyes, refusing to carry another's silence.",
        },
        "hi": {
            "conflict": "एक पुराना नैतिक और पारिवारिक दायित्व हर पात्र को वफ़ादारी और सच के बीच चुनने पर मजबूर करता है।",
            "discovery": "छिपाए गए त्याग सामने आते हैं और बताते हैं कि हर किसी ने कठिन निर्णय क्यों लिए।",
            "climax": "एक सीधी बातचीत में वर्षों की दबी पीड़ा और जिम्मेदारी खुलकर सामने आती है।",
            "ending_a": "आप सच स्वीकार कर नई शुरुआत और क्षमा का रास्ता खोलते हैं।",
            "ending_b": "आप नाज़ुक शांति बनाए रखने के लिए मौन समझौता चुनते हैं।",
            "ending_c": "आप स्पष्ट मन से आगे बढ़ते हैं और दूसरों का बोझ उतार देते हैं।",
        },
        "ja": {
            "conflict": "過去の負い目と家族・仲間の絆が、誠実さと忠誠の選択を突きつける。",
            "discovery": "語られなかった犠牲が明らかになり、それぞれの決断の理由が浮かび上がる。",
            "climax": "避けてきた本音と責任に、正面から向き合う瞬間が訪れる。",
            "ending_a": "あなたは真実を受け止め、許しと再生への一歩を踏み出した。",
            "ending_b": "あなたは壊れやすい平穏を守るため、静かな妥協を引き受けた。",
            "ending_c": "あなたは過去の重荷を手放し、自分の足で歩き出した。",
        },
        "fr": {
            "conflict": "Une dette morale ancienne oblige chacun à choisir entre loyauté et vérité.",
            "discovery": "Des sacrifices tus refont surface, éclairant des choix autrefois incompris.",
            "climax": "Lors d'une confrontation sincère, les non-dits ne peuvent plus être esquivés.",
            "ending_a": "Vous mettez la vérité au jour, ouvrant la voie au pardon et à la responsabilité.",
            "ending_b": "Vous acceptez un compromis silencieux pour préserver une paix fragile.",
            "ending_c": "Vous repartez lucide, libre d'un fardeau qui ne vous appartient plus.",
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
    fallback_key = "drama" if key in ("literary", "slice of life") else "mystery"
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


_GENRE_ARCHETYPE_ROTATION: dict[str, tuple[str, ...]] = {
    "mystery": ("missing_vanishing", "sabotage_conspiracy", "haunted_reckoning", "estranged_secret", "uncharted_expedition"),
    "psychological thriller": ("sabotage_conspiracy", "estranged_secret", "haunted_reckoning", "missing_vanishing", "forgotten_myth"),
    "dark fantasy": ("forgotten_myth", "ancient_pact", "haunted_reckoning", "uncharted_expedition", "missing_vanishing"),
    "horror": ("haunted_reckoning", "missing_vanishing", "ancient_pact", "sabotage_conspiracy", "forgotten_myth"),
    "romance": ("estranged_reunion", "estranged_secret", "uncharted_expedition", "missing_vanishing", "moral_reckoning"),
    "adventure": ("uncharted_expedition", "forgotten_myth", "missing_vanishing", "sabotage_conspiracy", "estranged_reunion"),
    "drama": ("moral_reckoning", "estranged_reunion", "sabotage_conspiracy", "missing_vanishing", "uncharted_expedition"),
}


def _select_story_archetype(
    title: str,
    premise: str,
    genre: str,
    theme: str,
    repeat_index: int = 0,
) -> str:
    """Select a distinct plot archetype from the story's concept, premise, genre, and repeat index."""
    g_low = (genre or "mystery").strip().lower()
    text = f"{title} {premise} {theme}".lower()

    if g_low == "romance" or any(w in text for w in ("love", "wedding", "letter", "estranged", "reunite", "vow", "heart", "promise")):
        base = "estranged_secret" if any(w in text for w in ("missing", "secret", "betray", "disappear", "ghost")) else "estranged_reunion"
    elif g_low == "adventure" or any(w in text for w in ("expedition", "voyage", "ruins", "treasure", "compass", "uncharted")):
        base = "uncharted_expedition"
    elif g_low == "dark fantasy" or any(w in text for w in ("kingdom", "crown", "pact", "curse", "spirit", "ritual", "shrine", "magic", "realm")):
        base = "forgotten_myth" if any(w in text for w in ("kingdom", "crown", "forgotten", "throne", "empire", "realm")) else "ancient_pact"
    elif g_low == "horror" or any(w in text for w in ("haunt", "stalk", "creature", "monster", "blood", "trapped", "nightmare", "shadow")):
        base = "haunted_reckoning"
    elif any(w in text for w in ("train", "missing", "vanish", "disappear", "never arrived", "lost", "kidnap", "runaway", "लापता", "失踪", "disparu")):
        base = "missing_vanishing"
    elif any(w in text for w in ("sabotage", "murder", "poison", "theft", "stolen", "forged", "confess", "alibi", "witness", "signal", "clock")):
        base = "sabotage_conspiracy"
    else:
        pool = (
            ("missing_vanishing", "sabotage_conspiracy", "estranged_secret")
            if g_low in ("mystery", "psychological thriller")
            else ("forgotten_myth", "haunted_reckoning", "uncharted_expedition", "moral_reckoning")
        )
        digest = hashlib.sha256(f"{g_low}|{title.strip().lower()}|{premise.strip().lower()}".encode("utf-8")).digest()
        base = pool[digest[0] % len(pool)]

    if repeat_index > 0:
        rotation = _GENRE_ARCHETYPE_ROTATION.get(g_low, _GENRE_ARCHETYPE_ROTATION["mystery"])
        base_idx = rotation.index(base) if base in rotation else 0
        return rotation[(base_idx + repeat_index) % len(rotation)]
    return base


def _localized_archetype_pack(
    *,
    lang_code: str,
    archetype: str,
    title: str,
    setting_name: str,
    lead_name: str,
    second_name: str,
    loc_a: str,
    loc_b: str,
    loc_deep: str,
    loc_climax: str,
) -> dict[str, Any]:
    """Return archetype-distinct developments, discoveries, truth, and resolution for hi/ja/fr."""
    key = archetype
    if key == "ancient_pact":
        key = "forgotten_myth"
    elif key == "estranged_secret":
        key = "estranged_reunion"
    elif key == "moral_reckoning":
        key = "sabotage_conspiracy"

    packs: dict[str, dict[str, dict[str, Any]]] = {
        "hi": {
            "missing_vanishing": {
                "conflict": f"'{title}' में {setting_name} से एक यात्री और मुख्य मार्ग रहस्यमय ढंग से गायब हो गए; {lead_name} इसे सामान्य बताते हैं जबकि {second_name} को साज़िश का संदेह है।",
                "developments": [
                    f"{loc_a} में छूटा हुआ टिकट और रुकी घड़ी साबित करते हैं कि '{title}' तय समय से अलग मोड़ा गया था।",
                    f"{loc_b} में {second_name} बताते हैं कि गायब होने से ठीक पहले एक अनसुनी घंटी बजी थी।",
                    f"{loc_deep} में एक बंद मोड़ और गुप्त सूची मिलती है जो बताती है कि रास्ता जानबूझकर बदला गया।",
                ],
                "discoveries": [
                    f"{loc_a} के ट्रैक स्विच पर ताज़ा तेल दिखाता है कि किसी ने हाथ से दिशा बदली।",
                    f"{loc_deep} की गुप्त सूची में छिपे यात्री का असली नाम दर्ज है।",
                ],
                "truth": f"{lead_name} ने {second_name} को संभावित खतरे से बचाने के लिए '{title}' का मार्ग गुप्त साइडिंग की ओर मोड़ दिया था।",
                "final_rev": f"'{title}' का पूरा सच सामने आता है: {lead_name} ने ही समय रहते रास्ता बदलकर {second_name} की जान बचाई थी।",
            },
            "sabotage_conspiracy": {
                "conflict": f"'{title}' के पीछे {setting_name} के भीतर ही किसी ने अभिलेख बदले और निर्दोष पर दोष मढ़ा।",
                "developments": [
                    f"{loc_a} में औज़ारों के निशान और बदली हुई मुहर साबित करते हैं कि यह अंदरूनी हेरफेर था।",
                    f"{loc_b} में {second_name} का बयान और {lead_name} की निजी बही आपस में टकराते हैं।",
                    f"{loc_deep} में छिपाया गया मूल पुर्जा और रसीद असली दबाव को उजागर करते हैं।",
                ],
                "discoveries": [
                    f"{loc_a} की मुहर केवल {setting_name} की निजी चाबी से ही बदली जा सकती थी।",
                    f"{loc_deep} में मिली रसीद बताती है कि {second_name} को ब्लैकमेल कर चुप कराया गया था।",
                ],
                "truth": f"{second_name} ने पुराने कर्ज़ के दबाव में '{title}' के संकेत बदले, जबकि {lead_name} के पास इसका प्रमाण था।",
                "final_rev": f"'{title}' की साज़िश खुलती है: {second_name} को दबाव में फँसाया गया था और असली दोषी सामने आता है।",
            },
            "haunted_reckoning": {
                "conflict": f"'{title}' में कोई पुरानी अनकही भूल {setting_name} को घेर रही है और दरवाज़े एक-एक कर बंद हो रहे हैं।",
                "developments": [
                    f"{loc_a} में जमी हुई पदचाप और टूटी लालटेन दिखाती हैं कि उपस्थिति किसी खास नाम को खोज रही है।",
                    f"{loc_b} में {second_name} स्वीकार करते हैं कि बरसों पहले किसी को पीछे छोड़ दिया गया था।",
                    f"{loc_deep} में एक बंद तहख़ाना मिलता है जहाँ पुरानी घटना का अनसुलझा साक्ष्य छिपा है।",
                ],
                "discoveries": [
                    f"{loc_a} के निशान केवल उसी रात के गवाहों का पीछा करते हैं।",
                    f"{loc_deep} का तहख़ाना बताता है कि पीड़ित का नाम जानबूझकर सूची से मिटाया गया था।",
                ],
                "truth": f"'{title}' की भयावह उपस्थिति उसी भूले हुए गवाह की याद है जिसे {lead_name} और {second_name} ने संकट में छोड़ दिया था।",
                "final_rev": f"'{title}' का रहस्य खुलता है: अतीत के छोड़े गए व्यक्ति का सच स्वीकार करने पर ही घेरा टूटता है।",
            },
            "forgotten_myth": {
                "conflict": f"'{title}' एक भूले हुए राज्य के प्राचीन वचन से जुड़ा है, जिसका मूल्य भोर से पहले {setting_name} में चुकाना होगा।",
                "developments": [
                    f"{loc_a} में टूटी राजमुद्रा और खुदे हुए शिलालेख '{title}' की प्राचीन प्रतिज्ञा को जगाते हैं।",
                    f"{loc_b} में {second_name} बताते हैं कि यह स्थान युद्ध से नहीं बल्कि एक गुप्त अनुबंध से समय में बंद हुआ।",
                    f"{loc_deep} में रखा प्राचीन कलश दिखाता है कि किसे इस बंधन को तोड़ना या स्वीकार करना होगा।",
                ],
                "discoveries": [
                    f"{loc_a} की राजमुद्रा {lead_name} के वंश को इस अनुबंध का रक्षक बताती है।",
                    f"{loc_deep} का कलश साबित करता है कि अनुबंध को अब शांतिपूर्वक समाप्त किया जा सकता है।",
                ],
                "truth": f"'{title}' में {lead_name} के पूर्वजों ने लोगों को बचाने के लिए स्वयं को इस स्थान के प्राचीन वचन से बाँध लिया था।",
                "final_rev": f"{loc_climax} में '{title}' का मिथक स्पष्ट होता है: स्वेच्छा से किए गए त्याग से ही सदियों पुराना बंधन खुलता है।",
            },
            "estranged_reunion": {
                "conflict": f"'{title}' में वर्षों की चुप्पी के बाद {lead_name} और {second_name} {setting_name} में फिर आमने-सामने हैं।",
                "developments": [
                    f"{loc_a} में एक अनभेजा पत्र और पुरानी निशानी मिलती है जो बीते बिछोह की असली वजह दिखाती है।",
                    f"{loc_b} में {second_name} बताते हैं कि गलतफहमी ने उन्हें दूर जाने पर मजबूर किया था।",
                    f"{loc_deep} में खुलकर हुई बातचीत वर्षों के अभिमान और संकोच को तोड़ देती है।",
                ],
                "discoveries": [
                    f"{loc_a} का पत्र कभी ठुकराया नहीं गया था, बल्कि रास्ते में ही अटक गया था।",
                    f"{loc_deep} में सँजोई निशानी साबित करती है कि {lead_name} ने हर मौसम इंतज़ार किया।",
                ],
                "truth": f"'{title}' में दूरी बेरुख़ी से नहीं, बल्कि खोए हुए संदेश और अधूरी बातचीत से पैदा हुई थी।",
                "final_rev": f"'{title}' की गलतफहमी मिटती है और {lead_name} व {second_name} ईमानदारी से नया निर्णय लेते हैं।",
            },
            "uncharted_expedition": {
                "conflict": f"'{title}' में कठिन मार्ग और परस्पर विरोधी लक्ष्य {lead_name} व {second_name} की परीक्षा लेते हैं।",
                "developments": [
                    f"{loc_a} में पुराने नक्शे और पथ-चिह्न एक अनजाने छोटे रास्ते की ओर इशारा करते हैं।",
                    f"{loc_b} में {second_name} पूछते हैं कि {lead_name} इस अभियान के पीछे क्या छिपा रहे हैं।",
                    f"{loc_deep} में मुख्य खोज सामने आती है, जहाँ तय करना होगा कि इसे उजागर करें या सुरक्षित रखें।",
                ],
                "discoveries": [
                    f"{loc_a} के चिह्न चेतावनी देते हैं कि संध्या के बाद मार्ग बदल जाता है।",
                    f"{loc_deep} का कक्ष सोने से अधिक मूल्यवान जीवित इतिहास समेटे है।",
                ],
                "truth": f"{lead_name} ने '{title}' की यात्रा निजी सम्मान और खोए हुए पारिवारिक साक्ष्य को बचाने के लिए शुरू की थी।",
                "final_rev": f"{loc_climax} में '{title}' का असली उद्देश्य स्पष्ट होता है और दोनों खोज के भविष्य पर सहमत होते हैं।",
            },
        },
        "ja": {
            "missing_vanishing": {
                "conflict": f"『{title}』では{setting_name}から乗客と記録が忽然と消え、{lead_name}の平穏な説明と{second_name}の疑念が対立する。",
                "developments": [
                    f"{loc_a}で見つかった半券と止まった時計が、予定外の進路変更を示す。",
                    f"{loc_b}で{second_name}は消失直前に鳴った不自然な合図を証言する。",
                    f"{loc_deep}の奥で封鎖された引き込み線と秘密の名簿が見つかる。",
                ],
                "discoveries": [
                    f"{loc_a}の分岐器に新しい油が差されており、手動で切り替えられたことが分かる。",
                    f"{loc_deep}の名簿が偽名で乗った人物の正体を明かす。",
                ],
                "truth": f"{lead_name}は{second_name}を迫る危険から守るため、意図的に進路を隠し線へ逸らしていた。",
                "final_rev": f"『{title}』の真相が明らかになる——{lead_name}の判断が{second_name}を危機から救っていたのだ。",
            },
            "sabotage_conspiracy": {
                "conflict": f"『{title}』の背後では{setting_name}内部の誰かが記録を改ざんし、無実の者に罪を着せようとしている。",
                "developments": [
                    f"{loc_a}に残された工具痕とすり替えられた封印が内部工作を証明する。",
                    f"{loc_b}で{second_name}のアリバイと{lead_name}の帳簿が真っ向から食い違う。",
                    f"{loc_deep}に隠された本来の部品と受領書が脅迫の構図を暴く。",
                ],
                "discoveries": [
                    f"{loc_a}の封印は施設内の合鍵を持つ者にしか開けられない。",
                    f"{loc_deep}の受領書から、{second_name}が脅されて沈黙していたと判明する。",
                ],
                "truth": f"{second_name}は借金の脅迫に屈して細工に関わり、{lead_name}がそれを裏付ける証拠を握っていた。",
                "final_rev": f"『{title}』の陰謀が崩れ、脅迫に抗って真実を明かす道が開かれる。",
            },
            "haunted_reckoning": {
                "conflict": f"『{title}』では過去の置き去りにされた過ちが{setting_name}を封じ込め、逃げ道が狭まっていく。",
                "developments": [
                    f"{loc_a}の凍てついた足跡と割れた灯りが、特定の人物を追う気配を示す。",
                    f"{loc_b}で{second_name}は数年前の見捨てられた証人の存在を告白する。",
                    f"{loc_deep}の封印された地下室に、葬られた真実の痕跡が残っていた。",
                ],
                "discoveries": [
                    f"{loc_a}の足跡はあの夜を知る者だけを狙っている。",
                    f"{loc_deep}の記録から、消された犠牲者の名前が浮かび上がる。",
                ],
                "truth": f"『{title}』の怪異は、かつて{lead_name}と{second_name}が見捨てた証人の未練だった。",
                "final_rev": f"『{title}』の恐怖の理由が解き明かされ、過去を認めることで夜明けが訪れる。",
            },
            "forgotten_myth": {
                "conflict": f"『{title}』は地図から消えた王国の古い誓約に縛られており、夜明け前に決断を迫る。",
                "developments": [
                    f"{loc_a}で欠けた王家の紋章と誓いの石碑が静かに共鳴を始める。",
                    f"{loc_b}で{second_name}は王国が滅びではなく契約で封印されたと語る。",
                    f"{loc_deep}の聖遺物室で、誰がその代償を終わらせるのかが問われる。",
                ],
                "discoveries": [
                    f"{loc_a}の紋章は{lead_name}の一族が誓約の守り手であることを示す。",
                    f"{loc_deep}の聖遺物が、呪いを解く正しい手順を伝えている。",
                ],
                "truth": f"『{title}』の封印は民を守るために{lead_name}の先祖が自ら引き受けた誓いだった。",
                "final_rev": f"{loc_climax}にて古の誓約の真相が明かされ、{lead_name}と{second_name}は長い宿命から解放される。",
            },
            "estranged_reunion": {
                "conflict": f"『{title}』では長い沈黙を挟んだ{lead_name}と{second_name}が、{setting_name}で避けてきた本音に向き合う。",
                "developments": [
                    f"{loc_a}で出されなかった手紙と古い形見が見つかり、別れの誤解が浮かぶ。",
                    f"{loc_b}で{second_name}は当時なぜ黙って去ったのかを打ち明ける。",
                    f"{loc_deep}での静かな対話が、長年の意地とためらいを溶かしていく。",
                ],
                "discoveries": [
                    f"{loc_a}の手紙は拒まれたのではなく、途中で失われていた。",
                    f"{loc_deep}の形見が、{lead_name}もまた待ち続けていた証となる。",
                ],
                "truth": f"『{title}』のすれ違いは冷たさではなく、届かなかった一通の手紙による誤解だった。",
                "final_rev": f"誤解が解けたことで、{lead_name}と{second_name}は誠実な未来を選び直す。",
            },
            "uncharted_expedition": {
                "conflict": f"『{title}』では険しい経路と異なる目的が、{lead_name}と{second_name}の信頼を試す。",
                "developments": [
                    f"{loc_a}の道標と破れた測量図が、未知の近道と先人の警告を示す。",
                    f"{loc_b}で{second_name}は{lead_name}が隠している本当の探索目的を問いただす。",
                    f"{loc_deep}でついに目的地へ至り、発見を世に出すか守るかの選択が迫る。",
                ],
                "discoveries": [
                    f"{loc_a}の測量印が日没後の地形変化を知らせている。",
                    f"{loc_deep}には財宝ではなく、先人たちの生きた記録が残されていた。",
                ],
                "truth": f"{lead_name}は名声ではなく、失われた家族の証を取り戻すために『{title}』の旅に出た。",
                "final_rev": f"{loc_climax}で探索の真の目的が明かされ、二人は発見の守り方を決める。",
            },
        },
        "fr": {
            "missing_vanishing": {
                "conflict": f"Dans « {title} », une disparition inexpliquée frappe {setting_name} ; {lead_name} nie toute anomalie tandis que {second_name} soupçonne un détournement.",
                "developments": [
                    f"À {loc_a}, un billet oublié et une montre arrêtée prouvent que l'horaire officiel est faux.",
                    f"À {loc_b}, {second_name} révèle avoir entendu un signal imprévu juste avant la disparition.",
                    f"À {loc_deep}, une voie de garage condamnée et un manifeste caché dévoilent le vrai trajet.",
                ],
                "discoveries": [
                    f"L'aiguillage de {loc_a} porte de la graisse fraîche : quelqu'un l'a actionné à la main.",
                    f"Le manifeste de {loc_deep} révèle l'identité dissimulée du voyageur.",
                ],
                "truth": f"{lead_name} a détourné l'itinéraire de « {title} » pour soustraire {second_name} à un sabotage imminent.",
                "final_rev": f"La vérité de « {title} » éclate : {lead_name} a dissimulé l'arrivée pour sauver {second_name}.",
            },
            "sabotage_conspiracy": {
                "conflict": f"Dans « {title} », quelqu'un au sein de {setting_name} a falsifié les preuves et fabriqué un faux alibi.",
                "developments": [
                    f"À {loc_a}, des traces d'outils et un sceau échangé prouvent un sabotage interne.",
                    f"À {loc_b}, l'alibi de {second_name} contredit le registre privé de {lead_name}.",
                    f"À {loc_deep}, la pièce d'origine et un reçu signé révèlent un chantage.",
                ],
                "discoveries": [
                    f"Le sceau de {loc_a} exigeait une clé réservée au personnel de {setting_name}.",
                    f"Le reçu trouvé à {loc_deep} prouve que {second_name} a agi sous la contrainte.",
                ],
                "truth": f"{second_name} a altéré le dispositif de « {title} » sous l'effet d'un chantage financier.",
                "final_rev": f"Le complot de « {title} » s'effondre et le véritable maître chanteur est démasqué.",
            },
            "haunted_reckoning": {
                "conflict": f"Dans « {title} », une faute passée encercle {setting_name} et transforme l'abri en piège.",
                "developments": [
                    f"À {loc_a}, des pas glacés et une lanterne brisée visent des témoins précis.",
                    f"À {loc_b}, {second_name} avoue qu'une personne fut abandonnée ici des années plus tôt.",
                    f"À {loc_deep}, un cellier muré renferme le souvenir que tous voulaient taire.",
                ],
                "discoveries": [
                    f"Les traces de {loc_a} ne poursuivent que ceux qui étaient présents cette nuit-là.",
                    f"Le cellier de {loc_deep} restitue le nom effacé du registre.",
                ],
                "truth": f"La présence de « {title} » est la mémoire d'un témoin abandonné par {lead_name} et {second_name}.",
                "final_rev": f"La vérité sur « {title} » est reconnue au grand jour, brisant enfin l'emprise.",
            },
            "forgotten_myth": {
                "conflict": f"Dans « {title} », le serment d'un royaume oublié lie encore {setting_name} et exige un choix avant l'aube.",
                "developments": [
                    f"À {loc_a}, des sceaux royaux brisés s'éveillent au passage des voyageurs.",
                    f"À {loc_b}, {second_name} confie que le royaume s'est scellé par un pacte volontaire.",
                    f"À {loc_deep}, le reliquaire révèle le prix exact pour rompre ou reprendre l'ancien serment.",
                ],
                "discoveries": [
                    f"Les sceaux de {loc_a} désignent la lignée de {lead_name} comme gardienne du pacte.",
                    f"Le reliquaire de {loc_deep} montre comment libérer le domaine sans le détruire.",
                ],
                "truth": f"Les ancêtres de {lead_name} ont scellé « {title} » pour protéger les survivants d'une chute ancienne.",
                "final_rev": f"À {loc_climax}, le mythe de « {title} » s'éclaire et libère {lead_name} comme {second_name}.",
            },
            "estranged_reunion": {
                "conflict": f"Dans « {title} », des années de silence entre {lead_name} et {second_name} se heurtent à une explication devenue inévitable.",
                "developments": [
                    f"À {loc_a}, une lettre jamais envoyée remet en cause toute leur séparation.",
                    f"À {loc_b}, {second_name} confie le malentendu qui l'a poussé à partir.",
                    f"À {loc_deep}, un aveu sincère balaie l'orgueil et ravive l'essentiel.",
                ],
                "discoveries": [
                    f"La lettre de {loc_a} avait été égarée en chemin, jamais refusée.",
                    f"L'objet gardé à {loc_deep} prouve que {lead_name} n'a jamais cessé d'attendre.",
                ],
                "truth": f"La rupture derrière « {title} » reposait sur un message perdu et non sur l'indifférence.",
                "final_rev": f"Le malentendu de « {title} » se dissipe et chacun choisit son avenir avec franchise.",
            },
            "uncharted_expedition": {
                "conflict": f"Dans « {title} », un terrain instable et des ambitions opposées mettent {lead_name} et {second_name} à l'épreuve.",
                "developments": [
                    f"À {loc_a}, d'anciens cairns et une carte déchirée révèlent un passage oublié.",
                    f"À {loc_b}, {second_name} interroge {lead_name} sur le véritable objectif de l'expédition.",
                    f"À {loc_deep}, la découverte finale impose de choisir entre gloire et préservation.",
                ],
                "discoveries": [
                    f"Les repères de {loc_a} avertissent que la passe se referme après le crépuscule.",
                    f"La salle de {loc_deep} renferme une mémoire vivante plutôt qu'un trésor matériel.",
                ],
                "truth": f"{lead_name} menait l'expédition de « {title} » pour retrouver un testament familial perdu.",
                "final_rev": f"À {loc_climax}, le vrai sens de « {title} » apparaît et unit {lead_name} et {second_name}.",
            },
        },
    }
    lang_packs = packs.get(lang_code, {})
    return lang_packs.get(key, lang_packs.get("missing_vanishing", {}))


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
    theme: str = "",
    archetype: str = "",
) -> StoryNarrativePlan:
    """Build a persistent, concept-driven story outline and (for mysteries) consistent underlying truth."""
    lead_name = localize_character_name(cast[0].name, story_language) if cast else "the keeper"
    second_name = localize_character_name(cast[1].name, story_language) if len(cast) > 1 else lead_name
    lead_secret = (cast[0].secrets[0] if cast and getattr(cast[0], "secrets", None) else "") or "a concealed past decision"
    lead_goal = (cast[0].goals[0] if cast and getattr(cast[0], "goals", None) else "") or "protect what remains"
    second_fear = (cast[1].fears[0] if len(cast) > 1 and getattr(cast[1], "fears", None) else "") or "the truth coming out too late"

    mystery_mode = _is_mystery_driven(genre, title, premise)
    g_low = (genre or "mystery").strip().lower()
    if not archetype:
        archetype = _select_story_archetype(title, premise, genre, theme)
    clean_premise = (premise or "").strip().rstrip(".")
    premise_ref = clean_premise or f"{title} at {setting_name}"

    if lang_code == "hi":
        pack = _localized_archetype_pack(
            lang_code="hi",
            archetype=archetype,
            title=title,
            setting_name=setting_name,
            lead_name=lead_name,
            second_name=second_name,
            loc_a=loc_a,
            loc_b=loc_b,
            loc_deep=loc_deep,
            loc_climax=loc_climax,
        )
        concept = f"'{title}' — {premise}"
        conflict = pack["conflict"]
        objective = f"'{title}' के पीछे की सच्चाई, पात्रों के वास्तविक इरादों और अंतिम परिणाम को समझना।"
        motivations = [
            f"{lead_name}: {lead_goal} (छिपा दबाव: {lead_secret})",
            f"{second_name}: {second_fear} से बचना और सही मार्ग चुनना",
        ]
        developments = pack["developments"]
        discoveries = pack["discoveries"]
        climax_goal = f"{loc_climax} में {lead_name} और {second_name} के सामने '{title}' का निर्णायक सत्य और परिणाम तय करना।"
        resolution_goal = f"'{title}' के मुख्य संघर्ष को स्पष्ट करना और हर पात्र की अंतिम स्थिति दिखाना।"
        fates = f"{lead_name} अपने निर्णय के परिणाम को स्वीकार करते हैं, जबकि {second_name} नई शुरुआत या भारी सत्य के साथ आगे बढ़ते हैं।"
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"'{title}' वास्तव में क्यों हुआ और {setting_name} में किसे क्या छिपाना पड़ा?",
                actual_truth=pack["truth"],
                underlying_cause=f"अतीत के एक अधूरे वादे और {second_fear} के डर ने {lead_name} को सच्चाई छिपाने पर मजबूर किया।",
                responsible_character_or_force=lead_name,
                motive=f"{lead_goal} तथा {second_name} को अतीत के परिणामों से बचाना।",
                important_clues=developments[:3],
                clue_revelations=discoveries[:2],
                final_revelation=pack["final_rev"],
                resolution_consequences=f"सच खुलने पर {lead_name} को अपने छिपाए निर्णय की जिम्मेदारी लेनी पड़ती है और {second_name} को अतीत से मुक्ति मिलती है।",
            )
    elif lang_code == "ja":
        pack = _localized_archetype_pack(
            lang_code="ja",
            archetype=archetype,
            title=title,
            setting_name=setting_name,
            lead_name=lead_name,
            second_name=second_name,
            loc_a=loc_a,
            loc_b=loc_b,
            loc_deep=loc_deep,
            loc_climax=loc_climax,
        )
        concept = f"『{title}』——{premise}"
        conflict = pack["conflict"]
        objective = f"『{title}』の核心にある事情と登場人物たちの本当の動機を見極め、決着へ導くこと。"
        motivations = [
            f"{lead_name}: {lead_goal}（秘めた事情: {lead_secret}）",
            f"{second_name}: {second_fear}を恐れつつ、真実の行方を見極めようとしている",
        ]
        developments = pack["developments"]
        discoveries = pack["discoveries"]
        climax_goal = f"{loc_climax}で{lead_name}と{second_name}の対峙を通じて『{title}』の真相と結末を決める。"
        resolution_goal = f"『{title}』の核心を明確に解き明かし、人物たちのその後を描く。"
        fates = f"{lead_name}は自らの選択の結果を引き受け、{second_name}もそれぞれの未来へ踏み出す。"
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"『{title}』はなぜ起き、{setting_name}で誰が何を隠していたのか？",
                actual_truth=pack["truth"],
                underlying_cause=f"過去の約束と「{second_fear}」という恐れが、真相を伏せる決断を生んだ。",
                responsible_character_or_force=lead_name,
                motive=f"{lead_goal}のため、そして{second_name}に同じ過ちを背負わせないため。",
                important_clues=developments[:3],
                clue_revelations=discoveries[:2],
                final_revelation=pack["final_rev"],
                resolution_consequences=f"真実が語られたことで、{lead_name}は過去の責任と向き合い、{second_name}は長い疑念から解き放たれる。",
            )
    elif lang_code == "fr":
        pack = _localized_archetype_pack(
            lang_code="fr",
            archetype=archetype,
            title=title,
            setting_name=setting_name,
            lead_name=lead_name,
            second_name=second_name,
            loc_a=loc_a,
            loc_b=loc_b,
            loc_deep=loc_deep,
            loc_climax=loc_climax,
        )
        concept = f"« {title} » — {premise}"
        conflict = pack["conflict"]
        objective = f"Comprendre ce qui s'est réellement joué dans « {title} » et en assumer les conséquences."
        motivations = [
            f"{lead_name} : {lead_goal} (secret : {lead_secret})",
            f"{second_name} : surmonter sa crainte ({second_fear}) et découvrir ce qui a changé",
        ]
        developments = pack["developments"]
        discoveries = pack["discoveries"]
        climax_goal = f"À {loc_climax}, confronter {lead_name} et {second_name} pour résoudre « {title} »."
        resolution_goal = f"Expliquer clairement l'issue de « {title} » et le destin de chaque personnage."
        fates = f"{lead_name} assume la portée de ses actes tandis que {second_name} choisit comment reconstruire l'avenir."
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"Que s'est-il réellement passé dans « {title} » et qui a dissimulé la vérité à {setting_name} ?",
                actual_truth=pack["truth"],
                underlying_cause=f"Une promesse ancienne et la peur liée à « {second_fear} » ont poussé {lead_name} au silence.",
                responsible_character_or_force=lead_name,
                motive=f"Accomplir son but ({lead_goal}) tout en épargnant {second_name}.",
                important_clues=developments[:3],
                clue_revelations=discoveries[:2],
                final_revelation=pack["final_rev"],
                resolution_consequences=f"Une fois le secret révélé, {lead_name} répond de son choix et {second_name} est libéré du doute qui pesait sur {setting_name}.",
            )
    else:
        concept = f"'{title}' ({genre}) — {premise_ref}"
        if archetype == "missing_vanishing":
            conflict = f"In '{title}', {premise_ref}; {lead_name} insists nothing went wrong, while {second_name} believes the disappearance was deliberate."
            objective = f"Trace what actually happened in '{title}', follow the physical trail past {loc_a}, and uncover where the missing path leads."
            developments = [
                f"At {loc_a}, a discarded boarding pass and stalled timepiece tied to '{title}' show the departure never matched the official schedule.",
                f"At {loc_b}, {second_name} admits hearing an unscheduled signal right before '{title}' began, contradicting {lead_name}'s calm account.",
                f"Inside {loc_deep}, an abandoned siding and emergency diversion log reveal '{title}' was rerouted on purpose.",
            ]
            discoveries = [
                f"Freshly oiled switch gears at {loc_a} prove someone manually diverted the route.",
                f"The manifest hidden in {loc_deep} names who boarded in secret and why the arrival was stopped.",
            ]
            relationship_line = f"{lead_name} guards the official schedule while {second_name} quietly suspects {lead_name} knows where the missing journey ended."
            culprit = lead_name
            actual_truth = f"{lead_name} diverted the route in '{title}' to an overgrown siding after receiving a credible warning of sabotage ahead."
            underlying_cause = f"An anonymous threat against {second_name} forced {lead_name} to vanish the arrival rather than risk a catastrophe."
            motive = f"Keep {second_name} alive while buying time to expose who planted the threat."
            clues = [
                f"The stalled timepiece and manual switch marks at {loc_a}",
                f"{second_name}'s memory of the unscheduled warning bell at {loc_b}",
                f"The emergency diversion manifest concealed inside {loc_deep}",
            ]
            clue_revs = [
                f"The switch marks at {loc_a} prove '{title}' was redirected by hand, not lost to weather.",
                f"The manifest at {loc_deep} shows {lead_name} acted to stop a worse disaster from reaching {setting_name}.",
            ]
            final_rev = f"The truth of '{title}' surfaces: {lead_name} diverted the arrival onto the sealed siding to save {second_name} from a sabotaged crossing."
            consequences = f"With the hidden siding opened, {second_name} learns the danger {lead_name} intercepted and both must confront the real saboteur."
        elif archetype == "sabotage_conspiracy":
            conflict = f"Behind '{title}' ({premise_ref}), someone inside {setting_name} tampered with the evidence and framed an innocent scapegoat."
            objective = f"Expose the tampered mechanism behind '{title}', test each alibi at {loc_b}, and unmask the orchestrator at {loc_climax}."
            developments = [
                f"At {loc_a}, tool marks and a swapped seal prove the incident in '{title}' was engineered from inside.",
                f"At {loc_b}, {second_name}'s alibi collides with {lead_name}'s private ledger, exposing a quiet blackmail debt.",
                f"Inside {loc_deep}, the missing original component and signed receipt pinpoint who profited from '{title}'.",
            ]
            discoveries = [
                f"The swapped seal at {loc_a} matches a private workshop key kept at {setting_name}.",
                f"The receipt inside {loc_deep} proves {second_name} was coerced into silence before '{title}' occurred.",
            ]
            relationship_line = f"{lead_name} and {second_name} trade guarded accusations as old debts turn allies into rivals."
            culprit = f"A coordinated insider scheme involving {second_name} under coercion"
            actual_truth = f"{second_name} tampered with the mechanism in '{title}' under blackmail from a creditor hoping to force {setting_name} to close."
            underlying_cause = f"Fear of '{second_fear.lower()}' left {second_name} vulnerable to extortion."
            motive = "Erase a ruinous debt before the quarterly audit."
            clues = [
                f"Precision tool marks and a swapped seal at {loc_a}",
                f"The blackmail note fragments hidden near {loc_b}",
                f"The signed payoff receipt locked inside {loc_deep}",
            ]
            clue_revs = [
                f"The workshop key mark at {loc_a} rules out an outsider.",
                f"The payoff receipt in {loc_deep} proves {second_name} acted under threat rather than greed.",
            ]
            final_rev = f"The conspiracy behind '{title}' unravels: {second_name} staged the sabotage under extortion, while {lead_name} holds the proof to clear their name."
            consequences = f"Exposed at {loc_climax}, {second_name} testifies against the extortioner and {lead_name} rebuilds trust at {setting_name}."
        elif archetype in ("forgotten_myth", "ancient_pact"):
            conflict = (
                f"In '{title}', {premise_ref}—an ancient bargain ties {setting_name}'s forgotten crown and pact to a price due before dawn."
                if g_low == "dark fantasy"
                else f"In '{title}', {premise_ref}; a forgotten kingdom's oath still binds {lead_name} and {second_name} to an unfinished reckoning."
            )
            objective = f"Uncover who forged the covenant behind '{title}', trace its broken relics through {loc_deep}, and decide whether to break or claim the pact at {loc_climax}."
            developments = [
                f"At {loc_a}, weathered royal sigils and a cracked oath-stone tied to '{title}' awaken as you approach.",
                f"At {loc_b}, {second_name} reveals that the kingdom fell not to invasion, but to a bargain sealed by blood and memory.",
                f"Inside {loc_deep}, the buried reliquary exposes the true cost of '{title}': someone must release or inherit the crown's debt.",
            ]
            discoveries = [
                f"The sigils at {loc_a} name {lead_name}'s lineage as the pact's sworn warden.",
                f"The reliquary in {loc_deep} proves the curse feeds on unspoken guilt rather than malice.",
            ]
            relationship_line = f"{lead_name} bears the inherited oath while {second_name} fears what breaking the seal will unleash."
            culprit = f"The ancient covenant bound to {lead_name}'s lineage"
            actual_truth = f"'{title}' stems from an ancestral pact forged to shelter survivors inside {setting_name}, trapping {lead_name} until an heir willingly breaks or renews it."
            underlying_cause = f"An old ruler traded memory for sanctuary, leaving {lead_name} to guard the threshold alone."
            motive = "Keep the forgotten realm from collapsing before dawn."
            clues = [
                f"The awakened royal sigil carved at {loc_a}",
                f"{second_name}'s chronicle of the kingdom's final night at {loc_b}",
                f"The unbroken oath-vessel resting inside {loc_deep}",
            ]
            clue_revs = [
                f"The sigil at {loc_a} proves the haunting is an active pact, not a dead ruin.",
                f"The oath-vessel at {loc_deep} reveals {lead_name} has been paying the pact's toll in secret.",
            ]
            final_rev = f"At {loc_climax}, the myth of '{title}' stands clear: {lead_name}'s ancestors bound the realm to save {second_name}'s kin, and only a chosen release can end the pact."
            consequences = f"Breaking or claiming the covenant reshapes {setting_name}, freeing {lead_name} and {second_name} from centuries of debt."
        elif archetype == "haunted_reckoning":
            conflict = f"In '{title}' ({premise_ref}), an unseen presence stalks {setting_name}, feeding on a buried wrongdoing that {lead_name} refuses to name."
            objective = f"Survive the closing trap of '{title}', uncover what angered the presence, and confront it at {loc_climax}."
            developments = [
                f"At {loc_a}, frozen footprints and a shattered lantern mark where the entity first crossed into {setting_name}.",
                f"At {loc_b}, {second_name} breaks down and confesses a past abandonment connected directly to '{title}'.",
                f"Inside {loc_deep}, a sealed cellar holds the unburied remnant anchoring the entity's wrath.",
            ]
            discoveries = [
                f"The cold marks at {loc_a} follow only those who remember the night of '{title}'.",
                f"The cellar in {loc_deep} proves the entity seeks acknowledgment of a real victim, not random slaughter.",
            ]
            relationship_line = f"Terror drives a wedge between {lead_name}'s denial and {second_name}'s guilt."
            culprit = f"The restless remnant of the wrong behind '{title}'"
            actual_truth = f"The entity in '{title}' returned because {lead_name} and {second_name} left a witness behind during a past crisis at {setting_name}."
            underlying_cause = "Unanswered guilt and a sealed cellar kept the victim's fate hidden for years."
            motive = "Force the survivors to speak the truth and lay the past to rest."
            clues = [
                f"Frost-rimmed handprints along {loc_a}",
                f"{second_name}'s panicked confession at {loc_b}",
                f"The bricked-up cellar door inside {loc_deep}",
            ]
            clue_revs = [
                f"The handprints at {loc_a} target specific names rather than attacking blindly.",
                f"Opening {loc_deep} reveals whose name was struck from the survivor roll.",
            ]
            final_rev = f"The terror of '{title}' is explained: the entity was the forgotten victim of {setting_name}'s past crisis, demanding truth from {lead_name} and {second_name}."
            consequences = f"Honoring the forgotten victim breaks the siege, leaving {lead_name} and {second_name} forever changed by survival."
        elif archetype in ("estranged_reunion", "estranged_secret"):
            conflict = f"In '{title}' ({premise_ref}), years of silence between {lead_name} and {second_name} collide with a choice that can no longer be postponed."
            objective = f"Uncover why {lead_name} and {second_name} drifted apart before '{title}', and decide whether to mend or release the bond at {loc_climax}."
            developments = [
                f"At {loc_a}, an unsent letter and a faded keepsake from '{title}' prove neither forgot the night they parted.",
                f"At {loc_b}, {second_name} reveals the misunderstanding that drove them away from {setting_name}.",
                f"Inside {loc_deep}, a quiet confession strips away pride and forces honest vulnerability.",
            ]
            discoveries = [
                f"The postmarked envelope at {loc_a} was intercepted years ago, never refused.",
                f"The keepsake in {loc_deep} shows {lead_name} waited at {setting_name} every season since.",
            ]
            relationship_line = f"{lead_name} and {second_name} carry bruised affection beneath guarded politeness."
            culprit = "A missed message and years of wounded pride"
            actual_truth = f"In '{title}', {lead_name} never abandoned {second_name}; the farewell letter was lost, leaving both believing the other walked away."
            underlying_cause = "Pride and fear of rejection kept both silent for years."
            motive = f"Protect fragile dignity while hoping the other still cared."
            clues = [
                f"The unopened envelope wedged behind {loc_a}",
                f"{second_name}'s admission of why they left {loc_b}",
                f"The matching keepsake kept inside {loc_deep}",
            ]
            clue_revs = [
                f"The unopened letter at {loc_a} proves the separation began in a misunderstanding.",
                f"The keepsake at {loc_deep} confirms {lead_name}'s loyalty never faded.",
            ]
            final_rev = f"The misunderstanding behind '{title}' clears: the lost letter kept {lead_name} and {second_name} apart, not indifference."
            consequences = f"With old hurt spoken aloud, {lead_name} and {second_name} choose their future honestly at {loc_climax}."
        else:  # uncharted_expedition / moral_reckoning
            conflict = f"In '{title}' ({premise_ref}), competing ambitions and harsh terrain test whether {lead_name} and {second_name} will protect or exploit what awaits at {loc_climax}."
            objective = f"Chart the way through {loc_a} and {loc_deep}, resolve the rivalry over '{title}', and claim or safeguard the final discovery."
            developments = [
                f"At {loc_a}, weathered cairns and torn survey maps reveal a hidden shortcut—and signs of a previous failed party.",
                f"At {loc_b}, {second_name} questions {lead_name}'s real reason for leading the journey into '{title}'.",
                f"Inside {loc_deep}, the expedition reaches the threshold of '{title}', where the true prize demands a moral choice.",
            ]
            discoveries = [
                f"The old survey markers at {loc_a} warn that the path shifts after dusk.",
                f"The chamber in {loc_deep} holds not gold, but a living record of those who came before.",
            ]
            relationship_line = f"{lead_name} chases vindication while {second_name} weighs the safety of the crew."
            culprit = f"{lead_name}'s concealed ambition"
            actual_truth = f"{lead_name} mounted the expedition in '{title}' to recover a lost family testament, not mere fame."
            underlying_cause = "Years of ridicule pushed {lead_name} to risk everything for proof."
            motive = f"Vindicate a tarnished name before {setting_name} is sealed."
            clues = [
                f"The torn survey map at {loc_a}",
                f"{second_name}'s discovery of spare provisions hidden at {loc_b}",
                f"The ancestral crest inside {loc_deep}",
            ]
            clue_revs = [
                f"The map at {loc_a} shows {lead_name} knew this route long before the expedition.",
                f"The crest in {loc_deep} explains why '{title}' mattered personally to {lead_name}.",
            ]
            final_rev = f"At {loc_climax}, '{title}' reveals its true purpose: {lead_name} sought to restore a lost testament rather than plunder {setting_name}."
            consequences = f"Together, {lead_name} and {second_name} decide whether to publish the discovery or protect the sanctuary."

        motivations = [
            f"{lead_name}: Driven to {lead_goal.lower()} while hiding '{lead_secret.lower()}'",
            f"{second_name}: Haunted by {second_fear.lower()} and forced to choose a side in '{title}'",
        ]
        climax_goal = f"At {loc_climax}, confront {lead_name} and {second_name} with the truth of '{title}' ({premise_ref}) and seal the outcome."
        resolution_goal = f"Resolve '{title}' completely, showing what happened, why it mattered, and where {lead_name} and {second_name} stand afterward."
        fates = f"{lead_name} faces the consequence of their choices, while {second_name} steps into a changed future."
        mystery_truth = None
        if mystery_mode:
            mystery_truth = MysteryTruthPlan(
                central_question=f"What actually happened in '{title}' ({premise_ref}), why was it concealed at {setting_name}, and who or what caused it?",
                actual_truth=actual_truth[:500],
                underlying_cause=underlying_cause[:400],
                responsible_character_or_force=culprit[:200],
                motive=motive[:400],
                important_clues=clues,
                clue_revelations=clue_revs,
                final_revelation=final_rev[:500],
                resolution_consequences=consequences[:400],
            )

    return StoryNarrativePlan(
        central_concept=concept[:400],
        main_conflict=conflict[:400],
        protagonist_objective=objective[:300],
        character_motivations=motivations,
        important_relationships=relationship_line[:300] if lang_code == "en" else f"{lead_name} and {second_name} share a strained bond shaped by secrecy and mutual stakes.",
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
        f"{arc['ending_b']} {plan_fates}".strip()
        if narrative_plan is not None
        else arc["ending_b"]
    )
    ending_c_detail = (
        f"{arc['ending_c']} {mystery.central_question}".strip()
        if mystery is not None
        else (
            f"{arc['ending_c']} {plan_fates}".strip()
            if narrative_plan is not None
            else arc["ending_c"]
        )
    )

    def _plan_stage(fallback_stage: str) -> str:
        if phase in ("branch_a", "branch_b", "branch_c", "deep", "outer") and narrative_plan is not None:
            devs = narrative_plan.major_developments or []
            discs = narrative_plan.important_discoveries or []
            stage_map = {
                "branch_a": devs[0] if len(devs) > 0 else "",
                "branch_b": devs[1] if len(devs) > 1 else "",
                "branch_c": discs[0] if len(discs) > 0 else "",
                "deep": devs[2] if len(devs) > 2 else "",
                "outer": discs[-1] if discs else "",
            }
            if stage_map.get(phase):
                return stage_map[phase]
        return fallback_stage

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
            return f"{sub_loc}にて『{title}』の旅路は終わりを告げた。{ending_c_detail}".strip()
        return _plan_stage(_STAGE_PROGRESSION["ja"].get(phase, _STAGE_PROGRESSION["ja"]["branch_a"]))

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
            return f"{sub_loc} में '{title}' की यात्रा समाप्त हुई। {ending_c_detail}".strip()
        return _plan_stage(_STAGE_PROGRESSION["hi"].get(phase, _STAGE_PROGRESSION["hi"]["branch_a"]))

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
            return f"À {sub_loc}, le voyage de « {title} » prend fin. {ending_c_detail}".strip()
        return _plan_stage(_STAGE_PROGRESSION["fr"].get(phase, _STAGE_PROGRESSION["fr"]["branch_a"]))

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
        return f"At {sub_loc}, '{title}' concludes. {ending_c_detail}".strip()
    if phase in ("branch_a", "branch_b", "branch_c", "deep", "outer") and narrative_plan is not None:
        devs = narrative_plan.major_developments or []
        discs = narrative_plan.important_discoveries or []
        plan_stage_map = {
            "branch_a": devs[0] if len(devs) > 0 else "",
            "branch_b": devs[1] if len(devs) > 1 else "",
            "branch_c": discs[0] if len(discs) > 0 else "",
            "deep": devs[2] if len(devs) > 2 else "",
            "outer": discs[-1] if discs else "",
        }
        if plan_stage_map.get(phase):
            stage_text = plan_stage_map[phase]
            if title and title not in stage_text:
                stage_text = f"{stage_text} (Thread: '{title}')"
            return stage_text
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


_ARCHETYPE_CHOICE_EN: dict[str, dict[str, str]] = {
    "missing_vanishing": {
        "investigate": "Inspect the passenger manifest at",
        "counsel": "Question {second} about the disappearance at",
        "survey": "Search the outer tracks near",
        "descend": "Follow the diverted switch toward",
        "lead": "Trace the missing luggage clue to",
        "heart": "Examine the sealed siding at",
        "confront": "Demand the truth about the vanishing at",
    },
    "sabotage_conspiracy": {
        "investigate": "Check the tampered records at",
        "counsel": "Test {second}'s alibi at",
        "survey": "Inspect the cut relay lines at",
        "descend": "Unlock the sealed cabinet in",
        "lead": "Follow the blackmail trail to",
        "heart": "Expose the forged timeline at",
        "confront": "Confront the orchestrator at",
    },
    "haunted_reckoning": {
        "investigate": "Trace the impossible footprints at",
        "counsel": "Press {second} on who boarded at",
        "survey": "Check the frost-rimed threshold at",
        "descend": "Enter the sealed lower passage at",
        "lead": "Follow the echoing footsteps to",
        "heart": "Face the phantom arrival at",
        "confront": "Confront what lingered at",
    },
    "forgotten_myth": {
        "investigate": "Examine the carved oath-stone at",
        "counsel": "Ask {second} about the ancient vow at",
        "survey": "Read the boundary sigils at",
        "descend": "Descend to the buried reliquary at",
        "lead": "Carry the royal crest to",
        "heart": "Step into the oath sanctum at",
        "confront": "Confront the ancient covenant at",
    },
    "estranged_reunion": {
        "investigate": "Read the unsent letter at",
        "counsel": "Speak candidly with {second} at",
        "survey": "Walk the quiet overlook at",
        "descend": "Share the kept memory at",
        "lead": "Follow the unspoken promise to",
        "heart": "Meet honestly at",
        "confront": "Speak the final truth at",
    },
    "uncharted_expedition": {
        "investigate": "Chart the survey markers at",
        "counsel": "Weigh {second}'s warning at",
        "survey": "Scout the outer ridge at",
        "descend": "Cross the narrow pass toward",
        "lead": "Follow the forgotten route to",
        "heart": "Press toward the threshold at",
        "confront": "Claim the expedition's truth at",
    },
}


def _choice_label(
    lang_code: str,
    action_key: str,
    target_loc: str,
    genre: str,
    archetype: str = "",
    second_name: str = "",
) -> str:
    if lang_code == "en":
        arch_key = archetype
        if arch_key == "ancient_pact":
            arch_key = "forgotten_myth"
        elif arch_key == "estranged_secret":
            arch_key = "estranged_reunion"
        elif arch_key == "moral_reckoning":
            arch_key = "sabotage_conspiracy"
        arch_map = _ARCHETYPE_CHOICE_EN.get(arch_key, {})
        if action_key in arch_map:
            verb = arch_map[action_key].format(second=second_name or "your companion")
            return f"{verb} {target_loc}".strip()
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

    repeat_index = int(
        db.query(Story)
        .filter(
            Story.user_id == story.user_id,
            Story.id < story.id,
            Story.title == story.title,
            Story.genre == story.genre,
        )
        .count()
    )

    archetype = _select_story_archetype(
        story.title,
        premise,
        story.genre,
        story.theme or "",
        repeat_index=repeat_index,
    )

    # 1. Seed story- and setting-consistent characters first so scenes can bind character_ids
    existing_chars = list_characters(db, story.id)
    created_chars_count = 0
    if not existing_chars:
        for char_payload in _resolve_cast(
            setting_id,
            setting_name,
            title=story.title,
            premise=premise,
            genre=story.genre,
            theme=story.theme or "",
            archetype=archetype,
            repeat_index=repeat_index,
        ):
            create_character(db, story.id, CharacterCreate(**char_payload))
            created_chars_count += 1
        existing_chars = list_characters(db, story.id)

    char_ids = [c.id for c in existing_chars]
    second_char_name = (
        localize_character_name(existing_chars[1].name, story.story_language)
        if len(existing_chars) > 1
        else ""
    )
    cast_names = ", ".join(
        localize_character_name(c.name, story.story_language) for c in existing_chars
    ) or localize_location_name("The Secluded Sanctuary", story.story_language)

    # 2. Resolve localized sub-locations and graph topology by story.length
    loc_start, loc_a, loc_b, loc_c, loc_deep, loc_climax = _resolve_sublocations(
        setting_id,
        setting_name,
        story.story_language,
        repeat_index=repeat_index,
        archetype=archetype,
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
            theme=story.theme or "",
            archetype=archetype,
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
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre, archetype, second_char_name), {"yugen_meter": 5}, 0),
            ("branch_a", "climax", _choice_label(lang_code, "carry", loc_climax, story.genre, archetype, second_char_name), {"hidden_truth_discovered": True, "yugen_meter": 5}, 0),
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
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre, archetype, second_char_name), {"yugen_meter": 5}, 0),
            ("start", "branch_b", _choice_label(lang_code, "counsel", loc_b, story.genre, archetype, second_char_name), {"yugen_meter": -5}, 1),
            ("start", "branch_c", _choice_label(lang_code, "survey", loc_c, story.genre, archetype, second_char_name), {"yugen_meter": 10}, 2),
            ("branch_a", "deep", _choice_label(lang_code, "descend", loc_deep, story.genre, archetype, second_char_name), {"yugen_meter": 5}, 0),
            ("branch_b", "deep", _choice_label(lang_code, "lead", loc_deep, story.genre, archetype, second_char_name), {"yugen_meter": 0}, 0),
            ("branch_c", "deep", _choice_label(lang_code, "passage", loc_deep, story.genre, archetype, second_char_name), {"yugen_meter": -5}, 0),
            ("deep", "outer", _choice_label(lang_code, "trail", beyond_loc, story.genre, archetype, second_char_name), {"hidden_truth_discovered": True, "yugen_meter": -10}, 0),
            ("deep", "climax", _choice_label(lang_code, "unlock", loc_climax, story.genre, archetype, second_char_name), {"hidden_truth_discovered": True, "yugen_meter": -15}, 1),
            ("outer", "climax", _choice_label(lang_code, "confront", loc_climax, story.genre, archetype, second_char_name), {"yugen_meter": 10}, 0),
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
            ("start", "branch_a", _choice_label(lang_code, "investigate", loc_a, story.genre, archetype, second_char_name), {"yugen_meter": 5}, 0),
            ("start", "branch_b", _choice_label(lang_code, "counsel", loc_b, story.genre, archetype, second_char_name), {"yugen_meter": -5}, 1),
            ("branch_a", "deep", _choice_label(lang_code, "descend", loc_deep, story.genre, archetype, second_char_name), {"yugen_meter": 5}, 0),
            ("branch_b", "deep", _choice_label(lang_code, "lead", loc_deep, story.genre, archetype, second_char_name), {"yugen_meter": 0}, 0),
            ("deep", "climax", _choice_label(lang_code, "heart", loc_climax, story.genre, archetype, second_char_name), {"hidden_truth_discovered": True, "yugen_meter": -10}, 0),
            ("deep", "climax", _choice_label(lang_code, "confront", loc_climax, story.genre, archetype, second_char_name), {"yugen_meter": 10}, 1),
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
