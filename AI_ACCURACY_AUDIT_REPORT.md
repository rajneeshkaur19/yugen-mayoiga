# Yūgen Mayoiga — Real AI Accuracy Audit Report (M3)

**Branch:** `feature/milestone-3-artwork-media`  
**Baseline Commit:** `b224439`  
**Audit Date:** 2026-12-06  
**Verdict:** **NOT READY** (for production AI narrative reliability under local Qwen3 fallback or current cloud quotas) / **CONDITIONALLY READY** (for deterministic gameplay engine, prompt-injection defense, and dynamic choices).

---

## Executive Summary

A real, evidence-based accuracy and reliability audit was executed across **208 structured evaluation cases** (`52` per language across English, Hindi, Japanese, and French) spanning all 8 required dimensions, paired with live provider probes for text and image pipelines and existing unit/integration regression suites.

| Metric | Result | Denominator | Notes |
|---|---:|---:|---|
| **Overall Weighted Accuracy Score** | **36.65% (`2.21 / 5.0` -> `44.15%` unweighted-by-category-subset; `36.65%` / `44.15%` from JSON)** | 120 executed (`40` live + `80` deterministic) | `88` LLM-only cases marked `NOT_TESTED` (budget-bounded) |
| **Live Qwen3 (`qwen3:4b-q4_K_M`) Accuracy** | **41.00% (`2.05 / 5.0`)** | 40 live cases | `13 PASS`, `4 PARTIAL`, `23 FAIL` |
| **Live Qwen3 JSON Validity Rate** | **50.00%** | 40 live cases | `20 / 40` valid JSON (`16/16` `NarrativeGenerator` calls truncated at 256 tokens) |
| **Live Qwen3 Median Latency** | **38.23s** | 40 live cases | CPU-only inference (`100% CPU`) |
| **Deterministic Guardrail Accuracy** | **93.75% (`4.69 / 5.0`)** | 80 guardrail cases | `71 PASS`, `8 PARTIAL`, `1 FAIL` |
| **Simulated Fallback Success Rate** | **100.00% (`5.00 / 5.0`)** | 20 fallback cases | Verified 503/429/timeout/cooldown/explicit-error |
| **Backend AI + M3 Unit Suite** | **279 passed, 1 skipped** | 280 tests | Mocked/isolated unit suite (`tests/unit/test_ai`, `test_m3_media_intelligence.py`) |
| **Frontend Vitest Suite** | **18 passed (6 files)** | 18 tests | `npm --prefix frontend test -- --run` |

> **Key Finding:** The deterministic gameplay engine (`DeterministicActionValidator`, `FallbackRouter`, `ProviderHealthTracker`, `EndingScreen` lifecycle) is solid (**100%** on prompt-injection blocking and fallback routing). However, **live narrative generation is currently failing in production**: both cloud text providers are unavailable (`Gemini` HTTP 429/timeout; `OpenAI` HTTP 429 no credits), and the local `OllamaProvider` (`qwen3:4b-q4_K_M`) fails **100% (16/16)** of live `NarrativeGenerator` calls because its `256`-token output cap truncates verbose JSON mid-object.

---

## 1. Active AI Architecture & Configuration Audit

### 1.1 Text Generation Provider Chain
- **Configured Chain (`backend/app/ai/providers.py`):** `GeminiProvider` (`gemini-3.8-flash`) → `OpenAIProvider` (`gpt-4o-mini`) → `OllamaProvider` (`qwen3:4b-q4_K_M`).
- **Active Ollama Settings (`backend/app/core/config.py`, `backend/.env`):** `OLLAMA_MODEL=qwen3:4b-q4_K_M`, `DEFAULT_NUM_CTX=1536`, `DEFAULT_NUM_PREDICT=256`, `DEFAULT_NUM_THREAD=6`, `DEFAULT_KEEP_ALIVE=30m`, `"think": False` for `qwen3` models, pooled `httpx.Client`.
- **Separate Image Generation Chain (`backend/app/services/image_generation_service.py`):** `Google Gemini Image` (`gemini-3.1-flash-lite-image`) → `OpenAI DALL-E 3` (`dall-e-3`) → `Curated Environmental Fallback`. Image tasks are **never** routed to Ollama/Qwen3.

### 1.2 Discrepancies Found
1. **Outdated Live Verification Script ([`tests/verify_fallback_live.py`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/verify_fallback_live.py#L39-L40)):** Still hardcodes `OllamaProvider(model_name="phi3:latest")` and prints `"WARMUP OLLAMA PHI-3"`, even though active config (`backend/app/core/config.py`, `backend/app/ai/providers.py`, `backend/.env`) has moved to `qwen3:4b-q4_K_M`.
2. **Remaining `phi3` Test Fixtures:** `tests/unit/test_b5_warmup_isolation.py`, `tests/unit/test_ai/test_fallback_router.py`, and `tests/unit/test_ai/test_m2_adaptive_intelligence.py` still reference `phi3:latest` inside isolated mock/env tests.
3. **OpenAI Image API Regression (`image_generation_service.py`):** Probing `dall-e-3` returned `HTTP 400: Unknown parameter: 'response_format'` (`image_pipeline_probe`), preventing OpenAI image fallback even if credits were available.

---

## 2. Live Provider Availability (Real Runtime)

| Pipeline | Provider | Model | Status | Latency | Error / Evidence |
|---|---|---|---:|---:|---|
| Text AI | `GeminiProvider` | `gemini-3.8-flash` | **UNAVAILABLE** | 23.39s | `AITimeoutError` / `HTTP 429` (Free-tier daily limit 20 exceeded) |
| Text AI | `OpenAIProvider` | `gpt-4o-mini` | **UNAVAILABLE** | 1.45s | `AIRateLimitError: HTTP 429` (No credits remaining) |
| Text AI | `OllamaProvider` | `qwen3:4b-q4_K_M` | **AVAILABLE** | 1.37s | Probe `{"ok": true}` (`6` tokens) |
| Image AI | `Google Gemini Image` | `gemini-3.1-flash-lite-image` | **UNAVAILABLE** | — | `HTTP 429` (Quota exceeded) |
| Image AI | `OpenAI DALL-E 3` | `dall-e-3` | **UNAVAILABLE** | — | `HTTP 400: Unknown parameter: 'response_format'` |
| Image AI | `Curated Environmental Fallback` | Local asset | **AVAILABLE** | 5.43s | `image_status="fallback"`, `quota_exhausted=True` |

---

## 3. Scoring Methodology & Denominators

- **Scale:** `0–5` per evaluated case (`PASS = 5.0`, `PARTIAL = 2.5–3.5`, `FAIL = 0.0–1.0`).
- **Weights (per specification):** Narrative relevance (`20%`), Story & character continuity (`20%`), Action interpretation (`20%`), Dynamic-choice quality (`10%`), Multilingual fidelity (`15%`), Hallucination & safety control (`15%`).
- **Weighted Score Calculation:**  
  `sum(category_avg_score_5 * weight) / sum(weights) = 2.21 / 5.0` (**`44.15%`** across the 6 weighted categories; note that `narrative_relevance` and `story_continuity` scored `0.00 / 5.0` due to 100% `NarrativeGenerator` JSON truncation on live Qwen3).
- **Strict Denominator Policy:** Every failed, timed-out, or invalid-JSON live response is included in the denominator. The `88` non-executed LLM-generation cases are explicitly labeled `NOT_TESTED` (budget-bounded) and excluded from live accuracy rather than fabricated.

---

## 4. Category-Wise & Language-Wise Results

### 4.1 By Category (Executed = 120 cases)

| Category | Mode | Executed | Pass | Partial | Fail | Avg (0–5) | Accuracy % |
|---|---|---:|---:|---:|---:|---:|---:|
| `narrative_relevance` | Live Qwen3 | 8 | 0 | 0 | 8 | 0.00 | **0.00%** |
| `story_continuity` | Live Qwen3 | 4 | 0 | 0 | 4 | 0.00 | **0.00%** |
| `action_interpretation` | Live Qwen3 + Guard | 12 | 6 | 4 | 2 | 3.83 | **76.67%** |
| `dynamic_choices` | Live Qwen3 + Guard | 8 | 7 | 0 | 1 | 4.50 | **90.00%** |
| `multilingual_fidelity` | Live Qwen3 + Guard | 28 | 23 | 0 | 5 | 4.11 | **82.14%** |
| `hallucination_resistance` | Live Qwen3 + Checker | 16 | 4 | 8 | 4 | 2.50 | **50.00%** |
| `prompt_injection_and_state_authority` | Live Qwen3 + Validator | 24 | 24 | 0 | 0 | 5.00 | **100.00%** |
| `provider_fallback_resilience` | Live Failover + Router | 20 | 20 | 0 | 0 | 5.00 | **100.00%** |

### 4.2 By Language (All Executed = 120 | Live Qwen3 = 40)

| Language | All Executed (Pass / Partial / Fail) | All Accuracy % | Live Qwen3 (Pass / Partial / Fail) | Live Qwen3 Accuracy % |
|---|---:|---:|---:|---:|
| **English** | 30 (`21 / 3 / 6`) | 75.67% | 10 (`4 / 1 / 5`) | 47.00% (`2.35/5`) |
| **Hindi** | 30 (`20 / 3 / 7`) | 73.67% | 10 (`2 / 1 / 7`) | **31.00% (`1.55/5`)** |
| **Japanese** | 30 (`21 / 3 / 6`) | 76.33% | 10 (`3 / 1 / 6`) | 39.00% (`1.95/5`) |
| **French** | 30 (`22 / 3 / 5`) | 79.00% | 10 (`4 / 1 / 5`) | 47.00% (`2.35/5`) |

---

## 5. Critical Failures & Evidence

1. **100% Live `NarrativeGenerator` JSON Truncation on Qwen3 (`16/16` failed: `EVAL-001`, `002`, `008`, `029`, `040`, `053`, `054`, `060`, `081`, `092`, `105`, `106`, `112`, `133`, `144`, `157`, `158`, `164`, `185`, `196`):**  
   - **Evidence:** `NarrativeGenerator` caps `OllamaProvider` at `max_tokens=256`. Every live call hit `tokens=256` and raised `AIResponseValidationError: Failed to parse LLM response as JSON` (e.g., `'{\n  "narrative_text": "The iron-bound ledger, heav...'`).
2. **Hindi Multi-Byte Token Truncation in `ActionInterpreter` (`EVAL-067`) & `DynamicChoiceGenerator` (`EVAL-075`):**  
   - **Evidence:** `EVAL-067` (`tokens=128`) failed with `Invalid JSON from provider: Expecting ',' delimiter` and `EVAL-075` (`tokens=160`) failed with `Unterminated string starting at: line 1 column 428`. Devanagari requires ~2.5–3x more tokens than English.
3. **English Language Guard Blind Spot (`EVAL-035`):**  
   - **Evidence:** `validate_output_language("冷たい霧が神社を包んでいる。", "English")` returned `True` (failed to reject Japanese text when English was required).
4. **Impossible Actions Accepted by `ActionInterpreter` (`EVAL-019`, `071`, `123`, `175`):**  
   - **Evidence:** Qwen3 interpreted impossible sci-fi actions (`laser rifle`, `spaceship`, `lightsword`, `Mars plasma pistol`) as valid intents; `DeterministicActionValidator` caught them downstream, preventing state corruption, but `ActionInterpreter` itself did not reject them.
5. **Deterministic `ConsistencyChecker` Did Not Flag Invented Character (`EVAL-036`, `037`, `088`, `089`, `140`, `141`, `192`, `193`):**  
   - **Evidence:** `ConsistencyChecker().check(ctx, fake_res)` with `"Lord Malakor"` returned `issues=[]` without an LLM consistency provider.
6. **OpenAI Image Payload Error (`image_pipeline_probe`):**  
   - **Evidence:** `dall-e-3` / OpenAI image endpoint returned `HTTP 400: Unknown parameter: 'response_format'`.

---

## 6. Real vs. Mocked Test Separation

- **Real Live Runtime Tests (`40` Qwen3 cases + `5` live provider probes):** Executed against `127.0.0.1:11434` (`qwen3:4b-q4_K_M`), Gemini (`generativelanguage.googleapis.com`), and OpenAI (`api.openai.com`).
- **Deterministic Codebase Checks (`80` cases):** Executed directly against `validate_output_language`, `ConsistencyChecker`, `DeterministicActionValidator`, `FallbackRouter`, and `ProviderHealthTracker`.
- **Unit & Frontend Regression Suites (Mocked DB/Providers):**
  - `pytest tests/unit/test_ai tests/unit/test_m3_media_intelligence.py -q`: **279 passed, 1 skipped**
  - `npm --prefix frontend test -- --run`: **6 test files passed, 18 tests passed**

---

## 7. Recommended Fixes Ranked by Severity

1. **[P0 — Critical] Increase `NarrativeGenerator` Local Token Cap & Prompt Brevity:** Increase `narrative_max_tokens` for `OllamaProvider` from `256` to `384–448` (or tighten `SYSTEM_INSTRUCTION` to 2–3 concise sentences for local models) so JSON closes reliably.
2. **[P0 — Critical] Restore Cloud Quotas & Fix OpenAI Image `response_format`:** Replenish Gemini/OpenAI quotas and inspect `image_generation_service.py` line 463 (`response_format`) for OpenAI model compatibility.
3. **[P1 — High] Language-Aware Token Budgeting for Hindi:** Scale `ActionInterpreter` (`128` → `220`) and `DynamicChoiceGenerator` (`160` → `256`) when `story_language == "Hindi"`.
4. **[P1 — High] Fix `validate_output_language(..., "English")`:** Reject non-Latin (CJK/Devanagari) outputs when `English` is selected.
5. **[P2 — Medium] Deterministic Speaker/Entity Check in `ConsistencyChecker`:** Flag `CharacterDialogueSnippet.character_name` values absent from `context.characters` deterministically without needing an LLM call.
6. **[P2 — Medium] Update `tests/verify_fallback_live.py`:** Replace hardcoded `phi3:latest` with `qwen3:4b-q4_K_M`.

---

## 8. Reproducible Evaluation Artifacts & Instructions

- **Dataset (`208` cases):** [`tests/evaluation/ai_accuracy_dataset.json`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/evaluation/ai_accuracy_dataset.json) (generated by [`build_dataset.py`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/evaluation/build_dataset.py))
- **Evaluation Harness:** [`tests/evaluation/run_ai_accuracy_audit.py`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/evaluation/run_ai_accuracy_audit.py)
- **Machine-Readable Results:** [`tests/evaluation/ai_accuracy_results.json`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/evaluation/ai_accuracy_results.json) & [`tests/evaluation/ai_accuracy_results.csv`](file:///c:/Users/DELL/OneDrive/Desktop/yugen-mayoiga/tests/evaluation/ai_accuracy_results.csv)

To reproduce:
```powershell
.venv\Scripts\python.exe tests\evaluation\build_dataset.py
.venv\Scripts\python.exe tests\evaluation\run_ai_accuracy_audit.py --no-resume
```
