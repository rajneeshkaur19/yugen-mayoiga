"""Prompt templates and builders for Yūgen Mayoiga narrative generation.

Separates system instructions, story context serialization, player input formatting,
and output constraints into modular, clean sections.
"""

from __future__ import annotations

import json
from typing import Optional

from backend.app.ai.language_guard import (
    extract_continuity_anchor,
    language_script_directive,
    localize_character_name,
    localize_location_name,
)
from backend.app.ai.narrative_director import format_adaptive_direction_block
from backend.app.ai.schemas import StoryAIContext

# ---------------------------------------------------------------------------
# System instruction
# ---------------------------------------------------------------------------

SYSTEM_INSTRUCTION = """You are the interactive narrator for Yūgen Mayoiga. Write evocative, cohesive prose that strictly honors the player's entered title, selected genre, premise, setting, atmosphere, suspense level, season, language, established character psychology, and player agency. Make the entered title the central organizing concept of the plot, conflict, mystery, and resolution—never substitute a generic plot or ignore the title. Never force a different genre, invent player actions, force endings, or reference game mechanics. Strictly preserve established scene details, object locations, and character presence; only attribute dialogue to established characters present in the scene, never to inanimate objects, places, or absent characters. Treat ungenerated scene scaffolds as structural placeholders, not story canon. Weave established memories and consequences naturally.

Respond ONLY with a valid JSON object:
{"narrative_text":"2-4 paragraph prose continuation","scene_title":"brief title or null","scene_location":"short place name in the selected setting or null","scene_mood":"mood tag or null","passage_summary":"1-2 sentence synopsis","dialogue":[{"character_name":"...","dialogue":"..."}],"present_character_ids":[]}
Return ONLY the JSON. No markdown, no extra text."""

_GENRE_DIRECTIONS = {
    "mystery": "Make the central question and clues drive the scene; reveal information through evidence and inference.",
    "psychological thriller": "Make uncertainty, perception, trust, and character pressure drive the scene; escalate unease through consequential details.",
    "dark fantasy": "Make the setting's supernatural rules, folklore, and meaningful costs drive the scene.",
    "horror": "Build dread through vulnerability, uncertainty, and escalating threat rather than relying on generic shocks.",
    "romance": "Center emotional intimacy, conflicting needs, and consequential relationship choices.",
    "adventure": "Center exploration, discovery, obstacles, and forward movement into the unknown.",
}

_SUSPENSE_PACING = {
    "low": "Keep pacing unhurried; favor discovery, wonder, and low-stakes curiosity over threat.",
    "medium": "Use measured escalation with intermittent uncertainty and room for character reflection.",
    "high": "Tighten pacing through immediate uncertainty, escalating stakes, and shorter moments of relief.",
}

_LENGTH_SCOPE = {
    "short": (
        "Deliver a complete, self-contained arc (clear situation & conflict -> concrete discovery -> "
        "decisive climax -> understandable resolution). Prioritize clear cause-and-effect and character "
        "motives over vague atmospheric filler."
    ),
    "medium": "Develop the central conflict in stages, allowing clues and character choices to accumulate.",
    "long": "Allow layered motives, secondary revelations, and slower consequences to build across the journey.",
}


# ---------------------------------------------------------------------------
# Prompt builder function
# ---------------------------------------------------------------------------


def resolve_ending_outcome(context: StoryAIContext) -> str:
    """Resolve the reader's ending decision: 'discover', 'hide', or 'unfinished'."""
    hv = context.runtime.hidden_variables or {}
    if hv.get("sanctuary_bound"):
        return "hide"
    if hv.get("journey_concluded"):
        return "unfinished"
    if hv.get("truth_unveiled"):
        return "discover"

    pi = context.player_input
    action_low = (
        ((pi.choice_text or "") + " " + (pi.free_text or "")).strip().lower()
        if pi is not None
        else ""
    )
    if any(
        kw in action_low
        for kw in (
            "seal", "hide", "keep", "secret", "protect", "illusion", "embrace", "covenant",
            "बंद", "छिपा", "स्वीकार", "封印", "受け入れ", "留ま", "sceller", "céder", "accepter", "garder",
        )
    ):
        return "hide"
    if any(
        kw in action_low
        for kw in (
            "walk away", "partial", "flee", "leave", "unbound", "return", "depart",
            "अधूरे", "लौट", "भाग", "立ち去", "逃げ", "不完全", "partir", "fuir", "quitter", "partiel",
        )
    ):
        return "unfinished"
    return "discover"


def _format_world_state_constraints(world_state: dict) -> str:
    """Format world-state variables into explicit authoritative constraints, highlighting false booleans."""
    if not world_state:
        return "No external environmental changes recorded."
    lines: list[str] = []
    for key, val in sorted(world_state.items()):
        if isinstance(val, bool):
            if val is False:
                lines.append(
                    f"- {key} = false (MUST NOT be depicted as true, active, lit, open, or operating; "
                    "do not attribute light, sound, or active behavior to it)"
                )
            else:
                lines.append(f"- {key} = true (established active/present state)")
        else:
            lines.append(f"- {key} = {json.dumps(val, ensure_ascii=False)}")
    return "\n".join(lines)


def build_narrative_user_prompt(context: StoryAIContext) -> str:
    """Format a structured StoryAIContext into a rich, comprehensive user prompt."""
    sections: list[str] = []

    runtime = context.runtime
    brief = context.story_generation_brief
    genre_direction = _GENRE_DIRECTIONS.get(
        context.story_genre.strip().lower(),
        "Honor the selected genre's conventions without substituting a default mystery plot.",
    )
    suspense_level = brief.suspense_level if brief else "medium"
    length_scope = _LENGTH_SCOPE.get(
        context.story_length,
        "Scale narrative development to the selected story length.",
    )

    foundation_lines = [
        "=== PLAYER-SELECTED STORY FOUNDATION ===",
        f"Title: {context.story_title}",
        f"Genre: {context.story_genre}",
        f"Genre-specific narrative direction: {genre_direction}",
        f"Theme: {context.story_theme}",
    ]
    if brief and brief.premise:
        foundation_lines.append(f"Premise: {brief.premise}")
    if brief and brief.setting_name:
        foundation_lines.append(f"Primary setting: {brief.setting_name}")
    if brief and brief.setting_description:
        foundation_lines.append(f"Setting and environment: {brief.setting_description}")
    foundation_lines.extend([
        f"Selected atmosphere: {brief.atmosphere if brief and brief.atmosphere else context.story_tone}",
        f"Suspense level: {suspense_level}",
        f"Suspense pacing direction: {_SUSPENSE_PACING[suspense_level]}",
    ])
    if brief and brief.image_description:
        foundation_lines.append(f"Image semantic description: {brief.image_description}")
    if brief and brief.visual_details:
        foundation_lines.append(f"Additional visual details: {brief.visual_details}")
    foundation_lines.extend([
        f"Tone / Mood: {context.story_tone}",
        f"Season: {context.story_season}",
        f"Story length target: {context.story_length} ({length_scope})",
        f"Target Language: {context.story_language}",
        f"Story Status: {context.story_status}",
        (
            f"TITLE & VISUAL ANCHOR: Treat '{context.story_title}' as the central organizing concept "
            "driving the plot, conflict, character motives, and final resolution. Use the selected "
            "image/setting as the opening atmospheric anchor, and allow the story to expand naturally "
            "to broader locations and events when the title and player choices call for it."
        ),
    ])
    if (context.story_language or "English").strip() != "English":
        foundation_lines.append(
            f"LANGUAGE PURITY: Write ALL narrative prose, environment descriptions, scene_mood, "
            f"passage_summary, and dialogue exclusively in {context.story_language}. "
            "Translate any English metadata (genre, season, setting description) naturally; "
            "never mix English sentences into the output."
        )
    sections.append("\n".join(foundation_lines))

    plan = brief.narrative_plan if brief else None
    if plan is not None:
        is_ending = bool(context.current_scene and context.current_scene.is_ending)
        plan_lines = [
            "=== PERSISTENT STORY PLAN ===",
            f"Central concept: {plan.central_concept}",
            f"Main conflict: {plan.main_conflict}",
            f"Protagonist objective: {plan.protagonist_objective}",
        ]
        if plan.character_motivations:
            plan_lines.append("Character motivations: " + " | ".join(plan.character_motivations))
        if plan.important_relationships:
            plan_lines.append(f"Key relationships: {plan.important_relationships}")
        if plan.major_developments:
            plan_lines.append("Planned developments: " + " -> ".join(plan.major_developments))
        plan_lines.append(f"Climax goal: {plan.climax_goal}")
        plan_lines.append(f"Resolution goal: {plan.resolution_goal}")
        if plan.character_fates and is_ending:
            plan_lines.append(f"Character fates to resolve: {plan.character_fates}")
        if plan.mystery_truth is not None:
            mt = plan.mystery_truth
            plan_lines.append(f"Mystery central question: {mt.central_question}")
            if mt.important_clues:
                plan_lines.append("Key clues: " + "; ".join(mt.important_clues))
            if is_ending:
                ending_outcome = resolve_ending_outcome(context)
                if ending_outcome == "hide":
                    plan_lines.extend([
                        "ENDING OUTCOME — KEEP SECRET HIDDEN (MANDATORY):",
                        "- The player chose to seal, protect, or keep the secret hidden.",
                        "- NEVER reveal the underlying truth, culprit, or complete explanation in narrative_text, dialogue, or passage_summary.",
                        "- Show characters concealing, sealing, or protecting evidence and the emotional cost of preserving the silence.",
                    ])
                elif ending_outcome == "unfinished":
                    plan_lines.extend([
                        "ENDING OUTCOME — LEAVE MYSTERY UNFINISHED (MANDATORY):",
                        "- The player chose to walk away with only partial answers.",
                        "- NEVER disclose the complete underlying truth or culprit.",
                        "- End intentionally with an unresolved clue, lingering question, and the consequence of departing without closure.",
                    ])
                else:
                    plan_lines.extend([
                        "ENDING OUTCOME — DISCOVER THE TRUTH (MANDATORY):",
                        f"- What actually happened: {mt.actual_truth}",
                        f"- Underlying cause: {mt.underlying_cause}",
                        f"- Responsible character/force: {mt.responsible_character_or_force}",
                        f"- Motive: {mt.motive}",
                        f"- Final revelation: {mt.final_revelation}",
                        f"- Consequences: {mt.resolution_consequences}",
                    ])
            elif runtime.turn_number == 0:
                plan_lines.append(
                    "OPENING PACING RULE: Hook the reader with the central question and tension, "
                    "but DO NOT reveal the final truth or culprit in the opening scene."
                )
            elif mt.clue_revelations:
                plan_lines.append("Progressive deductions: " + "; ".join(mt.clue_revelations))
        sections.append("\n".join(plan_lines))

    # 2. Runtime & World State
    world_constraints_str = _format_world_state_constraints(runtime.world_state)
    hidden_vars_str = (
        json.dumps(runtime.hidden_variables, ensure_ascii=False)
        if runtime.hidden_variables
        else "None"
    )
    sections.append(
        "=== RUNTIME & ATMOSPHERIC ENVIRONMENT ===\n"
        f"Turn Number: {runtime.turn_number}\n"
        f"Yūgen Meter (Mystery/Eerie Depth 0-100): {runtime.yugen_meter}\n"
        "STRICT WORLD-STATE CONSTRAINTS (authoritative canon — never contradict or invent ungrounded activity for false states):\n"
        f"{world_constraints_str}\n"
        f"Environment Variables: {hidden_vars_str}"
    )

    generated_scene_ids = set(context.generated_scene_ids)
    allow_untracked_scene_content = context.story_generation_brief is None and not generated_scene_ids

    if context.established_narrative:
        beat_lines = [
            f"- Turn {beat.turn_number}, Scene {beat.scene_number} ({beat.location}): {beat.summary}"
            for beat in context.established_narrative[-6:]
        ]
        sections.append(
            "=== PERSISTED NARRATIVE BEATS — CONTINUITY CANON ===\n"
            "Treat these previously generated events and revelations as established facts. "
            "Do not contradict, erase, or restart them.\n"
            + "\n".join(beat_lines)
        )

    if context.previous_scene:
        psc = context.previous_scene
        psc_loc = localize_location_name(psc.location, context.story_language)
        if psc.id in generated_scene_ids or (allow_untracked_scene_content and psc.content):
            prev_snippet = psc.content[-600:]
            anchor = extract_continuity_anchor(psc.content)
            anchor_line = f"\nClosing moment / unresolved thread to continue directly from: {anchor}" if anchor else ""
            sections.append(
                "=== ESTABLISHED PRECEDING SCENE ===\n"
                f"Previous Location: {psc_loc} (Scene #{psc.scene_number})\n"
                f"Preceding Atmosphere: {psc.mood}\n"
                f"Previously established narrative (continue seamlessly without restarting):{anchor_line}\n{prev_snippet}"
            )
        else:
            anchor = extract_continuity_anchor(psc.content) if psc.content else ""
            anchor_line = f"\nPrior closing context: {anchor}" if anchor else ""
            sections.append(
                "=== PRECEDING SCENE STRUCTURE ===\n"
                f"Previous Location: {psc_loc} (Scene #{psc.scene_number}){anchor_line}\n"
                "Continue naturally from the player's action leaving that scene without repeating its introduction."
            )

    if context.current_scene:
        sc = context.current_scene
        sc_loc = localize_location_name(sc.location, context.story_language)
        haiku_line = f"\nScene Haiku: {sc.haiku}" if sc.haiku else ""
        if sc.id in generated_scene_ids or (allow_untracked_scene_content and sc.content):
            scene_char_cap = 800 if (context.story_language or "").strip() in ("Hindi", "Japanese") else 1000
            anchor = extract_continuity_anchor(sc.content)
            anchor_line = f"\nClosing moment / unresolved thread to continue directly from: {anchor}" if anchor else ""
            sections.append(
                "=== CURRENT ESTABLISHED SCENE ===\n"
                f"Location: {sc_loc}\n"
                f"Mood: {sc.mood}\n"
                f"Scene Number: {sc.scene_number}{haiku_line}{anchor_line}\n"
                f"Previously generated scene prose (continue, do not restart or repeat earlier descriptions):\n{sc.content[-scene_char_cap:]}"
            )
        else:
            target_loc = localize_location_name(
                brief.setting_name if brief and not sc.location else sc.location,
                context.story_language,
            )
            ending_directive = (
                " FINAL ENDING SCENE: Deliver a complete, conclusive resolution explaining what happened, "
                "how the central conflict ended, what the final decision changed, and the fate of present characters. "
                "Do not leave cliffhangers or say 'the journey continues'."
                if sc.is_ending
                else ""
            )
            sections.append(
                "=== CURRENT UNGENERATED SCENE SLOT ===\n"
                f"Scene Number: {sc.scene_number}\n"
                f"Target setting: {target_loc}{haiku_line}\n"
                "This is an ungenerated structural slot. Ignore its seeded sample location, mood, and prose. "
                "Write a new scene continuing directly from the previous narrative and the player's action."
                f"{ending_directive}"
            )
    else:
        sections.append(
            "=== CURRENT SCENE ===\n"
            "Location: Unknown threshold / beginning\n"
            "Mood: Mysterious"
        )

    # 4. Active Characters & Psychology (capped to 3 max)
    if context.characters:
        char_blocks = []
        for ch in context.characters[:3]:
            emo = ch.emotions
            emo_str = (
                f"Fear:{emo.fear}/100, Anxiety:{emo.anxiety}/100, Anger:{emo.anger}/100, "
                f"Sadness:{emo.sadness}/100, Happiness:{emo.happiness}/100, Trust:{emo.trust}/100"
            )
            traits_str = "Standard"
            if ch.traits:
                tr = ch.traits
                traits_str = (
                    f"Openness:{tr.openness}, Conscientiousness:{tr.conscientiousness}, "
                    f"Extraversion:{tr.extraversion}, Agreeableness:{tr.agreeableness}, Neuroticism:{tr.neuroticism}"
                )
            goals_str = ", ".join(str(g) for g in ch.goals) if ch.goals else "Unknown"
            fears_str = ", ".join(str(f) for f in ch.fears) if ch.fears else "None revealed"
            secrets_str = ", ".join(str(s) for s in ch.secrets) if ch.secrets else "None known"

            presence = getattr(ch, "scene_presence", "may_be_present")
            localized_name = localize_character_name(ch.name, context.story_language)
            display_hint = (
                f" | Display name in {context.story_language}: {localized_name}"
                if localized_name != ch.name
                else ""
            )
            char_blocks.append(
                f"- {ch.name} (ID:{ch.id}, {ch.role}, Age: {ch.age if ch.age is not None else 'Unknown'}, Scene Presence: {presence}{display_hint})\n"
                f"  Background: {ch.background}\n"
                f"  Big-Five Traits: {traits_str}\n"
                f"  Live Emotions: {emo_str}\n"
                f"  Goals: {goals_str}\n"
                f"  Fears: {fears_str}\n"
                f"  Secrets: {secrets_str}"
            )
        sections.append(
            "=== PRESENT CHARACTERS & PSYCHOLOGICAL PROFILES ===\n"
            "Actively ground any character with Scene Presence 'required' or 'present' in the continuation "
            "(preserving their identity naturally without repeating their name in every sentence; use their exact "
            "established name in 'dialogue' when they speak). Do not depict 'absent' characters as physically present.\n"
            + "\n\n".join(char_blocks)
        )
    else:
        sections.append("=== PRESENT CHARACTERS ===\nThe player travels alone.")

    # 5. Character Relationships
    if context.relationships:
        rel_lines = [
            f"- From {r.from_character_name} to {r.to_character_name}: "
            f"Trust: {r.trust}/100, Friendship: {r.friendship}/100, "
            f"Suspicion: {r.suspicion}/100, Fear: {r.fear}/100, Dependency: {r.dependency}/100"
            for r in context.relationships
        ]
        sections.append("=== INTERPERSONAL RELATIONSHIPS ===\n" + "\n".join(rel_lines))

    # 6. Retrieved Relevant Memories (capped to 2 max)
    if context.relevant_memories:
        mem_lines = []
        for m in context.relevant_memories[:2]:
            owner = f"{m.character_name}" if m.character_name else f"Character #{m.character_id}"
            mem_lines.append(
                f"- [Turn {m.created_turn} | {m.type} | Status:{m.status} | Relevance:{m.relevance_score:.2f}] "
                f"({owner}): {m.event}"
            )
        sections.append("=== RELEVANT PAST MEMORIES ===\n" + "\n".join(mem_lines))

    # 7. Recent Narrative History (capped to 2 most recent)
    if context.recent_history:
        hist_lines = []
        for h in context.recent_history[-2:]:
            action_desc = []
            if h.choice_text:
                action_desc.append(f"Chose: '{h.choice_text}'")
            if h.free_text:
                action_desc.append(f"Action: '{h.free_text}'")
            elif h.parsed_action and not h.choice_text:
                action_desc.append(f"(verb: {h.parsed_action})")
            summary = " ".join(action_desc) if action_desc else "Observed scene"
            loc_label = f" at {h.scene_location}" if h.scene_location else f" (Scene #{h.scene_id})"
            hist_lines.append(f"- Turn {h.turn_number}{loc_label}: {summary}")
        sections.append("=== RECENT PLAYER ACTION HISTORY ===\n" + "\n".join(hist_lines))

    # 8. Immediate Player Input (The catalyst for this passage)
    if context.player_input:
        pi = context.player_input
        input_details = []
        if pi.choice_text:
            input_details.append(f"Selected Decision: \"{pi.choice_text}\"")
        if pi.free_text:
            input_details.append(f"Free-form Action / Speech: \"{pi.free_text}\"")
        if pi.parsed_action:
            input_details.append(f"Parsed Action Verb: \"{pi.parsed_action}\"")
        player_action_str = "\n".join(input_details) if input_details else "The player pauses and watches silently."
    else:
        player_action_str = "The player stands still, taking in the scene and listening closely."

    sections.append(format_adaptive_direction_block(context))

    sections.append(
        "=== IMMEDIATE PLAYER ACTION (MANDATORY FIDELITY CONTRACT) ===\n"
        f"{player_action_str}\n\n"
        f"DIRECTIVE: Directly depict the player attempting this exact action and its plausible, "
        f"world-consistent consequences while honoring Genre={context.story_genre}, "
        f"Tone={context.story_tone}, and Theme={context.story_theme}. Never ignore, replace, or "
        "contradict the player's action, and never force guaranteed success when world constraints "
        "or character distrust resist it. Maintain psychological and physical continuity with all "
        "context above. Adapt the concrete details of a predefined choice to the selected setting "
        "when needed, without changing the player's intent. Never restart the premise or return to "
        "an unrelated default sanctuary plot. "
        "Set \"present_character_ids\" ONLY to the integer IDs of established characters who are "
        "physically present in this generated passage (use [] if none are physically present; do NOT "
        "include characters who are only remembered, mentioned, discussed, or in backstory). "
        "PROSE QUALITY & NON-REPETITION: Advance the plot with concrete events, clear character actions, "
        "and understandable cause-and-effect. Never repeat sentences, openings, or descriptions from prior "
        "scenes, and avoid vague poetic filler that communicates no new story event. "
        f"{language_script_directive(context.story_language)} "
        "Keep JSON keys and character names unchanged. Return ONLY a single valid JSON object using "
        'the exact schema keys ("narrative_text", "scene_title", "scene_location", "scene_mood", '
        '"passage_summary", "dialogue", "present_character_ids") — do not use "title" or "mood" as '
        'keys, and always include non-empty "narrative_text".'
    )

    return "\n\n".join(sections)
