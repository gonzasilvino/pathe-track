import json
import os
import sys
from pathlib import Path
from curl_cffi import requests

FILM_SLUG = os.getenv("FILM_SLUG", "dune-troisieme-partie-50828").strip()
CINEMA_SLUG = os.getenv("CINEMA_SLUG", "cinema-pathe-labege").strip()
TARGET_DATE = os.getenv("TARGET_DATE", "2026-12-24").strip()
REQUIRED_VERSION = os.getenv("REQUIRED_VERSION", "").strip().lower()  # e.g. "vost" or "vf"
REQUIRED_TAG = os.getenv("REQUIRED_TAG", "").strip().lower()          # e.g. "imax" or "4dx"
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "").strip()
PROXY_URL = os.getenv("PROXY_URL", "").strip()

STATE_FILE = Path("seen_sessions.json")
CINEMA_URL = f"https://www.pathe.fr/cinemas/{CINEMA_SLUG}"
API_URL = (
    f"https://www.pathe.fr/api/show/{FILM_SLUG}"
    f"/showtimes/{CINEMA_SLUG}/{TARGET_DATE}?language=fr"
)


def load_seen() -> set[str]:
    if STATE_FILE.exists():
        try:
            return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            return set()
    return set()


def save_seen(seen: set[str]) -> None:
    STATE_FILE.write_text(
        json.dumps(sorted(seen), indent=2) + "\n",
        encoding="utf-8",
    )


def matches_filters(session: dict) -> bool:
    if session.get("status") != "available":
        return False
    if REQUIRED_VERSION:
        if str(session.get("version", "")).lower() != REQUIRED_VERSION:
            return False
    if REQUIRED_TAG:
        tags = [str(t).lower() for t in session.get("tags", [])]
        if not any(REQUIRED_TAG in tag for tag in tags):
            return False
    return True


def send_ntfy_alert(matches: list[dict]) -> None:
    if not NTFY_TOPIC:
        print("NTFY_TOPIC secret is not set; skipping push notification.")
        return

    fallback_url = f"https://www.pathe.fr/films/{FILM_SLUG}"
    first_url = matches[0].get("refCmd", fallback_url)

    lines = []
    for s in matches:
        time_str = s.get("time", TARGET_DATE)
        version = str(s.get("version", "")).upper()
        room = s.get("auditoriumName", "?")
        url = s.get("refCmd", fallback_url)
        lines.append(f"- {time_str} ({version}, Salle {room}): {url}")

    body = f"Dune 3 available at Pathe Labege on {TARGET_DATE}:\n" + "\n".join(lines)

    resp = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers={
            "Title": f"Pathe Labege - Dune 3 ({TARGET_DATE})",
            "Priority": "high",
            "Click": first_url,
        },
        timeout=15,
    )
    resp.raise_for_status()


def main() -> int:
    proxies = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None
    http = requests.Session(impersonate="chrome", proxies=proxies)

    # 1. Warm up cookies on the cinema page first
    r_page = http.get(
        CINEMA_URL,
        headers={"Accept-Language": "fr-FR,fr;q=0.9"},
        timeout=20,
    )
    print(f"Cinema page warm-up HTTP {r_page.status_code}")

    # 2. Query the showtimes JSON endpoint
    r_api = http.get(
        API_URL,
        headers={
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "fr-FR,fr;q=0.9",
            "Referer": CINEMA_URL,
        },
        timeout=20,
    )

    if r_api.status_code == 404:
        print(f"No schedule published yet for {TARGET_DATE} (404).")
        return 0

    if r_api.status_code == 403:
        print(
            "403 Forbidden from Akamai. GitHub's cloud runner IP is likely blocked; "
            "add a PROXY_URL secret or switch runs-on to self-hosted."
        )
        return 1

    r_api.raise_for_status()
    payload = r_api.json()
    sessions = payload if isinstance(payload, list) else []

    seen = load_seen()
    matching = [s for s in sessions if matches_filters(s)]
    new_matches = [
        s for s in matching
        if s.get("refCmd", s.get("time", "")) not in seen
    ]

    print(
        f"Date {TARGET_DATE}: {len(sessions)} total, "
        f"{len(matching)} matching, {len(new_matches)} new."
    )

    if new_matches:
        send_ntfy_alert(new_matches)
        for s in new_matches:
            seen.add(s.get("refCmd", s.get("time", "")))
        save_seen(seen)
        print("Notification sent and seen_sessions.json updated.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
