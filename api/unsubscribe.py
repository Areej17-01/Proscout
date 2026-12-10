"""Public unsubscribe pages (no auth), mounted at the app root.

GET  /unsubscribe?t=...  shows a confirm page only. It never unsubscribes by
                         itself because mail scanners prefetch links.
POST /unsubscribe?t=...  unsubscribes. Also accepts RFC 8058 one-click POSTs
                         (body "List-Unsubscribe=One-Click"); the body is ignored.
"""

import html
import logging
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agents.outreach_executor import verify_unsubscribe_token
from database.connection import get_db
from database.models import EmailSuppression, User

logger = logging.getLogger(__name__)

router = APIRouter(tags=["unsubscribe"], include_in_schema=False)

INVALID_LINK = "This unsubscribe link is invalid or incomplete. If you keep receiving emails, reply to one and ask to be removed."


def page(title: str, body_html: str, status_code: int = 200) -> HTMLResponse:
    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{html.escape(title)}</title>
<style>
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#070a0e; color:#f7fafc; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }}
  .card {{ width:min(420px, calc(100vw - 32px)); padding:32px; background:#0f1419;
          border:1px solid rgba(255,255,255,0.14); border-radius:12px; text-align:center; }}
  h1 {{ margin:0 0 12px; font-size:20px; word-break:break-word; }}
  p {{ margin:0 0 20px; color:#9aa7b3; font-size:14px; line-height:1.55; }}
  button {{ min-height:40px; padding:8px 22px; border:0; border-radius:6px; cursor:pointer;
           color:#07100f; background:#5ee0d0; font-size:14px; font-weight:700; }}
</style>
</head>
<body><main class="card">{body_html}</main></body>
</html>"""
    return HTMLResponse(document, status_code=status_code)


@router.get("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe_confirm(t: str | None = None) -> HTMLResponse:
    data = verify_unsubscribe_token(t)
    if data is None:
        return page("Invalid link", f"<h1>Link not valid</h1><p>{html.escape(INVALID_LINK)}</p>", 400)
    email = html.escape(data["email"])
    token = html.escape(t or "", quote=True)
    return page(
        "Unsubscribe",
        f"<h1>Unsubscribe {email}?</h1>"
        "<p>You will not receive any more emails from this sender.</p>"
        f'<form method="post" action="/unsubscribe?t={token}"><button type="submit">Unsubscribe</button></form>',
    )


@router.post("/unsubscribe", response_class=HTMLResponse)
async def unsubscribe(t: str | None = None, db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    data = verify_unsubscribe_token(t)
    if data is None:
        return page("Invalid link", f"<h1>Link not valid</h1><p>{html.escape(INVALID_LINK)}</p>", 400)
    user_id = UUID(data["uid"])
    if await db.scalar(select(User.id).where(User.id == user_id)) is None:
        return page("Invalid link", f"<h1>Link not valid</h1><p>{html.escape(INVALID_LINK)}</p>", 400)

    await db.execute(
        insert(EmailSuppression)
        .values(user_id=user_id, email=data["email"], reason="unsubscribed")
        .on_conflict_do_nothing(constraint="uq_email_suppression_user_email")
    )
    await db.commit()
    logger.info("[Outreach] Unsubscribed %s for user %s", data["email"], user_id)
    return page(
        "Unsubscribed",
        f"<h1>You have been unsubscribed</h1><p>{html.escape(data['email'])} will not receive any more emails from this sender.</p>",
    )
