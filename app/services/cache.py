import json
import os
from .rate_limit_service import redis_client
from ..core.config import LINK_MAX, LINK_WINDOW_SECONDS, IP_MAX, IP_WINDOW_SECONDS


# --- Dual-write helpers (call after every Postgres write) ---
# NOTE: these use the async redis_client but are called from sync contexts in links.py
# in a non-blocking fire-and-forget way is not needed here since link writes are rare;
# links.py will need to `await` these now that redis_client is async.

async def cache_link(link) -> None:
    key = f"link:{link.code}"
    await redis_client.hset(key, mapping={
        "link_id": str(link.id),
        "destination_url": link.destination_url,
        "deleted": "0",
        "preview": "0",
    })


async def delete_cached_link(code: str) -> None:
    key = f"link:{code}"
    await redis_client.hset(key, "deleted", "1")


async def restore_cached_link(link) -> None:
    await cache_link(link)


# --- Combined lookup + rate-limit ---

with open(os.path.join(os.path.dirname(__file__), "redirect.lua")) as f:
    _REDIRECT_SCRIPT_SRC = f.read()

_redirect_script = redis_client.register_script(_REDIRECT_SCRIPT_SRC)


async def check_and_redirect(code: str, client_ip: str) -> dict:
    result = await _redirect_script(
        keys=[
            f"link:{code}",
            f"ratelimit:link:{code}",
            f"ratelimit:link:{code}:ip:{client_ip}",
        ],
        args=[
            LINK_WINDOW_SECONDS,
            LINK_MAX,
            IP_WINDOW_SECONDS,
            IP_MAX,
        ],
    )
    return json.loads(result)