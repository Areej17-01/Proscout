import asyncio

from agents.lead_researcher import research_lead
from workers.celery_app import celery_app


@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def research_lead_task(self, lead_id: str, user_id: str):
    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(research_lead(lead_id, user_id))
        finally:
            loop.close()
    except Exception as exc:
        raise self.retry(exc=exc)
