"""Full video generation pipeline Celery tasks."""

from __future__ import annotations

import logging
import os
import tempfile
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as SyncSession

from app.core.celery_app import celery_app
from app.core.config import settings

logger = logging.getLogger(__name__)


def _get_sync_session() -> SyncSession:
    engine = create_engine(settings.DATABASE_URL_SYNC)
    return SyncSession(engine)


@celery_app.task(name="app.tasks.pipeline.generate_images", bind=True, max_retries=2)
def generate_images_task(self, episode_id: str) -> dict:
    """Generate images for all scenes in an episode."""
    from app.models.episode import Episode
    from app.models.scene import Scene
    from app.models.style_preset import StylePreset
    from app.models.video_asset import VideoAsset
    from app.services.image.providers import generate_image_with_fallback

    session = _get_sync_session()
    try:
        episode = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one()

        scenes = list(
            session.execute(
                select(Scene).where(Scene.episode_id == episode_id).order_by(Scene.scene_order)
            )
            .scalars()
            .all()
        )

        # Get visual style config
        style_config = {}
        if episode.visual_style_id:
            preset = session.execute(
                select(StylePreset).where(StylePreset.id == episode.visual_style_id)
            ).scalar_one_or_none()
            if preset:
                style_config = preset.config

        # Anchor-frame locking: the first generated scene becomes the canonical
        # reference for every subsequent scene, so the recurring character and
        # art style stay consistent instead of drifting per-prompt. Providers
        # that can't condition on a reference image ignore it (see providers.py).
        anchor_frame: bytes | None = None

        for i, scene in enumerate(scenes):
            logger.info(
                "Generating image %d/%d for episode %s (anchor: %s)",
                i + 1,
                len(scenes),
                episode_id,
                "yes" if anchor_frame else "no",
            )
            try:
                # Try the configured provider, then any configured fallbacks.
                # `used_provider` is the one that actually produced the bytes.
                image_bytes, used_provider = generate_image_with_fallback(
                    prompt=scene.visual_description,
                    style_suffix=style_config.get("style_prompt_suffix", ""),
                    negative_prompt=style_config.get("negative_prompt", ""),
                    cfg_scale=style_config.get("cfg_scale", 7),
                    reference_images=[anchor_frame] if anchor_frame else None,
                )

                # Store image bytes directly in database
                asset = VideoAsset(
                    scene_id=scene.id,
                    asset_type="image",
                    file_data=image_bytes,
                    file_size_bytes=len(image_bytes),
                    mime_type="image/png",
                    metadata_={
                        "provider": used_provider,
                        "anchor_locked": anchor_frame is not None,
                    },
                )
                session.add(asset)

                # The first successfully generated frame locks the look for the
                # rest of the episode.
                if anchor_frame is None:
                    anchor_frame = image_bytes

                # Set image prompt on scene
                scene.image_prompt = (
                    f"{scene.visual_description}, {style_config.get('style_prompt_suffix', '')}"
                )

            except Exception as e:
                logger.error("Failed to generate image for scene %s: %s", scene.id, e)
                raise

        session.commit()
        return {"episode_id": episode_id, "images_generated": len(scenes)}

    finally:
        session.close()


@celery_app.task(name="app.tasks.pipeline.regenerate_scene_image", bind=True, max_retries=1)
def regenerate_scene_image_task(self, scene_id: str, job_id: str) -> dict:
    """Regenerate the image for a single scene without re-running the whole
    episode. Deactivates the scene's prior image(s) and stores a fresh one,
    tracking progress on the given GenerationJob (job_type='scene_image')."""
    from app.models.episode import Episode
    from app.models.generation_job import GenerationJob
    from app.models.scene import Scene
    from app.models.style_preset import StylePreset
    from app.models.video_asset import VideoAsset
    from app.services.generation_errors import friendly_error
    from app.services.image.providers import generate_image_with_fallback

    session = _get_sync_session()
    try:
        job = session.execute(select(GenerationJob).where(GenerationJob.id == job_id)).scalar_one()
        job.status = "running"
        job.stage = "Generating image"
        job.progress = Decimal(10)
        job.started_at = datetime.now(UTC)
        session.commit()

        scene = session.execute(select(Scene).where(Scene.id == scene_id)).scalar_one()
        episode = session.execute(
            select(Episode).where(Episode.id == scene.episode_id)
        ).scalar_one()

        style_config = {}
        if episode.visual_style_id:
            preset = session.execute(
                select(StylePreset).where(StylePreset.id == episode.visual_style_id)
            ).scalar_one_or_none()
            if preset:
                style_config = preset.config

        # Anchor-frame: condition on the episode's first scene image for
        # character/style consistency — unless this *is* the first scene.
        anchor_frame: bytes | None = None
        first_scene = session.execute(
            select(Scene).where(Scene.episode_id == episode.id).order_by(Scene.scene_order).limit(1)
        ).scalar_one_or_none()
        if first_scene and first_scene.id != scene.id:
            anchor_asset = session.execute(
                select(VideoAsset)
                .where(
                    VideoAsset.scene_id == first_scene.id,
                    VideoAsset.asset_type == "image",
                    VideoAsset.is_active.is_(True),
                    VideoAsset.file_data.isnot(None),
                )
                .order_by(VideoAsset.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()
            if anchor_asset:
                anchor_frame = anchor_asset.file_data

        image_bytes, used_provider = generate_image_with_fallback(
            prompt=scene.visual_description,
            style_suffix=style_config.get("style_prompt_suffix", ""),
            negative_prompt=style_config.get("negative_prompt", ""),
            cfg_scale=style_config.get("cfg_scale", 7),
            reference_images=[anchor_frame] if anchor_frame else None,
        )

        # Retire the scene's existing image(s) so the latest-active query picks
        # up the new one (keeps history rather than hard-deleting).
        prior = (
            session.execute(
                select(VideoAsset).where(
                    VideoAsset.scene_id == scene.id,
                    VideoAsset.asset_type == "image",
                )
            )
            .scalars()
            .all()
        )
        for a in prior:
            a.is_active = False

        asset = VideoAsset(
            scene_id=scene.id,
            asset_type="image",
            file_data=image_bytes,
            file_size_bytes=len(image_bytes),
            mime_type="image/png",
            is_active=True,
            metadata_={
                "provider": used_provider,
                "regenerated": True,
                "anchor_locked": anchor_frame is not None,
            },
        )
        session.add(asset)
        scene.image_prompt = (
            f"{scene.visual_description}, {style_config.get('style_prompt_suffix', '')}"
        )

        job.status = "completed"
        job.progress = Decimal(100)
        job.stage = "Image ready"
        job.completed_at = datetime.now(UTC)
        session.commit()
        return {"scene_id": scene_id, "provider": used_provider}

    except Exception as e:
        logger.exception("Scene image regeneration failed for scene %s", scene_id)
        session.rollback()
        failed = session.execute(
            select(GenerationJob).where(GenerationJob.id == job_id)
        ).scalar_one_or_none()
        if failed:
            failed.status = "failed"
            failed.error_message = friendly_error(e)
            failed.completed_at = datetime.now(UTC)
            session.commit()
        raise

    finally:
        session.close()


@celery_app.task(name="app.tasks.pipeline.generate_animations", bind=True, max_retries=1)
def generate_animations_task(self, episode_id: str) -> dict:
    """Animate scene images into video clips. The provider is chosen by the
    episode's generation_tier (see TIER_ANIMATION_MAP); standard/enhanced tiers
    stay as silent storyboard. The global VIDEO_ANIMATION_PROVIDER can override
    (auto | none | <provider>)."""
    from app.models.episode import Episode
    from app.models.scene import Scene
    from app.models.video_asset import VideoAsset
    from app.services.video.animation_providers import resolve_animation_provider

    session = _get_sync_session()
    try:
        episode = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one()
        tier = getattr(episode, "generation_tier", None) or "standard"

        provider = resolve_animation_provider(tier)
        if provider is None:
            logger.info(
                "No animation for episode %s (tier=%s) — storyboard mode",
                episode_id,
                tier,
            )
            return {
                "episode_id": episode_id,
                "animations_generated": 0,
                "skipped": True,
                "tier": tier,
            }

        logger.info(
            "Animating episode %s with provider %s (tier=%s)",
            episode_id,
            provider.name,
            tier,
        )

        scenes = list(
            session.execute(
                select(Scene).where(Scene.episode_id == episode_id).order_by(Scene.scene_order)
            )
            .scalars()
            .all()
        )

        generated = 0
        for i, scene in enumerate(scenes):
            # Find the scene's image asset to animate
            image_asset = session.execute(
                select(VideoAsset)
                .where(
                    VideoAsset.scene_id == scene.id,
                    VideoAsset.asset_type == "image",
                    VideoAsset.is_active.is_(True),
                    VideoAsset.file_data.isnot(None),
                )
                .order_by(VideoAsset.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()

            if not image_asset:
                logger.warning("No image asset for scene %s — skipping animation", scene.id)
                continue

            # Build a public URL for the image. WaveSpeed/Kling fetches it over
            # the internet, so it must point at THIS backend's public URL —
            # not the frontend origin and not localhost.
            backend_base = (settings.BACKEND_PUBLIC_URL or "").rstrip("/")
            if not backend_base or "localhost" in backend_base or "127.0.0.1" in backend_base:
                logger.error(
                    "BACKEND_PUBLIC_URL is unset or local (%r) — Kling cannot fetch "
                    "scene images; skipping animation for episode %s. Set it to the "
                    "deployed backend URL.",
                    backend_base or None,
                    episode_id,
                )
                break
            image_url = f"{backend_base}/api/v1/assets/{image_asset.id}/file"

            # Build animation prompt from visual description + beat type.
            # Scene carries `beat_label` (hook/setup/escalation_1.../climax/button).
            beat_motions = {
                "hook": "slow dramatic zoom in, atmospheric lighting",
                "setup": "gentle pan across scene, establishing shot",
                "escalation": "camera push in, increasing tension",
                "climax": "dynamic camera movement, dramatic lighting shift",
                "button": "slow pull back, fading atmosphere",
            }
            beat_label = (getattr(scene, "beat_label", None) or "setup").split("_")[0]
            motion = beat_motions.get(beat_label, "subtle camera movement")
            animation_prompt = f"{scene.visual_description}. Camera: {motion}."

            logger.info(
                "Animating scene %d/%d for episode %s (provider: %s)",
                i + 1,
                len(scenes),
                episode_id,
                provider.name,
            )
            try:
                video_bytes = provider.animate(
                    image_url=image_url,
                    prompt=animation_prompt,
                    duration=5,
                )

                asset = VideoAsset(
                    scene_id=scene.id,
                    asset_type="animation",
                    file_data=video_bytes,
                    file_size_bytes=len(video_bytes),
                    mime_type="video/mp4",
                    metadata_={"provider": provider.name, "duration": 5},
                )
                session.add(asset)
                generated += 1

            except Exception as e:  # noqa: BLE001 — one failed scene must not stop the rest
                logger.error("Failed to animate scene %s: %s", scene.id, e)
                # Non-fatal: continue with remaining scenes

        session.commit()
        return {"episode_id": episode_id, "animations_generated": generated}

    finally:
        session.close()


@celery_app.task(name="app.tasks.pipeline.generate_voiceovers", bind=True, max_retries=2)
def generate_voiceovers_task(self, episode_id: str) -> dict:
    """Generate voiceovers for all scenes in an episode.

    Non-fatal: if TTS fails (bad API key, quota exceeded, etc.),
    the pipeline continues without voiceovers. Images are more
    important for the preview experience.
    """
    from app.models.episode import Episode
    from app.models.scene import Scene
    from app.models.style_preset import StylePreset
    from app.models.video_asset import VideoAsset
    from app.services.tts.generator import generate_voiceover

    session = _get_sync_session()
    try:
        episode = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one()

        scenes = list(
            session.execute(
                select(Scene).where(Scene.episode_id == episode_id).order_by(Scene.scene_order)
            )
            .scalars()
            .all()
        )

        # Get voice config
        voice_config = {}
        if episode.voice_style_id:
            preset = session.execute(
                select(StylePreset).where(StylePreset.id == episode.voice_style_id)
            ).scalar_one_or_none()
            if preset:
                voice_config = preset.config

        generated = 0
        skipped = 0
        for i, scene in enumerate(scenes):
            text = scene.narration_text or scene.dialogue_text
            if not text:
                continue

            logger.info(
                "Generating voiceover %d/%d for episode %s",
                i + 1,
                len(scenes),
                episode_id,
            )
            try:
                audio_bytes = generate_voiceover(
                    text=text,
                    voice_id=voice_config.get("voice_id", "EXAVITQu4vr4xnSDxMaL"),
                    stability=voice_config.get("stability", 0.5),
                    similarity_boost=voice_config.get("similarity_boost", 0.75),
                    style=voice_config.get("style", 0.3),
                )

                # Store audio bytes directly in database
                asset = VideoAsset(
                    scene_id=scene.id,
                    asset_type="voiceover",
                    file_data=audio_bytes,
                    file_size_bytes=len(audio_bytes),
                    mime_type="audio/mpeg",
                    metadata_={"provider": "elevenlabs"},
                )
                session.add(asset)
                generated += 1

            except Exception as e:  # noqa: BLE001 — one failed scene must not stop the rest
                logger.error("Failed to generate voiceover for scene %s: %s", scene.id, e)
                skipped += 1

        session.commit()

        if skipped > 0:
            logger.warning(
                "Episode %s: %d voiceovers generated, %d skipped due to errors",
                episode_id,
                generated,
                skipped,
            )

        return {
            "episode_id": episode_id,
            "voiceovers_generated": generated,
            "voiceovers_skipped": skipped,
        }

    finally:
        session.close()


@celery_app.task(name="app.tasks.pipeline.compose_and_render", bind=True)
def compose_and_render_task(self, episode_id: str) -> dict:
    """Build composition JSON and render final video via the ffmpeg pipeline."""
    from app.models.episode import Episode
    from app.services.video.composer import build_composition_json
    from app.services.video.renderer import render_video

    session = _get_sync_session()
    try:
        composition = build_composition_json(session, episode_id)

        episode = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one()
        episode.composition_json = composition

        output_dir = os.path.join(tempfile.gettempdir(), "scooby", str(episode_id))
        os.makedirs(output_dir, exist_ok=True)
        output_path = os.path.join(output_dir, "final.mp4")

        render_video(composition, output_path, session)

        # Persist the rendered MP4 in Postgres so it survives worker restarts.
        # Worker /tmp is wiped on every redeploy; final_video_url alone is unsafe.
        with open(output_path, "rb") as f:
            video_bytes = f.read()
        episode.final_video_data = video_bytes
        episode.final_video_size_bytes = len(video_bytes)
        episode.final_video_mime_type = "video/mp4"
        episode.final_video_url = output_path  # kept for debugging / log correlation
        episode.status = "preview_ready"
        fps = composition.get("fps", 30)
        total_frames = composition.get("totalDurationFrames", 0)
        episode.final_video_duration_sec = (
            Decimal(str(round(total_frames / fps, 2))) if fps else Decimal(0)
        )

        session.commit()
        return {
            "episode_id": episode_id,
            "video_path": output_path,
            "video_bytes": len(video_bytes),
        }

    finally:
        session.close()


@celery_app.task(name="app.tasks.pipeline.run_full_pipeline", bind=True)
def run_full_pipeline_task(self, episode_id: str) -> dict:
    """Orchestrate the full video generation pipeline."""
    from app.models.episode import Episode
    from app.models.generation_job import GenerationJob

    session = _get_sync_session()
    try:
        episode = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one()
        episode.status = "generating"

        job = GenerationJob(
            episode_id=episode_id,
            job_type="full_pipeline",
            status="running",
            celery_task_id=self.request.id,
            started_at=datetime.now(UTC),
            stage="Starting pipeline",
        )
        session.add(job)
        session.commit()

        # Step 1: Generate images
        job.stage = "Generating images"
        job.progress = Decimal(10)
        session.commit()
        generate_images_task(episode_id)

        # Step 2: Animate scene images (if animation provider is configured)
        job.stage = "Animating scenes"
        job.progress = Decimal(40)
        session.commit()
        try:
            anim_result = generate_animations_task(episode_id)
            if anim_result.get("skipped"):
                logger.info("Animation skipped (Storyboard mode) for episode %s", episode_id)
        except Exception as e:  # noqa: BLE001 — animation is optional; pipeline continues
            logger.warning(
                "Animation generation failed for episode %s, continuing: %s", episode_id, e
            )

        # Step 3: Generate voiceovers (non-fatal — continues if TTS fails)
        job.stage = "Generating voiceovers"
        job.progress = Decimal(60)
        session.commit()
        try:
            vo_result = generate_voiceovers_task(episode_id)
            vo_skipped = vo_result.get("voiceovers_skipped", 0)
        except Exception as e:  # noqa: BLE001 — voiceover is optional; pipeline continues
            logger.warning(
                "Voiceover generation failed for episode %s, continuing: %s", episode_id, e
            )
            vo_skipped = -1  # all failed

        # Step 4: Compose and render (non-fatal — slideshow preview still works without final MP4)
        job.stage = "Rendering video"
        job.progress = Decimal(85)
        session.commit()
        render_succeeded = False
        try:
            compose_and_render_task(episode_id)
            render_succeeded = True
        except Exception as e:  # noqa: BLE001 — episode completes even if render fails
            logger.warning("Video render failed for episode %s: %s", episode_id, e)

        # Done — mark completed even without video render. compose_and_render_task
        # flips episode.status to 'preview_ready' on success in its own session;
        # if it failed, ensure the episode still leaves 'generating' so the UI
        # doesn't spin forever (slideshow preview works with just images).
        if not render_succeeded:
            session.refresh(episode)
            if episode.status == "generating":
                episode.status = "preview_ready"

        job.status = "completed"
        job.progress = Decimal(100)
        job.stage = "Video ready"
        job.completed_at = datetime.now(UTC)

        warnings = []
        if vo_skipped != 0:
            warnings.append(
                "Some or all voiceovers could not be generated (check ElevenLabs API key)"
            )
        if job.metadata_ is None:
            job.metadata_ = {}
        if warnings:
            job.metadata_["warnings"] = warnings

        session.commit()

        return {"episode_id": episode_id, "status": "completed"}

    except Exception as e:
        logger.exception("Pipeline failed for episode %s", episode_id)
        session.rollback()
        job_result = session.execute(
            select(GenerationJob).where(
                GenerationJob.episode_id == episode_id,
                GenerationJob.job_type == "full_pipeline",
                GenerationJob.status == "running",
            )
        ).scalar_one_or_none()
        if job_result:
            from app.services.generation_errors import friendly_error

            job_result.status = "failed"
            job_result.error_message = friendly_error(e)
            job_result.completed_at = datetime.now(UTC)

        ep = session.execute(select(Episode).where(Episode.id == episode_id)).scalar_one_or_none()
        if ep:
            # If a prior run already produced a video, keep it viewable (preview
            # still works) rather than dropping back to draft and hiding it; the
            # failed job above is what signals the failure to the UI.
            ep.status = "preview_ready" if ep.final_video_data else "draft"

        session.commit()
        raise

    finally:
        session.close()
