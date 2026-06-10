from celery import Celery

from proscout.core.config import get_settings

settings = get_settings()

celery_app = Celery("proscout", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(task_track_started=True)

