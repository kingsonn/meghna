# Meghna — Voice Booking Latency Audit & Optimization Report

Date: 2026-12-02 · Scope: mic → transcript → plan → tools → spoken reply (the `/api/voice/ws`
path, Pipecat pipeline, Sarvam speech, routed LLM, Postgres/Supabase).
No source file was changed for this audit.

## 1. Headline

| What | Measured |
|---|---|
| Speech ends → first sound in the ear (ack) | **1.24–1.26 s** |
| Speech ends → full reply spoken (normal turn) | **~3.1–3.5 s** |
| Same turn when the first model 503s | **~11 s** (observed in this audit) |
| Of a 4.1 s text turn, time inside Postgres | **2.1–2.7 s** |
| Time inside the LLM itself | **0.62–0.91 s** |

The model is not the bottleneck. **Remote Postgres round trips are**: a measured voice turn
issues **10 sequential statements across 5 separate connection checkouts**, and each
checkout costs **~600 ms** on this link (4 round trips × 153 ms). Sarvam STT adds ~0.9 s after
speech end, TTS ~2.1 s for any line that is not pre-synthesized, and the retry policy can add
5 s before failover.

## 2. How this was measured

Everything below is measured, not estimated, on the running app against the production
Supabase database, using the same providers (`reasoning=routed speech=sarvam inference=gemini_vision`).

- A copy of the API was started with a SQLAlchemy `before/after_cursor_execute` listener that
  logged every statement and its wall time (`/tmp/audit/instr.py`), then driven with real turns.
- The voice path was exercised with a real websocket client: PCM16 16 kHz audio streamed in
  20 ms frames exactly as `src/lib/live.ts` does, control frames read back with timestamps.
- STT, TTS, DB round trips and the routing query were timed in isolation.
- Baseline: database round trip on the pooler `aws-1-ap-northeast-1.pooler.supabase.com`
  is **153 ms per statement** (`SELECT 1` × 8: 153,153,153,153,153,153,153 after a 306 ms first call).

## 3. Stage budget — one voice sale ("do kilo cheeni bech do")

| Stage | Measured | Source |
|---|---|---|
| Websocket open + session load (once per connection) | ~0.9 s | `SELECT shops` 306 + session get/touch 450 |
| Local VAD end-of-turn (`voice_stop_secs`) | 400 ms | `backend/app/config.py:46` |
| Sarvam STT finalize after speech end | ~0.5–0.9 s (provider reports 131 ms processing for 2.6 s audio) | ws transcript event at speech_end + 917 ms |
| Ack audio DB lookup (`_ack_audio`) | 595–766 ms | `backend/app/voice/pipeline.py:150` |
| Ack delay setting | 350 ms | `backend/app/config.py:48` |
| Orchestrator turn (DB + tools) | 1.2–2.1 s | statement profile below |
| LLM plan call | 664 ms (Groq after failover) / 690 ms (Gemini) | server log |
| Reply audio lookup (`audio_for_text`) | 595 ms | `backend/app/voice/pipeline.py:173` |
| Sarvam TTS for a non-template line (batch) | 2.05–2.31 s | `POST /api/tts` × 3 |

Measured socket transcript → first audio: **1 248 / 1 260 / 1 262 ms** across three runs, and the
first audio received is the ack (19 frames, 0.76 s of PCM), not the reply.

## 4. Where the turn time actually goes (statement profile, voice sale)

Captured from one sale turn, verbatim:

| ms | Statement |
|---|---|
| 301 | `SELECT shops …` (websocket dependency) |
| 151 | `SELECT voice_sessions …` |
| 151 | `UPDATE voice_sessions SET updated_at …` (touch on read) |
| 301 | `SELECT shops …` again in `_turn` |
| 151 | `UPDATE proposals SET status='expired' …` (sweep, usually 0 rows) |
| 602 | `SELECT reply_templates …` (ack audio) |
| 301 | `SELECT shop_setup …` |
| 304 | `SELECT model_usage … GROUP BY provider, model` (routing) |
| 307 | `SELECT shops …` a third time |
| 153 | `INSERT INTO model_usage …` |
| **2 721** | **10 statements, 5 separate `SessionLocal()` checkouts** |

The shop row is fetched **three times** in one turn (900 ms), the session row is read, touched
and later rewritten, and only one of those statements changes anything a user can see.

Why each block is ~600 ms: `backend/app/db.py:20` sets `pool_pre_ping=True`, and a
`with SessionLocal() as db:` block costs **4 round trips** — pre-ping, implicit BEGIN, the query,
and COMMIT/rollback. Measured directly: `Session+select1+commit` = **613–614 ms**; bare
`SessionLocal()` open/close = 0 ms.

## 5. Findings, ranked by latency impact

**F1 — One database session per turn is opened five times, and the shop row is fetched three
times.** `pipeline.py:150` (ack), `pipeline.py:166` (`_turn`), the websocket dependency
(`routes.py`), `SessionStore` and the routing provider (`router.py:80/87/217`) each build their
own session. Expected saving from passing one session through: **~1.2–1.5 s on this link**
(≈0.5 s in production).

**F2 — The ack is delayed by a DB lookup.** The 350 ms ack exists, but `_ack_audio` first opens a
session and reads `reply_templates` (595 ms), so the first sound lands at ~1.25 s instead of
~0.45 s. The ack PCM is two fixed files per language; it should be loaded once at startup and
kept in memory.

**F3 — Routing aggregates `model_usage` on every plan call.** `router.py:217` calls
`usage_service.today_totals(db)` — a `GROUP BY` over all of today's rows — before choosing a
model, on its own session: **306 ms per turn**, growing with volume. A 60 s process cache makes
it free and is safe for a budget that only needs to be approximately current.

**F4 — Two queries run every turn on data that rarely changes.** `setup.needs_setup(db, shop)`
(`orchestrator.py:268`) and `proposal_store.sweep` (`orchestrator.py:260`) cost **302 + 300 ms**
per turn. `shop_setup` flips once in a shop's life; `sweep` only matters when a proposal is
pending. Cache the setup status per shop (60 s TTL, invalidated on writes) and skip the sweep
unless `session.pending` is set.

**F5 — Session state is written 3× per turn and read twice.** `SessionStore.get` commits a
`updated_at` touch (`session_manager.py:110`), `save` does a `SELECT` + `UPDATE` + `COMMIT`
(`:132–152`). Merge into one UPDATE, and skip it when nothing changed.

**F6 — Retry policy can add 5 s before failover.** `provider_max_attempts=3`,
`provider_timeout_seconds=10` (`config.py:51–52`) with 0.5 s / 1.0 s backoff. Observed live:
`gemini attempt 1/3 failed (HTTP 503)` → `attempt 2/3` → `attempt 3/3` → `failed after 3 attempts`,
**4.9 s**, then Groq answered in 664 ms. A voice turn needs a deadline (~2.5 s) and hedging:
one attempt per provider, next model immediately, and only retry the chosen model afterwards.

**F7 — Geography.** The app runs in Azure `centralindia`, Supabase is `aws-1-ap-northeast-1`

**Update (2026-12-08):** the database has since moved to a Supabase project in `ap-south-1`
(Mumbai), reached through `aws-0-ap-south-1.pooler.supabase.com:6543`. The numbers above were
measured against Tokyo and are kept as the baseline; the statement round trip is expected to drop
to roughly a fifth of what is recorded here.
(Tokyo, per `.mlai/DEPLOY.md`), Sarvam is in India. Every statement is a cross-region hop through
the Supabase pooler. Moving the database to `ap-south-1` (Mumbai) — or the app to Tokyo — cuts
the per-statement cost roughly in half and is the single largest constant-factor win available.

**F8 — Only 24 reply templates are pre-synthesized; everything else pays 2.1 s of TTS.** A
non-template sentence takes **2.05–2.31 s** end-to-end through `POST /api/tts`. Options: keep
streaming TTS (already used in the pipeline) and start playback on first chunk rather than
sentence; broaden the hot set (totals, "not found", "confirm?", common item names); cache by
text hash (the `reply_templates` table already stores audio — use it for replies, not just the
fixed lines).

**F9 — Client-side fallback waits a full second.** `src/lib/capture.ts:18` uses
`silenceMs: 1000` on the HTTP fallback path, versus 400 ms server VAD on the socket path. On a
phone with a flaky socket every turn silently pays 1 s. Capture also uses the deprecated
`createScriptProcessor` (`src/lib/live.ts:42`, 4096 samples ⇒ ~85 ms per send at 48 kHz);
AudioWorklet would remove main-thread jitter.

## 6. Fix plan, in order

| # | Change | Where | Expected saving (measured link) |
|---|---|---|---|
| 1 | One `Session` per turn, passed into ack, plan, save, audio | `voice/pipeline.py`, `routes.py`, `router.py` | 1.2–1.5 s |
| 2 | `pool_pre_ping=False` + `pool_recycle=300` (or ping only after idle) | `backend/app/db.py:20` | 0.5–0.7 s/turn |
| 3 | Load ack PCM at startup; ack path never touches the DB | `voice/pipeline.py:142` | takes ack from 1.25 s → ~0.45 s |
| 4 | Cache `today_totals` 60 s; cache `needs_setup` per shop | `routing/router.py`, `services/setup.py` | 0.6 s |
| 5 | Sweep only when `session.pending`; merge session touch + save | `orchestrator.py:260`, `session_manager.py` | 0.4–0.6 s |
| 6 | Turn deadline + immediate hedge across the model catalogue | `routing/router.py`, `providers/http.py` | removes the 5 s tail |
| 7 | Move Supabase to `ap-south-1` (or app to Tokyo) | infra / deploy | ~half of all DB time |
| 8 | Cache/reuse reply audio by text; widen hot templates | `services/reply_templates.py` | up to 2 s on non-hot replies |
| 9 | Fallback silence 600 ms; AudioWorklet | `src/lib/capture.ts`, `src/lib/live.ts` | 0.4 s on fallback |

Items 1–5 alone take the measured turn from **~4.1 s to ~1.6–1.8 s**, and the first sound from
**1.25 s to ~0.5 s**, without touching the model, the STT or the TTS.

## 7. Guardrail to add with the fixes

A test that drives `Orchestrator.handle_turn` with a counting SQLAlchemy event listener and
asserts **≤ 4 statements per turn**, plus a websocket test asserting
`latency.first_audio_ms ≤ 700`. Both would have caught F1–F5 the day they landed.

## 8. Not measured

- First-audio latency of the deployed Azure app (the hostname is redacted in this session);
  the per-statement cost there is estimated at 80–120 ms from geography, not measured.
- Sarvam streaming TTS time-to-first-chunk inside the Pipecat service (only the batch HTTP path
  was timed).
- Real phone hardware, mobile network, and iOS Safari audio unlock behaviour.

## 9. Assumptions

- The numbers above come from this sandbox's network path to Supabase/Sarvam (153 ms per
  statement). Production latency scales with RTT: halve the DB figures for a ~75 ms RTT.
- "Booking" is read as the sale/turn flow over the voice socket, which is what the app's
  `/api/voice/ws` serves.
