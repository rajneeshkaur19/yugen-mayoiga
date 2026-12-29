"""State and story action API endpoints."""

import threading
import time
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.action_interpreter import ActionInterpreter
from backend.app.ai.action_validator import execute_ai_mediated_action
from backend.app.ai.choice_generator import DynamicChoiceGenerator
from backend.app.ai.consistency_checker import ConsistencyChecker
from backend.app.ai.context_builder import StoryContextBuilder
from backend.app.ai.exceptions import (
    AIConfigurationError,
    AINarrativeError,
    AIProviderError,
    AIRateLimitError,
    AITimeoutError,
)
from backend.app.ai.narrative_generator import (
    NarrativeGenerator,
    build_deterministic_fallback_narrative,
)
from backend.app.ai.schemas import (
    AIActionExecutionResponse,
    AIStoryActionRequest,
    ActionInterpretationResult,
    ChoiceGenerationStatus,
    ChoiceRiskLevel,
    DynamicChoice,
    DynamicChoiceSet,
    NarrativeGenerationRequest,
    NarrativeResponseEnvelope,
    PlayerInputContext,
)
from backend.app.api.auth import get_current_user, get_db
from backend.app.models.user import User
from backend.app.models.scene import Scene
from backend.app.schemas.state import (
    StoryActionRequest,
    StoryActionResponse,
    StoryStateRead,
    StoryUndoResponse,
    YugenMeterRead,
)
from backend.app.core.timing import logger, pipeline_timer
from backend.app.services.action_pipeline import process_story_action, undo_last_action
from backend.app.services.choice_service import list_choices
from backend.app.services.scene_service import get_scene, sync_scene_characters
from backend.app.services.state_service import (
    get_or_create_story_state,
    get_unified_story_state,
)
from backend.app.services.story_service import get_story
from backend.app.services.world_state_engine import (
    GENERATED_NARRATIVE_SCENES_KEY,
    NARRATIVE_HISTORY_KEY,
    set_world_var,
)

router = APIRouter(prefix="/stories/{story_id}", tags=["Story State & Action Engine"])


def _require_user_story(story_id: int, user: User, db: Session):
    story = get_story(db, story_id, user.id)
    if story is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Story not found",
        )
    return story


@router.get("/state", response_model=StoryStateRead)
def get_story_runtime_state(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve full runtime narrative state (visible emotions, world state, relationships, turn, Yūgen Meter)."""
    _require_user_story(story_id, current_user, db)
    unified = get_unified_story_state(db, story_id, include_hidden=False)
    return unified


@router.post("/choice", response_model=StoryActionResponse)
def submit_story_choice(
    story_id: int,
    action_data: StoryActionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Execute a story button choice or action through the integrated deterministic pipeline."""
    _require_user_story(story_id, current_user, db)
    try:
        res = process_story_action(
            db=db,
            user_id=current_user.id,
            story_id=story_id,
            choice_id=action_data.choice_id,
            free_text=action_data.free_text,
            active_character_id=action_data.character_id,
        )
        _invalidate_story_choice_cache(story_id)
        return res
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )


@router.post("/action", response_model=StoryActionResponse)
def submit_story_action(
    story_id: int,
    action_data: StoryActionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Execute a story free-text action or choice through the integrated pipeline."""
    return submit_story_choice(story_id, action_data, db, current_user)


@router.post("/undo", response_model=StoryUndoResponse)
def undo_story_action(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Revert the latest reversible story action and restore the previous state snapshot."""
    _require_user_story(story_id, current_user, db)
    try:
        res = undo_last_action(
            db=db,
            user_id=current_user.id,
            story_id=story_id,
        )
        _invalidate_story_choice_cache(story_id)
        return res
    except ValueError as exc:
        detail = str(exc)
        status_code = (
            status.HTTP_409_CONFLICT
            if "Nothing to undo" in detail
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(
            status_code=status_code,
            detail=detail,
        ) from exc


@router.get("/yugen-meter", response_model=YugenMeterRead)
def get_story_yugen_meter(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve current Yūgen Meter value (0-100) reflecting unresolved mystery."""
    _require_user_story(story_id, current_user, db)
    state = get_or_create_story_state(db, story_id)
    val = state.yugen_meter

    if val >= 75:
        desc = "Deep obscurity; profound mysteries linger unrevealed."
    elif val >= 40:
        desc = "Veiled truth; clues have begun to surface."
    else:
        desc = "Clarity dawns; the core mystery has been largely unveiled."

    return {
        "story_id": story_id,
        "yugen_meter": val,
        "mystery_description": desc,
    }


# In-memory scene choice cache to prevent unnecessary duplicate AI calls when scene has not changed
# Keys supported: (story_id, scene_id, turn_number)
_SCENE_CHOICE_CACHE: dict[tuple, DynamicChoiceSet] = {}
_SCENE_CHOICE_CACHE_TS: dict[tuple, float] = {}
_SCENE_CHOICE_CACHE_LOCK = threading.Lock()
_SCENE_CHOICE_CACHE_TTL = 300.0
_SCENE_CHOICE_CACHE_MAX = 256
_INFLIGHT_CHOICE_LOCKS: dict[tuple, threading.Lock] = {}
_INFLIGHT_GUARD = threading.Lock()


def _invalidate_story_choice_cache(story_id: int) -> None:
    with _SCENE_CHOICE_CACHE_LOCK:
        for k in [k for k in _SCENE_CHOICE_CACHE if k[0] == story_id]:
            _SCENE_CHOICE_CACHE.pop(k, None)
            _SCENE_CHOICE_CACHE_TS.pop(k, None)


def _get_cached_choices(key: tuple) -> Optional[DynamicChoiceSet]:
    now = time.monotonic()
    with _SCENE_CHOICE_CACHE_LOCK:
        cached = _SCENE_CHOICE_CACHE.get(key)
        ts = _SCENE_CHOICE_CACHE_TS.get(key, 0.0)
        if cached is not None and (now - ts) < _SCENE_CHOICE_CACHE_TTL:
            return cached
        if cached is not None:
            _SCENE_CHOICE_CACHE.pop(key, None)
            _SCENE_CHOICE_CACHE_TS.pop(key, None)
        return None


def _store_cached_choices(story_id: int, turn_num: int, key: tuple, value: DynamicChoiceSet) -> None:
    with _SCENE_CHOICE_CACHE_LOCK:
        _SCENE_CHOICE_CACHE[key] = value
        _SCENE_CHOICE_CACHE_TS[key] = time.monotonic()
        stale_keys = [
            k for k in list(_SCENE_CHOICE_CACHE.keys())
            if k[0] == story_id and len(k) > 2 and k[2] < turn_num
        ]
        for sk in stale_keys:
            _SCENE_CHOICE_CACHE.pop(sk, None)
            _SCENE_CHOICE_CACHE_TS.pop(sk, None)
        while len(_SCENE_CHOICE_CACHE) > _SCENE_CHOICE_CACHE_MAX:
            oldest = next(iter(_SCENE_CHOICE_CACHE))
            _SCENE_CHOICE_CACHE.pop(oldest, None)
            _SCENE_CHOICE_CACHE_TS.pop(oldest, None)


def _get_inflight_choice_lock(key: tuple) -> threading.Lock:
    with _INFLIGHT_GUARD:
        if key not in _INFLIGHT_CHOICE_LOCKS:
            if len(_INFLIGHT_CHOICE_LOCKS) > 512:
                _INFLIGHT_CHOICE_LOCKS.clear()
            _INFLIGHT_CHOICE_LOCKS[key] = threading.Lock()
        return _INFLIGHT_CHOICE_LOCKS[key]


@router.get("/dynamic-choices", response_model=DynamicChoiceSet)
def get_dynamic_choices(
    story_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate context-aware dynamic AI choices for the story's current scene."""
    _require_user_story(story_id, current_user, db)
    with pipeline_timer("Dynamic Choice Retrieval Endpoint", {"story_id": story_id}) as endpoint_timer:
        story_state = get_or_create_story_state(db, story_id, commit=True)
        turn_num = story_state.turn_number if story_state else 1
        current_scene_id = story_state.current_scene_id or 0
        endpoint_timer["scene_id"] = current_scene_id
        endpoint_timer["turn"] = turn_num

        turn_cache_key = (story_id, current_scene_id, turn_num)
        cached = _get_cached_choices(turn_cache_key)
        if cached is not None and cached.generation_status == "success" and cached.choices:
            endpoint_timer["cached"] = True
            endpoint_timer["choices_count"] = len(cached.choices)
            return cached

        with _get_inflight_choice_lock(turn_cache_key):
            # Re-check cache after acquiring single-flight lock
            cached = _get_cached_choices(turn_cache_key)
            if cached is not None and cached.generation_status == "success" and cached.choices:
                endpoint_timer["cached"] = True
                endpoint_timer["choices_count"] = len(cached.choices)
                return cached

            # Check if current scene is an ending scene (no choices required)
            context_builder = StoryContextBuilder(db)
            context = context_builder.build(story_id=story_id, memory_limit=2, history_limit=2)

            if context.current_scene and context.current_scene.is_ending:
                empty_set = DynamicChoiceSet(
                    choices=[],
                    generation_status="success",
                    generation_metadata={"reason": "Ending scene reached; no emergent paths."},
                )
                _store_cached_choices(story_id, turn_num, turn_cache_key, empty_set)
                endpoint_timer["ending_scene"] = True
                return empty_set

            # Fetch existing deterministic choices to prevent duplicate suggestions
            active_scene_id = context.current_scene.id if context.current_scene else current_scene_id
            existing_choices = list_choices(db, story_id=story_id, scene_id=active_scene_id)
            existing_texts = [c.choice_text for c in existing_choices]

            generator = DynamicChoiceGenerator()
            result = generator.generate_choices(
                context=context,
                existing_choices=existing_texts,
                max_choices=3,
            )
            if result.generation_status != ChoiceGenerationStatus.SUCCESS or not result.choices:
                loc = context.current_scene.location if context.current_scene else "surroundings"
                lang = (context.story_language or "English").strip()
                localized_endpoint_fallbacks = {
                    "English": (
                        f"Examine the {loc} closely for obscured markings or subtle clues.",
                        "Pause in the stillness and listen for distant echoes in the mist.",
                    ),
                    "Japanese": (
                        f"{loc}の周囲を注意深く調べ、隠された印や手がかりを探す。",
                        "静寂の中で立ち止まり、霧の向こうから響く音に耳を澄ます。",
                    ),
                    "Hindi": (
                        f"{loc} के आसपास छिपे निशानों या सूक्ष्म संकेतों के लिए ध्यानपूर्वक जाँच करें।",
                        "शांति में रुकें और कोहरे में दूर से आती गूँज को सुनें।",
                    ),
                    "French": (
                        f"Examiner attentivement {loc} à la recherche d'indices ou de marques dissimulées.",
                        "S'arrêter dans le silence et écouter les échos lointains dans la brume.",
                    ),
                }
                if lang not in localized_endpoint_fallbacks:
                    return DynamicChoiceSet(
                        choices=[],
                        generation_status=ChoiceGenerationStatus.FAILED,
                        generation_metadata={
                            "error": (
                                f"Dynamic choice generation failed and no fallback is available "
                                f"for unsupported language '{lang}'."
                            ),
                            "requested_language": lang,
                        },
                    )

                fb_text_1, fb_text_2 = localized_endpoint_fallbacks[lang]
                fallback_choices = [
                    DynamicChoice(
                        choice_id="emergent_fb_1",
                        choice_text=fb_text_1[:200],
                        action_intent="inspect",
                        target=loc,
                        approach="cautiously",
                        risk_level=ChoiceRiskLevel.LOW,
                        choice_type="emergent_fallback",
                        requires_validation=True,
                        scene_id=active_scene_id,
                    ),
                    DynamicChoice(
                        choice_id="emergent_fb_2",
                        choice_text=fb_text_2[:200],
                        action_intent="listen",
                        target="mist",
                        approach="quietly",
                        risk_level=ChoiceRiskLevel.LOW,
                        choice_type="emergent_fallback",
                        requires_validation=True,
                        scene_id=active_scene_id,
                    ),
                ]
                result = DynamicChoiceSet(
                    choices=fallback_choices,
                    generation_status=ChoiceGenerationStatus.SUCCESS,
                    generation_metadata={
                        "fallback": True,
                        "reason": result.generation_metadata.get("error", "AI service fallback active"),
                    },
                )

            if result.generation_status == ChoiceGenerationStatus.SUCCESS and result.choices:
                _store_cached_choices(story_id, turn_num, turn_cache_key, result)

            endpoint_timer["cached"] = False
            endpoint_timer["choices_count"] = len(result.choices)
            return result


@router.post("/interpret-action", response_model=ActionInterpretationResult)
def interpret_player_action(
    story_id: int,
    action_data: StoryActionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Interpret natural-language player input into structured semantic intent without executing state changes."""
    _require_user_story(story_id, current_user, db)
    if not action_data.free_text or not action_data.free_text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="free_text is required for action interpretation.",
        )

    context_builder = StoryContextBuilder(db)
    context = context_builder.build(story_id=story_id)

    interpreter = ActionInterpreter()
    return interpreter.interpret(
        context=context,
        player_text=action_data.free_text.strip(),
    )


@router.post("/ai-action", response_model=AIActionExecutionResponse)
def submit_ai_story_action(
    story_id: int,
    action_data: AIStoryActionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Execute a free-text action or dynamic choice with AI interpretation and deterministic validation."""
    _require_user_story(story_id, current_user, db)
    try:
        res = execute_ai_mediated_action(
            db=db,
            user_id=current_user.id,
            story_id=story_id,
            action_request=action_data,
        )
        if res.status == "executed":
            _invalidate_story_choice_cache(story_id)
        return res
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )


@router.post("/generate-narrative", response_model=NarrativeResponseEnvelope)
def generate_story_narrative(
    story_id: int,
    request_data: Optional[NarrativeGenerationRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate an AI narrative continuation and consistency check for the current story state."""
    _require_user_story(story_id, current_user, db)
    with pipeline_timer("Narrative Endpoint Request", {"story_id": story_id}) as req_timer:
        get_or_create_story_state(db, story_id, commit=True)

        player_input = None
        if request_data:
            player_input = PlayerInputContext(
                choice_text=request_data.choice_text,
                free_text=request_data.free_text,
            )

        context_builder = StoryContextBuilder(db)
        context = context_builder.build(
            story_id=story_id,
            player_input=player_input,
            memory_limit=2,
            history_limit=2,
        )

        generator = NarrativeGenerator()
        is_fallback = False
        generation_source = "ai"
        fallback_error_message: Optional[str] = None
        try:
            narrative_result = generator.generate_narrative(context)
            req_timer["status"] = "success"
        except (AIConfigurationError, AITimeoutError, AIRateLimitError, AIProviderError, AINarrativeError) as exc:
            logger.warning(
                "[TIMING] AI narrative generation unavailable for story %s; using deterministic fallback: %s",
                story_id,
                exc,
            )
            req_timer["status"] = "fallback"
            req_timer["error"] = str(exc)
            narrative_result = build_deterministic_fallback_narrative(context, reason=str(exc))
            is_fallback = True
            generation_source = "deterministic_fallback"
            fallback_error_message = f"AI providers unavailable; deterministic fallback used: {exc}"
        except Exception as exc:
            req_timer["status"] = "failed"
            req_timer["error"] = str(exc)
            return NarrativeResponseEnvelope(
                status="failed",
                narrative=None,
                consistency=None,
                error_message=f"Narrative generation failed: {exc}",
            )

        if context.current_scene is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot persist a narrative without a current scene.",
            )

        scene = db.scalar(
            select(Scene).where(
                Scene.id == context.current_scene.id,
                Scene.story_id == story_id,
            )
        )
        if scene is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The current scene no longer exists.",
            )

        generated_scene_ids = set(context.generated_scene_ids)
        if is_fallback:
            # Never overwrite richer initialized scene content with deterministic fallback prose.
            if scene.id in generated_scene_ids and narrative_result.narrative_text:
                scene.content = f"{scene.content.rstrip()}\n\n{narrative_result.narrative_text}"
        elif scene.id in generated_scene_ids:
            scene.content = f"{scene.content.rstrip()}\n\n{narrative_result.narrative_text}"
        else:
            scene.content = narrative_result.narrative_text
            if narrative_result.scene_location:
                scene.location = narrative_result.scene_location
            elif context.story_generation_brief:
                scene.location = context.story_generation_brief.setting_name

        if not is_fallback and narrative_result.scene_mood:
            scene.mood = narrative_result.scene_mood
        if not is_fallback:
            generated_scene_ids.add(scene.id)
        narrative_beats = [
            beat.model_dump()
            for beat in context.established_narrative
        ]
        narrative_beats.append(
            {
                "scene_number": scene.scene_number,
                "turn_number": context.runtime.turn_number,
                "location": scene.location,
                "summary": (
                    narrative_result.passage_summary
                    or narrative_result.narrative_text[:400]
                ),
            }
        )
        try:
            sync_scene_characters(
                db=db,
                story_id=story_id,
                scene_id=scene.id,
                character_ids=narrative_result.present_character_ids,
                presence="present",
                commit=False,
            )
            set_world_var(
                db,
                story_id,
                GENERATED_NARRATIVE_SCENES_KEY,
                sorted(generated_scene_ids),
            )
            set_world_var(
                db,
                story_id,
                NARRATIVE_HISTORY_KEY,
                narrative_beats[-24:],
            )
            db.commit()
            scene = get_scene(db, story_id, scene.id) or scene
        except ValueError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except Exception:
            db.rollback()
            raise

        # Advisory consistency check (deterministic to conserve API quota per requirement 8)
        checker = ConsistencyChecker(skip_ai_check=True)
        consistency_report = None
        try:
            consistency_report = checker.check(context, narrative_result)
        except Exception:
            pass

        return NarrativeResponseEnvelope(
            status="success",
            narrative=narrative_result,
            scene=scene,
            consistency=consistency_report,
            error_message=fallback_error_message,
            is_fallback=is_fallback,
            generation_source=generation_source,
        )


