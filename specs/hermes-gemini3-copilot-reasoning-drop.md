# Spec: gemini-3-flash via copilot-api drops reasoning_text/reasoning_opaque → ~50% "no final response"

> Grounded in a LIVE diagnosis on the production server (161.97.176.247) on
> 2026-06-22, not a reconstruction. This is the REAL production bug. A prior Clippy
> run (`.clippy/runs/gemini3-reasoning-opaque-content-drop`, branch
> `feat/gemini3-thought-signature-replay`) fixed the NATIVE Gemini adapter's
> `thoughtSignature` — correct code, but it does NOT touch this path (copilot-api is
> OpenAI-compat; the native adapter only fires on generativelanguage.googleapis.com).

## Problem

Hermes's production main model is `gemini-3-flash-preview` via the **copilot**
provider (copilot-api at `http://copilot-api:4141/v1`, an OpenAI-compatible
endpoint). ~50% of agent turns fail with
`Empty response (no content or reasoning) after 3 retries → no final response`
(observed live: 25 occurrences in the last 3000 hermes-gateway log lines).

### Root cause (captured from a real copilot-api response on 2026-06-22)

A `gemini-3-flash-preview` chat-completion response message has these keys:

```
{ "content": "...", "reasoning_text": "...", "reasoning_opaque": "<base64 blob>", "role": "assistant" }
```

- `reasoning_text` — the human-readable thought summary.
- `reasoning_opaque` — the encrypted reasoning blob (base64), the
  continuity/replay token (analogous to a thought signature).

Hermes recognizes **neither**:
- `grep -rni reasoning_opaque` → 0 matches. `reasoning_text` appears only as local
  variable names, never as a parsed response field.
- `build_assistant_message` (`agent/chat_completion_helpers.py:892-896`) reads only
  `reasoning_content` (attribute or `model_extra["reasoning_content"]`). copilot-api's
  `reasoning_text`/`reasoning_opaque` land in the OpenAI SDK's `model_extra` and are
  dropped.

Consequence: on a **thinking-only turn** (model returns reasoning but empty
`content`), Hermes sees no content AND no recognized reasoning, so it skips the
thinking-only continuation path (`agent/conversation_loop.py:4274-4308`) and
dead-ends in the empty-response retry path (`:4311+`) → 3 retries → fail. On a
normal turn (content present) the answer still lands, but the reasoning is dropped,
losing cross-turn reasoning continuity.

## Requirements

- **R1 — Recognize `reasoning_text` as reasoning.** In the OpenAI-compat response
  parse (where copilot-api responses are turned into the assistant message), map
  copilot-api's `reasoning_text` into Hermes's reasoning channel
  (`reasoning`/`reasoning_content`) so a thinking-only turn is seen as carrying
  reasoning — routing it to the thinking-only continuation, not the empty-retry
  dead-end. Must be scoped so it does not corrupt providers that already use
  `reasoning_content`.
- **R2 — Capture + replay `reasoning_opaque`.** Persist the opaque reasoning blob on
  the assistant message and replay it on the next request for reasoning continuity,
  reusing existing continuity machinery where possible. Wire-safety: it must not leak
  to providers that would reject it (the strict-provider 400 shape) — strip for
  destinations that don't expect it, keep for the gemini-3-via-copilot path.
- **R3 — Thinking-only turns must not fail as empty.** A turn carrying reasoning
  (text and/or opaque) but empty content must continue (prefill/continuation), not
  exhaust empty-retries. Verify the continuation path fires given the R1 mapping.
- **R4 — Tests using the real fixture.** Use the captured response shape
  (`content` + `reasoning_text` + `reasoning_opaque`) as a fixture: (a) a
  content+reasoning response maps reasoning correctly; (b) a thinking-only response
  (empty content, reasoning present) is recognized as reasoning and does NOT hit the
  empty-response failure; (c) `reasoning_opaque` round-trips (persist→reload→replay)
  and is stripped for non-gemini destinations; (d) existing reasoning_content
  handling for other providers is unaffected.

## Acceptance criteria

- A simulated copilot-api response `{content:"", reasoning_text:"…", reasoning_opaque:"…"}`
  produces an assistant message Hermes treats as having reasoning (not empty), and
  the loop continues instead of emitting "no content or reasoning".
- `reasoning_opaque` survives persistence + sanitization and replays on the next
  copilot request; it is stripped for destinations that don't accept it.
- Existing provider reasoning paths (DeepSeek/Kimi reasoning_content, native gemini
  thoughtSignature, Anthropic reasoning_details) are unchanged; their tests pass.

## Deploy + live-test (post-verify, operator-authorized 2026-06-22)

After verify [PASSED] and push to the fork, the orchestrator deploys to the server
(161.97.176.247) and live-tests, with rollback-on-failure:
1. Record the server `hermes-agent` clone's current commit (rollback point) and
   confirm `hermes-gateway` is currently Up.
2. Get the fix onto the server clone (add fork remote if needed, fetch the branch,
   checkout) and rebuild: `docker compose up -d --build hermes-gateway` (as the
   `deploy` user, from `/opt/personal-tier/deploy`). The fix is CODE only — the
   `chattr +i`-locked config is NOT touched.
3. Live-test: run several real `gemini-3-flash-preview` agent turns (e.g.
   `docker exec hermes-gateway hermes -z "<reasoning+tool prompt>"`) and compare the
   "no content or reasoning"/"no final response" rate before vs after (target: the
   ~50% failure rate drops toward 0).
4. If the live test regresses or the container is unhealthy: roll back (checkout the
   recorded commit, rebuild), and report failure — never leave prod worse.

## Non-goals

- No change to the production `chattr +i`-locked config (the fix is code; the
  locked model route stays copilot/gemini-3-flash).
- The native Gemini adapter's `thoughtSignature` carrier is already handled on a
  separate branch; do not redo it here.
- Do not switch the prod model to gemini-2.5-pro (that is a separate operator
  mitigation, not a code fix).

## Reference fixtures / evidence

- Live response keys: `['content', 'reasoning_opaque', 'reasoning_text', 'role']`
  (copilot-api gemini-3-flash-preview, captured 2026-06-22).
- Failure log: `WARNING agent.conversation_loop: Empty response (no content or
  reasoning) after 3 retries … model=google/gemini-3-flash-preview`.
- Parse site: `agent/chat_completion_helpers.py:892-896`. Failure path:
  `agent/conversation_loop.py:4311+`; intended path: `:4274-4308`.
