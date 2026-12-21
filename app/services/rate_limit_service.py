import redis.asyncio as redis
import os
from ..core.config import LINK_MAX, LINK_WINDOW_SECONDS, IP_MAX, IP_WINDOW_SECONDS

redis_client = redis.Redis(host="localhost", port=6379, decode_responses=True)

with open(os.path.join(os.path.dirname(__file__), "limiter.lua")) as f:
    LIMITER_SCRIPT = f.read()


async def _check(key: str, window: int, limit: int) -> bool:
    result = await redis_client.eval(LIMITER_SCRIPT, 1, key, window, limit)
    return result == 1


async def is_allowed(link_code: str, client_ip: str) -> bool:
    link_key = f"ratelimit:link:{link_code}"
    ip_key = f"ratelimit:link:{link_code}:ip:{client_ip}"

    link_ok = await _check(link_key, LINK_WINDOW_SECONDS, LINK_MAX)
    ip_ok = await _check(ip_key, IP_WINDOW_SECONDS, IP_MAX)

    return link_ok and ip_ok