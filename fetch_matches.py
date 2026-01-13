import json
import time
import random
from pathlib import Path
from datetime import datetime, timezone

import requests

# =====================
# CONFIG
# =====================

URL = "https://api.deadlock-api.com/v1/matches/metadata"

OUT_DIR = Path("matchdata")
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Patch start (UTC)
PATCH_START = datetime(2025, 11, 25, 0, 0, 0, tzinfo=timezone.utc)
MIN_UNIX_TIMESTAMP = int(PATCH_START.timestamp())

# Keep this modest if you re-enable heavy includes (items/stats).
LIMIT = 500

# Number of new files to create this run
# 0-9 is unknown, 0010 and above is 500 games per file
MAX_FILES = 10

# Include flags (these are heavy; turn off if you get intermittent 500s)
INCLUDE_INFO = True
INCLUDE_PLAYER_INFO = True
INCLUDE_PLAYER_ITEMS = True
INCLUDE_PLAYER_STATS = True

MIN_AVERAGE_BADGE = 101

# Retry behavior
MAX_RETRIES = 6
TIMEOUT_S = 30

STATE_FILE = OUT_DIR / "state.json"


# =====================
# STATE HELPERS
# =====================

def load_state():
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except json.JSONDecodeError:
            return {}
    return {}


def save_state(state: dict):
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(STATE_FILE)


def next_file_index():
    existing = sorted(OUT_DIR.glob("matches_*.json"))
    if not existing:
        return 1
    # matches_0001.json -> 1
    last = existing[-1].stem.split("_")[-1]
    try:
        return int(last) + 1
    except ValueError:
        return 1


# =====================
# FETCH
# =====================

def build_params(min_match_id: int | None):
    params = {
        "include_info": "true" if INCLUDE_INFO else "false",
        "include_player_info": "true" if INCLUDE_PLAYER_INFO else "false",
        "include_player_items": "true" if INCLUDE_PLAYER_ITEMS else "false",
        "include_player_stats": "true" if INCLUDE_PLAYER_STATS else "false",
        "min_average_badge": MIN_AVERAGE_BADGE,
        "min_unix_timestamp": MIN_UNIX_TIMESTAMP,
        "order_by": "match_id",
        "order_direction": "asc",
        "limit": LIMIT,
    }
    if min_match_id is not None:
        params["min_match_id"] = min_match_id
    return params


def fetch_matches(session: requests.Session, min_match_id: int | None):
    params = build_params(min_match_id)

    for attempt in range(MAX_RETRIES):
        r = session.get(URL, params=params, timeout=TIMEOUT_S)

        if r.status_code in (500, 502, 503, 504):
            # brief debug + backoff
            print("HTTP", r.status_code, "URL:", r.url)
            print("Body:", r.text[:800])
            sleep_s = min(60, (2 ** attempt)) + random.random()
            time.sleep(sleep_s)
            continue

        if r.status_code >= 400:
            print("HTTP", r.status_code, "URL:", r.url)
            print("Body:", r.text[:2000])
            r.raise_for_status()

        # Expecting JSON list of matches; if API wraps it, handle that too
        data = r.json()
        if isinstance(data, dict) and "matches" in data:
            return data["matches"]
        return data

    raise RuntimeError(f"Failed after {MAX_RETRIES} retries due to repeated server errors.")


# =====================
# MAIN
# =====================

def main():
    state = load_state()
    min_match_id = state.get("min_match_id")  # resume cursor if present

    file_index = next_file_index()
    files_written = 0
    total_matches = 0

    session = requests.Session()
    session.headers.update({"Accept": "application/json"})

    while files_written < MAX_FILES:
        matches = fetch_matches(session, min_match_id)

        if not matches:
            print("No more matches returned. Stopping.")
            break

        # Determine last match_id in this batch and advance cursor
        try:
            last_id = max(m["match_id"] for m in matches)
        except Exception:
            # If the response isn't a list of dicts with match_id, fail loudly
            raise RuntimeError("Unexpected response shape: cannot find match_id in matches.")

        # Write to a brand-new file; never overwrite
        out_path = OUT_DIR / f"matches_{file_index:04d}.json"
        if out_path.exists():
            # Extremely defensive: should not happen with next_file_index(), but refuse overwrite
            raise RuntimeError(f"Refusing to overwrite existing file: {out_path}")

        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(matches, f, ensure_ascii=False, indent=2)

        count = len(matches)
        total_matches += count
        files_written += 1

        print(f"Saved {count} matches → {out_path}")

        # Advance cursor + persist state so reruns continue
        min_match_id = last_id + 1
        state["min_match_id"] = min_match_id
        save_state(state)

        file_index += 1

        # Stop early if we hit the end of available data for the query
        if count < LIMIT:
            print("Received a partial page (count < LIMIT). Likely reached the end. Stopping.")
            break

    print(f"Done. Files created this run: {files_written}. Total matches saved this run: {total_matches}")
    if min_match_id is not None:
        print(f"Next min_match_id to resume from: {min_match_id}")


if __name__ == "__main__":
    main()
