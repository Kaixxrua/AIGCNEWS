"""Recover captured ShinyDesk orders without another PayPal capture."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from backend.app.repositories.error_event_repository import ErrorEventRepository
from backend.app.repositories.shinydesk_order_repository import ShinyDeskOrderRepository
from backend.app.services.shinydesk.checkout import issue_license
from backend.app.services.shinydesk.license_client import ShinyDeskLicenseClient
from backend.app.services.shinydesk.notify import SendPlain, send_license_email

logger = logging.getLogger(__name__)
BATCH_SIZE = 12
COOLDOWN = timedelta(minutes=5)
MAX_AGE = timedelta(hours=24)


async def recover_fulfillment(
    *,
    orders: ShinyDeskOrderRepository,
    license_client: ShinyDeskLicenseClient,
    error_events: ErrorEventRepository,
    site_url: str,
    send_plain: SendPlain | None,
    now: datetime | None = None,
) -> bool:
    """Retry only fresh captured orders; old and ambiguous deliveries need review."""
    now = now or datetime.now(timezone.utc)
    window = {"paid_since": now - MAX_AGE, "quiet_before": now - COOLDOWN}
    candidates = await asyncio.to_thread(
        orders.list_recovery_candidates,
        **window,
        include_email=send_plain is not None,
        limit=BATCH_SIZE,
    )
    ok = True
    for order_id, status in candidates:
        try:
            if status == "paid":
                row = await asyncio.to_thread(orders.claim_issue_recovery, order_id=order_id, **window)
                if row is None:
                    continue
                current = await asyncio.to_thread(
                    issue_license, orders=orders, license_client=license_client,
                    error_events=error_events, order=row,
                )
                if current["status"] != "fulfilled":
                    if current["status"] == "paid":
                        ok = False
                    continue
            if send_plain is not None:
                result = await send_license_email(
                    orders=orders, order={"id": order_id}, site_url=site_url,
                    send_plain=send_plain, for_recovery=True,
                )
                if result == "failed":
                    ok = False
        except Exception:
            logger.exception("[ShinyDesk] recovery failed: id=%s", order_id)
            ok = False
    return ok
