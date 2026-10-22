from __future__ import annotations

import asyncio
import logging

from app.config import settings
from app.database import AsyncSessionLocal
from app.services.alert_service import run_reminder_cycle


log = logging.getLogger(__name__)


async def reminder_worker_loop() -> None:
    interval = max(30, settings.reminder_poll_interval_seconds)
    while True:
        try:
            async with AsyncSessionLocal() as db:
                delivered = await run_reminder_cycle(db)
                log.info("Reminder cycle completed; delivered=%s", delivered)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Reminder cycle failed")
        await asyncio.sleep(interval)
