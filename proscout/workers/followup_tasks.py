from proscout.workers.celery_app import celery_app


@celery_app.task(name="proscout.followups.fire")
def fire_followup(lead_id: str, campaign_id: str) -> dict[str, str]:
    return {"status": "follow-up queued", "lead_id": lead_id, "campaign_id": campaign_id}

