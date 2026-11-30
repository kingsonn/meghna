# ADR 0001 — Voice-first, three-layer architecture with a spoken confirmation gate

- **Status:** accepted
- **Date:** 2026-11-30

## Context

Meghna runs a kirana shop counter by voice for owners who cannot rely on reading a screen, including
blind and low-vision workers. Three constraints drive every decision:

1. The interface is audio. A sale, a khata entry and a supplier payment must be completable without
   touching the screen.
2. Speech recognition is lossy. A misheard product or quantity must never reach the books.
3. Money and stock must stay correct under retries, duplicate frames and model failures, on a
   free-tier budget with third-party LLM and speech providers that rate-limit and go down.

The system already has a FastAPI service, PostgreSQL (Supabase in production) and one shop per
deployment. The question is where understanding, validation and writing live.

## Options considered

**A. One tool-calling agent, model writes to the database.** Simplest to build: a system prompt, a
set of SQL-backed tools, and the LLM decides everything.
Rejected: the model would compute totals and choose rows. Hallucinated prices and duplicated writes
are unacceptable for a ledger, and a misheard quantity becomes a wrong bill with no recovery path.

**B. Deterministic dialog only, no LLM.** A finite state machine over fixed phrasings.
Rejected: real shop speech is unbounded ("do Maggi aur ek Parle-G, cash", "Ramesh ko do box mangwa
do"). Hand-written grammars collapse on aliases, code-mixing and accents; the product would stall.

**C. Three layers, model plans and Python executes.** The LLM receives only the current mode's tools
plus a small global set, and returns `tool` / `arguments` / `reply`. Pydantic validates the
arguments against the tool's model; prices come from the database; paise arithmetic is Python.
Every write is parked as a proposal with a 120-second TTL and commits only on a confirmation turn,
through a write-once guard. A confirmed write emits an event in the same transaction, and a separate
worker (LangGraph, Postgres checkpointer) consumes it. A provider router picks the model per task
within free-tier budgets and fails over.

**Chosen: C.** It keeps the language flexibility of A and the determinism of B, and it puts the
trust boundary where a human can see it — the read-back the owner confirms.

## Consequences

- The model never holds SQL, and never computes money. Prices, totals and balances stay in
  `app/services/*`; `shop_id` comes from server config, not the request.
- A lost turn is loud: proposals expire and the owner is told nothing was recorded. A duplicated
  "haan" is idempotent. A worker outage loses no writes, because events are already committed.
- Mode is explicit state, not a prompt hint: `app/engine/modes.py` gates which tools exist per turn,
  so a stock question cannot trigger a sale.
- Cost and availability are contained in `app/routing/catalog.py`; swapping a provider is a catalogue
  row, not a rewrite.
- Trade-offs accepted: extra latency for the read-back turn (mitigated by a warm filler phrase), one
  more moving part (the outbox and worker), and a mode table that must be maintained when tools are
  added.

## Follow-ups

- `auth.uid()` row policies before a second shop shares the database.
- Real WhatsApp/SMS delivery for the outbox; today replies are rendered in-app.
