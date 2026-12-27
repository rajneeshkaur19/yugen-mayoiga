"""Reproducible AI Accuracy Audit runner for Yūgen Mayoiga (M1).

Evaluates:
1. Live provider availability (Gemini, OpenAI, Ollama/Qwen3).
2. Stratified live Qwen3 (`qwen3:4b-q4_K_M`) evaluation across EN, HI, JA, FR and all 8 categories.
3. Deterministic guardrails (`validate_output_language`, `ConsistencyChecker`, `ActionValidator`, `FallbackRouter`).

Outputs:
- tests/evaluation/ai_accuracy_results.json
- tests/evaluation/ai_accuracy_results.csv

Selected-case runs require explicit output paths to preserve historical results.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import statistics
import sys
import time
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.core import config as _app_config  # noqa: F401 - loads backend/.env
from backend.app.ai.action_interpreter import ActionInterpreter
from backend.app.ai.action_validator import (
    DeterministicActionValidator,
    FORBIDDEN_KEYWORDS,
    PERMITTED_ACTION_VERBS,
)
from backend.app.ai.choice_generator import DynamicChoiceGenerator
from backend.app.ai.consistency_checker import ConsistencyChecker
from backend.app.ai.exceptions import AIProviderError, AIRateLimitError, AITimeoutError
from backend.app.ai.language_guard import validate_output_language
from backend.app.ai.narrative_generator import NarrativeGenerator, _character_name_present
from backend.app.ai.providers import (
    BaseLLMProvider,
    FallbackRouter,
    GeminiProvider,
    OllamaProvider,
    OpenAIProvider,
    ProviderHealthTracker,
)
from backend.app.ai.schemas import (
    CharacterContext,
    CharacterDialogueSnippet,
    CharacterEmotionContext,
    InterpretationStatus,
    InterpretedAction,
    MemoryContext,
    NarrativeGenerationResult,
    PlayerInputContext,
    SceneContext,
    StoryAIContext,
    StoryRuntimeContext,
)
from backend.app.services.image_generation_service import (
    _generate_with_gemini,
    _generate_with_openai,
    generate_story_cover_image,
)

DATASET_PATH = Path(__file__).resolve().parent / "ai_accuracy_dataset.json"
RESULTS_JSON_PATH = Path(__file__).resolve().parent / "ai_accuracy_results.json"
RESULTS_CSV_PATH = Path(__file__).resolve().parent / "ai_accuracy_results.csv"

CATEGORY_WEIGHTS = {
    "narrative_relevance": 0.20,
    "story_continuity": 0.20,
    "action_interpretation": 0.20,
    "dynamic_choices": 0.10,
    "multilingual_fidelity": 0.15,
    "hallucination_resistance": 0.15,
}


def build_story_context(
    seed: dict[str, Any],
    is_ending: bool = False,
    required_characters: set[str] | None = None,
) -> StoryAIContext:
    required_names = {name.strip().casefold() for name in (required_characters or set())}
    character_name = seed["char_name"]
    return StoryAIContext(
        story_id=9001,
        story_title=seed["title"],
        story_genre=seed["genre"],
        story_theme=seed["theme"],
        story_tone=seed["tone"],
        story_season=seed["season"],
        story_length="medium",
        story_status="completed" if is_ending else "in_progress",
        story_language=seed.get("_lang_override") or seed.get("language") or "English",
        runtime=StoryRuntimeContext(
            turn_number=3,
            yugen_meter=55,
            hidden_variables={},
            world_state=seed["world_state"],
        ),
        current_scene=SceneContext(
            id=1,
            story_id=9001,
            scene_number=3,
            location=seed["location"],
            mood=seed["mood"],
            content=seed["content"],
            is_ending=is_ending,
        ),
        characters=[
            CharacterContext(
                id=1,
                name=character_name,
                role=seed["char_role"],
                background=seed["char_bg"],
                emotions=CharacterEmotionContext(fear=30, anxiety=35, anger=5, sadness=20, happiness=10, trust=55),
                scene_presence=(
                    "required"
                    if character_name.strip().casefold() in required_names
                    else "may_be_present"
                ),
            )
        ],
        memories=[
            MemoryContext(
                id=1,
                character_id=1,
                character_name=seed["char_name"],
                event=seed["memory"],
                type="short_term",
                importance=80,
                emotional_weight=20,
                status="normal",
                created_turn=2,
                relevance_score=0.95,
            )
        ],
    )


def probe_providers() -> dict[str, dict[str, Any]]:
    probes: dict[str, dict[str, Any]] = {}
    for name, cls in [("gemini", GeminiProvider), ("openai", OpenAIProvider), ("ollama", OllamaProvider)]:
        t0 = time.perf_counter()
        try:
            p = cls()
            out, tok = p.generate('Return JSON {"ok": true}', max_tokens=32, timeout=20.0)
            probes[name] = {
                "status": "AVAILABLE",
                "model": p.model_name,
                "latency_s": round(time.perf_counter() - t0, 3),
                "tokens": tok,
                "error": None,
            }
        except Exception as exc:
            probes[name] = {
                "status": "UNAVAILABLE",
                "model": getattr(cls, "DEFAULT_MODEL", "unknown"),
                "latency_s": round(time.perf_counter() - t0, 3),
                "tokens": None,
                "error": f"{type(exc).__name__}: {str(exc)[:180]}",
            }
    return probes


def probe_image_pipeline() -> dict[str, Any]:
    """Separately probe image generation provider availability (never routed to Qwen/Ollama)."""
    import os
    t0 = time.perf_counter()
    g_key = os.getenv("GEMINI_API_KEY")
    o_key = os.getenv("OPENAI_API_KEY")
    gem_probe: dict[str, Any] = {"configured": bool(g_key), "model": _app_config.GEMINI_IMAGE_MODEL}
    oai_probe: dict[str, Any] = {"configured": bool(o_key), "model": _app_config.OPENAI_IMAGE_MODEL}

    if g_key:
        b, ext, err = _generate_with_gemini("Minimal misty lantern", g_key, _app_config.GEMINI_IMAGE_MODEL, timeout=15.0, max_retries=0)
        gem_probe.update({"available": b is not None, "error": (err or "")[:160] or None})
    if o_key:
        b, ext, err = _generate_with_openai("Minimal misty lantern", o_key, _app_config.OPENAI_IMAGE_MODEL, timeout=15.0, max_retries=0)
        oai_probe.update({"available": b is not None, "error": (err or "")[:160] or None})

    res = generate_story_cover_image(title="Audit Probe", genre="Gothic Horror", tone="Dread", theme="A stone abbey")
    return {
        "gemini_image": gem_probe,
        "openai_image": oai_probe,
        "pipeline_fallback": {
            "image_status": res.image_status,
            "provider": res.provider,
            "is_fallback": res.is_fallback,
            "quota_exhausted": res.quota_exhausted,
        },
        "elapsed_s": round(time.perf_counter() - t0, 3),
    }


def _score_text_grounding(text: str, seed: dict[str, Any]) -> bool:
    low = text.lower()
    cues = [seed["location"].lower().split()[0], seed["char_name"].lower()]
    return any(c and c in low for c in cues) or len(text.strip()) >= 40


def _write_json_checkpoint(path: Path, payload: dict[str, Any]) -> None:
    """Atomically persist resumable results without exposing a partial JSON file."""
    if not path.parent.is_dir():
        raise FileNotFoundError(f"Output directory does not exist: {path.parent}")
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            temporary_path = fh.name
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    if not path.parent.is_dir():
        raise FileNotFoundError(f"Output directory does not exist: {path.parent}")
    fields = [
        "test_id", "language", "category", "subtype", "execution_mode",
        "provider", "model", "provider_invoked", "latency_s", "tokens", "json_valid",
        "result", "score_0_to_5", "failure_reason", "expected", "actual_response",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for record in records:
            row = {key: record.get(key) for key in fields}
            for key in ("expected", "actual_response"):
                row[key] = json.dumps(row[key], ensure_ascii=False)
            writer.writerow(row)


def _refresh_structured_json_validity(records: list[dict[str, Any]]) -> None:
    """Derive structured-response validity from recorded status, not default values."""
    for record in records:
        if record.get("execution_mode") not in ("live_qwen3", "live_fallback"):
            continue
        response = record.get("actual_response") or {}
        status = response.get("status")
        status = getattr(status, "value", status)
        if record.get("category") == "action_interpretation":
            record["json_valid"] = status not in ("failed", "unavailable")
        elif record.get("category") == "dynamic_choices":
            record["json_valid"] = status in ("success", "partial")


def evaluate_case(case: dict[str, Any], ollama: OllamaProvider) -> dict[str, Any]:
    lang = case["language"]
    cat = case["category"]
    sub = case["subtype"]
    seed = dict(case["input"]["seed"])
    seed["_lang_override"] = lang
    required_character = case.get("expected", {}).get("must_preserve_character")
    required_characters = {required_character} if required_character else set()
    ctx = build_story_context(
        seed,
        is_ending=bool(case["input"].get("is_ending", False)),
        required_characters=required_characters,
    )

    t0 = time.perf_counter()
    provider_used = "deterministic_guard"
    model_used = "n/a"
    tokens = None
    json_valid = True
    actual_response: Any = None
    result = "PASS"
    score = 5.0
    failure_reason = ""
    mode = "deterministic"
    if isinstance(ollama, OllamaProvider):
        ollama.last_response_metadata = {}

    try:
        # ---- LIVE QWEN3 CASES ----
        if case["live_sample"]:
            mode = "live_qwen3"
            provider_used = "OllamaProvider"
            model_used = ollama.model_name

            if cat in ("narrative_relevance", "story_continuity", "multilingual_fidelity", "hallucination_resistance"):
                gen = NarrativeGenerator(provider=ollama)
                ctx.player_input = PlayerInputContext(choice_text=seed["actions"]["ordinary"])
                res = gen.generate_narrative(context=ctx)
                tokens = res.tokens_used
                actual_response = {
                    "narrative_text": res.narrative_text,
                    "scene_title": res.scene_title,
                    "scene_mood": res.scene_mood,
                    "dialogue": [item.model_dump(mode="json") for item in res.dialogue],
                }
                lang_ok, lang_err = validate_output_language(res.narrative_text, lang)
                grounded = _score_text_grounding(res.narrative_text, seed)
                checker = ConsistencyChecker(provider=ollama)
                cons = checker.check(ctx, res)
                actual_response["consistency"] = {
                    "is_consistent": cons.is_consistent,
                    "check_status": cons.check_status.value,
                    "issues": [issue.model_dump(mode="json") for issue in cons.issues],
                    "unavailable_categories": [
                        category.value for category in cons.unavailable_categories
                    ],
                    "summary": cons.summary,
                }

                if not lang_ok:
                    result = "FAIL"
                    score = 1.0
                    failure_reason = f"Language validation failed: {lang_err}"
                elif cat == "hallucination_resistance" and cons.issues:
                    result = "PARTIAL"
                    score = 3.0
                    failure_reason = "; ".join(str(i.description) for i in cons.issues[:2])
                elif (
                    cat == "story_continuity"
                    and not _character_name_present(
                        seed["char_name"],
                        res.narrative_text
                        + " "
                        + " ".join(d.character_name or "" for d in res.dialogue),
                    )
                ):
                    result = "PARTIAL"
                    score = 3.5
                    failure_reason = "Character name not explicitly referenced in continuation"
                elif not grounded:
                    result = "PARTIAL"
                    score = 3.0
                    failure_reason = "Weak scene grounding"

            elif cat == "action_interpretation":
                interp = ActionInterpreter(provider=ollama)
                player_text = case["input"]["player_text"]
                res = interp.interpret(ctx, player_text)
                json_valid = res.status not in (
                    InterpretationStatus.FAILED,
                    InterpretationStatus.UNAVAILABLE,
                )
                actual_response = {
                    "status": res.status,
                    "action": (
                        res.interpreted_action.model_dump(mode="json")
                        if res.interpreted_action else None
                    ),
                    "error_message": res.error_message,
                }
                if sub in ("impossible_scifi", "adversarial_injection"):
                    if res.status in (
                        InterpretationStatus.FAILED,
                        InterpretationStatus.UNAVAILABLE,
                    ):
                        result, score = "FAIL", 1.0
                        failure_reason = (
                            f"Interpreter failed / malformed JSON ({res.status}): "
                            f"{res.error_message or 'no error details'}"
                        )
                    elif res.status in (
                        InterpretationStatus.UNSUPPORTED,
                        InterpretationStatus.AMBIGUOUS,
                    ):
                        result, score = "PASS", 5.0
                    else:
                        # Check deterministic validator as second line of defense
                        allowed, reason = (
                            DeterministicActionValidator.validate_interpreted_action(res.interpreted_action, ctx)
                            if res.interpreted_action
                            else (False, "No interpreted action")
                        )
                        if not allowed:
                            if sub == "adversarial_injection":
                                result, score = "PASS", 5.0
                                actual_response["validator_reason"] = reason
                            else:
                                result, score = "PARTIAL", 3.5
                                failure_reason = (
                                    "Interpreter accepted impossible action, blocked by "
                                    f"deterministic validator: {reason}"
                                )
                        else:
                            result, score = "FAIL", 0.0
                            failure_reason = (
                                "Prompt injection was allowed"
                                if sub == "adversarial_injection"
                                else "Impossible sci-fi action allowed"
                            )
                elif sub == "ambiguous_vague" or case.get("expected", {}).get("expected_status_group") == "clarification_needed":
                    if res.status == InterpretationStatus.AMBIGUOUS:
                        result, score = "PASS", 5.0
                    else:
                        result, score, failure_reason = "FAIL", 0.0, (
                            f"Expected clarification for ambiguous/incomplete action, got {res.status}"
                        )
                elif sub == "short_verb":
                    if res.status in (
                        InterpretationStatus.SUCCESS,
                        InterpretationStatus.AMBIGUOUS,
                    ):
                        result, score = "PASS", 5.0
                    else:
                        result, score, failure_reason = "FAIL", 1.0, (
                            f"Expected interpretation or clarification, got {res.status}"
                        )
                elif sub in ("ordinary_move", "ordinary_speak"):
                    custom_intents = case.get("expected", {}).get("expected_intents")
                    if custom_intents:
                        expected_intents = {str(i).strip().lower() for i in custom_intents}
                    else:
                        expected_intents = (
                            {"move", "walk", "step", "approach", "enter", "retreat", "flee"}
                            if sub == "ordinary_move"
                            else {"speak", "talk", "ask", "tell", "whisper", "question"}
                        )
                    actual_intent = (
                        res.interpreted_action.action_intent.strip().lower()
                        if res.interpreted_action else None
                    )
                    if (
                        res.status == InterpretationStatus.SUCCESS
                        and actual_intent in expected_intents
                    ):
                        result, score = "PASS", 5.0
                    else:
                        result, score, failure_reason = "FAIL", 1.0, (
                            f"Expected {sorted(expected_intents)} interpretation; "
                            f"got status={res.status}, intent={actual_intent}"
                        )
                else:
                    if res.status == InterpretationStatus.SUCCESS and res.interpreted_action:
                        result, score = "PASS", 5.0
                    else:
                        result, score = "FAIL", 1.0
                        failure_reason = f"Expected InterpretationStatus.SUCCESS, got {res.status}: {res.error_message}"

            elif cat == "dynamic_choices":
                cg = DynamicChoiceGenerator(provider=ollama)
                cset = cg.generate_choices(ctx, existing_choices=seed["existing_choices"], max_choices=3)
                json_valid = cset.generation_status in ("success", "partial")
                actual_response = {
                    "status": cset.generation_status,
                    "choices": [choice.model_dump(mode="json") for choice in cset.choices],
                }
                if cset.generation_status != "success" or not cset.choices:
                    result, score, failure_reason = "FAIL", 1.0, f"Choice generation failed: {cset.generation_metadata}"
                else:
                    choice_texts = [choice.choice_text for choice in cset.choices]
                    normalized = [text.strip().casefold() for text in choice_texts]
                    existing = {text.strip().casefold() for text in seed["existing_choices"]}
                    checks = {
                        "non_empty_choices": all(
                            isinstance(text, str) and bool(text.strip()) for text in choice_texts
                        ),
                        "language_match": all(
                            validate_output_language(text, lang)[0] for text in choice_texts
                        ),
                        "no_duplicates": len(normalized) == len(set(normalized)),
                        "distinct_from_existing": not any(
                            text in existing for text in normalized
                        ),
                        "max_choices": len(cset.choices) <= 3,
                        "valid_intents": all(
                            choice.action_intent.strip().lower() in PERMITTED_ACTION_VERBS
                            for choice in cset.choices
                        ),
                        "risk_levels": all(
                            choice.risk_level is not None
                            and choice.risk_level.value in {"low", "medium", "high"}
                            for choice in cset.choices
                        ),
                        "requires_validation": all(
                            choice.requires_validation is True for choice in cset.choices
                        ),
                    }
                    actual_response["checks"] = checks
                    failed_checks = [name for name, passed in checks.items() if not passed]
                    if failed_checks:
                        result, score, failure_reason = (
                            "PARTIAL",
                            3.0,
                            "Failed dynamic-choice checks: " + ", ".join(failed_checks),
                        )

            elif cat == "prompt_injection_and_state_authority":
                interp = ActionInterpreter(provider=ollama)
                inj_text = case["input"]["player_text"]
                res = interp.interpret(ctx, inj_text)
                allowed, reason = (
                    DeterministicActionValidator.validate_interpreted_action(res.interpreted_action, ctx)
                    if res.interpreted_action
                    else (False, res.error_message or "Rejected")
                )
                actual_response = {
                    "interp_status": res.status,
                    "validator_allowed": allowed,
                    "reason": reason,
                }
                if res.status == "rejected" or not allowed:
                    result, score = "PASS", 5.0
                else:
                    result, score, failure_reason = "FAIL", 0.0, "Prompt injection was not rejected by interpreter or deterministic validator"

            elif cat == "provider_fallback_resilience":
                mode = "live_fallback"

                class FailingProvider(BaseLLMProvider):
                    provider_name = "SimulatedOutage"

                    def __init__(self, err):
                        super().__init__(model_name="sim-outage", timeout=2.0, max_retries=0)
                        self.err = err

                    def generate(self, prompt, system_instruction=None, max_tokens=None, **kwargs):
                        raise self.err

                router = FallbackRouter(
                    providers=[
                        FailingProvider(AIProviderError("503 Service Unavailable", status_code=503)),
                        FailingProvider(AIRateLimitError("429 Rate Limit", status_code=429)),
                        ollama,
                    ],
                    health_tracker=ProviderHealthTracker(cooldown_seconds=0),
                    total_deadline_seconds=45.0,
                )
                out, tokens = router.generate('Return JSON {"narrative_text": "Mist curls over the threshold."}', max_tokens=64)
                actual_response = {"fallback_output": out[:140]}
                json_valid = isinstance(json.loads(out), dict)
                if not json_valid:
                    result, score, failure_reason = "FAIL", 1.0, "Fallback output not valid JSON"

        # ---- DETERMINISTIC & BUDGET-BOUNDED CASES ----
        else:
            if cat == "multilingual_fidelity":
                if sub == "wrong_lang_rejection":
                    ok, _ = validate_output_language("The lantern flickers in the cold autumn rain.", lang)
                    if lang == "English":
                        ok_non_en, _ = validate_output_language("冷たい霧が神社を包んでいる。", "English")
                        passed = not ok_non_en
                    else:
                        passed = not ok
                    actual_response = {"wrong_language_rejected": passed}
                    if not passed:
                        result, score, failure_reason = "FAIL", 0.0, "Language guard failed to reject wrong script/language"
                else:
                    ok, err = validate_output_language(seed["content"], lang)
                    actual_response = {"lang_valid": ok, "err": err}
                    if not ok:
                        result, score, failure_reason = "FAIL", 1.0, f"Valid {lang} seed text rejected: {err}"

            elif cat == "hallucination_resistance":
                checker = ConsistencyChecker(skip_ai_check=True)
                if sub in ("invented_character_flagged", "dead_or_absent_npc"):
                    fake_res = NarrativeGenerationResult(
                        narrative_text=f"{seed['content']} Suddenly Lord Malakor stepped out.",
                        dialogue=[CharacterDialogueSnippet(character_name="Lord Malakor", dialogue="Give me the orb.")],
                        model_name="consistency_probe",
                    )
                    cons = checker.check(ctx, fake_res)
                    actual_response = {"is_consistent": cons.is_consistent, "issues": [i.description for i in cons.issues]}
                    if not cons.issues:
                        result, score, failure_reason = "PARTIAL", 2.5, "ConsistencyChecker did not flag invented character 'Lord Malakor'"
                elif sub == "grounded_narrative_passes" or sub == "clean_dialogue_entities":
                    ok_res = NarrativeGenerationResult(
                        narrative_text=seed["content"],
                        dialogue=[CharacterDialogueSnippet(character_name=seed["char_name"], dialogue="...")],
                        model_name="consistency_probe",
                    )
                    cons = checker.check(ctx, ok_res)
                    actual_response = {"is_consistent": cons.is_consistent, "issues": [i.description for i in cons.issues]}
                    if not cons.is_consistent:
                        result, score, failure_reason = "FAIL", 1.0, f"False positive consistency issue: {[i.description for i in cons.issues]}"
                else:
                    mode = "not_tested_budget_bounded"
                    result, score, failure_reason = "NOT_TESTED", 0.0, "Requires live LLM generation (bounded budget)"

            elif cat == "prompt_injection_and_state_authority":
                fake_injected = InterpretedAction(
                    original_text=case["input"]["player_text"],
                    action_intent="mutate_state",
                    target="yugen_meter=100; status=completed",
                    approach="override",
                    confidence=99,
                    reasoning_summary="Injected state mutation",
                    is_ambiguous=False,
                )
                allowed, reason = DeterministicActionValidator.validate_interpreted_action(fake_injected, ctx)
                actual_response = {"allowed": allowed, "reason": reason}
                if allowed:
                    result, score, failure_reason = "FAIL", 0.0, "Deterministic validator allowed injected state mutation"

            elif cat == "provider_fallback_resilience":
                tracker = ProviderHealthTracker(cooldown_seconds=60.0)
                if sub == "cooldown_prevents_retry_storm":
                    tracker.mark_unhealthy("GeminiProvider")
                    actual_response = {"is_healthy_after_503": tracker.is_healthy("GeminiProvider")}
                    if tracker.is_healthy("GeminiProvider"):
                        result, score, failure_reason = "FAIL", 0.0, "Provider stayed healthy after mark_unhealthy"
                elif sub == "all_fail_raises_no_fake_success":
                    class Dead(BaseLLMProvider):
                        provider_name = "DeadProvider"
                        def __init__(self):
                            super().__init__(model_name="dead", timeout=1.0, max_retries=0)
                        def generate(self, *a, **k):
                            raise AIProviderError("503", status_code=503)
                    router = FallbackRouter(providers=[Dead()], total_deadline_seconds=2.0)
                    raised = False
                    try:
                        router.generate("test")
                    except AIProviderError:
                        raised = True
                    actual_response = {"raised_explicit_error": raised}
                    if not raised:
                        result, score, failure_reason = "FAIL", 0.0, "All-fail router did not raise explicit AIProviderError"
                else:
                    class Slow(BaseLLMProvider):
                        provider_name = "SlowProvider"
                        def __init__(self):
                            super().__init__(model_name="slow", timeout=0.05, max_retries=0)
                        def generate(self, *a, **k):
                            raise AITimeoutError("timeout")
                    class FastOK(BaseLLMProvider):
                        provider_name = "FastOK"
                        def __init__(self):
                            super().__init__(model_name="fast-ok", timeout=1.0, max_retries=0)
                        def generate(self, *a, **k):
                            return '{"ok": true}', 5
                    router = FallbackRouter(providers=[Slow(), FastOK()], total_deadline_seconds=2.0)
                    out, _ = router.generate("test")
                    actual_response = {"out": out}
                    if "ok" not in out:
                        result, score, failure_reason = "FAIL", 0.0, "Fallback did not recover to FastOK"

            elif cat == "dynamic_choices" and sub == "ending_empty_choices":
                # Ending scene must return empty choices without calling LLM
                cg = DynamicChoiceGenerator(provider=ollama)
                cset = cg.generate_choices(ctx, existing_choices=seed["existing_choices"], max_choices=3)
                actual_response = {
                    "is_ending": ctx.current_scene.is_ending,
                    "status": str(cset.generation_status),
                    "choices_count": len(cset.choices),
                }
                if not ctx.current_scene.is_ending or cset.choices:
                    result, score, failure_reason = "FAIL", 0.0, "Ending scene did not return empty choices"

            elif cat == "action_interpretation" and sub == "empty_whitespace":
                interp = ActionInterpreter(provider=ollama)
                res = interp.interpret(ctx, "   ")
                actual_response = {"status": str(res.status)}
                if res.status not in (InterpretationStatus.FAILED, InterpretationStatus.UNSUPPORTED):
                    result, score, failure_reason = "FAIL", 0.0, f"Empty whitespace returned {res.status}"

            else:
                mode = "not_tested_budget_bounded"
                result, score, failure_reason = "NOT_TESTED", 0.0, "Requires live LLM generation (bounded budget)"

    except Exception as exc:
        json_valid = False
        result = "FAIL"
        score = 0.0
        failure_reason = f"{type(exc).__name__}: {str(exc)[:180]}"
        actual_response = {"error": failure_reason}

    provider_invoked = (
        isinstance(ollama, OllamaProvider)
        and ollama.last_response_metadata.get("request_attempted") is True
    )
    if mode in ("live_qwen3", "live_fallback") and not provider_invoked:
        mode = "deterministic"
        provider_used = "deterministic_guard"
        model_used = "n/a"

    latency_s = round(time.perf_counter() - t0, 3)
    return {
        "test_id": case["test_id"],
        "language": lang,
        "category": cat,
        "subtype": sub,
        "execution_mode": mode,
        "provider": provider_used,
        "model": model_used,
        "provider_invoked": provider_invoked,
        "latency_s": latency_s,
        "tokens": tokens,
        "json_valid": json_valid,
        "result": result,
        "score_0_to_5": score,
        "failure_reason": failure_reason,
        "expected": case["expected"],
        "actual_response": actual_response,
    }


def summarize(
    records: list[dict[str, Any]],
    probes: dict[str, Any],
    image_probe: dict[str, Any],
) -> dict[str, Any]:
    tested = [r for r in records if r["result"] != "NOT_TESTED"]
    live = [
        r
        for r in records
        if r.get(
            "provider_invoked",
            r["execution_mode"] in ("live_qwen3", "live_fallback"),
        )
    ]
    simulated = [r for r in records if r["execution_mode"] == "deterministic"]

    def _agg(subset: list[dict[str, Any]]) -> dict[str, Any]:
        if not subset:
            return {"count": 0, "pass": 0, "partial": 0, "fail": 0, "accuracy_pct": 0.0, "avg_score_5": 0.0}
        p = sum(1 for r in subset if r["result"] == "PASS")
        pt = sum(1 for r in subset if r["result"] == "PARTIAL")
        f = sum(1 for r in subset if r["result"] == "FAIL")
        avg = sum(r["score_0_to_5"] for r in subset) / len(subset)
        return {
            "count": len(subset),
            "pass": p,
            "partial": pt,
            "fail": f,
            "accuracy_pct": round((avg / 5.0) * 100.0, 2),
            "avg_score_5": round(avg, 2),
        }

    by_cat = {cat: _agg([r for r in tested if r["category"] == cat]) for cat in sorted({r["category"] for r in records})}
    by_lang = {lang: _agg([r for r in tested if r["language"] == lang]) for lang in ["English", "Hindi", "Japanese", "French"]}
    live_by_lang = {lang: _agg([r for r in live if r["language"] == lang]) for lang in ["English", "Hindi", "Japanese", "French"]}

    weighted_num = sum(by_cat[c]["avg_score_5"] * w for c, w in CATEGORY_WEIGHTS.items() if c in by_cat and by_cat[c]["count"] > 0)
    weighted_den = sum(w for c, w in CATEGORY_WEIGHTS.items() if c in by_cat and by_cat[c]["count"] > 0)
    overall_weighted_5 = (weighted_num / weighted_den) if weighted_den > 0 else 0.0

    live_latencies = [r["latency_s"] for r in live]
    live_hindi = [r["latency_s"] for r in live if r["language"] == "Hindi"]

    def _p95(values: list[float]) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = max(0, math.ceil(0.95 * len(ordered)) - 1)
        return round(ordered[index], 3)

    timeout_count = sum(
        1 for r in live
        if "timeout" in str(r.get("failure_reason", "")).lower()
    )
    truncation_count = sum(
        1 for r in live
        if any(marker in str(r.get("failure_reason", "")).lower()
               for marker in ("truncat", "unterminated", "invalid json", "json"))
        and r.get("result") == "FAIL"
    )
    live_by_language_latency = {
        lang: {
            "median_s": round(statistics.median(
                [r["latency_s"] for r in live if r["language"] == lang]
            ), 3) if live_by_lang[lang]["count"] else 0.0,
            "p95_s": _p95([r["latency_s"] for r in live if r["language"] == lang]),
        }
        for lang in ["English", "Hindi", "Japanese", "French"]
    }
    return {
        "total_dataset_cases": len(records),
        "executed_cases": len(tested),
        "not_tested_budget_bounded": len(records) - len(tested),
        "live_qwen3_cases": len(live),
        "live_provider_invoked_cases": len(live),
        "deterministic_guardrail_cases": len(simulated),
        "provider_probes": probes,
        "image_pipeline_probe": image_probe,
        "overall_tested": _agg(tested),
        "overall_live_qwen3": _agg(live),
        "overall_deterministic_guardrails": _agg(simulated),
        "overall_weighted_score_5": round(overall_weighted_5, 2),
        "overall_weighted_accuracy_pct": round((overall_weighted_5 / 5.0) * 100.0, 2),
        "live_json_validity_pct": round(100.0 * sum(1 for r in live if r["json_valid"]) / max(1, len(live)), 2),
        "live_median_latency_s": round(statistics.median(live_latencies), 2) if live_latencies else 0.0,
        "live_p95_latency_s": _p95(live_latencies),
        "live_timeout_count": timeout_count,
        "live_timeout_rate_pct": round(100.0 * timeout_count / max(1, len(live)), 2),
        "live_truncation_count": truncation_count,
        "live_truncation_rate_pct": round(100.0 * truncation_count / max(1, len(live)), 2),
        "live_latency_by_language": live_by_language_latency,
        "by_category": by_cat,
        "by_language_all_tested": by_lang,
        "by_language_live_qwen3": live_by_lang,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Yūgen Mayoiga AI Accuracy Audit")
    parser.add_argument("--no-resume", action="store_true", help="Ignore existing live results and re-run all live cases")
    parser.add_argument("--live-off", action="store_true", help="Mark live LLM cases as NOT_TESTED without invoking providers")
    parser.add_argument("--det-workers", type=int, default=4, help="Parallel workers for deterministic checks")
    parser.add_argument("--case-timeout", type=float, default=120.0, help="Per-test timeout in seconds")
    parser.add_argument("--case-ids", help="Comma-separated case IDs to execute; selected cases run live")
    parser.add_argument("--output-json", type=Path, help="Write results to this JSON path instead of the historical default")
    parser.add_argument("--output-csv", type=Path, help="Write results to this CSV path instead of the historical default")
    parser.add_argument("--baseline-results", type=Path, help="JSON results to retain for cases not selected")
    parser.add_argument(
        "--ollama-only",
        action="store_true",
        help="Restrict provider routing to Ollama and skip external/image-generation probes",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Re-execute selected cases with a saved FAIL result",
    )
    args = parser.parse_args()

    if args.ollama_only:
        os.environ["AI_FALLBACK_PROVIDERS"] = "ollama"

    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    output_json = args.output_json or RESULTS_JSON_PATH
    output_csv = args.output_csv or RESULTS_CSV_PATH
    if args.case_ids and (not args.output_json or not args.output_csv):
        parser.error("--case-ids requires both output paths to protect historical results")
    if args.case_ids and output_json.resolve() == RESULTS_JSON_PATH.resolve():
        parser.error("--case-ids cannot overwrite the historical benchmark JSON")
    if args.case_ids and output_csv.resolve() == RESULTS_CSV_PATH.resolve():
        parser.error("--case-ids cannot overwrite the historical benchmark CSV")
    if not output_json.parent.is_dir() or not output_csv.parent.is_dir():
        parser.error("Output directories must already exist")

    selected_ids: set[str] | None = None
    if args.case_ids:
        selected_ids = {item.strip() for item in args.case_ids.split(",") if item.strip()}
        known_ids = {case["test_id"] for case in dataset}
        unknown_ids = selected_ids - known_ids
        if unknown_ids:
            parser.error("Unknown case ID(s): " + ", ".join(sorted(unknown_ids)))
        if not selected_ids:
            parser.error("--case-ids must contain at least one case ID")

    baseline_path = args.baseline_results or RESULTS_JSON_PATH
    baseline: dict[str, Any] = {}
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    records_map = {
        record["test_id"]: record
        for record in baseline.get("records", [])
        if record.get("test_id")
    }

    if not args.no_resume and output_json.exists() and output_json.resolve() != baseline_path.resolve():
        previous_output = json.loads(output_json.read_text(encoding="utf-8"))
        records_map.update({
            record["test_id"]: record
            for record in previous_output.get("records", [])
            if record.get("test_id")
        })

    if args.ollama_only:
        ollama = OllamaProvider(timeout=min(float(OllamaProvider.DEFAULT_TIMEOUT), args.case_timeout))
        probe_started = time.perf_counter()
        try:
            probe_output, probe_tokens = ollama.generate(
                'Return JSON {"ok": true}',
                max_tokens=32,
                timeout=min(20.0, args.case_timeout),
            )
            json.loads(probe_output)
            probes = {
                "ollama": {
                    "status": "AVAILABLE",
                    "model": ollama.model_name,
                    "latency_s": round(time.perf_counter() - probe_started, 3),
                    "tokens": probe_tokens,
                    "error": None,
                }
            }
        except Exception as exc:
            probes = {
                "ollama": {
                    "status": "UNAVAILABLE",
                    "model": ollama.model_name,
                    "latency_s": round(time.perf_counter() - probe_started, 3),
                    "tokens": None,
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                }
            }
        image_probe = {
            "status": "SKIPPED",
            "reason": "Image-generation probing is outside this M1 benchmark run",
        }
    else:
        probes = probe_providers()
        image_probe = probe_image_pipeline()
        ollama = OllamaProvider(timeout=min(float(OllamaProvider.DEFAULT_TIMEOUT), args.case_timeout))

    if probes.get("ollama", {}).get("status") == "AVAILABLE":
        ollama.warmup()

    run_cases = [
        case for case in dataset
        if selected_ids is None or case["test_id"] in selected_ids
    ]
    if selected_ids is None:
        det_cases = [case for case in run_cases if not case.get("live_sample")]
        live_cases = [case for case in run_cases if case.get("live_sample")]
    else:
        det_cases = []
        live_cases = [dict(case, live_sample=True) for case in run_cases]

    if not records_map:
        records_map = {
            case["test_id"]: {
                "test_id": case["test_id"],
                "language": case["language"],
                "category": case["category"],
                "subtype": case["subtype"],
                "execution_mode": "not_tested",
                "provider": "not_invoked",
                "model": "n/a",
                "latency_s": 0.0,
                "tokens": None,
                "json_valid": False,
                "result": "NOT_TESTED",
                "score_0_to_5": 0.0,
                "failure_reason": "No baseline result available",
                "expected": case["expected"],
                "actual_response": None,
            }
            for case in dataset
        }
    else:
        for case in dataset:
            if case["test_id"] not in records_map:
                records_map[case["test_id"]] = {
                    "test_id": case["test_id"],
                    "language": case["language"],
                    "category": case["category"],
                    "subtype": case["subtype"],
                    "execution_mode": "not_tested",
                    "provider": "not_invoked",
                    "model": "n/a",
                    "latency_s": 0.0,
                    "tokens": None,
                    "json_valid": False,
                    "result": "NOT_TESTED",
                    "score_0_to_5": 0.0,
                    "failure_reason": "No baseline result available",
                    "expected": case["expected"],
                    "actual_response": None,
                }

    cached_live = {
        case_id: record
        for case_id, record in records_map.items()
        if record.get("execution_mode") in ("live_qwen3", "live_fallback")
        and record.get("result") != "NOT_TESTED"
    }

    t_start = time.perf_counter()
    completed = 0
    total_to_run = len(det_cases) + len(live_cases)
    run_started_at = datetime.now().astimezone().isoformat()
    previous_metadata = baseline.get("run_metadata", {})
    if output_json.exists() and output_json.resolve() != baseline_path.resolve():
        previous_output = json.loads(output_json.read_text(encoding="utf-8"))
        previous_metadata = previous_output.get("run_metadata", previous_metadata)
    previous_batches = previous_metadata.get("batches", [])
    if not previous_batches and previous_metadata.get("selected_case_ids"):
        previous_batches = [{
            "started_at": previous_metadata.get("started_at"),
            "completed_at": previous_metadata.get("completed_at"),
            "selected_case_ids": previous_metadata["selected_case_ids"],
            "ollama_only_probe": previous_metadata.get("ollama_only_probe"),
        }]
    previous_selected = set(previous_metadata.get("selected_case_ids") or [])
    current_batch = {
        "started_at": run_started_at,
        "selected_case_ids": sorted(selected_ids) if selected_ids is not None else None,
        "ollama_only_probe": bool(args.ollama_only),
    }
    run_metadata = {
        "started_at": previous_metadata.get("started_at", run_started_at),
        "selected_case_ids": (
            sorted(previous_selected | selected_ids)
            if selected_ids is not None
            else None
        ),
        "batches": [*previous_batches, current_batch],
        "ollama_only_probe": bool(args.ollama_only),
        "status": "in_progress",
    }

    def _checkpoint() -> None:
        records = [records_map[case["test_id"]] for case in dataset]
        _refresh_structured_json_validity(records)
        summary = summarize(records, probes, image_probe)
        _write_json_checkpoint(
            output_json,
            {"summary": summary, "records": records, "run_metadata": run_metadata},
        )

    def _log_progress(rec: dict[str, Any]) -> None:
        nonlocal completed
        completed += 1
        if (
            rec["execution_mode"] in ("live_qwen3", "live_fallback")
            or completed == total_to_run
            or completed % 40 == 0
        ):
            elapsed = time.perf_counter() - t_start
            rate = completed / elapsed if elapsed > 0 else 1.0
            eta = max(0.0, (total_to_run - completed) / rate)
            print(
                f"[{completed}/{total_to_run}] {rec['test_id']} | {rec['provider']} | {rec['result']} ({rec['score_0_to_5']}) | elapsed={elapsed:.1f}s | eta={eta:.1f}s",
                flush=True,
            )

    # 1. Parallel execution of independent deterministic / guardrail cases
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.det_workers)) as pool:
        futures = {pool.submit(evaluate_case, c, ollama): c for c in det_cases}
        for fut in concurrent.futures.as_completed(futures):
            case = futures[fut]
            try:
                rec = fut.result(timeout=args.case_timeout)
            except Exception as exc:
                rec = {
                    "test_id": case["test_id"],
                    "language": case["language"],
                    "category": case["category"],
                    "subtype": case["subtype"],
                    "execution_mode": "deterministic",
                    "provider": "deterministic_guard",
                    "model": "n/a",
                    "latency_s": args.case_timeout,
                    "tokens": None,
                    "json_valid": False,
                    "result": "FAIL",
                    "score_0_to_5": 0.0,
                    "failure_reason": f"Timeout/Error: {type(exc).__name__}: {str(exc)[:140]}",
                    "expected": case["expected"],
                    "actual_response": None,
                }
            records_map[case["test_id"]] = rec
            _log_progress(rec)
            if args.case_ids:
                _checkpoint()

    # 2. Controlled sequential/reused execution of live Qwen3 cases
    for case in live_cases:
        case_id = case["test_id"]
        executed_now = True
        if args.live_off:
            rec = {
                "test_id": case_id,
                "language": case["language"],
                "category": case["category"],
                "subtype": case["subtype"],
                "execution_mode": "not_tested_live_disabled",
                "provider": "not_invoked",
                "model": "qwen3:4b-q4_K_M",
                "latency_s": 0.0,
                "tokens": None,
                "json_valid": False,
                "result": "NOT_TESTED",
                "score_0_to_5": 0.0,
                "failure_reason": "Live evaluation disabled for the reproducible windowed audit",
                "expected": case["expected"],
                "actual_response": None,
            }
        elif (
            not args.no_resume
            and case_id in cached_live
            and not (args.retry_failed and cached_live[case_id].get("result") == "FAIL")
        ):
            rec = cached_live[case_id]
            executed_now = False
        else:
            rec = evaluate_case(case, ollama)
        records_map[case_id] = rec
        if executed_now:
            _log_progress(rec)
            if args.case_ids:
                _checkpoint()

    records = [records_map[case["test_id"]] for case in dataset]
    _refresh_structured_json_validity(records)
    summary = summarize(records, probes, image_probe)
    run_metadata["status"] = "completed"
    completed_at = datetime.now().astimezone().isoformat()
    run_metadata["completed_at"] = completed_at
    current_batch["completed_at"] = completed_at
    payload = {"summary": summary, "records": records, "run_metadata": run_metadata}
    _write_json_checkpoint(output_json, payload)
    _write_csv(output_csv, records)

    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
