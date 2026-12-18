"""Import all models so Alembic autogenerate can detect them."""

from app.models.episode import Episode
from app.models.generation_job import GenerationJob
from app.models.scene import Scene
from app.models.share_token import ShareToken
from app.models.story import Story
from app.models.style_preset import StylePreset
from app.models.user import User
from app.models.video_asset import VideoAsset

__all__ = [
    "Episode",
    "GenerationJob",
    "Scene",
    "ShareToken",
    "Story",
    "StylePreset",
    "User",
    "VideoAsset",
]
