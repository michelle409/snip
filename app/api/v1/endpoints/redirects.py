import hashlib
import asyncio
from typing import Optional
from sqlalchemy.orm import Session
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse
from .... import models
from ....database.session import AsyncSessionLocal
from sqlalchemy import select
from ....core.config import BASE_URL, LINK_WINDOW_SECONDS
from ....services.cache import check_and_redirect

router = APIRouter()

async def _write_click(link_id: int, referrer: str, device: str, ip_hash: str):
    async with AsyncSessionLocal() as db:
        click = models.Click(
            link_id=link_id,
            referrer=referrer,
            device=device,
            ip_hash=ip_hash,
        )
        db.add(click)
        await db.commit()


def not_found_page(code: str) -> HTMLResponse:
    html = f"""
    <html><body style="margin:0;background:#f8fafc;font-family:Arial,sans-serif;display:flex;
    justify-content:center;padding-top:80px;">
    <div style="text-align:center;max-width:420px;">
      <div style="display:inline-flex;align-items:center;margin-bottom:24px;">
        <div style="background:#5046e4;color:#fff;width:32px;height:32px;border-radius:8px;
        text-align:center;line-height:32px;font-weight:bold;">s/</div>
        <div style="margin-left:10px;font-size:20px;font-weight:600;">snip</div>
      </div>
      <h2 style="color:#111;">This link doesn't exist</h2>
      <p style="color:#6b7280;">snip.to/{code} isn't a Snip link. Check the spelling — short links are easy to mistype.</p>
      <p style="color:#9ca3af;font-size:13px;">HTTP 404 · never cached</p>
      <a href="/" style="display:inline-block;margin-top:16px;padding:10px 24px;background:#fff;
      border:1px solid #d1d5db;border-radius:8px;text-decoration:none;color:#111;">Go to snip.to</a>
    </div></body></html>
    """
    return HTMLResponse(content=html, status_code=404)


def gone_page(code: str) -> HTMLResponse:
    html = f"""
    <html><body style="margin:0;background:#f8fafc;font-family:Arial,sans-serif;display:flex;
    justify-content:center;padding-top:80px;">
    <div style="text-align:center;max-width:420px;">
      <div style="display:inline-flex;align-items:center;margin-bottom:24px;">
        <div style="background:#5046e4;color:#fff;width:32px;height:32px;border-radius:8px;
        text-align:center;line-height:32px;font-weight:bold;">s/</div>
        <div style="margin-left:10px;font-size:20px;font-weight:600;">snip</div>
      </div>
      <h2 style="color:#111;">This link was turned off</h2>
      <p style="color:#6b7280;">The owner of snip.to/{code} moved it to Trash. It may come back if they restore it within 30 days.</p>
      <p style="color:#9ca3af;font-size:13px;">HTTP 410 Gone</p>
      <a href="/" style="display:inline-block;margin-top:16px;padding:10px 24px;background:#fff;
      border:1px solid #d1d5db;border-radius:8px;text-decoration:none;color:#111;">Go to snip.to</a>
    </div></body></html>
    """
    return HTMLResponse(content=html, status_code=410)


def preview_page(link: models.Link, owner_name: Optional[str]) -> HTMLResponse:
    owner_line = f"Created by {owner_name}" if owner_name else "Created on Snip"
    html = f"""
    <html><body style="margin:0;background:#f8fafc;font-family:Arial,sans-serif;display:flex;
    justify-content:center;padding-top:80px;">
    <div style="text-align:center;max-width:420px;">
      <div style="display:inline-flex;align-items:center;margin-bottom:24px;">
        <div style="background:#5046e4;color:#fff;width:32px;height:32px;border-radius:8px;
        text-align:center;line-height:32px;font-weight:bold;">s/</div>
        <div style="margin-left:10px;font-size:20px;font-weight:600;">snip</div>
      </div>
      <p style="color:#6b7280;font-size:13px;">Preview</p>
      <h2 style="color:#111;">snip.to/{link.code}+</h2>
      <p style="color:#6b7280;">See where this short link goes before you open it.</p>
      <div style="background:#fff;border:1px solid #e5e7eb;border-radius:8px;padding:16px;margin:16px 0;text-align:left;">
        <div style="color:#9ca3af;font-size:12px;">Goes to</div>
        <div style="word-break:break-all;">{link.destination_url}</div>
        <div style="color:#16a34a;font-size:13px;margin-top:8px;">&#10003; {owner_line}</div>
      </div>
      <a href="{link.destination_url}" style="display:inline-block;padding:12px 24px;background:#5046e4;
      color:#fff;border-radius:8px;text-decoration:none;font-weight:600;">Continue to destination</a>
    </div></body></html>
    """
    return HTMLResponse(content=html, status_code=200)


@router.get("/{code}")
async def redirect_or_preview(code: str, request: Request):
    is_preview = code.endswith("+")
    if is_preview:
        lookup_code = code[:-1]
        async with AsyncSessionLocal() as db:
            result_q = await db.execute(select(models.Link).filter(models.Link.code == lookup_code))
            link = result_q.scalar_one_or_none()
            if not link:
                return not_found_page(lookup_code)
            if link.deleted_at is not None:
                return gone_page(lookup_code)
            owner_q = await db.execute(select(models.User).filter(models.User.id == link.owner_id))
            owner = owner_q.scalar_one_or_none()
            owner_name = owner.full_name if owner else None
            return preview_page(link, owner_name)

    # HOT PATH: one Redis call — no Postgres
    ip = request.client.host if request.client else "unknown"
    result = await check_and_redirect(code, ip)
    print(f"[REDIRECT] code={code} | ip={ip} | redis_result={result}")

    if result["status"] == "not_found":
        print(f"[REDIRECT] Code not found in Redis cache")
        return not_found_page(code)

    if result["status"] == "gone":
        return gone_page(code)

    if result["status"] == "rate_limited":
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests"},
            headers={"Retry-After": str(LINK_WINDOW_SECONDS)},
        )

    # fire-and-forget: click INSERT happens in background thread
    ip_hash = hashlib.sha256(ip.encode()).hexdigest()
    asyncio.create_task(_write_click(
        int(result["link_id"]),
        request.headers.get("referer"),
        request.headers.get("user-agent"),
        ip_hash,
    ))

    print(f"[REDIRECT] Redirecting to: {result['destination_url']}")
    return RedirectResponse(url=result["destination_url"], status_code=302)
