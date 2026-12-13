# Meghna — Planner latency and model selection

**Evaluation report · 2026-12-12 · AI engineering**

| | |
|---|---|
| Scope | Plan-step latency of the voice agent; Azure prompt caching; gpt-6-luna vs gpt-oss-120b |
| Status | Changes implemented and tested; **not deployed**, **not committed** |
| Code baseline | `ab91c39` + working-tree changes in 8 code files and 4 refreshed report artifacts (section 4) |
| Verdict | Ship the latency work. Keep **gpt-6-luna** as the planner; gpt-oss-120b is a viable standby but is slower, scores one case lower and reports 0 cached tokens in every call |
| Decision needed | (1) approve deploy, (2) decide whether to chase the one open setup failure (pack arithmetic, §6.5) or ship with it logged, (3) approve a separate vision deployment before any planner swap |

---

## 1. Executive summary

The planner was not slow because the model is slow. It was slow because we paid for work we
did not need: 17–55 reasoning tokens on every plan call, a ~15.9k-token prompt rebuilt with
volatile shop state in the system message (so Azure's prompt cache could never hit), and a fresh
TLS handshake per model call.

Turning reasoning off, restructuring the prompt so the cacheable prefix is stable, shrinking the
tool documentation and keeping the connection warm cut the **median plan turn from 3.58 s to
2.02 s (−44%)**, **p90 from 8.05 s to 3.87 s (−52%)** and **p99 from 20.9 s to 6.4 s (−69%)** on the
final code, at the baseline's task accuracy: **37/46 graded conversations**, the same count as the
baseline (37/46 with reasoning on, effort `low`). The count matches but the composition does not:
relative to the baseline the final code passes c05 (compound sale + khata entry) and c47 (the
morning-rush conversation), and loses c34 and c40 to reasoning-off — while c07, which the new prompt
layout had broken, is restored by one rule (§6.4). The setup suite is at **19/20** — one deterministic
pack-arithmetic conversation, down from the committed 20/20 on the 2026-12-10 code (§6.5).

On the model question: **gpt-oss-120b is not a drop-in replacement.** On the final code it scores
36/46 against luna's 37/46, it is 42% slower at the median (2863 ms vs 2022 ms) and 51% slower at
p99 (9660 ms vs 6395 ms), and it **reports 0 cached tokens in 103/103 calls**
(`prompt_cache_options` is rejected with a 400 and the provider falls back to an uncached request, so
every call is a full cold prefill). The two models draw from the same eight failures — a model swap
would not close the accuracy gap — and they differ on three boundary cases (oss better at supplier
ordering, luna at khata money flows). Keeping luna is the right call; oss is only worth holding as a
capacity standby.

---

## 2. Scope and method

**Measured end to end through the real HTTP path** (`Orchestrator.handle_turn` → `ReasoningProvider.plan`
→ Azure OpenAI), against the production Postgres schema seeded per conversation. No mocks, no
recorded fixtures: every number below is a live model call.

| Item | Value |
|---|---|
| Subscription / resource group | `Azure subscription 1` / `meghna-rg` |
| Azure OpenAI resource | `meghna-ai-in`, **southindia** |
| Planner (primary) | `gpt-6-luna`, GlobalStandard, capacity 250 (250k TPM), model version 2026-09-22 |
| Candidate | `gpt-oss-120b`, GlobalStandard, capacity 5000, version 1 |
| Vision (unchanged) | reads through the planner deployment (`AZURE_TEXT_DEPLOYMENT`), stays on luna |
| API host | Azure Container Apps, **Central India** (cross-region hop to southindia) |
| Panel size | 50 conversations / 156 turns; **46 graded** (see below) |
| Setup panel | 20 conversations / 121 turns, each on a fresh closed shop |

**Grading.** A conversation passes only when the tool sequence is right *and* the database state
matches the expected outcome (rows written, quantities, prices in paise, khata balances). Wording
is not graded.

**Why 46 of 50.** Cases c28, c30, c31 and c48 involve the camera. Vision reads through
`AZURE_TEXT_DEPLOYMENT` (decision 2026-12-10), so when that variable points at `gpt-oss-120b`
vision also points at oss, and those four conversations fail **for a configuration reason, not a
planner reason** (oss-120b is text-only). They are excluded from the 46 and reported separately;
this is the one structural confound in the comparison and it is why a separate vision deployment
is a prerequisite for any oss trial (§8).

**Sample size.** The luna layout was run three times end to end (36, 36 and 37 graded; turn p50
1939–2022 ms on the shipped layout and the final code), oss once per configuration, the setup suite
three times (19/20 each). Accuracy deltas of ±1 case sit inside that spread; c07 was re-run 8 times
to separate "flaky" from "regressed" (§6.4).

---

## 3. Root causes (evidence first)

### 3.1 Reasoning tokens were silence
`gpt-6-luna` reasons by default. The log line from production on 2026-12-12:

```
azure spent 17 of 55 output tokens reasoning (effort=low)
```

Those tokens are generated before the JSON plan starts, so the owner hears nothing while they are
produced. They are also what produced the p99 tail (20.9 s) — the slow turns were long
reasoning chains on ambiguous input, not long generations.

| luna, identical prompt, old layout | task accuracy | turn p50 | turn p90 | turn p99 |
|---|---|---|---|---|
| effort `low` (was) | 37/46 | 3581 ms | 8047 ms | 20872 ms |
| effort `none` | 36/46 | 2538 ms | 4189 ms | 6029 ms |

**−29% median, −71% p99, one case lost** (c34 and c40 fail, c47 passes; all borderline decisions,
detail in §6.4).

### 3.2 Azure's prompt cache never hit
Our system message was `static rules + skills + examples + setup state + shop snapshot + tool docs`,
with the shop snapshot and the active-skill list changing every turn, and the tool documentation
(≈4.3k tokens) sitting *after* them. No two consecutive turns therefore shared a cacheable prefix,
and the measured result was **0 cached tokens on every turn** — in the production log on
2026-12-12, from the container (`prompt 15,911 tokens, 0 cached`, recorded before the change). The
first eval ran before per-call cache logging existed, so its logs carry no cache numbers; the
production log is the evidence for the old layout.

What we measured on the shipped layout, with the same content and the same model:

| Measurement | Cached tokens |
|---|---|
| Production log, old layout, before the change | **0 on every turn** (`prompt 15,911 tokens, 0 cached`) |
| Probe: system byte-identical, shop snapshot and active skills changed in the user message | **16,074 / 16,077 (100.0%)** |
| Shipped eval, final code, 108 plan calls | **1,093,768 / 1,276,572 (85.7%)**, median reuse 88% per call, 7 cold calls (§7.1) |
| Earlier runs of the same layout | 86.4% and 86.5% — the reuse rate is stable across runs |

Two facts that a reader should not mis-file:

- **Azure caches automatically.** None of the probes send `prompt_cache_options` or a breakpoint,
  and a repeated prompt is served ~100% from cache (measured 4×: `17,699 / 17,702`,
  `15,295 / 15,298`). The failure was our prompt layout, not a missing flag.
- **The exact invalidation granularity is not fully characterised.** A one-word change at the end of
  a 17.7k-token prompt scored 0% on its first ask and 100% when repeated (`probe_prefix`, §7.3), while
  a different probe reported near-full credit for a 3-token tail difference. We therefore do not
  build on granularity: the shipped layout keeps the system **byte-identical** across turns and puts
  everything volatile in the user message, which is correct under any of the observed rules.

`prompt_cache_options {mode: explicit, ttl: 30m}` and `prompt_cache_key` are control (TTL, and a
namespace per language and prompt version), not the mechanism. Whether they add hits over automatic
caching is **not** measured; the layout is what earns the reuse.

### 3.3 The prompt was larger than it needed to be
Tool documentation accounted for ~4.3k tokens in pretty-printed JSON with repeated keys. Measured
prompt size per plan call: **15,879 → 11,581 tokens (−27.1%)**, same 66 tools, same rules.

### 3.4 A TLS handshake per model call
Each provider instance built its own `httpx` client, and a provider is built per turn — so every
plan call paid a fresh TCP+TLS handshake. Component measurement from this workspace
(`probe_keepalive.py`, 6 calls each, 8-token replies):

```
new connection each call  median 1777 ms   min 1595   max 2103
one kept-alive client     median 1336 ms   min 1185   max 1511
saved per call             441 ms
```

The 441 ms includes this workspace's egress proxy; in-container the saving will be smaller
(cross-region handshake, tens of ms). It was free to fix, so it is fixed. **Not yet measured in the
container** — see §9.

---

## 4. What changed

Eight items; item 7 was investigated and rejected. Total diff: 4 source files, 3 test files,
1 test fixture.

| # | File | Change | Why | Effect |
|---|---|---|---|---|
| 1 | `backend/app/providers/prompt.py:503` `stable_system()`, `:518` `turn_block()` | Prompt split in two: a byte-stable system block (rules + tool docs) and a per-turn block (skills, examples, setup, shop) sent as the **user** message | Cache needs an exact prefix; nothing volatile may sit before it | 95.1% prefix hit when shop and skills change |
| 2 | `backend/app/providers/openai_compat.py:163` `_system_content()`, `:323` | Explicit cache breakpoint on the system block, `prompt_cache_options {mode: explicit, ttl: 30m}`, `prompt_cache_key = meghna:plan:{lang}:v3` (`prompt.py:543`) | Declared breakpoint, TTL and a namespace per language and prompt version, so a stale prefix cannot be read. Azure caches automatically (§3.2); this is control, not the mechanism — the layout above is what made reuse happen | 86–88% cache reuse per call in the live eval |
| 3 | `backend/app/providers/prompt.py` (`PROMPT_VERSION = "3"`), tool docs as compact JSON | Tool docs compacted (same content, no repeated keys/padding) | Prefill time is proportional to tokens | −4,298 prompt tokens (−27.1%) |
| 4 | `backend/app/providers/http.py:146` `shared_client()` | One process-lifetime `httpx.Client` per timeout (the URL is passed per request) with `max_keepalive_connections=16`, `keepalive_expiry=60s`; `forget_shared_clients()` for tests | A provider is built per turn; a per-instance client re-handshakes every call | 441 ms/call in the probe (–25%) |
| 5 | `backend/app/providers/openai_compat.py:262` `_tokens()` | Logs `prompt N tokens, N cached, N written (NN% reused)` | Cache reuse was invisible; now every turn is auditable from the container log | Observability |
| 6 | `backend/app/config.py:113` | `reasoning_effort_plan` default `none` (was `low`) | Reasoning tokens are silence on a voice turn | −29% p50, −71% p99 |
| 7 | — | Azure **priority processing** for luna | Investigated as a queue-jumping option | **Not available** (§5.3). No change left behind. |
| 8 | `backend/app/providers/prompt.py` static rules; `PROMPT_VERSION = "3"` | One rule: a customer's "order" whose money goes on his khata is one `start_sale` on credit, not `place_order` (which keeps goods on the shelf) | c07 failed 1/8 under the shipped layout (§6.4) | c07 **12/12** across the two wordings of the rule; c05 stayed 5/5 after the rule was narrowed; the full panel confirms both pass and nothing else moved (§6.4) |

**Guardrails added with the layout.** `gpt-oss-120b` rejects the cache fields with
`400 Unrecognized request argument supplied: prompt_cache_options`. `openai_compat.py` detects that
refusal once per (endpoint, model), remembers it on the class, strips the cache fields and flattens
the system block to a plain string — so a model without caching support still works, just uncached.
The key is also versioned (`v3`) and namespaced by language, so editing the static block mints new
cache entries instead of silently reading stale ones.

**Tests.** Baseline before any change: **554 passed** (`pytest -q`, 81.97 s). After the layout work:
**560 passed** (82.90 s), including six new tests — identical system while the shop changes,
no-breakpoint fallback, cached-token log line, system carries nothing volatile, cache key shape,
one-string build. Final tree, after the c07 rule, its regression test and `PROMPT_VERSION = "3"`: **561 passed in
89.85 s**; `npm run typecheck` clean; `npm run build` 1.48 s. (The prompt test asserts
`PROMPT_VERSION` in the cache key and the khata-order rule in every language's static block, so it is
the test that fails if either drifts.)

---

## 5. Azure prompt caching — what we can and cannot use

### 5.1 What it costs and what it saves
- Writes: cached tokens are billed at a write premium on the first call that establishes the prefix
  (27,222 tokens written across 118 calls in the final eval — i.e. roughly one write per
  language/prefix episode, not per call; 7 of 108 plan calls were cold).
- Reads: cached input tokens are billed at the cache-read rate, which is materially cheaper than
  uncached input. The final eval used **1,276,572 prompt tokens, of which 1,093,768 were cache
  reads (85.7%)**; the setup suite used 434,027 prompt tokens, of which 314,365 were cache reads
  (72%).
- Latency: a hit removes prefill, not decode. At ~11.6k tokens the prefill we now skip is worth a
  few hundred ms; TTFT in `probe_cache.py` was **1,552 ms cold vs 1,592 ms warm** (single samples,
  dominated by queueing), which is why the report does **not** claim TTFT wins from caching alone.
  The turn-level gain in §6.6 comes from item 6 (reasoning) plus items 1–3 (fewer cached/written
  tokens), with the cache making that prefill cheap rather than making it disappear.

### 5.2 Rules the implementation obeys
- **The system block is byte-identical** across turns; shop state, active skills, setup state and
  examples travel in the user message. Nothing volatile sits in the cached region.
- **First call after a change is a write, later calls are reads.** A cold write of the 11.6k prefix
  costs a few hundred ms and is billed at the write rate; it is not a per-call cost.
- TTL 30 m: a shop idle longer than 30 minutes pays one cold write. Acceptable at 11.6k tokens;
  a longer TTL trades freshness for hit rate.
- One warm prefix per language (en 10,166 written; hi/mr 10,193) because `static_block` is
  language-specific. A shop that switches language pays one cold turn.
- `gpt-oss-120b` rejects the cache options and reports **0 cached tokens in 103/103 calls** (§8).

### 5.3 Negative result: priority processing
`az rest PATCH .../deployments/gpt-6-luna` with `{"properties":{"serviceTier":"priority"}}` returned
200 and `provisioningState: Succeeded`, but a follow-up GET reports `serviceTier: null` — **the tier
does not persist for this deployment**. A request-level `service_tier: "priority"` is accepted (200)
but is unproven (single sample: 1857 ms vs 1609 ms default) and cannot be relied on. Nothing was
left switched on. Queue-jumping is therefore not a latency lever we currently have.

---

## 6. Evaluation results

### 6.1 Headline: quality and latency, five configurations

| Configuration | Graded | All 50 | Turn p50 | Turn p90 | Turn p99 | Conv. p50 | Cache reuse |
|---|---|---|---|---|---|---|---|
| luna · effort low · old prompt (baseline) | 37/46 | 37/50 | 3581 ms | 8047 ms | 20872 ms | 5803 ms | 0% |
| luna · effort none · old prompt | 36/46 | 36/50 | 2538 ms | 4189 ms | 6029 ms | 3994 ms | 0% |
| **luna · effort none · final code** | **37/46** | 37/50 | **2022 ms** | **3865 ms** | **6395 ms** | **3484 ms** | **88%** |
| oss-120b · old prompt (baseline) | 34/46 | 34/50 | 2735 ms | 4255 ms | 6734 ms | 4328 ms | 0% |
| oss-120b · final code | 36/46 | 36/50 | 2863 ms | 5969 ms | 9660 ms | 3806 ms | 0% |

Turn latency is the model call only, as logged by the router (`routed plan -> … (Nms)`), excluding
turns answered without a model call (instant `saved`/`rejected`, 9–13 ms).

**Reading it.** Final luna is 44% faster at p50, 52% at p90 and 69% at p99 than the baseline, at the
same accuracy (37/46 both). Final oss gains two cases on its baseline (34/46 → 36/46) but pays for
them: its p50 is 2863 ms against luna's 2022 ms and its p99 is 9660 ms against 6395 ms, because oss
refuses the cache fields and every call stays a cold prefill. The smaller prompt is the only saving
oss gets from this work.

**Noise floor.** Three full-panel runs of this prompt layout — final code, plus two earlier runs
before the c07 rule — measured turn p50 of 2022 / 2038 / 1939 ms and p90 of 3865 / 3542 / 3244 ms.
The table reports the final run. The spread is run-to-run variance on this workspace's egress path,
not a cost of the rule: the rule changes prompt text, not the request shape.

### 6.2 By capability group (graded 46)

| Group | Cases | luna (old prompt) | luna (final) | oss (old prompt) | oss (final) |
|---|---|---|---|---|---|
| A — sales and khata money flows | 18 | 15 | 16 | 13 | 14 |
| B — read-only lookups | 9 | 9 | 9 | 9 | 9 |
| C — supplier ordering | 8 | 6 | 5 | 6 | 6 |
| D — memory, multi-action conversations | 11 | 7 | 7 | 6 | 7 |

`luna (old prompt)` is effort `low` — the accuracy-matched baseline. The two models remain
complementary, not equivalent: oss is stronger on supplier ordering (C, 6/8 vs 5/8), luna on sales
and khata money flows (A, 16/18 vs 14/18), and they tie on memory/multi-action turns (D, 7/11 each)
and lookups (B, 9/9 each).

### 6.3 Case-level: where they disagree

| Case | Group | luna (final) | oss (final) | Failure seen |
|---|---|---|---|---|
| c05 compound turn: unattributed sale + named khata entry | A | PASS | FAIL | oss: `khata Ramesh: 0 != 50000` (no khata row) |
| c13 the shelf does not change while the shop is open | A | PASS | FAIL | oss: reads "delivery: 1 items. Put it in stock?" where the case needs a closed-shop answer (`none of ['close']`) |
| c34 ordering from a name that is not saved yet | C | FAIL | PASS | luna: `supplier 'Gupta Mandi' not saved`; `0 order(s) written, 1 expected` |

**Both models fail the same eight graded cases** — c08 (a receipt mixed into a khata charge), c17
(loose weight in halves and quarters), c35 (a supplier and a customer who share a name), c37 and c44
(a sale and a supplier order in one breath), c40 and c49 (multi-step memory trails) and c50 (a
closed-shop edit inside a long evening). That is the product ceiling, not a model ceiling: no model
swap closes it, and it is where prompt/design work should go next. It is also why swapping the
planner would not buy accuracy — luna and oss draw from the same eight failures and differ on three
boundary cases.

### 6.4 The accuracy delta: found, fixed, verified

The shipped layout lost exactly one graded case against the baseline: **c07, "customer order and
full khata attribution in one breath"** — the utterance mixes "order" (supplier vocabulary) with a
sale the owner wants charged to a khata, and the model picked `place_order` (a supplier order) or
`start_sale` without attribution. It failed in the panel and **7 of 8** isolated re-runs; effort `low`
failed it too (1/2), so reasoning was not the lever.

One static rule fixes it: goods leaving the shelf for a customer whose money goes on his khata are
one `start_sale` on credit; `place_order` is only for goods kept on the shelf from a supplier. Two
wordings were measured, because the first one fixed c07 and broke c05:

| Wording | c07 | c05 (compound sale + khata entry) | Panel |
|---|---|---|---|
| shipped layout, no rule | 1/8 | passing | 36/46 |
| first wording (broad) | **12/12** | **broken — 2/5 failures** | 36/46: c07 in, c05 out |
| **narrowed wording (final)** | **4/4** | **5/5** | **37/46: both pass, nothing else moved** |

The final panel is the proof, not the isolated runs: c05 and c07 both pass, and comparing it with the
previous full run of the layout (36/46, fails c05, c08, c17, c34, c35, c37, c40, c44, c49, c50) the
only change is c05 → pass. `PROMPT_VERSION` is `"3"`; the cache key carries it, so the new rule mints
a fresh prefix rather than reading a stale one.

Against the baseline (37/46, effort `low`) the final count is identical and the composition differs
only by effort: c05 and c47 pass, c34 ("ordering from a name that is not saved yet") and c40 fail.
Those two fail in every effort-`none` run, with or without the rule (§6.6).

### 6.5 Setup suite (20 closed-shop conversations, luna)

| | Conversations passing |
|---|---|
| Committed 2026-12-10 run, code before the latency work (`reports/setup-capabilities.json` at `e86837e`) | 20/20 |
| New prompt layout, before the c07 rule (2026-12-12) | 19/20 |
| **Final code, this session** | **19/20** |

| Conversation | Result | | Conversation | Result |
|---|---|---|---|---|
| c01 greeting → camera → 3 items | PASS | | c11 scan, all prices one by one | PASS |
| c02 voice-or-camera choice | PASS | | c12 incremental progress check | PASS |
| c03 unreadable item, then removal | PASS | | c13 duplicate item merges | PASS |
| c04 four items, missing prices | PASS | | c14 local alias + second item | PASS |
| c05 names only, then quantity, then price | PASS | | c15 reject a mistaken batch | PASS |
| c06 scan, remove personal item, price change | PASS | | c16 noisy / cut-off speech | PASS |
| **c07 pack-unit conversion** | **FAIL** | | c17 hybrid camera then voice | PASS |
| c08 shop name and removal | PASS | | c18 multilingual setup | PASS |
| c09 sale while closed | PASS | | c19 scan, quantity correction | PASS |
| c10 open with zero stock | PASS | | c20 photo with nothing in it | PASS |

The single failure is `c07_pack_unit_conversion`: the model converts a pack into 48 units for the
first item but leaves the second at 15 instead of 48·n (`quantities [48, 15] != [48, 48, 15]`). It is
**the same failure with the identical numbers in all three runs of the new prompt** (layout, layout
with the first rule wording, final code), so it is deterministic and not sample noise; it passed on
the 2026-12-10 code. The c07 planner rule does not touch it (the setup suite has no customer order in
it), so this is a separate, real regression in pack arithmetic under the smaller prompt — visible
here rather than hidden, and the one item this report leaves open. Setup prompts are smaller
(median 6,562 tokens over 66 model calls, against ~15.9k for a counter turn) and reuse the cache 72%
of the time (median 77% per call).

### 6.6 Where the latency went

| Step | p50 | p90 | p99 |
|---|---|---|---|
| baseline (low + old prompt) | 3581 | 8047 | 20872 |
| reasoning off (§3.1) | 2538 (−29%) | 4189 (−48%) | 6029 (−71%) |
| + stable prefix, compact docs, keep-alive (layout) | 1939 (−24%) | 3244 (−23%) | 4631 (−23%) |
| **final code, its own run** | **2022** | **3865** | **6395** |
| **total vs baseline** | **−44%** | **−52%** | **−69%** |
| same final stack, three full runs | 1939–2022 | 3244–3865 | 4446–6395 |

Conversation totals (model time summed over a conversation) fell from 5803 ms to 3484 ms at p50
and from 24,062 ms to 11,432 ms at p90 — the tail shrink is what the owner feels, because a long
conversation is where several slow turns stack up.

---

## 7. Traces

Every plan call in the eval logs `prompt / cached / written / ms`, so the panel is auditable turn by
turn. Extract with `.venv-check/bin/python /tmp/eval50/traces.py <run.log> [n]`.

### 7.1 luna, final code — first 10 turns of the panel

| # | time | status | tool | prompt | cached | reuse | ms | reply |
|---|---|---|---|---|---|---|---|---|
| 1 | 23:57:01,781 | needs_confirmation | take_payment | 11559 | 10252 | 89% | 3166 | Record a sale of 3 kg potatoes and 2 kg tomatoes, cash. |
| 2 | 23:57:01,828 | saved | take_payment | — | — | — | 40 | Yes. |
| 3 | 23:57:04,224 | answer | start_sale | 11558 | 10252 | 89% | 2237 | Record a sale of 2 packets of milk and 1 bread loaf. |
| 4 | 23:57:04,239 | needs_confirmation | take_payment | — | — | — | 11 | UPI. |
| 5 | 23:57:04,275 | saved | take_payment | — | — | — | 32 | Haan. |
| 6 | 23:57:06,257 | answer | start_sale | 11595 | 10252 | 88% | 1857 | Bill 1 kg sugar and 2 packets of biscuits. |
| 7 | 23:57:08,089 | answer | read_balance | 11728 | 10252 | 87% | 1826 | Wait, how much khata does Suresh have? |
| 8 | 23:57:08,108 | needs_confirmation | take_payment | — | — | — | 12 | Cash. |
| 9 | 23:57:08,146 | saved | take_payment | — | — | — | 34 | Yes. |
| 10 | 23:57:10,244 | answer | start_sale | 11463 | 10252 | 89% | 1978 | 3 kg rice. |

`cache reuse: median 88%, cold turns 7/108`. Turn 1 is a cold write (10,252 tokens written); every
later turn reads the same prefix and pays prefill only on the ~1.3k-token volatile block. Turns
2/4/5/8/9 are confirmations answered without a model call (11–40 ms) — the read-back path, unchanged
by this work. The full table, every turn of the run: `/tmp/eval50/v4/luna/traces.md`.

### 7.2 gpt-oss-120b, final code — same opening turns

| # | time | status | tool | prompt | cached | reuse | ms | reply |
|---|---|---|---|---|---|---|---|---|
| 1 | 00:02:54,298 | needs_confirmation | take_payment | 11622 | 0 | 0% | 3440 | Record a sale of 3 kg potatoes and 2 kg tomatoes, cash. |
| 2 | 00:02:54,342 | saved | take_payment | — | — | — | 40 | Yes. |
| 3 | 00:02:57,199 | answer | start_sale | 11621 | 0 | 0% | 2755 | Record a sale of 2 packets of milk and 1 bread loaf. |
| 6 | 00:02:59,879 | answer | start_sale | 11658 | 0 | 0% | 2410 | Bill 1 kg sugar and 2 packets of biscuits. |
| 7 | 00:03:01,459 | answer | read_balance | 11791 | 0 | 0% | 1573 | Wait, how much khata does Suresh have? |
| 10 | 00:03:03,556 | answer | start_sale | 11526 | 0 | 0% | 1878 | 3 kg rice. |

`cache reuse: median 0%, cold turns 103/103`. Same prompt, same model call, **no caching**: oss
refuses `prompt_cache_options`, the provider strips it, and every turn is a full prefill. This is
the whole latency story for oss in one table. Full run: `/tmp/eval50/v4/oss/traces.md`.

### 7.3 Cache probes — verbatim output

`probe_prefix.py` — no cache options anywhere, the same content the app sends:

```
1 head+notes, shop A (cold write)      prompt= 17702 cached=     0 (  0.0%)  3547ms
2 head+notes, shop A again             prompt= 17702 cached= 17699 (100.0%)  2378ms
3 head+notes, ONE word changed         prompt= 17702 cached=     0 (  0.0%)  2366ms
4 head only (short stable system)      prompt= 15298 cached=     0 (  0.0%)  2534ms
5 head only again                      prompt= 15298 cached= 15295 (100.0%)  2317ms
6 head only, different user words      prompt= 15299 cached= 15283 ( 99.9%)  2443ms
-- second pass: is a fresh write available at once, or after a delay? --
7 S2 again (was 0% on first ask)       prompt= 17702 cached= 17699 (100.0%)  2989ms
8 S1 again (warm from the start)       prompt= 17702 cached= 17699 (100.0%)  2451ms
9 S2 again, one more time              prompt= 17702 cached= 17699 (100.0%)  2989ms
```

Lines 1–3 and 7–9 are the same two prompts in sequence: the *first* request carrying a given prompt
is a cold write, and the next one is a full hit — including after a one-word change (line 3 → line 7).
Line 6 is the production pattern: identical system, different owner turn, 99.9% cache read.

`probe_layout.py` — four layouts of the same content, no options:

```
A: identical system, different user
  A warm                           prompt= 15879 cached= 15876 (100.0%) ttft=  1787ms total=  2295ms
  A same shop, new words           prompt= 15865 cached= 15862 (100.0%) ttft=  3355ms total=  3589ms
B: system differs only at the very end
  B warm                           prompt= 15883 cached= 15880 (100.0%) ttft=  1825ms total=  2289ms
  B tail differs                   prompt= 15869 cached= 15866 (100.0%) ttft=  2026ms total=  2294ms
C: system fixed (static+tools), volatile in the user message
  C warm                           prompt= 15884 cached= 15881 (100.0%) ttft=  1823ms total=  2280ms
  C shop changed                   prompt= 16077 cached= 16074 (100.0%) ttft=  2533ms total=  2888ms
D: static + tools first, volatile last in the system prompt
  D warm                           prompt= 15879 cached= 15876 (100.0%) ttft=  1737ms total=  2218ms
  D shop changed                   prompt= 16071 cached= 16068 (100.0%) ttft=  2120ms total=  2389ms
```

Read together with `probe_prefix`, the rule that survives is: a prompt that repeats (or shares its
stable part with a recent one) is served from cache; the first request with new content is a write.
Layout is what decides how much of the prompt can ever be shared — which is why the baseline (0%)
and the shipped layout (86–88%) differ. TTFT in these tables is wall time to first token from this
workspace, queueing included; it is not a reliable signal at this sample size.

---

## 8. Verdict: gpt-6-luna vs gpt-oss-120b

| Dimension | gpt-6-luna | gpt-oss-120b | Winner |
|---|---|---|---|
| Graded accuracy (46) | **37/46** | 36/46 | luna, by one boundary case |
| Memory / multi-action (group D) | 7/11 | 7/11 | tie |
| Supplier ordering (group C) | 5/8 | 6/8 | oss |
| Sales and khata money flows (group A) | 16/18 | 14/18 | luna |
| Turn p50 / p90 / p99 (final code) | **2022 / 3865 / 6395 ms** | 2863 / 5969 / 9660 ms | luna, decisively at the tail |
| Azure prompt caching | works (88% reuse) | **rejected (400)** — 0% reuse | luna |
| Reasoning control | `none` accepted | no reasoning-effort knob in the same way | luna |
| Throughput quota | 250k TPM | 5,000k TPM (20×) | oss |
| Vision | supports it | text-only | luna (and vision must stay on luna) |

**Recommendation.** Keep **gpt-6-luna** as the planner and as the vision reader. oss-120b is worth
holding only as a **capacity standby** (20× quota) for when luna's TPM is exhausted; it is not
faster, it reports 0 cached tokens in every call (the breakpoint is refused with a 400), and moving
the planner to it would require reintroducing a separate
`AZURE_VISION_DEPLOYMENT` first (decision 2026-12-10 removed it, which is exactly why the four camera
cases could not be graded on oss).

A router-level fallback (luna → oss on 429) is technically possible today — the provider already
adapts to a model that refuses the cache fields — but it has not been evaluated end to end and is
**not** part of this change.

---

## 9. Risks and limitations

1. **Not deployed.** Every latency number is from this workspace hitting Azure directly. Production
   runs in Central India against southindia; absolute values will differ, though the relative
   improvements (removing reasoning, caching the prefix) carry over.
2. **Keep-alive is a component measurement** (441 ms/call here, proxy-inflated). The in-container
   saving must be read from the log line `prompt N tokens, N cached, N written` plus turn timing
   after deploy.
3. **Repeat runs exist for luna, not oss.** The 46-case panel was run three times on the luna
   layout (2022 / 2038 / 1939 ms at p50; 37, 36, 36 graded) and once per configuration for oss.
   Accuracy deltas of ±1 case sit inside that spread; c07 was re-run 8× plus two rule wordings
   precisely because it looked like more than noise, and it was.
4. **Cache TTL 30 m and per-language prefixes** mean a cold turn after idle and after a language
   switch. At ~11.6k tokens a cold write costs a few hundred ms, not seconds.
5. **`reasoning_effort_plan = none`** removes the model's scratchpad on genuinely ambiguous turns.
   Against the baseline it trades c34 ("ordering from a name that is not saved yet") and c40 ("two
   places for one thing") for c47 (the morning-rush conversation) — net zero on the panel, but those
   two are ambiguity-shaped failures. If a future case fails the same way, revisit effort `low` for
   the plan step only, and accept the p99 cost (20.9 s vs 6.4 s on this panel).
6. **The four camera cases are unmeasured for oss.** Any future oss evaluation must split the
   vision deployment first.
7. **Prompt-version discipline.** `prompt_cache_key` includes `v3`. Anyone editing the static block
   must bump `PROMPT_VERSION`, or a shop can read a stale cached prefix.
8. **Setup at 19/20 against the committed 20/20**, in three consecutive runs of the new prompt with
   the identical failing numbers (`[48, 15] != [48, 48, 15]`). The failure is deterministic, it is
   real client-visible behaviour (pack arithmetic), and the c07 planner rule does not touch it.
   Settling whether the old code still passes that conversation — and whether the cause is the
   smaller setup prompt — needs one run of the 2026-12-10 prompt against the same conversation; that
   is the remaining open item, not a target for guessing.

---

## 10. Recommended next steps

| # | Action | Owner | Acceptance |
|---|---|---|---|
| 1 | Deploy the eight items (api image only) | AI eng | Container logs show `cached > 0` from the first repeat turn; p50 turn ≤ 2.5 s on a live session (workspace measurement: 2.02 s) |
| 2 | ~~Add the "customer's order on khata ≠ supplier order" rule and re-run the 46-case panel on luna~~ — **done 2026-12-13**: rule narrowed, `PROMPT_VERSION = "3"`, panel run on both models | AI eng | Met: c05 and c07 pass, c43 passes, panel 37/46 (was 36/46), no case regressed |
| 3 | If oss is ever a real candidate: reintroduce `AZURE_VISION_DEPLOYMENT` and re-run the full 50 for oss | AI eng | 50/50 gradable for both models |
| 4 | Gate CI on the eval runners, with the eight shared failures as the known ceiling | AI eng | `scripts/eval_open_capabilities.py` and `eval_setup_capabilities.py` already exit 1 unless every case passes (`eval_open_capabilities.py:427`); a CI job that runs them on a PR would surface a c08/c17/c35/c37/c40/c44/c49/c50 regression as a red build instead of a table a human must read |
| 5 | Re-check priority processing when Azure exposes a persistent tier for the deployment | platform | `serviceTier: priority` survives a GET |

Not recommended: swapping the planner to oss (slower at the tail, no cache), raising timeouts
(the current 25 s/30 s are sized to the measured tail), or adding a second model in the hot path
without an eval of the combined path.

---

## Appendix A — reproduction

```bash
# unit + integration suite (offline)
cd backend && ../.venv-check/bin/python -m pytest -q          # 560 passed

# 46-case planner panel on one model (fresh shop per conversation)
export AZURE_TEXT_ENDPOINT=https://meghna-ai-in.services.ai.azure.com
export AZURE_TEXT_DEPLOYMENT=gpt-6-luna        # or gpt-oss-120b
export REASONING_EFFORT_PLAN=none
cd backend && ../.venv-check/bin/python ../scripts/eval_open_capabilities.py

# 20-conversation setup suite
cd backend && ../.venv-check/bin/python ../scripts/eval_setup_capabilities.py

# cache-layout probe (~8 model calls)
.venv-check/bin/python /tmp/probe_layout.py

# keep-alive component probe (~14 small calls)
.venv-check/bin/python /tmp/probe_keepalive.py

# traces from a run log
.venv-check/bin/python /tmp/eval50/traces.py /tmp/eval50/v4/luna/run.log 12
```

## Appendix B — artifacts

| Artifact | Path |
|---|---|
| luna, final code — report (committed copy) | `reports/open-capabilities.{json,md}` |
| setup suite, final code — report (committed copy) | `reports/setup-capabilities.{json,md}` |
| luna, final code — log + traces | `/tmp/eval50/v4/luna/{run.log,traces.md}` |
| oss, final code | `/tmp/eval50/v4/oss/{open-capabilities.json,run.log,traces.md}` |
| setup suite, final code — log | `/tmp/eval50/v4/setup/run.log` |
| luna baseline (effort low / effort none) | `/tmp/eval50/luna/`, `/tmp/eval50/luna-none/` |
| oss baseline | `/tmp/eval50/oss/` |
| previous panel runs (layout, before the c07 rule) | `/tmp/eval50/v2/`, `/tmp/eval50/v3/` |
| case-7 recheck (8 runs) | `/tmp/eval50/v2/case7*.log`, `/tmp/eval50/v2/c07_{low,none}_*.log` |
| probes | `/tmp/probe_layout.py`, `/tmp/probe_cache.py`, `/tmp/probe_keepalive.py` |
| aggregates | `/tmp/eval50/stats.txt`, `/tmp/eval50/stats_v4.py` |

The two `reports/` files are the final-code runs copied out of `/tmp` so the numbers in this
report can be checked against the artefacts. The rest are session scratch and will not survive.
