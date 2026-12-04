# BLOCKERS

B1 RESOLVED (dev machine): pnpm install, pnpm test, api:test, Playwright and the Docker images all run. Original note: Sandbox has no network + no reachable Node: deps cannot install here. Core stays zero-dep; run pnpm install && pnpm test && pnpm demo:phase1 on a dev machine/CI. apps/web needs pnpm install before next dev.

B2 Sandbox write channel intermittently drops larger writes (zombie powershells compound it). Every file here was verified post-write; delivery notes contain authoritative sources if anything looks truncated.

B3 Errata vs FIRST chat delivery: E1 mailer h-rear-lid fold -90 -> +90 (lid folds back over opening). E2 STE upward flaps now CCW on disk; old ste.golden.json needs those 4 polygon arrays reversed (tuck-top-front, tuck-top-back, dust-top-left, dust-top-right, all 3 cases). On-disk templates.ts supersedes chat version.

B4 RESOLVED: RSC MIN_JOINT check restored in core.ts (inserted after ASPECT).

B5 Partly resolved: CF2 writer and Ghostscript PDF/X-4 (D62) are done. The SVG artwork texture in 3D is done (D66). Still deferred: server share links, crash-lock diagonals (D14), fin-seal pouch math (D15).

B6 Channel behavior characterized: "timed-out" write commands actually COMPLETE late in the background. Protocol: after any timeout, WAIT ~15s and RE-VERIFY before retrying - blind retries caused duplicated file content (caught and repaired in design.ts, types.ts).

B7 PARTLY RESOLVED (D62): services/prepress converts and structurally verifies PDF/X-4, and the API export uses it when PREPRESS_URL is set. Still open: veraPDF (full ISO 15930 validation) is not installed, total ink coverage is NOT_RUN, and ECI ICC profiles must be supplied per deployment. Original note: Ghostscript + pikepdf + veraPDF live in services/prepress (Python, not scaffoldable in this sandbox). packages/preflight deliberately reports IMAGE_DPI/TAC/FONT_EMBEDDED as NOT_RUN rather than guessing; the export endpoint must refuse PDF_X4 kind until the converter is reachable - never emit metadata-only PDF/X (Law #5).

B8 GSTIN/Udyam LIVE lookup APIs (gst.gov.in / udyamregistration.gov.in public endpoints) require network + rate-limit handling + captcha strategy at the API layer; packages/marketplace owns format validation and the admin document-check gate. The verify endpoint must combine BOTH before flipping status to verified.

B9 RESOLVED: shell channel intermittent this session (large writes bounce, complete late after zombie cleanup). Mitigation used: micro-chunked writes + verify-after-write + Stop-Process on CPU-0 zombies. No repo impact.

B10 RESOLVED (D67): POST /webhooks/stripe and /webhooks/razorpay verify the gateway HMAC over the raw body, record each event once (replays answer 200 with duplicate: true) and change credits and plan through packages/collab applyPayment. POST /billing/checkout starts a Stripe Checkout session or a Razorpay order or subscription. Exports and artwork renders go through a BullMQ queue when REDIS_URL is set, exports are stored on S3 when S3_BUCKET is set, and the API and web app report errors to Sentry when SENTRY_DSN is set. docker compose runs redis (host port 6380) and an S3 mock (adobe/s3mock, port 9090). Covered by apps/api/test/e2e.test.mjs and packages/collab/test/collab.test.ts. Still open: checkout and webhooks are tested with locally signed payloads only, never against live Stripe or Razorpay test accounts; Sentry is tested against a stub DSN only. Original note: Not built yet, no code reads their env vars: Stripe/Razorpay checkout and webhooks (credits are granted by the ledger only), BullMQ/Redis job queue (exports run inline), S3 storage, Sentry. Each needs accounts and keys; .env.example lists them as unused.
B11 RESOLVED (D66): packages/ai/src/artwork converts panel artwork SVG to Konva node configs and back. Positions, sizes, fills, strokes and data-URI images round-trip, and markup it does not model is passed through unchanged. The editor draws each art layer as draggable Konva nodes and writes every move or fill change back to the stored SVG as one undo step. The 3D fold viewer rasterises a flat-sheet SVG (composeSheetSvg) into a CanvasTexture instead of role colours. Covered by packages/ai/test/konva-bridge.test.ts and apps/web/e2e/artwork-bridge.spec.ts. Original note: Not built yet: Konva <-> SVG round-trip bridge in the editor and real artwork textures in the 3D fold viewer (it still uses role colours).
B12 Local dev: another app may already listen on 127.0.0.1:3000. Playwright therefore starts its own server on 127.0.0.1:3100 (E2E_PORT).
