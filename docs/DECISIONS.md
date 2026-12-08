# Decisions (ADR log)

Format: context → decision → consequences. Newest at the bottom.

## ADR-001 · Claude Runner instead of the Anthropic SDK (2026-11-06)
**Context.** Spec §5.1/§15.1 specifies `AnthropicProvider` with `ANTHROPIC_API_KEY`. At kickoff Srijoy chose "no LLM API keys anywhere; all AI through a Claude Runner and MCP". (His message cited §5.0/§10.3, which the v1.0 PDF does not contain; he confirmed the Runner approach.)
**Decision.** `ClaudeRunnerProvider` implements `LLMProvider` by running the local Claude Code CLI as a subprocess:
`claude -p --output-format json --model <tier alias> --system-prompt-file <tmp> --json-schema <schema> --tools "" --strict-mcp-config --no-session-persistence --setting-sources ""`, prompt on stdin (avoids the Windows 32k command-line limit). For Ask SIGNAL the runner may pass `--mcp-config` pointing at SIGNAL's own read-only MCP server. Never `--bare` (it ignores OAuth and requires an API key).
Verified 2026-11-06 against CLI 2.1.319 `--help` and code.claude.com docs (headless, cli-reference, legal-and-compliance). A probe call returned keys `type, subtype, is_error, result, structured_output?, total_cost_usd, usage, modelUsage, session_id, …`. **A failed auth came back with `subtype: "success"` and `is_error: true`**, so the runner treats `is_error` as authoritative.
**Terms.** Docs permit an end user signing in to the unmodified CLI with their own subscription; products for *other* users must use API keys. SIGNAL is single-user and local, so it stays inside that line. Must not be shared or hosted for others in Runner mode. Subscription 5-hour and weekly limits are shared with interactive Claude use, so the router caps concurrency (default 2) and daily calls.
**Consequences.** No token-level prompt caching control and no Batches API (§15.2). Instead SIGNAL caches responses itself and batches items into one call. `total_cost_usd` is a client-side "API-equivalent" estimate; the ledger stores it and the budget guard (§15.3) applies to it, which keeps the degrade paths meaningful. Auth failures mark the provider unhealthy, and the brief degrades per §16.4.

## ADR-002 · Infra in Alpine WSL Docker, apps native (2026-11-06)
Postgres 16 + pgvector (`pgvector/pgvector:pg16`, host port 5442) and Redis 7 (6390) run in the WSL distro's Docker as compose project `signal`. api/worker/scheduler/web run natively on Windows, because the Runner needs the host's `claude` login. `docker-compose.yml` also defines app services (profile `full`) for a future Linux/VPS deploy, where the runner calls a `claude` installed in the worker image. Ports chosen to avoid the user's other projects (3000, 5173, 5433, 6379, 55432).

## ADR-003 · Task runner `scripts/dev.py` (2026-11-06)
There is no `make` on the Windows host. `scripts/dev.py` implements up/test/seed/mock/check, and a thin `Makefile` delegates to it so the spec's `make up` etc. still work on Linux/WSL.

## ADR-004 · SPEC.md generation (2026-11-06)
`docs/SPEC.md` is generated with `pdftotext -layout` + `scripts/pdf2md.py`. Prose is verbatim. Tables and code are preformatted blocks in their original layout. Emoji glyphs the PDF font could not map are dropped.

## ADR-005 · Python 3.12 via uv, Next.js 16 (2026-11-06)
Host Python is 3.14, but the spec says 3.12. uv pins 3.12 for wheel availability (fastembed/onnxruntime, asyncpg). Next.js 16.4.5 and @playwright/test 1.65.0 are current on npm today.

## ADR-006 · Model tiers → CLI aliases (2026-11-06)
`config/budget.yaml`: fast = `haiku` (claude-haiku-5-5), balanced = `sonnet` (claude-sonnet-5-5), deep = `opus` (claude-opus-5-5). Verified at models/overview and model-config docs. Prices come from published API pricing, stored in config and used only for notional cost.

## ADR-007 · Job queue: Arq + inline fallback (2026-11-06)
`signal_core.jobs`: with `SIGNAL_USE_REDIS_QUEUE=true` jobs go to Arq/Redis (idempotent `_job_id = name:key`). Otherwise they run inline (tests, single-process dev). Every attempt goes in `jobs`. After 3 failures a job is `dead` (dead-letter list for Ops). The scheduler claims due routines (sets `last_run_at`) before enqueueing, so a slow run is never double-fired.

## ADR-008 · Auth details (2026-11-06)
Signed session cookie (itsdangerous, 30 days, HttpOnly, SameSite=Lax) plus a double-submit CSRF cookie and the `x-csrf-token` header on writes. Bearer API token (sha256-hashed) skips CSRF. Login is limited to 10/min per IP, and the account locks for 15 min after 5 failures. The web app proxies `/api/*` to the API (Next rewrites), so cookies stay same-origin.

## ADR-009 · Mock providers (2026-11-06)
MockProvider looks up `fixtures/llm/<task>/<hash12>.json` first, then a deterministic per-task generator that only quotes input text, so mock outputs pass the same truth validators as live. MockEmbeddingProvider is a hashed bag of words with bigrams (384-d), so cosine tracks lexical overlap and dedupe/cluster tests stay deterministic.

## ADR-010 · Playwright uses installed Chrome locally (2026-11-06)
The sandbox blocked the Playwright browser download (cdn.playwright.dev ENOTFOUND from node). Locally, e2e uses `channel: "chrome"` (installed Google Chrome; override with `PW_CHANNEL`). CI uses the bundled Chromium.

## ADR-011 · Ledger writes in their own transaction (2026-11-06)
`llm_calls` rows are committed independently of the caller's transaction, so failed or blocked calls still count toward the budget even when the caller rolls back.

## ADR-012 · Starter source pack verified live (2026-11-06)
`scripts/verify_sources.py` probed all 59 sources in `config/sources.yaml`. **54 enabled sources returned entries**; 5 are credential/flag-gated (Reddit, Product Hunt, X, IMAP, capture) and disabled by default. Changes from the spec's examples after verification:
- **Anthropic has no official RSS** (`/rss.xml`, `/news/rss.xml`, `/news/feed` all 404). Using the community mirror `Olshansk/rss-feeds` (tier 2, noted in `terms_note`). Primary-source tracing links to anthropic.com.
- LangChain blog (no entries at any feed URL), Mistral and Meta AI (no feeds) were dropped. Moneycontrol returns 503 to non-browser clients, so it was replaced by Analytics India Magazine and MediaNama.
- Karpathy YouTube channel id corrected to `UCYO_jab_esuFRV4b17AJtAw` (taken from the channel page).
- GitHub watched-repo releases use public `releases.atom` feeds (no API quota). GitHub's robots.txt allows `/trending` and `releases.atom`.
- Network behaviour of this host: ~60 parallel requests cause timeouts and disconnects. The polite client caps global concurrency at 6, with a 45 s timeout, 2 retries, 1 s per-host spacing, 3 s for arXiv (its API terms) and 0.1 s for the HN Firebase API.

## ADR-013 · Ingest pipeline shape (2026-11-06)
- Fetches run concurrently per source (each in its own transaction). **Dedupe + prefilter run afterwards as one sequential "screening" pass, oldest first**, so every item is compared with committed items from all sources. Doing it inline missed cross-source duplicates.
- Near-duplicate = SimHash ≤ 3 bits **or** embedding cosine ≥ 0.95 **or** 3-shingle containment ≥ 0.90 among the 5 nearest embedding neighbours. Containment was added because syndicated copies of short feed items change SimHash too much. On the fixture set, same-event rewrites reach 0.84 containment and true copies 1.0.
- When two sources race to insert the same canonical URL, the loser's signal metadata (HN points, stars) is merged into the winning row.
- Full-page text extraction is not done at ingest for feed items (the feed body is used). It happens for captures and, from M2, for items that pass the prefilter, which saves thousands of page fetches a day.
- Mock mode only fetches fixture sources (`params.fixture=true`) through `FixtureTransport`, so mock mode never touches the network.
- Captures are a user-directed single-page fetch, so robots.txt is not applied (crawlers/feeds still honour it). Captures have a 4 s timeout and always create an item.
- Prefilter keywords match case-insensitively with plural tolerance. A lone, generic, one-word keyword hit counts half (it stopped "former agents" in a history story from passing).

## ADR-014 · Fictional fixture corpus (2026-11-06)
Tests and the mock-mode demo use `signal_core.fixtures_corpus`. Every company, product and event in it is fictional (Nimbus AI, Orchid Labs, Kestrel, Tessera, Digital Standards Board…) and all URLs are `.example`. Demo content therefore can never be mistaken for real news, which honours the never-invent-facts rule even in demo mode. Secondary outlets deterministically paraphrase the shared fact sentences (names and numbers verbatim). Twenty syndicated copies provide the dedupe recall set.

## ADR-015 · Scoring, clustering and judgement details (2026-11-06)
- **One judge call per story.** The spec rates impact and durability with the LLM and relevance with P3. To save calls, P3 `relevance_judge` also returns impact, durability and content/build/learn potentials (balanced tier, top 60 only). The deterministic pass runs first; the judge refines only the top of the list.
- **Thresholds are per embedding model.** `scoring.yaml` keeps the spec defaults (join 0.82, merge 0.88) for bge-small. Measured on the fixture corpus, same-event pairs score ≥ 0.82 and different events have p95 0.67. The mock embedder gets calibrated overrides (join 0.42, merge 0.60). Relevance maps raw cosine onto 0–1 with a per-embedder `[cos_at_0, cos_at_1]` scale.
- **Entity compatibility rule for joining.** If both sides name *specific* entities (models, products, repos, papers), they must share one. Otherwise ≥ 1 shared entity is enough, and if either side has none, cosine alone decides. Without this, "Nimbus-4 launch" and "Nimbus-3 price cut" (same company, cosine 0.865 with bge) merged.
- Enriched entities are kept only if they literally appear in the item (anti-hallucination), and quote spans must be verbatim (`signal_core.truth`). Insight sentences without a resolvable `[item_id]` are dropped. If nothing verifiable survives, an extractive cited summary is stored instead.
- **Preference model.** L2 logistic regression in numpy (no scikit-learn), retrained after each explicit feedback and nightly. It needs ≥ 6 labelled stories; before that `learned = 0.5`. With the spec's 0.05 weight, feedback moves rankings gently: the acceptance test checks that scores and order change, not that the #1 story falls.
- **Topic nudges** are bounded to ±20% per calendar month. At a month boundary the previous drift is folded into the base weight (capped 0–2), so learning persists while each month's change stays bounded.
- Embedding with fastembed uses batch 16 and texts clipped to 1,200 characters. The default batch tried to allocate 3 GB in ONNX attention on this machine.
- Ingest is two-phase (network fetch with no DB connection held, then short per-source transactions). Holding a session per concurrent fetch exhausted the pool (20 connections) during the live run.

## ADR-017 · SSRF guard on outbound fetches (2026-11-07)
Flagged by the automated security review. Captures arrive with the API token (bookmarklet, Telegram), so a crafted URL could make the server fetch internal addresses. `PoliteClient` now has a guard, on by default for real network access (`SIGNAL_SSRF_GUARD`): http(s) only, every resolved address must be public (no private, loopback, link-local, multicast, reserved, unspecified or IPv4-mapped internal addresses), redirects are followed manually and each hop re-validated (max 5). Source create/update and `/capture` return 422 for blocked URLs. Injected transports (mock fixtures, tests) bypass the guard, and the test suite disables it globally because respx `.example` hosts don't resolve; the guard has its own unit tests. Residual risk: DNS rebinding between check and connect (no IP pinning). Acceptable for a single-user local app; revisit if hosted.

## ADR-018 · Studio implementation choices (2026-11-07)
- **One writer template** (`prompts/writer/v1.md`) with the platform spec, format rules and rubric injected, instead of near-duplicate `writer_<platform>` files. The grader gets the platform-specific rubric (§7.5 variants). Same behaviour, a third of the prompts to maintain.
- **AI-tell scan = deterministic scanner + the grader's `ai_phrases`.** The grader already reads the draft with fresh context and lists AI-sounding phrases, so a separate LLM pass would double the cost for the same signal. Deterministic hits (banned phrases/patterns, em dash, numbered lessons, bold Unicode, hashtag/emoji/length limits) block Ready. LLM-flagged phrases are advisory highlights.
- **Ready gate** blocks on: blocking AI-tell issues, fact-check `unsupported`, factual sentences (numbers / proper names) not covered by a sourced claim, claims citing unknown ids, high safety flags, and 16+ words copied from a source (§7.8 "quotes under 15 words"). An override needs a written reason (≥ 5 chars) and is stored with the overridden reasons. A human edit re-enters the gate.
- **Ask-me answers** are stored as `raw_materials` (origin `ask_me`; consent toggle → `public`, otherwise `private`) and passed to the writer as `r:<id>` facts. Skipping means the writer gets no personal facts. For build-log seeds the log is the only source of personal facts.
- Every writer call is `user_initiated` (the user is waiting), so budget degrade paths never block an interactive draft at the hard limit. They only downgrade deep → balanced.

## ADR-016 · PWA installability check replaces "Lighthouse PWA installable" (2026-11-07)
Lighthouse 12 removed the PWA category, so the M3 gate checks installability directly: the Playwright spec `e2e/m3-brief.spec.ts` asks Chrome over CDP (`Page.getInstallabilityErrors`) and expects `[]`. Playwright's default contexts are incognito, where Chrome always reports `in-incognito`, so that test uses a throwaway persistent profile (`launchPersistentContext`). The service worker (`public/sw.js`) serves static assets cache-first, pages network-first, and never touches `/api`. Under `next dev` it is registered with `?dev=1`, because dev asset URLs are not content-hashed: assets then go network-first so stale code is never served.

## ADR-019 · Publishing APIs and platform limits (verified 2026-11-07)
Researched from official docs (details and URLs in `config/platforms.yaml`). **LinkedIn:** self-serve "Share on LinkedIn" (`w_member_social`) lets a member post to their own profile via `POST /rest/posts`. Organic carousels are PDF document posts (≤ 300 pages, ≤ 100 MB); native carousels are ads-only. **X:** pay-per-use (~$0.015 per post create), 100 posts / 15 min / user. **Instagram:** Business or Creator account required (Facebook Login with a linked Page, or Business Login for Instagram). Carousels up to 20 items, captions 2,200 characters / 30 hashtags. **Hashnode:** GraphQL `publishPost(input: PublishPostInput!)`. The schema comes from Hashnode's generated starter-kit types because the docs site was unreachable. The PAT goes in a raw `Authorization` header (unverified; third-party sources only). Errors can arrive with HTTP 200, so the client always checks `errors`. Only Hashnode has an API adapter in v1, behind a flag, a token, a Ready gate and `confirm: true` for that specific post. Everything else uses publish-assist (copy + composer link + "Posted" URL), so nothing is ever auto-posted (§7.10).

## ADR-020 · Ask SIGNAL and the SIGNAL MCP server (2026-11-08)
- Retrieval: pgvector cosine over items plus Postgres full-text (`websearch_to_tsquery`) over items, story insights, notes, ideas, build logs and explainers, fused with reciprocal-rank fusion (k = 60). Time phrases ("today", "this week", "last month", "since March 2026") become a date filter. Slash prompts: /compare, /timeline, /explain (→ explainer + cards), /whatchanged.
- The answer comes from P15 using only retrieved chunks. Unknown citations are stripped. With no supported citation, the reply says "Not in your knowledge base yet." and offers a watch. Raw-material entries are never searched by Ask (privacy).
- Streaming: the Claude Runner returns whole responses, so `/ask` with `stream: true` emits the finished answer as SSE token events ("streaming progress", §16.1), not true token streaming.
- **MCP server** `signal_core.mcp.server` (stdio, MCP Python SDK 2.3 `MCPServer`; FastMCP was renamed in 2.x). Read-only tools: `search_knowledge`, `get_story`, `get_item`, `top_stories`, `latest_brief`. `python -m signal_core.cli mcp-config` writes `data/mcp-signal.json`. With the `ask.mcp_tools` flag in live mode the Runner passes it via `--mcp-config` and allows only `mcp__signal` tools. The same config can be added to your own Claude Code or Claude Desktop.
- Metric prompts identify posts by the last 8 hex of the publication id: UUID v7 ids start with a timestamp, so prefixes collide for posts created close together.

## ADR-021 · Docker daemon in WSL (2026-11-08)
The Alpine WSL distro isn't booted by OpenRC, so `rc-service docker start` fails and dockerd doesn't restart after a Windows reboot. `scripts/dev.py infra` now starts `dockerd` detached (`setsid nohup dockerd`) when the daemon isn't answering, then brings up `db` and `redis`. This touches no other project's containers.

## ADR-022 · Windows Application Control blocks compiled files in the venv (2026-11-09)
After a Windows restart, Application Control (Smart App Control) began refusing some unsigned binaries in `.venv`: SQLAlchemy's Cython extensions (`_collections_cy…pyd`), mypy's mypyc build (`fscache…pyd`), and the console launchers `uvicorn.exe`, `arq.exe` and `mypy.exe`. Changing Windows security settings is the user's call, so the project works around it instead:
- `pyproject.toml` `[tool.uv] no-binary-package = ["sqlalchemy", "mypy"]`, with `DISABLE_SQLALCHEMY_CEXT=1` as a build variable. Both install as pure Python; both ship .py fallbacks. Performance targets have large headroom (p95 ~25 ms against 500–1500 ms), and the cost is the same on Linux/VPS.
- `scripts/dev.py` and the Playwright web server start every tool as `python -m <tool>` instead of the `.exe` shims.
- If another package gets blocked later, the error is `ImportError: DLL load failed … An Application Control policy has blocked this file`. Add that package to `no-binary-package` if it has a pure-Python build; otherwise allow the file in Windows Security.

## ADR-023 · Docker on WSL: MTU, slow links, live config (2026-11-09)
- WSL's `eth0` has MTU 1400, while Docker bridges default to 1500, so large TLS downloads stalled. SIGNAL's compose network sets `com.docker.network.driver.mtu: 1400` and image builds use `network: host`. The daemon config and other projects' containers are untouched.
- The npm/CDN link here is slow (~850 KB/s) and pnpm/Playwright downloads time out. The web image installs with `--network-concurrency=2` in a retry loop over a BuildKit-cached pnpm store. The Python image installs dependencies and Chromium in layers keyed only on the lockfiles (retry loop for Chromium), so a code change rebuilds in about a minute.
- Containers run `uv run --no-sync` and the web image starts `next start` directly (no Corepack download at runtime). Compose sets `SIGNAL_USE_REDIS_QUEUE=true` for the multi-container stack.
- There was no `.env`, so everything ran on defaults (mock mode, placeholder secret). Live mode now refuses placeholder `SIGNAL_SECRET_KEY` / `SIGNAL_ADMIN_PASSWORD`. `python scripts/dev.py init-env` creates `.env` (0600) with generated secrets and never overwrites an existing one.
- Windows Application Control later also blocked Next's native SWC and Tailwind's oxide binary. The Windows dev server uses `next dev --webpack` (WASM SWC), but Tailwind still cannot compile there, so dev and tests move into a Linux toolbox container (ADR-024).

## ADR-025 · UI design system: bento light + midnight dark (2026-11-09)
Chosen from `docs/design/directions.html`: direction A ("Bento intelligence") is the light theme, D ("Midnight pulse") the dark theme, and C's editorial header is used on the story page only. Presentation-only change: no API, hook, route or test-id changes.
- **Theme:** `prefers-color-scheme` by default; Light / Dark / System toggle in the sidebar footer (mobile header: one cycle button). An explicit choice is stored in `localStorage["signal-theme"]` and set as `<html data-theme>` by an inline head script before first paint (no flash). `lib/theme.ts` also repoints the `theme-color` metas; the manifest uses the dark colour `#07080a` for the splash.
- **Tokens** (`app/globals.css`, Tailwind v4 `@theme inline`): light canvas `#EEEFF2`, sidebar `#F7F7F9`/`#E3E4E8`, cards white with `#E6E7EB` border, text `#16181D`, muted `#606575` (the spec's `#6B7080` is 4.3:1 on the canvas, so it was darkened to 5.0:1), accent text `#13733A` (5.2:1; `#16A34A` stays as `--signal` for rings and bars only). Dark bg `#07080A`, sidebar `#0C0E11`/`#1A1D22`, cards `#111418→#0D0F12` gradient with `#1C2026` border, text `#E8EAED`, muted `#868C96` (≥ 4.9:1 on every dark surface), signal lime `#C6F432` for the active-nav inset bar, key numbers, progress and focus. Status colours (good/warn/bad/info) are tuned per theme and always paired with text.
- **Components:** `bento` (18 px card), `bento-invert` (the one inverted tile per dashboard: `#16181D` in light, lime-lit graphite in dark), `why-box` (tinted "Why it matters to you"), `.chip` via `<Badge tone>` (soft fills in light, outlined mono chips in dark), `.card-title`/`.label` (muted sans in light, tracked mono caps in dark), `num` (mono metric numerals, −0.04em), styled `kbd`. Primary buttons are ink `#16181D` in light and lime in dark. Lime glows are subtle and off under `prefers-reduced-motion`.
- **Type:** Inter (UI) and JetBrains Mono (numbers, ids, timestamps, kbd) via `next/font/google`; Archivo 800 and Instrument Serif are used only by the story header (`.story-rank` in hot orange `#FF5A1F`/`#FF7A45`, `.story-headline`, `.story-dek`). Source Serif was dropped.
- **Layout:** Today, Gym progress and Ops health/costs are bento grids. Brief story cards show a mono rank, chips, the tinted why box and `j k u p b l x` hints. Studio/Lab Kanban, tables and lists keep their structure with the card styling. Mobile keeps the bottom nav and gains a compact top bar.
- **Review:** `e2e/visual.spec.ts` writes full-page screenshots (light/dark × desktop/375 px) to `docs/design/screens/` without pixel assertions.

## ADR-026 · Real-data benchmark and the engine changes it justified (2026-11-10)
**Method.** A restored copy of the live DB (`signal_bench`, 6,899 non-duplicate items from 56 sources, bge-small embeddings) was the sample frame; the user's `signal` DB was only read by `pg_dump`. Its 300 enrichments, 253 stories and all ledger rows came from the mock provider and were dropped first. `python -m signal_core.ops.bench build …` then:
- sampled 300 items round-robin across sources: 120 the deployed keyword prefilter had rejected and 180 it had passed. Population metrics re-weight the two strata to the corpus (6,082 rejected / 817 passed);
- labelled them with Claude (`bench_label_items`, balanced tier, 15 per call): relevance 0–3 to `config/profile.yaml`, ring, reason. 124 of 300 are relevant (≥ 2);
- built 210 candidate same-event pairs (cosine-stratified 0.40–0.95 within 7 days, mostly cross-source, plus 30 random same-week pairs) and labelled them (`bench_label_pairs`): 54 same event;
- ran the real P1 enrichment (haiku) on all 636 sample/pair items for entities, ring and tech relevance; stored each labelled item's corpus neighbours (cosine ≥ 0.78) as a story proxy; computed keyword-seeded topic centroids from the whole corpus;
- generated 30 Ask questions from relevant items (`bench_questions`), and added each target's 25 nearest corpus items (428 hard negatives) so the Ask corpus is 1,064 items;
- ran the P3 judge on 40 held-out items.
Everything is committed under `fixtures/bench/` (text clipped to 4,000 characters, embeddings as base64 float16). `python -m signal_core.ops.bench run` recomputes every metric offline with the product code (`prefilter`, `compatible`, `apply_scores`, `ask.retrieve`); the clustering part replays `assign_item` + one `merge_pass` in memory and counts LLM tie-breaks as "not the same". `run --baseline` re-measures the pre-ADR engines. Ranking uses 50 pools of 40 held-out (test-split) items; weights were fitted on the train split only.

**Label source and limits.** Labels are Claude judgements, not facts, and are never shown as product output. A second, independent pass by the deep tier (opus) on 60 items agreed exactly on 80%, within one grade on 100%, on relevant/not on 92% (Cohen's κ 0.83, Spearman 0.89). Pair labels look right on inspection but are strict about "series" posts (two OpenAI posts about one launch were labelled different events). The judge and the labeller are both Claude, so the judge's gain is inflated. Clustering thresholds were chosen on the same 210 pairs they are reported on (half-split F1 0.80 / 0.88 shows they are not a fluke). Population prefilter estimates rest on 30 relevant items in the rejected stratum, each weighing ~51 corpus items, so they are noisy. `fixtures/bench/SPOTCHECK.md` has 30 random labels for the user to confirm.

**Found while measuring.** The live DB was seeded in mock mode and then ingested with fastembed: profile vectors were hashed bag-of-words, item vectors bge-small, so every profile cosine was ~0. The prefilter ran on keywords alone (deployed recall ~0.22), and relevance scoring had no embedding signal. `ensure_profile_vectors` now records which embedder made the profile vectors (setting `profile_vectors.embedder`) and rebuilds them on a mismatch.

**Before → after** (full benchmark; "before" = `run --baseline`, the engines as configured before this ADR):

| metric | deployed | before | after |
|---|---|---|---|
| Prefilter recall, relevant items (sample) | 0.76 | 0.88 | **0.94** |
| Prefilter recall, corpus estimate | 0.22 | 0.61 | **0.82** |
| Prefilter pass rate, corpus estimate | 11.8% | 30.9% | 47.6% |
| Prefilter precision, corpus estimate | 0.52 | 0.56 | 0.48 |
| Prefilter ranking AUC | — | 0.76 | **0.81** |
| Clustering pairwise P / R / F1 | — | 0.55 / 0.65 / 0.59 | **0.80 / 0.89 / 0.84** |
| Ranking NDCG@10 / P@7 (held out, no judge) | — | 0.54 / 0.54 | **0.69 / 0.80** |
| Ranking with the LLM judge, n = 40: NDCG@10 / P@7 | — | 0.79 / 1.00 | 0.75 / 1.00 |
| Ask recall@5 / recall@1 / MRR (30 q, 1,064 items) | — | 0.97 / 0.90 / 0.93 | **1.00 / 1.00 / 1.00** |

"Deployed" uses the statuses the live run actually stored; "before" re-runs the old code with today's keyword lists, which had already improved since that ingest. Without the judge the judged subset scores 0.66 (before) and 0.62 (after) NDCG@10; with it both reach P@7 1.0. On 40 items in a single pool these differences are noise.

**Changes kept** (each measured on its own before it was kept):
- **Hybrid prefilter** (`radar/prefilter.py`, `prefilter_hybrid`, `prefilter_min_by_embedder`): score = 0.6·scale(cosine to keyword-seeded topic centroids, 0.60→0.80) + 0.4·min(1, 2·keyword score), pass at 0.55. A centroid is the mean embedding of corpus items naming ≥ 2 of a topic's keywords (falling back to title hits; ≥ 20 items needed), rebuilt after profile changes and nightly (`seed.rebuild_topic_centroids`, `ProfileVector.kind = "centroid"`). AUC by score: one embedding of "topic: kw1, kw2 …" 0.73, keywords alone 0.76, centroids alone 0.77, hybrid 0.81. The old max(cosine, keyword) score with correct bge vectors passes 100% of items at 0.25, so the threshold had to move with the score. 0.55 trades a 48% pass rate (~260 of ~550 items/day, ~18 haiku enrichment calls) for corpus recall 0.82. The mock embedder has no scale entry and keeps the legacy score, so mock mode is unchanged.
- **Relevance from centroids** (`relevance_centroid_scale: fastembed [0.65, 0.85]`): held-out NDCG@10 0.57 → 0.65 with the old weights.
- **Weights refit** on the train split by grid search: relevance, signal, credibility and momentum were free (their sum fixed at 0.50, each ≥ 0.05, momentum ≥ 0); the judge-driven weights stayed fixed. Train optimum relevance 0.40 / signal 0.05 / credibility 0.05 / momentum 0. Held-out NDCG@10 0.65 → 0.69, P@7 0.69 → 0.80. Tier-1 vendor feeds (Vercel 2.1k, OpenAI 1.4k items) are mostly irrelevant to this reader, so signal and credibility correlate slightly negatively with the labels (Spearman −0.09 / −0.04). The labels measure relevance, not importance; importance still comes from the judge's impact score. On real data, relevant items still clear `brief.min_score` 0.55 at the same rate (95% / 100% for grades 2 / 3) while grade-0 items drop from 47% to 42%. `weight_overrides.mock` keeps the spec weights for the mock embedder its fixture tests were written for.
- **Clustering:** entity tags are normalised (unicode dashes, vendor prefixes such as `openai/`, corporate suffixes) and specific names match on equality or whole-word containment of ≥ 2 words. Two shared entities now also make two items compatible when their specific names differ. A story whose items all come from one feed only takes more of that feed at cosine ≥ `same_source_join_threshold` 0.90; feed series (fastapi 0.158 vs 0.159, Python point releases, Vercel changelog, arXiv) were most of the false merges. The sweep (join 0.70–0.95 × merge join+0–0.08 × same-feed none/0.88–0.96) chose join 0.82 (unchanged), merge 0.88 → 0.84, same-feed 0.90 (`cluster_overrides.fastembed`). F1: 0.59 → 0.72 (entities) → 0.84 (same-feed rule).
- **Ask:** FTS ORs the question's words (`ask.fts_mode: any`). With AND, a natural question rarely matched any document, so FTS contributed almost nothing. A local cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2` via fastembed `TextCrossEncoder`) re-ranks the top 10 fused candidates (`ask.rerank`); it is identity with the mock embedder and when fastembed is missing. Alone, each moved MRR 0.93 → 0.97; together they reach 1.00. Top 20 gave the same result at about twice the latency (~1 s per question on CPU). The benchmark is close to saturated; more and harder questions are the next step.

**Not kept / not changed:**
- **Momentum** (distinct sources in the last 24 h minus the 24 h before, mapped to 0–1) is computed and shown in "why", but the train-optimal weight was 0. It only helped when it took weight from signal/credibility. 203 of 300 items have no near neighbour, and relevance labels can't reward timeliness, so its weight is 0 until feedback data exists.
- A BGE query instruction prefix gave the same gain as FTS-any, but items were embedded without it, so it was not adopted.
- Other rerankers (MiniLM-L-12, jina turbo) failed to download on this link and were not measured.
- The spec's adjacent-ring exclusion (tech relevance < 0.6) drops 16 of 124 relevant items (funding, India tech, jobs). It is a spec rule, left for the user to decide.
- Keyword-list fixes (e.g. "open-weight" vs "open-weights", "agentic") were not measured and not changed.

**Locked in:** `tests/integration/test_bench.py` runs the engines in mock mode on a committed subset (`fixtures/bench/regression.json`: 337 items, 121 pairs, 30 questions, committed embeddings, no cross-encoder). It asserts the floors and that the current engines beat the baseline. Re-run `bench subset` only after a measured improvement.

**LLM usage:** 124 Claude Runner calls (24 item-label, including 4 opus agreement calls, 14 pair-label, 2 question, 43 haiku enrichment, 40 judge, 1 runner check). The cross-encoder and embeddings are local.

## ADR-027 · Everything in the app: Telegram off the product surface, trust panels (2026-11-10)
**Decision (user):** drop Telegram; notifications and all interaction happen in the app.
- **Telegram:** removed from Settings → Channels, the routine channel picker, `config/routines.yaml` (`daily_brief`/`weekend_brief` → `[app]`, `cards_nudge` → `[app]`, `metrics_prompts` → `[]` since its step already writes the in-app prompt), onboarding, `.env.example`, the Caddyfile route, USER_GUIDE and RUNBOOK. The backend adapter (`notify/telegram.py`, `telegram_poll.py`, `/telegram/webhook`, the dispatcher branch) and its tests stay, dormant: the channel flag defaults off and nothing targets it. `seed` rewrites unedited routines from config, so existing installs lose the channel after one `seed`.
- **In-app delivery:** the routine engine now also delivers to `app`: a small "ready" notification (`kind` brief / weekly / monthly / cards, with `payload.title` and `brief_id`) that the bell shows. Email stays optional.
- **Browser notifications:** local only. A per-device opt-in (localStorage) in Settings → Channels. While a tab or the installed PWA is open, the shell polls `GET /notifications` every 60 s and shows new briefs, reviews, instant watch hits, due cards, publish nudges and alerts via `ServiceWorkerRegistration.showNotification`; the service worker focuses or opens the target on click. No push service and no VAPID keys; delivery with the browser closed is out of scope.
- **PWA install:** `beforeinstallprompt` is captured at module load (`lib/pwa-install.ts`) and offered as an "Install SIGNAL" card on Today until installed or dismissed.
- **Demo/live badge:** from `GET /health.mode`: a "Demo data" chip in mock mode, a "Live" dot otherwise, and "Degraded" when the latest brief is degraded.
- **How this brief was made:** `GET /briefs/{id}/provenance`, computed from stored rows only: distinct sources fetched in the brief window; items in the window (published, or fetched when undated; captures excluded) and how many passed the prefilter (status not new/prefiltered_out/duplicate); stories considered/eligible (assembly now records `content.stats`), shown and quick hits; AI calls and models from `llm_calls` with the brief's `routine_run_id` (on-demand briefs have no run, so their untagged ledger rows from the 15 minutes before are shown and labelled as such); citations verified = card citation ids that still resolve to a stored item; degraded; generated at (IST in the UI).
- **Report inaccuracy:** one `<ReportInaccuracy>` control (POST `/feedback` kind `wrong` → `user_report` eval case) on brief story cards, explainers, Ask answers, Lab idea pages and the draft fact-check panel. The story page keeps its own button.
- **Change password:** `POST /auth/password` (browser session, current password, current TOTP when 2FA is on; new password ≥ 12 characters, not a placeholder, not the current one; shares login's 10/min/IP limiter). `/me.default_password` is true while the hash still verifies against a `PLACEHOLDER_PASSWORDS` entry (cached per hash); the shell shows a banner that can be dismissed for the session. Sessions are signed user ids and stay valid after a change (single user; rotate `SIGNAL_SECRET_KEY` to sign everything out).
- **Engine quality (Ops):** `GET /ops/bench` returns the last `bench run` summary (prefilter, clustering, ranking, Ask), its run time and the y/n tally of `fixtures/bench/SPOTCHECK.md` ("not reviewed yet" when empty). `POST /ops/bench/run` runs `python -m signal_core.ops.bench run --json` in a child process (about 2 min on the dev machine; its fixture embedder and scratch Ask DB never touch the API process) and stores `data/bench/latest.json`. Until a local run exists, the committed snapshot `fixtures/bench/latest.json` is shown (run 2026-11-10 without fastembed, so no cross-encoder: Ask MRR 0.97 instead of 1.00).

## ADR-028 · Run while logged in, with a WSL memory cap (2026-11-10)
A raw WSL distro is shut down when idle, taking dockerd and the stack with it. Instead of keeping WSL always on, a hidden Windows logon task (`SIGNAL`) runs `scripts/autostart.sh` as root in Alpine. The script starts dockerd if needed, runs `docker compose --profile full up -d`, then holds the VM open with `sleep infinity` for the logon session. `%USERPROFILE%\.wslconfig` caps WSL at `memory=3GB` with `autoMemoryReclaim=gradual`. Measured at rest: about 530 MB for all SIGNAL containers. Nothing is lost while the PC is off: on login the scheduler sees the missed windows, ingests what feeds still carry, and builds a catch-up brief. Rejected: always-on WSL (memory held when unused), Docker Desktop (duplicate engine), a VPS (monthly cost, login on a server).

## ADR-031 · SIGNAL stays in its own memory lane (2026-11-27)
WSL runs one VM shared by every distro and project, so a global `.wslconfig` cap (ADR-028) also limited the user's other projects, and raising it needs `wsl --shutdown`, which stops them. Instead: the global config is disabled (renamed to `%USERPROFILE%\.wslconfig.signal-disabled`, so WSL returns to its default at the next normal reboot, with no forced restart), and every SIGNAL container has its own Docker `mem_limit`: db 512m (with `oom_score_adj -500` so the kernel kills it last), redis 128m, api 1200m, worker 1500m, scheduler 256m, web 384m, toolbox 1800m. If SIGNAL needs more than its share, only SIGNAL's own process is affected; other projects and the database are protected.

## ADR-032 · Personal sources: one newsletter label, and X/Instagram through your own Chrome (2026-11-28)
The user wanted Gmail newsletters, X and Instagram as sources, with personal mail strictly off limits.
- **Gmail:** the `email_in` source opens exactly one named label over IMAP in read-only mode (EXAMINE, `BODY.PEEK[]`), reads the last 7 days, and refuses the inbox and system folders (`[Gmail]/…`, Sent, Drafts, Archive). A Gmail filter decides what lands in that label, so personal mail is never fetched at all, not just filtered afterwards. Credentials: an app password in `SIGNAL_IMAP_URL`, entered by the user. Rejected: inbox-wide access filtered in code (a bug or a mis-sorted mail would expose personal mail), and Gmail API OAuth (needs a Google Cloud project for one user).
- **X and Instagram:** neither offers a free, allowed read API for a personal feed, and SIGNAL runs headless in Docker without the user's browser. [OpenCLI](https://github.com/jackwener/opencli) (Apache-2.0) reads them through the user's own logged-in Chrome via its Browser Bridge extension. `scripts/social_collect.py` runs on Windows, executes the read-only commands in `config/social.yaml` (X following feed + bookmarks, Instagram saved + chosen creators), and writes atomic JSON drops to `data/inbox/social/<platform>/`. The `social_inbox` source ingests them; items dedupe on `x:<id>` / `instagram:<id>`. No cookies or tokens are copied, nothing is posted. It runs only when the user clicks **Fetch X & Instagram** (a per-user `signal-social://` link starts it; the URL carries no arguments, and a click within 5 minutes of the last pass reuses it), with 20 s between commands because automated reading of a personal account is against both platforms' terms; the user accepted that risk for their own account. Instagram rows carry no post id, so the id is a hash of author + caption and the link opens the profile.

## ADR-033 · Fetch on demand, spend Claude only where a brief can use it (2026-11-28)
The user wanted buttons instead of a scheduler, X beyond their follows, and no wasted credits.
- **Action buttons** (Today): *Refresh everything + brief*, *Public feeds*, *Newsletters*, *X*, *Build brief*. Each queues a never-scheduled `action_*` routine in the worker (`POST /actions/{name}`, 202), so runs are recorded and costed like any other; a click while one runs returns the running one. The 30-minute `continuous_ingest` is off. The morning briefs keep their schedule but now start with `ingest_group` (all groups), so a brief is never built on stale data; turning them off is one toggle in Settings → Routines.
- **X:** following + X's algorithmic feed re-ranked by engagement (top 25 of 60) + bookmarks + five topic searches built from the profile's core topics, filtered by X's own operators (`min_faves`, `lang:en`, no replies/retweets, `since:` 3 days). A wide net costs no Claude calls: the local prefilter drops off-topic posts before enrichment. Instagram was removed at the user's request.
- **Credits:** enrichment batches are packed by size (up to 15 full articles or 25 short items per call, bounded by the reply's token cap), and items older than `enrich_max_age_hours` (96) are never enriched — a brief looks back 36–60 h. Unchanged: Haiku for enrichment, Sonnet only for the top 60 relevance checks and top 25 insights, a 7-day response cache, at most 2 parallel Claude processes.

## ADR-034 · A brief is a mix of post types (2026-11-28)
A preference exercise with the user split tech posts along three dimensions: **type** (launch, release, research, deep dive, tutorial, case study, benchmark, tool, tips, opinion, industry, funding, security incident, policy, career, hype), **topic**, and **depth/freshness**. The user wanted every type, all five goals (stay sharp, grow into the next role, find things to build, write publicly, spot market moves), and balanced depth and freshness — so filtering by type would lose value; ranking and mix matter. Implementation: enrichment labels each item's post type (`enrich_items` v2, same call, no extra cost); a story's type is its items' most common type; the brief takes at most 2 stories of one type (the best skipped ones fill a short day); engagement bait (`hype`) never takes a brief or quick-hit slot; the Brief shows a type badge per story.

## ADR-036 · The brief ranks and labels; it doesn't hide (2026-11-29)
The user wants to see everything SIGNAL collected and decide himself, guided by indicators. The brief is now one
ranked list: SIGNAL's top picks first (5–7, labelled "Top pick", same selection rules as before), then **every other
new story** with the **same full analysis** (summary, "why it matters to you", citations, type) and indicator badges —
Low relevance, Hype, Wide lens, Close call — instead of being dropped or capped at 8 quick hits. Hype and wide-lens
stories never take a top slot but are listed. Items the relevance filter dropped are listed at the bottom ("Judged
off-topic") with source, relevance score, closest topic and a one-line Claude summary (fast tier, 40 per call, stored
so it's never paid twice). Everything listed is marked shown, so the next brief brings only what's new. Cost: about
+25–30 insight calls per refresh for the extra stories, plus a few cheap summary calls.

## ADR-037 · Refresh runs on the server; X via a watcher, not a browser link (2026-12-02)
Two failures in real use: a page reload during a Refresh stopped it (the orchestration lived in the page), and the X
step failed silently because Chrome asks "Open SIGNAL social collector?" on every click unless "Always allow" was
ticked (no saved permission was found), and a script-started link without a real click is blocked outright.
Now the click only queues the server-side Refresh; its running state is committed before the job is queued and
cleared when it ends, so any page or reload shows it. For X, the server writes `data/inbox/social/request.json`
(shared folder, cooldown permitting); a tiny watcher on the laptop (`social_collect.py --watch`, started with the
app on request via `--start-watcher`, never at logon; idle 3-second file check) runs the read and reports progress; the worker waits for it (up to
30 s to start, 6 min to finish) and then continues regardless. Trade-off: one idle background process on the laptop
instead of a browser prompt per Refresh — chosen because it removes the silent-failure path, works from any device,
and still reads X only when you press Refresh (90-min cooldown). Chrome must still run for OpenCLI.

## ADR-038 · A faster Refresh: brief first, X alongside the feeds, 3 Claude calls at once (2026-12-05)
A timed Refresh took about 24 minutes, mostly waiting: X read (~3 min) before any feed was fetched, then ~10 min of
analyses for every listed story before the brief appeared, at 2 Claude calls at a time. Three changes:
(1) The Refresh writes the full analysis for the **top picks** only, then commits the brief, so it is readable as soon
as the run ends. The other stories show their summary with an "Analysing…" badge, and a follow-up `brief_fill` job
writes their analyses 6 at a time, committing after each batch; the Brief page refetches every 8 s while
`content.filling > 0`. Ranking and badges are unchanged. A failed batch keeps its summary and the next Refresh
upgrades it (the same rule as before). (2) The feeds and newsletters are fetched while the laptop reads X; the worker
waits for X only after that, matching on the Refresh's `queued_at`, so a pass that finished early still counts.
(3) The worker runs 3 Claude CLI processes at once (it was 2), with its memory limit raised from 1500 MB to 2000 MB
(about 350 MB per process plus the embedding model). Four at once froze WSL earlier (ADR-031), so 3 is the ceiling.
Total Claude work per Refresh is unchanged; it only overlaps more.

## ADR-039 · One fetch-and-brief run at a time (2026-12-05)
The first timed Refresh after ADR-038 overlapped the scheduled weekend brief. That brief had been cut off by a worker
restart and was re-run by the lost-routine recovery. The two runs shared the 3 Claude slots, did the same fetching
twice, and produced two briefs, the newer replacing the Refresh one on the Brief page. Now every routine with an
`ingest_group`, `ingest_due_sources` or `assemble_brief` step holds one Postgres advisory lock for the whole run. It is
held on the worker's own connection, so a dying worker releases it at once. A run that cannot take the lock is not
run: it records a `skipped` run row with the reason, so the recovery never treats the slot as lost. A Refresh clicked
while a scheduled brief is running joins it instead: the API returns `running` with `joined`, and the Refresh bar
says so and shows "Your scheduled brief is ready" when it lands. Trade-off: that click does not read X, because the
scheduled run is already fetching everything else; the next Refresh reads X as usual.

## ADR-040 · SIGNAL reads what short X posts share; "why it matters" reasons from the reader's level (2026-12-06)
A top pick was "@Ahmed___khaan: Difference between Docker and Kubernetes https://t.co/…". SIGNAL ranked and explained
the headline alone: the link was never followed, and the post's 1:44 video was dropped from the item. The analysis
also matched the reader's resume literally ("he already works with Docker, Kubernetes… so nothing new").
Nothing is excluded or down-ranked for being short; the user asked for that explicitly, since short posts can be the
useful ones. Instead: (1) the X adapter records the media a post carries ("Media: 1 video (1:44) (not viewed by SIGNAL:
only the caption is known)"); (2) after screening, relevant X posts with at most 40 words of their own get the page
they link to read and appended ("Linked page (host): title" + up to 4,000 characters), at most 40 pages per Refresh,
with no DB connection held while reading. Links are resolved with HEAD requests through known shorteners only, then the
destination is fetched like any page (SSRF guard, robots.txt). X's own media can't be read this way and is skipped;
the outcome is stored in `signal_meta.linked`. (3) story_insight v2: first form a picture of the reader (experience,
day-to-day work, hands-on vs deep, where he is heading); the stack is "used hands-on", not "mastered"; name the angle
that is new for someone at his level; describe the content, never the container; when only a caption is known, say
so once. Images and videos are still not viewed. Doing so would mean sending media to Claude, which is a separate
decision.

## ADR-041 · A hung Claude call no longer breaks a draft (2026-12-06)
Drafts kept failing with "Internal Server Error". The ledger showed why: a `writer` call that normally takes 18 s
(slowest successful call 40 s) hung until the runner's flat 180 s limit, nothing retried it, the API turned the error
into a bare 500, and the request rolled back, losing the typed Ask-me answers. The same flat limit also killed 8% of
`enrich_items` calls, which legitimately take up to 174 s. Now: (1) each task has its own limit in
`config/budget.yaml` (`task_timeout_s`, about 2–3x its slowest successful call: writer 90 s, enrich_items 300 s),
and a timed-out process is reaped; (2) the router retries a failed CLI call (timeout, no JSON) once before the caller
sees it, without using up the JSON-repair attempt, and both attempts are in the ledger; auth and usage-limit failures
(`LLMUnavailable`) are not retried; (3) the API answers any remaining Claude failure with a 503 and a plain message
the page shows; (4) Ask-me answers are committed before writing starts, and sending the same answers again stores
nothing twice. Worst case for a draft step is now about 90 s + 90 s for a hung writer call, inside the 300 s proxy
limit. Also: the backend images were 8 days old with newer code copied on top, so a recreated container briefly
started old code (it crashed on a config file the old image didn't know). The images are rebuilt from the current
code.

## ADR-042 — His projects are optional in posts; the shape follows the angle (2026-12-06)
**Context:** every draft worked his resume in (AgentGate, the ECS platform…) whatever the topic. The cause was that
`raw_for` attached the top 3 saved entries above cosine 0.15 to every angle and every draft (bge-small scores
unrelated text at 0.55–0.68, so everything passed). The writer prompt also called them "personal facts you may use"
and applied the founder story arc (moment, flashback, turn, lesson) to every post.
**Decision:** (1) a draft gets his saved material only when its angle is in `voice.personal_angles` (personal_story,
build_in_public), when it is seeded from his own entry, or when he typed answers for that draft (those always count);
(2) the angle generator sees an entry only above `voice.raw_min_similarity` (fastembed 0.75; mock keeps 0.15);
(3) writer v2 says his material is optional and never forced, lets the angle decide the post's shape, and applies the
story arc only to personal stories; (4) angles v2 makes most angles stand on the seed itself, allows at most one about
his work (only when an entry clearly fits), and asks questions only for personal angles; (5) the LinkedIn rubric's
Specificity now credits concrete details from the news, not only his own numbers.

## ADR-043 — Several related items can seed one post (2026-12-06)
**Context:** a big development often lands as many separate stories over a week (the post-quantum week had a dozen:
Anthropic's lattice results, Cloudflare's reply, the NSA guidance, Chrome's P-256 date, the OpenAI-Anthropic
statement…). A story seed only covers one cluster, and only its first 5 items.
**Decision:** seed type `items`. `seed_text` holds a title on the first line and the item ids after it (up to 12). Each
item becomes a citable source (the first 250 words of each), ordered by date so the writer sees the timeline. The
post is news-reactive like a story seed (24 h freshness). There's no new table: the ids live in the idea's
`seed_text`, so drafts rebuild the same context.

## ADR-044 — Posts must explain and take a view, not list sourced lines (2026-12-06)
Drafts read as one cited fact per line. Writer v3 asks for the core idea explained plainly, the dots connected, only
3-5 facts that serve one point, and his own first-person take. The LinkedIn rubric swaps Restraint and some Rhythm,
Specificity and Voice points for Clarity (2) and Point of view (2). Voice match stays weak until real posts of his are
added as reference posts (there are none yet).

## ADR-045 — Pre-AI posts by another creator stand in as structure examples (2026-12-08)
SIGNAL had no reference posts, so "voice match" had nothing to match. The style playbook the voice rules came from
analyses Vaibhav Sisinty's pre-ChatGPT posts. Its 7 text posts (2019-2022) are stored as reference posts with
`is_own=false`, author and URL in `metrics`. `_references` puts his own posts first, then fills the remaining slots
with these, each prefixed with a label: match the rhythm, plainness and warmth, but never reuse the stories, names,
numbers or phrases. Once he adds 3 or more of his own posts, they fill every slot. Originality checks still compare
only against his own posts.
