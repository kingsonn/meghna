# Shelf pricing and release checks

## Mobile follow-up on 30 December 2026

This section supersedes the pricing instructions below. Store setup uses the photo for names and quantities. A printed MRP does not set a new product's price. Listen for the item name and position, then give its MRP after the double tone. Repeat for each item. Review the whole list and confirm once. If playback fails twice, tap to replay the question without resubmitting the operation.

The last December 13 commit was 2c3a83a. The changes through cc7ee84 were concentrated on the door and onboarding. The December 13 counter already opened a spare recorder, could leave the screen showing a dead listen after a clean socket close, and could return to wake-word mode after camera errors. The December 29 grouped prompts and use of printed prices also conflicted with one-at-a-time accessible setup.

Two English mobile Chromium runs used the built app with a disposable shop. They simulated sign-in, camera and microphone hardware and used real Azure vision and Sarvam speech. The track ended before price one and the socket closed before price two. The runs saved ₹35 and ₹35, then ₹35 and ₹25, only after a spoken yes. Two requests hit the six-second deadline and recovered on retry. The subsequent build allows twelve seconds and gives a waiting cue. Brand OCR varied. The Windows WebKit build lacked Web Audio, so iOS playback remains unverified. Physical device and noisy-room testing remain open.

Run `python scripts/mobile_voice_smoke.py` after `npm run build` with Playwright Chromium installed. Supply a deployed HTTPS origin as the argument to exercise its web assets with simulated APIs, including two failed speech requests. Run the backend suite against a separate PostgreSQL database and Redis. The prior container tag for both services is 601bc36.

The legacy streaming check exposed a sequenced answer followed by two copies from the speech synthesizer. The output serializer now leaves replies to the control channel. One Marathi transcription turned ₹35 into ₹30 and the test withheld confirmation. During review the owner can say “second item’s MRP 35 rupees”, “दूसरे का एमआरपी ३५ रुपये” or “दुसऱ्या वस्तूचा एम आर पी ३५ रुपये”. This replaces the pending proposal and requires a fresh confirmation.

## December 29 history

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

## Live verification on 29 December 2026

The first run on the pricing branch used Azure GPT-6 Luna with the repository shelf photograph and Sarvam Bulbul v4 Flash / Saaras v4 for speech. Test data stayed in a disposable PostgreSQL instance. The app ran locally with outbound delivery credentials omitted. Synthesized speech exercised the English PCM socket and Hindi and Marathi audio uploads. All three saved two products at ₹20 and ₹30 after a spoken confirmation. Brand spelling still varied across reads. No physical handset or noisy-room test was performed.

The initial broader run passed 17 of 20 setup and 38 of 50 open-shop conversations. The open-shop run used hashing embeddings and a disabled worker. Targeted retests are separate from those initial totals.

- Setup retests passed camera selection, per-unit prices, one-at-a-time photo pricing, Marathi quantity correction and explicit box multiplication. The glasses-removal case still expects the shop to open despite a missing bread price. The corrected flow retains both products, changes the named poha price and asks for the missing bread price. It never silently deletes the first product.
- Open-shop retests passed onboarding from a supplier card, split phone numbers, a number-only slip, a supplier sharing a customer name, and a combined sale and supplier order. Order lines now use a separate session field and require independent confirmation. Earlier retries included unsuccessful or slow card reads.
- Remaining limitations include fractional stock, ambiguous mixed ledger and sale instructions, note replacement, simultaneous tasks, follow-up wording after an order edit and a long closing / reopening conversation. Whole-unit inventory cannot represent a fractional kilo. The tested half-kilo sale is refused before billing instead of charging for a full kilo. Use separate commands for complex transactions. Review the spoken totals and names before confirming.

For rollback, restore the pre-release API image tagged 5e67a94 and web image tagged cc7ee84. Both manifests were verified in the registry before release. No database migrations were added. Finish or cancel outstanding supplier drafts before rolling back because the old API does not read the new supplier cart field.

### Release follow-up

In each language two separate live WebSocket connections supplied the same ₹35 price. The first priced one product, the second priced the other and the product table stayed empty until the spoken yes. Both prices were then present. The live mixed sale, order and note runs exposed a payment keyword being accepted as consent to an unrelated ledger entry. The guard now keeps that proposal pending. Scenarios 44, 48 and 49 passed on targeted replay. The queue also retains an explicit post-adjustment stock check without repeating already executed cart operations. These are focused reruns, not a second full benchmark.
