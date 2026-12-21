"""
Load test for the Snip rate limiter.

Fires a burst of concurrent requests at a single short link and reports:
  - how many succeeded (302) vs were rate-limited (429) vs errored
  - whether the server stayed up and responsive under load
  - actual achieved throughput (requests/sec)

Usage:
    python load_test.py <short_code> <num_requests>

Example:
    python load_test.py 65q127 1000
"""

import asyncio
import sys
import time
from collections import Counter
from typing import Union

import httpx

BASE_URL = "http://localhost:8000"


async def fire_one(client: httpx.AsyncClient, url: str) -> Union[int, str]:
    """Send a single request, return its status code (or an error label)."""
    try:
        response = await client.get(url, follow_redirects=False, timeout=15.0)
        return response.status_code
    except httpx.TimeoutException:
        return "TIMEOUT"
    except httpx.ConnectError:
        return "CONN_ERROR"
    except Exception as e:
        return f"ERROR:{type(e).__name__}"


async def run_load_test(code: str, num_requests: int):
    url = f"{BASE_URL}/{code}"
    print(f"Firing {num_requests} concurrent requests at {url} ...\n")

    limits = httpx.Limits(max_connections=2000, max_keepalive_connections=2000)
    async with httpx.AsyncClient(limits=limits) as client:
        start = time.perf_counter()

        # All requests are launched together, not one-by-one, so they
        # genuinely overlap in time rather than spreading across seconds.
        tasks = [fire_one(client, url) for _ in range(num_requests)]
        results = await asyncio.gather(*tasks)

        elapsed = time.perf_counter() - start

    counts = Counter(results)

    print("=" * 50)
    print(f"Total requests sent   : {num_requests}")
    print(f"Wall-clock time       : {elapsed:.3f} seconds")
    print(f"Achieved throughput   : {num_requests / elapsed:.1f} req/sec")
    print("-" * 50)
    for status, count in sorted(counts.items(), key=lambda kv: str(kv[0])):
        label = {
            302: "Redirected (allowed)",
            429: "Rate limited (blocked)",
        }.get(status, "Other / error")
        print(f"  {status!s:>12} : {count:>5}  ({label})")
    print("=" * 50)

    blocked = counts.get(429, 0)
    errors = sum(v for k, v in counts.items() if k not in (302, 429))

    if blocked > 0:
        print("Rate limiter correctly blocked excess requests.")
    else:
        print("WARNING: no requests were blocked — check the limiter config.")

    if errors == 0:
        print("Server stayed stable: no crashes, timeouts, or connection errors.")
    else:
        print(f"WARNING: {errors} requests errored out — server may be struggling.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python load_test.py <short_code> <num_requests>")
        sys.exit(1)

    short_code = sys.argv[1]
    count = int(sys.argv[2])
    asyncio.run(run_load_test(short_code, count))
