# Decisions

## Routing budget is a runaway guard, not a quota (2026-12-10)
Azure's daily token ceiling in `backend/app/routing/catalog.py` was set to ~50M (was 800k, which
let the post-setup prompt of ~17k tokens through only ~47 turns a day and silently dropped Azure
after that — it looked like "Azure not being called"). Rule: a budget gate must sit far above real
use so it only trips on runaway loops; when it does trip, `available()` logs the skip reason
("azure-oss: skipped, over token budget 812k/800k") and /api/routing shows `exhausted_since` for
that model. Never drop a provider silently again.

The usage ledger charges the `prompt_tokens`/`completion_tokens` the provider reports
(`OpenAICompatClient.last_usage`, set from the response `usage` block); the `len//4` estimate is
only the fallback for providers that send no usage.

## Timeouts sized to the observed provider, not the wish
PROVIDER_TIMEOUT_SECONDS=10, PLAN_DEADLINE_SECONDS=15 (was 4/6). Azure answers gpt-oss plans in
1.5–3.4 s observed; 4 s killed slow turns and left the fallback ~2 s. Never ship a timeout under
the provider's measured p95.

## gpt-oss-120b stays the planner until gpt-5-mini is deployed
gpt-5-mini is deployable on Azure Foundry (Global Standard, no registration) but no deployment
named anything like it exists on meghna-ai-in (404 on `gpt-5-mini`, `-2`, `gpt-5.1-mini`); calling
the model id without a deployment returns 404 invalid_request_error. To switch: create the
deployment, set AZURE_TEXT_DEPLOYMENT, and keep the catalog entry's `model` in sync with it.
