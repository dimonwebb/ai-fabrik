from celery import Celery

from app.config import get_settings

settings = get_settings()

celery = Celery(
    "fabrik_agent_factory",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    task_track_started=True,
)
