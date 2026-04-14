from app.celery_app import celery
from app.database import SessionLocal
from app.migrations import run_migrations
from app.services import ensure_skill_defaults, process_run


@celery.task(name="tasks.process_run")
def process_run_task(run_id: str) -> str:
    run_migrations()
    session = SessionLocal()
    try:
        ensure_skill_defaults(session)
        process_run(session=session, run_id=run_id)
        return run_id
    finally:
        session.close()
