from proscout.workers.celery_app import celery_app


@celery_app.task(name="proscout.patterns.analyze")
def analyze_patterns() -> dict[str, str]:
    return {"status": "pattern analysis queued"}

