"""Container healthcheck: exit 0 only when /api/health answers 200, else say why in one line.

The line is what `docker inspect --format '{{json .State.Health}}'` shows, so an unhealthy api
explains itself instead of printing a urllib traceback every 15 seconds.
"""

import json
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/api/health"


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=3) as response:
            response.read(1)
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        try:
            detail = json.loads(body)
            print(f"health: {exc.code} {detail.get('status', '')} {detail.get('error', body)}")
        except ValueError:
            print(f"health: {exc.code} {body.strip()}")
    except Exception as exc:  # noqa: BLE001 - any failure here means "not ready"
        print(f"health: {type(exc).__name__}: {exc}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
