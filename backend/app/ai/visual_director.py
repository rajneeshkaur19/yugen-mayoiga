"""Story-Specific Visual Intelligence & Continuity Director for Yūgen Mayoiga.

Derives a distinct, genre- and setting-appropriate visual identity for each story
without forcing Japanese aesthetics onto unrelated genres, and maintains visual
continuity across story covers, scenes, and character portraits.
"""

from __future__ import annotations

from typing import Optional

_JAPANESE_CUES = (
    "japanese", "japan", "yugen", "yūgen", "mayoiga", "shrine", "torii",
    "engawa", "tatami", "kyoto", "edo", "lantern", "bamboo", "miko",
    "samurai", "onsen", "ryokan",
)


def _has_japanese_context(*parts: Optional[str]) -> bool:
    combined = " ".join(p for p in parts if p).lower()
    return any(cue in combined for cue in _JAPANESE_CUES)


def build_story_visual_identity(
    *,
    genre: Optional[str] = None,
    tone: Optional[str] = None,
    theme: Optional[str] = None,
    season: Optional[str] = None,
    setting_name: Optional[str] = None,
    atmosphere: Optional[str] = None,
    premise: Optional[str] = None,
    title: Optional[str] = None,
) -> dict[str, str]:
    """Build a coherent visual identity dictionary tailored to a story's creative brief."""
    g = (genre or "").strip().lower()
    is_jp = _has_japanese_context(genre, theme, setting_name, atmosphere, premise, title)

    if any(k in g for k in ("sci-fi", "science fiction", "cyberpunk", "space")):
        style_direction = (
            "Cinematic science-fiction concept art, sleek obsidian and brushed-alloy architecture, "
            "subtle holographic instrumentation, volumetric starlight and atmospheric haze"
        )
        palette = "deep slate blacks, cold cyan starlight, muted amber console glow"
        motifs = "orbital glass, metallic bulkheads, distant nebulae, geometric corridors"
    elif "horror" in g or "gothic" in g:
        if is_jp:
            style_direction = (
                "Atmospheric Japanese gothic mystery concept art, weathered cedar shrines, "
                "chiaroscuro lantern light, creeping mist, and unsettling architectural stillness"
            )
            palette = "deep indigo shadows, warm amber lantern glow, cold silver moonlight"
            motifs = "mossy stone steps, weathered wood, paper screens, drifting fog"
        else:
            style_direction = (
                "Cinematic gothic horror concept art, weathered stone manor architecture, "
                "wrought-iron details, dramatic chiaroscuro candlelight, and creeping mist"
            )
            palette = "charcoal blacks, cold moonlight silver, dim tallow-candle amber, muted crimson"
            motifs = "arched stone corridors, ironwork gates, rain-streaked glass, shadows"
    elif "historical" in g:
        style_direction = (
            "Period-authentic historical concept art, tactile masonry and timber craftsmanship, "
            "naturalistic directional lighting, and grounded atmospheric realism"
        )
        palette = "warm earth tones, aged bronze, slate shadows, soft natural twilight"
        motifs = "period architecture, handwritten manuscripts, weathered stone, oil lamps"
    elif "romance" in g:
        style_direction = (
            "Evocative cinematic romance concept art, intimate architectural framing, "
            "soft twilight and warm lantern/candle illumination, poetic atmospheric depth"
        )
        palette = "warm rose-amber glow, deep dusk indigo, soft silver highlights"
        motifs = "moonlit balconies, quiet rain-washed courtyards, warm hearth light"
    elif "adventure" in g or "fantasy" in g:
        if is_jp:
            style_direction = (
                "Epic dark-fantasy Japanese concept art, ancient mountain sanctuaries, "
                "torii thresholds in mist, and atmospheric folklore architecture"
            )
            palette = "emerald pine shadows, amber shrine glow, silver-blue mist"
            motifs = "ancient cedar groves, stone lanterns, mountain bridges, mist"
        else:
            style_direction = (
                "Cinematic dark-fantasy adventure concept art, sweeping ancient ruins, "
                "weathered stone monoliths, misty mountain passes, and dramatic environmental scale"
            )
            palette = "deep slate blue, moss emerald, warm torchlight gold, silver mist"
            motifs = "ancient ruins, carved archways, winding trails, dramatic skies"
    else:
        if is_jp:
            style_direction = (
                "Japanese psychological mystery concept art, dark atmospheric nocturnal setting, "
                "dramatic directional lighting, warm amber lantern glow, and subtle mist"
            )
            palette = "deep rich blacks, warm amber lantern glow, cold silver moonlight"
            motifs = "weathered timber, stone lanterns, mist-veiled thresholds"
        else:
            style_direction = (
                "Cinematic atmospheric mystery concept art, moody architectural interiors, "
                "rain-slicked stone, symbolic clues, and dramatic directional lighting"
            )
            palette = "deep midnight slate, warm amber desk-lamp glow, cold silver moonlight"
            motifs = "locked doors, shadowed studies, rain-streaked windows, antique keys"

    extras = []
    if tone:
        extras.append(f"tone: {tone}")
    if season:
        extras.append(f"season: {season}")
    if atmosphere:
        extras.append(f"atmosphere: {atmosphere}")

    return {
        "style_direction": style_direction,
        "palette": palette,
        "motifs": motifs,
        "mood_notes": ", ".join(extras) if extras else "mysterious and atmospheric",
        "avoid": "NO text, NO watermarks, NO stock-photo look, NO anime-girl clichés, NO duplicate faces",
    }


def build_cover_visual_prompt(
    *,
    title: str,
    genre: Optional[str] = None,
    theme: Optional[str] = None,
    tone: Optional[str] = None,
    season: Optional[str] = None,
    setting_name: Optional[str] = None,
    setting_description: Optional[str] = None,
    atmosphere: Optional[str] = None,
    premise: Optional[str] = None,
    visual_details: Optional[str] = None,
) -> str:
    """Construct a story-specific cover artwork prompt respecting genre and setting."""
    identity = build_story_visual_identity(
        genre=genre,
        tone=tone,
        theme=theme,
        season=season,
        setting_name=setting_name,
        atmosphere=atmosphere,
        premise=premise,
        title=title,
    )
    parts = [f"A masterwork cinematic book/story cover illustration for '{title}'."]
    if setting_name:
        parts.append(f"Primary setting: {setting_name}.")
    if setting_description:
        parts.append(f"Environment: {setting_description[:240]}.")
    if premise:
        parts.append(f"Core premise mood: {premise[:200]}.")
    elif theme:
        parts.append(f"Theme: {theme[:160]}.")
    if visual_details:
        parts.append(f"Key visual motifs: {visual_details[:200]}.")

    parts.append(
        f"Style: {identity['style_direction']}. "
        f"Palette: {identity['palette']}. "
        f"Visual elements: {identity['motifs']}. "
        f"Atmospheric notes: {identity['mood_notes']}. "
        f"Vertical 3:4 cover composition, strong environmental storytelling, {identity['avoid']}."
    )
    return " ".join(parts)
