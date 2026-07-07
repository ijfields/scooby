# Scooby — Changelog

All notable changes to this project will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/). Tags: `[ADDED]`, `[CHANGED]`, `[FIXED]`, `[REMOVED]`.

---

## [0.6.10] — 2026-07-06

### [ADDED]

**Model-availability guardrails — so a retired model never silently 404s again.** The scene-breakdown outage happened because a pinned model ID was retired *with no deploy*, so nothing caught it for ~3 weeks. Now:
- **Centralized model IDs** (`backend/app/core/models.py`) — `SCENE_BREAKDOWN_MODEL` / `SERIES_PLANNER_MODEL` + a `REQUIRED_CLAUDE_MODELS` set. One place to change, one place to validate. Both AI call sites import from it.
- **Startup check** (FastAPI lifespan) — verifies every required model is live via the Anthropic Models API. **ENV-aware: dev/staging fails fast** (crash before you promote a broken config); **production warns loudly and keeps serving** (a transient Anthropic outage can't block a deploy). Result cached on `/health` (`status: degraded` if a required model is missing) plus a live `/health/models`.
- **Daily scheduled check** (`app.tasks.maintenance.check_models`, Celery beat) — catches retirements that happen *between* deploys, and surfaces **newly-available models worth evaluating before promoting** (it already flagged `claude-sonnet-5` as newly available). Requires a beat process — see DEPLOY.md.
- **Actionable failure** — `friendly_error()` now translates a model 404 into "The configured AI model is no longer available… update backend/app/core/models.py," used by the scene-breakdown task so the failed-job message is legible instead of a raw 404 dump.

---

## [0.6.9] — 2026-07-06

### [FIXED]

**Scene breakdown + series planning were 404ing on a retired Claude model.** Both `story_breakdown.py` and `series_planner.py` called `claude-sonnet-4-20250514`, which **retired on 2026-06-15** — so every scene breakdown failed in production with `anthropic.NotFoundError: model: claude-sonnet-4-20250514` (this is the error hit while showcasing with Joyce). Swapped both to `claude-sonnet-4-6` (the drop-in successor; pure model-ID change — the existing `temperature=0.7` is still valid on Sonnet 4.6, no other params needed migrating).

**Admin page 403.** `/admin/providers` returned "Admin access required" because `ADMIN_EMAILS` wasn't set on the Railway **backend** service and the account email is `ingrid@striketherockentertainment.com` (not `ijfields@gmail.com`). Set `ADMIN_EMAILS` on the backend; the 403 message is now self-diagnosing (names the exact account email).

---

## [0.6.8] — 2026-06-16

### [ADDED]

**Tier-driven video animation.** The animation provider is now chosen per episode by `generation_tier` instead of a single global on/off switch. New `TIER_ANIMATION_MAP` + `resolve_animation_provider(tier)` in `animation_providers.py`:
- `standard` / `enhanced` → silent storyboard (no per-clip cost)
- `movie_lite` → `kling_std` (~$0.42/5s clip)
- `movie` / `movie_pro` → `kling_pro` (~$0.56/5s clip)

`VIDEO_ANIMATION_PROVIDER` became a mode switch — `auto` (default; use the tier map), `none` (force storyboard everywhere), or an explicit `kling_std`/`kling_pro` (force one provider for all tiers, for testing). `generation_tier` is now settable via `PATCH /episodes/{id}` (validated `Literal`) and returned on `EpisodeResponse`, so an episode can actually be placed on a movie tier. The `/admin/providers` page shows the active mode and, in `auto`, the full tier→provider mapping.

**Video Quality picker** on the Choose-Style page — three tiers (Storyboard / Movie Lite / Movie Pro) with per-tier cost shown, saved to `generation_tier` alongside the other style choices. Closes the loop so writers can self-select Movie tiers without an API call.

Verified live (2026-06-15): real Kling 3.0 generation via WaveSpeed returned a 4.5 MB MP4 — full submit→poll→download path works once a directly-fetchable image URL is provided.

---

## [0.6.7] — 2026-06-15

### [ADDED]

**Image-provider fallback chain — one depleted provider can't break generation.** New `IMAGE_PROVIDER_FALLBACKS` setting (ordered, comma-separated) plus `generate_image_with_fallback()` in `providers.py`: the pipeline tries the configured `IMAGE_PROVIDER` first, then each fallback on any failure (429 / 5xx / quota), and records the provider that *actually* produced each frame in asset metadata. If every provider fails it raises `AllImageProvidersFailedError` carrying a per-provider error summary (for surfacing to the user). Verified live: direct `nanobanana2` (credit-depleted, 429) auto-recovers via both `stability` and `topview_nano_banana_2`.

Local `.env` set to `IMAGE_PROVIDER=topview_nano_banana_2` with `IMAGE_PROVIDER_FALLBACKS=stability` (pay-per-image, no subscription — always-on backstop).

**Generation failures are now surfaced, not swallowed.** Previously a failed regen reverted the episode to `draft` while the old MP4 kept being served, so "regeneration did nothing" looked like success. Now:
- New `app/services/generation_errors.py::friendly_error()` translates raw provider errors (429/quota/`RESOURCE_EXHAUSTED`, `AllImageProvidersFailedError`) into plain-language guidance, stored on the failed job (the generate page already renders `error_message`).
- A failed run no longer drops a previously-rendered episode back to `draft` — it stays `preview_ready` so the prior video is still viewable, with the failure carried by the job.
- The preview page fetches the latest generation status and shows an amber "your last generation attempt didn't finish — you're seeing the previous version" banner with a retry button, instead of silently presenting the stale render.

**Per-scene image regeneration + thumbnails in the scene editor.** The editor previously showed no images at all, and the only way to change one was to re-run the whole episode. Now each scene card shows its current generated image and a **Regenerate / Generate image** button:
- Backend: `POST /episodes/{id}/scenes/{scene_id}/regenerate-image` queues a `scene_image` job running the new `regenerate_scene_image_task` (re-generates from the scene's *current* Visual Description, reuses the episode's first frame as the consistency anchor, retires prior images via `is_active=False`, stores the new one). Poll `…/regenerate-image/status`.
- Frontend: per-scene spinner → polls the job → swaps the thumbnail on completion, shows the friendly error on failure.
- The card spells out that **the image comes from the Visual Description, and Narration only affects the voiceover** — directly addressing the "I edited the hook text and the picture didn't change" confusion.

**Admin providers & costs page (`/admin/providers`).** Email-allow-listed (`ADMIN_EMAILS`) page showing, for every image/animation provider: vendor, cost model (pay-per-use vs subscription+credits), approx price, **live account balance**, and **real assets-generated count** (aggregated from asset metadata). Live balances are pulled from each vendor's billing API:
- Stability — `GET /v1/user/balance` (credits) ✓
- TopView — `GET /user/credit/detail` (credits, needs `Topview-Uid`) ✓
- WaveSpeed — `GET /api/v3/balance` (USD) ✓ *(endpoint integrated; the current key returns 401 — likely expired/invalid)*
- Google AI Studio — no balance API; shown as "manage in Google Cloud Console"

New `app/services/billing.py` (httpx-only, unit-tested) + `app/api/v1/endpoints/admin.py`. Verified live: Stability 922.4 credits, TopView 159.2 credits.

### [FIXED]

**Local image generation was silently failing.** Local `.env` still pinned `IMAGE_PROVIDER=nanobanana2` (direct Google AI Studio), whose prepay has been depleted since 2026-04-30 and still 429s as of today — so every local render failed at the image step, the pipeline aborted, and the previously-rendered MP4 kept being served (looked like "regeneration did nothing"). Switched local to the TopView-routed provider + Stability fallback.

**Video animation (Kling) was wired to an unreachable image URL.** `generate_animations_task` built the scene-image URL from `ALLOWED_ORIGINS[0]` (the *frontend* origin), but asset files are served by the *backend* — so WaveSpeed/Kling would fetch a 404 and animation could never have worked. Now uses a new `BACKEND_PUBLIC_URL` setting (must be the internet-reachable backend URL; the task hard-skips with a clear log if it's unset or localhost, since Kling can't fetch local images). Also fixed two latent bugs in the same loop: the image-asset lookup used `scalar_one_or_none()` with no `is_active` filter (would raise `MultipleResultsFound` once a scene had a regenerated image) — now takes the latest active image; and the motion prompt read a non-existent `beat_type` attr — now reads `beat_label`. **Kling remains validate-after-deploy** (can't run against localhost). Note: the current `WAVESPEED_API_KEY` returns 401 and likely needs to be reissued before Kling will work.

---

## [0.6.6] — 2026-06-15

### [ADDED]

**Anchor-frame locking — character + art-style consistency across scenes.** `generate_images_task` now captures the first successfully generated scene image as an `anchor_frame` and feeds it as a reference into every subsequent scene in the episode, so the recurring character, art style, color palette, and world stay consistent instead of drifting prompt-to-prompt. The image-provider interface (`ImageProvider.generate`) gained an optional `reference_images: list[bytes] | None` argument:
- `nanobanana2` (Gemini 3.1 Flash) conditions on the reference natively — the frames are passed as image parts plus a "keep this canonical" instruction prepended to the prompt.
- `stability`, `topview_*` accept the argument for interface parity and ignore it (their text2image paths can't condition on an input image).

Assets generated with a locked anchor are tagged `anchor_locked: true` in their metadata for traceability.

### [FIXED]

**Stale unit tests repaired (11 tests, 4 files) — suite back to green.** Tests had drifted from earlier refactors and were failing on `master`:
- `test_image_providers.py` / `test_animation_providers.py` / `test_pipeline_providers.py` — patched module-local `settings`, but `get_image_provider` / `get_animation_provider` now import `settings` lazily from `app.core.config`; repointed the patches.
- `test_image_providers.py` — NB2 service now reads bytes off `image.image_bytes` (not `image.save()`); updated the mock.
- `test_pipeline_providers.py` — config-default test was polluted by the repo `.env` (`IMAGE_PROVIDER=nanobanana2`); now instantiates `Settings(_env_file=None, …)` to assert true code defaults.
- `test_youtube_import.py` — transcript service moved to `YouTubeTranscriptApi().fetch()` returning snippet objects; `series_planner.plan_series` was renamed `generate_series_plan` with a new signature and module-level client; `EpisodePlan`/`SeriesPlan` gained required fields (`key_content`, `hook_suggestion`, `series_thesis`, `total_episodes`). Tests realigned to the current contracts.

(The 16 remaining `ConnectionRefusedError` results are DB-integration tests that require a local Postgres/Redis — unchanged, not run in unit mode.)

---

## [0.6.5] — 2026-04-30

### [ADDED]

**TopView image provider — same Google models, different bill.** New module `backend/app/services/image/topview.py` plus three concrete provider classes registered in `IMAGE_PROVIDERS`:
- `topview_nano_banana_2` (Gemini-class, ~0.40 credits / 1K image)
- `topview_nano_banana_pro` (Gemini 3.0 Pro, ~0.80 credits / 1K)
- `topview_imagen_4` (~0.50 credits flat)

Submits to `POST /v1/common_task/text2image/task/submit`, polls `GET …/text2image/task/query` (4s interval, 5min timeout), downloads the resulting image bytes. `TOPVIEW_API_KEY` + `TOPVIEW_UID` are now first-class settings in `app/core/config.py` (the eval scripts had been reading them from `os.environ` directly).

Production switched to `topview_nano_banana_2` immediately on deploy — same Google models we wanted, but routed through TopView's funded credits instead of Google AI Studio's depleted prepay pool. Smoke test: 9:16 photorealistic kitchen scene generated cleanly, ~114s wall time, 3.2 MB image. Two users currently on the system (Ingrid + Joyce), so a hot-switch with no canary was acceptable here.

### [INFRA]

**Provider toggle history this session** — `stability` (default) → `nanobanana2` (local config) on a Stability 429 rate limit, then back to `stability` when NB2 hit Google AI Studio prepayment depletion, then to `topview_nano_banana_2` once the new TopView provider was built. End state is the TopView-routed NB2.

**Lessons for the polishing matrix:**
- When a pluggable provider is added, document baseline config per environment (local vs production). Source of truth is the active env var; running config isn't surfaced in the UI or any health endpoint, which makes debugging "which provider rendered this image?" harder than it should be.
- Provider failover (try secondary on 429/5xx from primary) is a real reliability gap — both Google direct and Stability had failure modes today that would have been recoverable with automatic fallback. With three TopView-routed providers + Stability + NB2 direct now in the registry, fallback is also a richer option (e.g., topview_nano_banana_2 → topview_imagen_4 → stability).
- TopView's per-image-task `status` comes back uppercase ("SUCCESS") even though the parent task uses lowercase ("success") — case-insensitive comparisons throughout the polling helper.

---

## [0.6.4] — 2026-04-29

### [ADDED]

**Public share link with `<video>` player.** The shared preview page (`/share/{token}`) now renders the rendered MP4 above the slideshow when one exists. New backend endpoint `GET /api/v1/shared/{token}/video?inline=1` streams the bytes from Postgres using only the share token as the credential — no Clerk JWT required, so anyone with the link can watch the final video. `SharedPreviewResponse` exposes `final_video_size_bytes` + `final_video_mime_type` so the frontend knows when to show the player.

This unblocks sending review links to non-Scooby users (e.g., the writer cofounder's friends, agents, social testers) without forcing them through sign-up.

### [FIXED]

**Scenes page polled forever when scene breakdown failed.** [scenes/page.tsx](frontend/src/app/episodes/[id]/scenes/page.tsx) checked `episode.status === 'draft' && scenes.length === 0` and started a 3-second poll loop that never inspected the underlying `GenerationJob.status`. Episodes whose Claude breakdown failed (e.g., depleted Anthropic credits, transient errors) were stuck on a spinner indefinitely with no way to know the job had errored. Now the page also fetches `/api/v1/episodes/{id}/jobs` on each poll, and if the latest `scene_breakdown` job is in `failed` state it stops polling and shows the error message + a way back to stories. Real example surfacing this: episode `7eda8b61` ("I'm gonna tell it") had been stuck since 2026-04-02 — its breakdown failed with "Your credit balance is too low to access the Anthropic API" but the UI had no way to surface that.

---

## [0.6.3] — 2026-04-27

### [FIXED]

**Captions truncated to a single overflowing line.** `_burn_captions` in the ffmpeg renderer joined wrapped lines with `'\n'` and fed the result into a single `drawtext text=` argument. ffmpeg's drawtext interpretation of `\n` as a real line break depends on expansion mode + font shaping; in production on the Linux worker it consumed the backslash and rendered the literal `n` inline, producing single-line captions that overflowed the 1080-wide frame. Now emits one `drawtext` filter per wrapped line with manual y-offsets so the block is vertically centered around y=75% — guaranteed multi-line behavior independent of font/expansion quirks. Tightened MAX_CHARS_PER_LINE from 35 → 32 (better fit at fontsize=42) and bumped LINE_SPACING from 8 → 12. Verified visually on Joyce's hook scene (`ab8bf1d4`): "Today I chose to just be." renders cleanly as a single centered line; longer narrations wrap properly.

### [ADDED]

**TopView Seedance text-to-video eval with character bible.** `scripts/eval_topview_joyce_heart.py` runs Joyce's "Heart for Fun" episode (6 scenes) through TopView's Seedance 1.5 Pro t2v API with a hand-curated character bible prepended to every scene's `visual_description`. Output is a side-by-side comparison set the writer can review for character consistency before we commit to wiring TopView as a production animation provider. Reference implementation for the broader character-bible pattern noted in `docs/Testing_Checklist.md`.

**Polishing matrix in [docs/Testing_Checklist.md](Testing_Checklist.md)** — visual style × image provider grid, animation provider comparison, voice-preset listing, caption render cases, character-consistency strategy. First documented finding: the Watercolor visual preset on Stability AI produces inconsistent character renders + duplicate-object hallucinations (verified on Joyce's "Heart for Fun" — two red balls in the same frame). Test the same preset on Nanobanana 2 before retiring it.

---

## [0.6.2] — 2026-04-27

### [ADDED]

**Final-video persistence in Postgres + in-app player.** Rendered MP4s now live in `episodes.final_video_data` (LargeBinary, deferred), with `final_video_size_bytes` and `final_video_mime_type` exposed on `EpisodeResponse`. The compositor task reads the rendered file after writing and stores its bytes alongside; the file path stays on `final_video_url` for log correlation only. Migration `f7g2h8i9k0l1`.

`GET /api/v1/episodes/{id}/download/video` rewritten — used to return JSON with the worker's `/tmp` path (which the browser couldn't load), now streams the bytes from Postgres with proper `Content-Type` / `Content-Length` / `Accept-Ranges` headers. New `?inline=1` query param for in-browser playback (Content-Disposition: inline) vs the default attachment download.

The episode preview page now renders a `<video>` player above the slideshow when a final video is available — fetched via the auth-aware blob-URL pattern (same as the existing script download). New "Download MP4" button next to "Download Script". Slideshow remains as the secondary preview.

`scripts/backfill_episode_videos.py` — one-shot recovery for the 2 production episodes (`00adb67f`, `3d7dae6b`) whose MP4s were rendered before the blob columns existed and would have vanished on the next worker `/tmp` wipe.

### [FIXED]

**Worker `/tmp` data loss on redeploy.** Before this release, `final_video_url` pointed to `/tmp/scooby/{id}/final.mp4` on the worker container. That path is wiped on every worker redeploy (env-var changes, code pushes, scaling, etc.), so any rendered episode would silently lose its video and the download endpoint would 404 on next request. Fixed by storing the bytes in Postgres directly.

---

## [0.6.1] — 2026-04-26

### [FIXED]

**Stalled episodes stuck at `status='generating'`.** When `compose_and_render_task` raised, the orchestrator caught the exception (intentional — render failure is non-fatal, slideshow preview still works) but never updated `episode.status` away from `'generating'`. The episode was effectively done (job marked completed, images all there) but the UI polled forever waiting for the status to change. Now if render fails, the orchestrator refreshes the episode and explicitly sets `status='preview_ready'` so the UI advances. Diagnosed via the 2 production episodes (`00adb67f`, `3d7dae6b`) that ran in early April before the Remotion → ffmpeg switch — Remotion render failed every time, episode stayed stuck.

---

## [0.6.0] — 2026-04-26

### [CHANGED]

**Video compositor: Remotion → ffmpeg.** The never-shipped Remotion Node.js sidecar is gone. `backend/app/services/video/renderer.py` now composes the final 9:16 MP4 directly via `ffmpeg` subprocess calls — Ken Burns zoompan on static images, scale+pad+tpad on animation clips, xfade crossfades (≤4 scenes) or concat demuxer (5+), `adelay`-mixed voiceovers, `drawtext` caption burn. `Dockerfile.worker` and `worker/Dockerfile` install `ffmpeg` + `fonts-liberation`. `FFMPEG_PATH` and `FFPROBE_PATH` config settings added (default to system PATH). `REMOTION_SIDECAR_PATH` retained as deprecated, unused. `compose_and_render_task` no longer skips on render failure — failures now surface in logs as errors. Verified end-to-end on production data 2026-04-25 (silent video; full render with VO not yet exercised).

### [ADDED]

**Clerk Backend API integration for user profiles.** Standard Clerk JWTs don't include email/name/avatar by default, so every new user fell through to a synthetic `user_<clerk_id>@clerk.user` email. Backend now calls `GET https://api.clerk.com/v1/users/{user_id}` on first auth (in `get_current_user`) and populates `email`, `display_name`, `avatar_url` from the real profile. JWT-claim and synthetic-email fallbacks remain as defense-in-depth. Requires new `CLERK_SECRET_KEY` env var on the backend service.

`scripts/backfill_user_emails.py` — idempotent one-shot migration tool, dry-run by default, skips users whose email already looks real. Used to update the 2 existing production users (Ingrid Fields, Joyce Harris) with their real Google emails on 2026-04-26.

`scripts/test_ffmpeg_renderer.py` — synthetic-asset smoke test for the compositor. Exercises Ken Burns, animation-clip path, xfade crossfade, concat demuxer, audio mixing, and caption burn — no DB or API keys needed.

### [FIXED]

**Caption render on Windows.** `_get_font_path()` over-escaped the `:` in Windows paths (`C\\:/Windows/...`) which broke ffmpeg's filter parser. Now uses single-backslash escape (`\:`). Linux paths unaffected (no colon to escape) so production was never broken; only local dev rendering with captions failed.

**`nanobanana2.py` BytesIO roundtrip removed** in favor of the SDK's direct `image.image_bytes` accessor.

### Infrastructure

- 4 stale empty Postgres services and 2 stale Redis services deleted from Railway, plus 4 orphaned `postgres-volume-*` volumes. Active services: backend, worker, scooby Frontend, Postgres, Redis-7bIt.
- Backend service env: `CLERK_SECRET_KEY` set.
- 2 production episodes (`00adb67f`, `3d7dae6b`) identified as stalled mid-pipeline at the voiceover step (6 images, 0 voiceovers, status `generating`). Pre-existed this release; cause not yet diagnosed.

---

## [0.5.1] — 2026-04-18

### [ADDED]

**TopView AI — Phase 0 evaluation:**
- Evaluation scripts: `scripts/test_topview_image2video.py` and `scripts/test_topview_text2video.py` for running TopView's Image-to-Video V2 and Text-to-Video endpoints against Scooby's 9:16 vertical drama use case
- Shared CSV logging helper `scripts/_topview_results.py` — auto-appends every run (ok / failed / error) to `test_generations/topview_results.csv` with model, credits, gen time, dims, output path
- `TOPVIEW_API_KEY` + `TOPVIEW_UID` added to `.env.example` (Pro plan required)
- Partner review page generator: `scripts/build_topview_review_page.py` renders a single-file `test_generations/index.html` in Scooby's brand styling, grouping clips by i2v/t2v with plain-language labels and per-clip feedback textareas
- Living evaluation report at `docs/research/TopView_Eval.md` — methodology, credit math, per-model qualitative checklists, decision matrix, tier recommendations
- Review deployed to https://scooby-video-review.netlify.app for non-technical partner feedback

**Runs completed (7 total, 6 successful):**
- Image-to-Video: Kling 2.6 (3.25 cr), Vidu Q3 Pro (7.2 cr), Seedance 1.0 Pro Fast (0.7 cr), Sora 2 Pro (blocked by moderation on human faces)
- Text-to-Video: Kling V3 (4.0 cr), Sora 2 Pro (13.44 cr), Seedance 1.5 pro (2.0 cr)

**Key findings:**
- Seedance 1.0 Pro Fast is ~10× cheaper per second than Kling 2.6 (0.07 vs 0.65 credits/sec) — if quality holds up in partner review, it becomes the budget-tier default
- Sora 2 Pro i2v rejects any source image containing a realistic human, ruling it out for Scooby's default character-driven pipeline (still viable for Freestyle t2v mode and environment-only shots)
- All working models produce genuine 9:16 vertical output

### [CHANGED]
- `.gitignore` adds `.firecrawl/` (local scrape cache) and `test_generations/` (eval output and generated videos)

---

## [0.5.0] — 2026-04-07

### [ADDED]

**YouTube-to-Series Import:**
- YouTube-to-Series input path: paste a YouTube URL to create a multi-episode visual series
- AI Series Planner: Claude analyzes full video transcript and plans 3-8 standalone episodes with dramatic structure
- YouTube transcript extraction service with auto-caption cleanup
- Series plan review UI: edit titles, remove episodes, reorder before generating
- `source_type`, `source_url`, `source_meta` columns on Story model for multi-source support
- `episode_number`, `series_angle` columns on Episode model for series ordering
- `POST /api/v1/youtube/import` — import YouTube video and plan series
- `GET /api/v1/youtube/{story_id}/plan` — retrieve series plan for review
- `POST /api/v1/youtube/{story_id}/approve` — approve plan and start episode generation
- Tab switcher on story creation page: "Write a Story" / "Import from YouTube"
- Fair use acknowledgment + relationship selector on YouTube import form
- Automatic non-removable attribution on all YouTube-sourced episodes (preview, share, MP4 end card)
- Source badge on stories list (YouTube vs original)

**Pluggable Generation Providers:**
- Provider registry pattern for image generation — swap AI models via `IMAGE_PROVIDER` env var
- Nanobanana 2 (Gemini 3.1 Flash) image provider via Google API ($0.034-0.067/image)
- Kling 3.0 image-to-video animation provider via WaveSpeed API ($0.35-1.20/clip)
- Animation provider registry — swap via `VIDEO_ANIMATION_PROVIDER` env var
- `generate_animations_task` in pipeline (between images and voiceover)
- `generation_tier` column on Episode model (standard/enhanced/movie_lite/movie/movie_pro)
- Phase 0 test scripts: `scripts/test_nanobanana2.py`, `scripts/test_kling_animation.py`, `scripts/compare_generations.py`

**Testing:**
- 34 automated unit tests (all mocked, no API keys needed)
- Testing checklist document (`docs/Testing_Checklist.md`)
- Tests cover: image providers, animation providers, pipeline integration, YouTube import

### [CHANGED]
- PRD updated to v0.2 with two input paths, content repurposer persona, and competitive differentiation
- Project plan updated to v0.6 with consolidated feature work
- Marketing plan updated with content repurposing positioning
- Overview deck updated with "Canva with multi-use" pitch
- Pipeline task uses pluggable provider registry instead of hardcoded Stability AI
- Enhancements doc expanded with Movie Lite tier, Script Mode, Freestyle Mode concepts
- Feature branches consolidated onto master (feat/youtube-to-series + feat/pluggable-generation-providers deleted)

---

## [0.4.0] — 2026-03-29

### [ADDED]
- Interactive scene-by-scene preview page with AI images, voiceover playback, auto-advance, transport controls, and scene sidebar with thumbnails
- `GET /episodes/{id}/scenes-with-assets` — JSON endpoint returning scenes with their generated asset URLs
- `GET /episodes/by-story/{story_id}` — list all episodes for a given story
- Story detail page now shows existing episodes with links to preview, scenes, and generation progress
- Preview button in scene editor header

### [CHANGED]
- Generate page completion message updated ("Your scenes are ready" instead of "Preview Video")
- Landing page demo section replaced with preview experience mockup
- Story detail CTA section redesigned with breakdown explanation
- Stories list empty state improved with icon and descriptive text
- Project plan updated to v0.4 with current sprint (lexicon, branding, shareable previews)

### [FIXED]
- Unused `stageProgress` variable in generate page

---

## [0.3.0] — 2026-03-28

### [ADDED]
- Frontend Railway deployment with Dockerfile multi-stage build and standalone output
- Celery worker Railway service (`Dockerfile.worker`) for async AI pipeline tasks
- Root endpoint (`/`) on backend returning service status JSON
- Voice ID validation with free-tier fallback in TTS generator
- Comprehensive deployment guide (`DEPLOY.md`) with troubleshooting

### [FIXED]
- CORS: Added production frontend URL to `ALLOWED_ORIGINS`
- JWT auth: Changed `pyjwt` to `pyjwt[crypto]` for RSA algorithm support
- UUID serialization: Changed `UserResponse.id` from `str` to `uuid.UUID`
- Trailing slash redirects: Collection routes use `""` instead of `"/"` to prevent 307 → mixed content
- Celery task discovery: Added `include=["app.tasks.ai", "app.tasks.pipeline"]` to celery config
- Celery task routing: Mapped pipeline tasks to correct queues, added default `celery` queue to worker
- ElevenLabs TTS model: Upgraded from deprecated `eleven_monolingual_v1` to `eleven_multilingual_v2`
- ElevenLabs voice fallback: Invalid voice IDs now fall back to George (Warm Storyteller)
- Duplicate video assets: Queries use `ORDER BY created_at DESC LIMIT 1` for retry resilience
- Backend Dockerfile: Fixed relative paths for `/backend` root directory context
- Backend start command: Wrapped in `sh -c` for `${PORT}` variable expansion
- Frontend Dockerfile: Fixed paths for `/frontend` root directory context

### [CHANGED]
- Backend builder switched from nixpacks to Dockerfile in `railway.toml`
- Removed root-level `railway.toml` to prevent service config conflicts in monorepo

---

## [0.2.0] — 2026-03-26

### [ADDED]
- Landing page with hero, how-it-works strip, feature cards, demo placeholder, footer
- SEO meta tags (Open Graph, Twitter cards)
- Responsive mobile-first layout
- Sticky navigation with backdrop blur
- Session summary: `docs/sessions/session-002-landing-page.md`

---

## [0.1.1] — 2026-03-26

### [ADDED]
- Phase 1.5 "Veo Movie Mode" section in `Enhancements.md` — generation mode toggle, character bible, cinematic script generation, Veo clip pipeline, clip composition, cost tier
- Section 2.5 in `Backend.md` — full technical spec for Movie Mode pipeline (Claude cinematic script prompt, Veo API integration, character bible schema, clip composition via Remotion)
- Phase 1.5 preview note in `PRD.md` Future Vision section
- Moved "Character consistency" from Beyond Phase 3 to Phase 1.5 in `Enhancements.md` (now addressed by character bible)

---

## [0.1.0] — 2026-03-25

### [ADDED]
- Genesis document (`genesis.md`) capturing platform concept evolution from manual Veo+CapCut workflow to automated platform
- Product Requirements Document (`PRD.md`) defining MVP scope, user flow, feature specs, and tech stack
- Database Schemas (`Schemas.md`) with 7 tables: users, stories, style_presets, episodes, scenes, video_assets, generation_jobs
- API Documentation (`API_Documentation.md`) with full endpoint specs, request/response examples
- Backend Architecture (`Backend.md`) covering AI pipelines, Celery orchestration, Remotion composition, cost estimates
- Project Plan (`Project_plan.md`) with Phase 1 action items across 10 workstreams
- Task Manager / Memory Bank (`Memory.md`) tracking project state and decisions
- Enhancements document (`Enhancements.md`) cataloging Phase 2+ features and ideas
- Marketing Plan (`Marketing_Plan.md`) with pre-launch, launch, and growth strategies
