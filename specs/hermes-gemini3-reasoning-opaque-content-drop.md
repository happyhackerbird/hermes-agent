# Spec: Gemini 3 opaque reasoning content (thoughtSignature) dropped on non-functionCall parts

> Status: derived task definition. The originally-named spec path did not exist;
> this file was reconstructed from a grounded investigation of the codebase so a
> Clippy run has a real, citable task. The operator may override any part of it.

## Problem

Gemini 3 thinking models return an **opaque `thoughtSignature`** — an encrypted
token carrying the model's internal reasoning state — attached to the parts of a
response. Echoing the signature back on the next request is how Gemini 3 keeps
reasoning context across turns; omitting it degrades reasoning quality and, for
function calls, makes Gemini 3 Pro reject the next request with HTTP 400. The
repo already knows this for the function-calling path:

- `agent/transports/chat_completions.py:138` / `:620` — "Gemini 3 thinking
  models attach extra_content with thought_signature — without replay on the
  next turn the API rejects the request with 400."
- `agent/chat_completion_helpers.py:1030` — "Without this, Gemini 3 thinking
  models reject the request with a 400 error."

The defect: Hermes preserves the signature **only when it rides on a
`functionCall` part**. When Gemini 3 attaches a `thoughtSignature` to a **text
part** or a **thought part** (which it does in text-answer turns and in
interleaved thinking/text/tool turns), Hermes drops it at parse time and has no
carrier to replay it on the next turn. The opaque reasoning content is silently
lost.

### Where the drop happens (grounded)

1. **Native adapter, non-functionCall parts** — `agent/gemini_native_adapter.py`:
   - `translate_gemini_response` thought-part branch (`:519-521`) and text-part
     branch (`:522-524`) read only `part["text"]`; the part's `thoughtSignature`
     is never read. `_tool_call_extra_from_part` (`:470-474`) — the only code
     that reads `thoughtSignature` — is invoked solely inside the `functionCall`
     branch (`:537`).
   - Streaming `translate_stream_event` (`:658-662`) has the same shape:
     signatures on text/thought parts are dropped.
   - Request rebuild `_build_gemini_contents` (`:293-344`) reconstructs assistant
     parts only from `content` (plain `{"text": …}` via `_extract_multimodal_parts`,
     `:324`) and `tool_calls` (`:335`). Only `_translate_tool_call_to_gemini`
     (`:245-264`) re-attaches a signature, and only from
     `extra_content.google.thought_signature` on a tool call. A text/thought-part
     signature has **no carrier** on the assistant message and nowhere to be
     replayed.

2. **Cloudcode adapter, all parts** — `agent/gemini_cloudcode_adapter.py`:
   - `_translate_gemini_response` (`:320-402`) never reads `thoughtSignature` from
     any part, including functionCall parts (no `extra_content` assignment).
   - On rebuild, `_translate_tool_call_to_gemini` hardcodes
     `"thoughtSignature": "skip_thought_signature_validator"` (`:104`) — a
     deliberate sentinel matching opencode-gemini-auth so Code Assist accepts
     externally-originated function calls. A **real** per-call signature is never
     round-tripped through this adapter.

3. **No carrier for reasoning-text signatures across turns** — persistence
   (`hermes_state.py` `reasoning`/`reasoning_content` columns) keeps only the
   flattened reasoning *text*; rebuild re-sends it as plain text parts, never as
   thought parts and never with a signature.

### What already works (must not regress)

- Tool-call `extra_content.google.thought_signature` is captured (native
  `:470/:537`), persisted through `build_assistant_message`
  (`agent/chat_completion_helpers.py:1030-1037`) and SQLite
  (`hermes_state.py` tool_calls JSON column), re-stripped by outgoing model name
  via `_model_consumes_thought_signature` (`agent/transports/chat_completions.py:102-115`),
  and replayed on rebuild. Covered by
  `tests/agent/test_gemini_native_adapter.py::test_build_native_request_preserves_thought_signature_on_tool_replay`
  and `tests/agent/transports/test_chat_completions.py::test_convert_messages_keeps_extra_content_for_gemini`.

## Requirements

- **R1 — Capture text/thought-part signatures (native).** When the native
  adapter parses a Gemini response, a `thoughtSignature` present on a text part
  or a thought part must be captured into the assistant message rather than
  dropped. Applies to both non-streaming (`translate_gemini_response`) and
  streaming (`translate_stream_event`) paths.

- **R2 — Carrier + round-trip (native).** The captured non-functionCall
  signature must survive Hermes's message state (persistence and strict-API
  sanitization) and be re-attached to the corresponding part when
  `build_gemini_request` reconstructs the next request, so Gemini 3 receives the
  opaque reasoning content it expects echoed back. The carrier must reuse the
  existing Gemini signature persistence/strip machinery where possible rather
  than introducing a parallel, unguarded path.

- **R3 — Cloudcode parity, reconciled.** Decide and implement the correct
  cloudcode behavior for real per-call signatures: either capture and round-trip
  them like the native adapter, or document why the `skip_thought_signature_validator`
  sentinel must remain. The decision must be grounded in what Code Assist
  actually requires, not assumed.

- **R4 — Tests.** Add coverage proving a signature on a text part and on a
  thought part is captured and replayed end-to-end (response → assistant message
  → next request), plus whatever R3 resolves to. Existing signature tests must
  continue to pass.

## Acceptance criteria

- A Gemini native response whose text part (and, separately, whose thought part)
  carries `thoughtSignature: "SIG"` produces an assistant message that, when fed
  back through `build_gemini_request`, yields a request whose corresponding part
  carries `thoughtSignature: "SIG"`.
- The existing functionCall-signature round-trip is unchanged and still passes.
- No regression in strict-API sanitization: the new carrier is stripped for
  non-Gemini outgoing models on the same basis as tool-call `extra_content`.
- `pytest` for the touched gemini/transport test modules is green.

## Non-goals

- Reworking `_model_consumes_thought_signature`'s substring model-name matching
  (a separate "wrong outgoing model strips the signature" concern). Note it if it
  blocks R2, otherwise leave it.
- Changing how reasoning *text* (`reasoning`/`reasoning_content`) is surfaced to
  the user or persisted, beyond what R2's carrier requires.
- Live-API validation (no network in the harness); ground Gemini 3 behavior in
  the repo's existing documented handling and the official API contract.
