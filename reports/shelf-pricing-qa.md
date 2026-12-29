# Shelf pricing and release checks

The checkout matched GitHub main at cc7ee84 for the application sources. The downloaded folder lacked Git metadata and the MediaPipe WebAssembly file. The runtime file was recovered from that revision. Differences in local environment examples and missing project notes were left outside the fix.

## What failed

| Stage | Finding | Change |
| --- | --- | --- |
| Photo and price entry | An 11-item photo raised a validation exception after the last price. The voice handler caught the exception and returned a generic reply. | Camera scans accept up to 60 lines. The accumulated draft no longer hits the old ten-item proposal limit. |
| Draft | Nested changes could escape SQLAlchemy change detection. The API could also return the previous question in its setup data. | Edit an independent copy and return updated queue data. |
| Listening | A non-echo transcript arriving in the 1.2 seconds after audio stopped could wait for a future stop event. | Schedule it on arrival while retaining the echo filter. |
| Confirmation | Only eight lines were named. A long browser speech request could exceed 400 characters. | Read all lines and split HTTP speech requests. Recheck the shared draft before accepting a stock confirmation. |
| Write | Product and alias writes committed inside the loop. A later error could leave earlier lines in stock. | Flush inside the batch and let the confirmation transaction commit it. |
| Delivery | The workflow built images without running tests. The voice dependency could upgrade to a different serializer interface. | Test before publishing, pin Pipecat 1.19.0, and use its list interface. |

## Reproduction and verification

Use the verify job in `.github/workflows/build-push.yml` as the clean-room recipe. The backend suite resets the demo shop. Only use a disposable database and an isolated Redis instance. Keep application .env files out of the test working directory. Local verification used Python 3.12, PostgreSQL 19, Redis 7, Node 26 and mock AI providers. CI targets PostgreSQL 16 and Node 24.

The regression cases in `backend/tests/test_setup_scenarios.py` exercise the actual camera and turn endpoints with controlled vision results. They check multi-price and single-price replies, repeated prices, incomplete lists, changed drafts, rollback and final product records. The voice tests inject frames. Browser tests check text splitting. These checks do not measure transcription or recognition accuracy.

## Before production

1. Use a staging shop and real phones in Hindi, Marathi and English. Scan four products with one printed price, give two prices together, then immediately repeat the last price for the remaining product. Verify the names, quantities and prices before and after one confirmation.
2. Repeat with eleven products, an interrupted read-back, a second device and a network drop. Check the entire spoken list fits the proposal lifetime. Very large batches may still outlast the two-minute confirmation window.
3. Run the live setup and open-shop evaluations with approved provider credentials and a separate test shop. Historical reports record a missed pack conversion and 13 failed open-shop conversations. These results predate this change.
4. Verify the GitHub check and staging image before rollout. Compare failed turns, repeated questions and duplicate stock movements against the previous release. Retain the previous image for rollback. No schema change is required.
