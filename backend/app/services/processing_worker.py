from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.operations import ExtractionRun
from app.services.processing_pipeline import process_case_async


log = logging.getLogger(__name__)


async def recover_queued_extractions() -> None:
    async with AsyncSessionLocal() as db:
        run_ids = (
            await db.execute(
                select(ExtractionRun.id)
                .where(ExtractionRun.status == "queued")
                .order_by(ExtractionRun.created_at)
                .limit(10)
            )
        ).scalars().all()
        for run_id in run_ids:
            run = await db.get(ExtractionRun, run_id)
            if run is None:
                continue
            try:
                await process_case_async(
                    db,
                    run.case_id,
                    run_id=run.id,
                    triggered_by=run.triggered_by,
                )
            except Exception:
                await db.rollback()
                log.exception("Queued extraction run %s could not be recovered", run_id)


async def processing_worker_loop() -> None:
    interval = max(10, settings.extraction_recovery_interval_seconds)
    while True:
        try:
            await recover_queued_extractions()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Extraction recovery cycle failed")
        await asyncio.sleep(interval)
