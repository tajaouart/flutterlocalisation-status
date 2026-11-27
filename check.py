"""Checks every FlutterLocalisation service once and folds the result into status.json.

Runs from GitHub Actions, outside our own server, so a server that is down is
still seen as down. Exits 1 only when a service has just gone down, so GitHub
mails the owner once per incident instead of every five minutes.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATUS = Path(__file__).with_name("status.json")
DAYS_KEPT = 90
INCIDENTS_KEPT = 30
TIMEOUT = 15

SERVICES = [
    {
        "id": "dashboard",
        "name": "Dashboard",
        "about": "Where teams edit and review texts, at app.flutterlocalisation.com",
        "url": "https://app.flutterlocalisation.com/",
        "expect": {200},
    },
    {
        "id": "api",
        "name": "API, CLI and MCP",
        "about": "What the dashboard, the fl command and editor agents talk to, with its database",
        "url": "https://api.flutterlocalisation.com/api/health/",
        "expect": {200},
        "body": '"status":"ok"',
    },
    {
        "id": "live",
        "name": "Live updates",
        "about": "New texts delivered to released apps without a store update",
        # Without an app key it answers 401: the endpoint is up and refusing.
        "url": "https://api.flutterlocalisation.com/api/v1/translations/live-update/",
        "expect": {401},
    },
    {
        "id": "website",
        "name": "Website and docs",
        "about": "Product pages, guides and the blog, at flutterlocalisation.com",
        "url": "https://flutterlocalisation.com/",
        "expect": {200},
    },
]


def probe(service):
    request = urllib.request.Request(
        service["url"], headers={"User-Agent": "flutterlocalisation-status"}
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            code, body = response.status, response.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        code, body = error.code, ""
    except urllib.error.URLError as error:  # DNS, TLS, refused connections
        return False, None, str(error.reason)[:120]
    except Exception as error:  # timeouts
        return False, None, type(error).__name__
    ms = round((time.monotonic() - started) * 1000)
    if code not in service["expect"]:
        return False, ms, f"HTTP {code}"
    if service.get("body") and service["body"] not in body.replace(" ", ""):
        return False, ms, "unexpected answer"
    return True, ms, None


def check(service):
    up, ms, reason = probe(service)
    if not up:
        # One retry, so a single dropped packet is not an incident.
        time.sleep(10)
        up, ms, reason = probe(service)
    return up, ms, reason


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.date().isoformat()
    oldest = (now.date() - timedelta(days=DAYS_KEPT - 1)).isoformat()
    data = json.loads(STATUS.read_text()) if STATUS.exists() else {}
    previous = {s["id"]: s for s in data.get("services", [])}
    incidents = data.get("incidents", [])
    newly_down = []
    services = []

    for service in SERVICES:
        before = previous.get(service["id"], {})
        up, ms, reason = check(service)
        days = {d: v for d, v in before.get("days", {}).items() if d >= oldest}
        ok, total = days.get(today, [0, 0])
        days[today] = [ok + (1 if up else 0), total + 1]

        open_incident = next(
            (i for i in incidents if i["service"] == service["id"] and not i.get("end")), None
        )
        if not up and not open_incident:
            incidents.append(
                {"service": service["id"], "start": now.isoformat(), "end": None, "reason": reason}
            )
            newly_down.append(f"{service['name']}: {reason}")
        elif up and open_incident:
            open_incident["end"] = now.isoformat()

        services.append(
            {
                "id": service["id"],
                "name": service["name"],
                "about": service["about"],
                "up": up,
                "ms": ms,
                "reason": reason,
                "days": dict(sorted(days.items())),
            }
        )

    STATUS.write_text(
        json.dumps(
            {
                "checked": now.isoformat(),
                "services": services,
                "incidents": incidents[-INCIDENTS_KEPT:],
            },
            indent=1,
        )
        + "\n"
    )
    for s in services:
        print(f"{s['name']}: {'up' if s['up'] else 'DOWN'} {s['ms'] or '-'} ms {s['reason'] or ''}")
    if newly_down:
        print("::error::Down: " + "; ".join(newly_down))
        sys.exit(1)


if __name__ == "__main__":
    main()
