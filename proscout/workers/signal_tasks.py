from proscout.workers.celery_app import celery_app


@celery_app.task(name="proscout.signals.scan")
def scan_signals() -> dict[str, str]:
    return {"status": "signal scan queued"}

