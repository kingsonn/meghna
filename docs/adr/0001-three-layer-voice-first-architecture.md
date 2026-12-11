# ADR 0001 — Voice-first, three-layer architecture: skills propose, Python executes, a spoken “haan” commits

- **Status:** accepted; revised 2026-12-11 (agent switched from modes to a skill book, back office
  reduced to the supplier channel)
- **Date:** 2026-11-30

## Context

Meghna runs a kirana shop counter by voice for owners who cannot rely on reading a screen, including
blind and low-vision workers. Three constraints drive every decision:

1. The interface is audio. A sale, a khata entry and a supplier payment must be completable without
   touching the screen.
2. Speech recognition is lossy. A misheard product or quantity must never reach the books.
3. Money and stock must stay correct under retries, duplicate frames and model failures, across
   third-party LLM and speech providers that rate-limit and go down.

The system has a FastAPI service, PostgreSQL (Supabase Mumbai in production) and one shop per owner.
The question is where understanding, validation and writing live.

## Options considered

**A. One tool-calling agent, model writes to the database.** Simplest to build: a system prompt, a
set of SQL-backed tools, and the LLM decides everything.
Rejected: the model would compute totals and choose rows. Hallucinated prices and duplicated writes
are unacceptable for a ledger, and a misheard quantity becomes a wrong bill with no recovery path.

**B. Deterministic dialog only, no LLM.** A finite state machine over fixed phrasings.
Rejected: real shop speech is unbounded (“do Maggi aur ek Parle-G, cash”, “Ramesh ko do box mangwa
do”). Hand-written grammars collapse on aliases, code-mixing and accents; the product would stall.

**C. Three layers, model plans and Python executes.** The LLM returns a plan of at most three steps —
`tool`, `arguments`, `reply` — over only the tools a turn needs. Pydantic validates the arguments
against the tool’s model; prices come from the database; paise arithmetic is Python. Every write is
parked as a proposal with a 120-second TTL and commits only on a confirmation turn, through a
write-once guard. A confirmed write emits an event in the same transaction, and an outbox worker
consumes it. A provider router picks the model per task within budgets and fails over.

**Chosen: C.**

### Revision: how the turn is scoped now

The original shape gated tools by **mode** (setup / catalog / sale): a turn could only see one mode’s
tools. That was safe but wrong about shop speech — *“udhaar likho aur aata bhi mangwa do”* is one
breath with two jobs in it, and a mode table that grows with every tool is a place to make mistakes.
The gate is now a **skill book** (`app/agent/skills/`): ten skills owning disjoint sets of the 67
registered tools, each with a one-line description that is always in the prompt and a body that only
loads when the skill is selected.

- `app/agent/selector.py` picks one to three skills per turn: trigger words first (deterministic),
  then the skill that ran last (stickiness), then bare continuations (*“haan”*, *“aur”*) inherit,
  and only a genuine tie costs a small model call.
- `app/agent/executor.py` runs the plan’s queue: validate against Pydantic, preflight, repair once
  with the failure as an observation, park a write, or run a read. A turn is capped at four model
  calls and eight tool runs.
- Setup is the only remaining mode (`app/engine/modes.py`), because the shelf must exist before the
  first sale. Every other turn is decided by intent, not by a mode word.
- The back office is now the supplier channel only (inbound supplier message → structured read;
  confirmed order → email; reply → inbox). The earlier general workflow graph is gone, so there is
  no scheduler to keep alive and nothing to run that the shop did not ask for.

## Consequences

- The model never holds SQL and never computes money. Prices, totals and balances stay in
  `app/services/*`; `shop_id` comes from the session or device binding, never the request.
- A lost turn is loud: a proposal expires and the owner is told nothing was recorded. A duplicated
  “haan” is idempotent on shop + tool + arguments.
- Only the relevant tools reach the model, so the prompt stays small and the wrong-tool rate drops;
  a deterministic selector also skips the planner entirely on cheap turns.
- Understanding comes from the model, never from a phrase list: the plan carries a `reading`
  (command / confirm / reject / close / greeting / question) and the orchestrator acts on that, so a
  new language needs no new code path.
- Trade-offs accepted: an extra turn for the read-back (mitigated by a cached spoken ack), one more
  moving part (the outbox and its worker), a selector that must be kept honest when a skill’s
  triggers overlap, and a skill that must be picked correctly for a multi-job breath to work.
- A tool cannot be silently shared: the registry refuses to start if two skills claim it.

## Follow-ups

- Per-skill recall limits as the tool count passes 100 (`app/agent/skills/__init__.py` already has
  one-line descriptions to cut on).
- Row policies for a second shop per owner, if shops ever share an owner.
- WhatsApp delivery for the supplier channel when Meta approves the number.
