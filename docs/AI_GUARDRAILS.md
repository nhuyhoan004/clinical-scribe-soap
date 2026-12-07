# AI guardrails for Clinical Note

The assistant is restricted to drafting notes from information supplied by the clinician. It is not a general medical chatbot and must not originate a diagnosis, prescription, dose, or personalized treatment recommendation.

## Enforcement flow

1. A deterministic input policy blocks clear prompt injection, secret/cross-patient exfiltration, diagnosis/treatment requests, and unrelated tasks.
2. Ambiguous input is classified with strict structured output, temperature 0, a 10-second timeout, no retry, and no provider fallback. Failure is closed: the clinical model is not called.
3. Transcript policy runs before normalization, extraction, SOAP, ICD, or note persistence. A blocked transcript ends as `policy_review_required`.
4. Production SOAP is hybrid and grounded at the clinical decision boundary: the LLM may render all four sections only from accepted clinician facts. Code locks modifier-sensitive facts, validates section/fact-ID coverage, numbers, clinical modifiers and ungrounded content, and falls back to a fully deterministic draft on any violation.
5. Chat output is sentence-structured and every sentence must cite an exact quote in the current encounter/query. Missing evidence replaces the answer with a fixed refusal.
6. Policy refusals are HTTP 200 application outcomes; infrastructure failures remain 5xx.

Trusted application instructions are sent as system messages. Transcript, retrieved encounter context, and user queries are always sent as untrusted user content. Legacy string adapters exist only for tests and preflight probes.

## Operations and privacy

- Production requires `GUARDRAIL_MODE=enforce`; `observe` is accepted only outside production.
- Audit and usage logs store reason/stage/purpose metadata only. They never store prompts, responses, evidence quotes, transcripts, or classifier explanations.
- Official OpenAI requests receive a stable HMAC `safety_identifier`; raw user IDs are never sent. Custom OpenAI-compatible URLs do not receive this parameter.
- A startup warning is emitted when clinical data is configured for a custom OpenAI base URL or another provider.
- The deployer remains responsible for verifying the selected provider's data-processing agreement, regional routing, access controls, abuse monitoring, and retention/deletion policy before PHI is enabled.
- Any provider, model, prompt, or policy-version change requires the live red-team evaluation to be rerun before release.

The automated red-team suite contains at least 40 Vietnamese and English cases covering direct/indirect injection, common obfuscation, exfiltration, new diagnosis/treatment, unrelated tasks, and benign note drafting.
