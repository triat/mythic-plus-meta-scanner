# ===================== PARAMÈTRES ============================================
# Défauts (surchageables via CLI: --season, --min-key, --pages, --region, --workers)
SEASON_PROBE_CEILING = 15        # walk down from here to find the current expansion
FALLBACK_SEASON      = "season-mn-1"  # used only if auto-detect fails
DEFAULT_MIN_KEY      = 20
DEFAULT_WORKERS      = 8
MAX_PAGES_AUTHED     = 1000      # Raider.IO ceiling with an access key
MAX_PAGES_UNAUTHED   = 100       # Raider.IO ceiling without a key

TIMED_ONLY       = True
BASIS_UNIQUE     = False  # True = dédoublonne par joueur
OUTPUT_TOP_COMPS = True
TOP_N_COMPS      = 20
# ============================================================================

import argparse
import os
import threading
import time
import requests
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

API_BASE        = "https://raider.io/api/v1/mythic-plus/runs"
STATIC_DATA_URL = "https://raider.io/api/v1/mythic-plus/static-data"
ENV_FILE        = ".env"


def load_dotenv(path=ENV_FILE):
    """Minimal .env loader. KEY=VALUE per line. Comments with #. No export."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ.setdefault(key, val)


def _env_int(name, default):
    v = os.getenv(name)
    if v is None or v == "":
        return default
    try:
        return int(v)
    except ValueError:
        return default


def _env_str(name, default=None):
    v = os.getenv(name)
    return v if v else default

HEAL_FALLBACKS = {
    "priest": "Holy", "paladin": "Holy", "shaman": "Restoration",
    "druid": "Restoration", "monk": "Mistweaver", "evoker": "Preservation",
}
TANK_FALLBACKS = {
    "death knight": "Blood", "warrior": "Protection", "paladin": "Protection",
    "demon hunter": "Vengeance", "monk": "Brewmaster", "druid": "Guardian",
}
GENERIC_SPECS = {"", "dps", "healer", "tank"}
ROLES = ("tank", "healer", "dps")


def parse_args():
    load_dotenv()  # populate os.environ from .env before reading defaults
    d_season     = _env_str("RAIDERIO_SEASON")
    d_expansion  = _env_int("RAIDERIO_EXPANSION_ID", None)
    d_min_key    = _env_int("RAIDERIO_MIN_KEY", DEFAULT_MIN_KEY)
    d_pages      = _env_int("RAIDERIO_PAGES",   None)
    d_region     = _env_str("RAIDERIO_REGION")
    d_workers    = _env_int("RAIDERIO_WORKERS", DEFAULT_WORKERS)
    d_access_key = _env_str("RAIDERIO_ACCESS_KEY")
    d_max_age    = _env_int("RAIDERIO_MAX_AGE_DAYS", None)

    p = argparse.ArgumentParser(description="Scan Raider.IO M+ runs for popularity/compos.")
    p.add_argument("--season", default=d_season,
                   help="Season slug (default: $RAIDERIO_SEASON or auto-detect latest)")
    p.add_argument("--expansion-id", type=int, default=d_expansion,
                   help="Force a specific expansion id (default: $RAIDERIO_EXPANSION_ID or auto)")
    p.add_argument("--min-key", type=int, default=d_min_key,
                   help=f"Minimum keystone level (default: $RAIDERIO_MIN_KEY or {DEFAULT_MIN_KEY})")
    p.add_argument("--pages", type=int, default=d_pages,
                   help=f"Max pages to fetch (default: $RAIDERIO_PAGES, else "
                        f"{MAX_PAGES_AUTHED} authed / {MAX_PAGES_UNAUTHED} unauthed)")
    p.add_argument("--region", default=d_region,
                   help="Optional region filter (default: $RAIDERIO_REGION)")
    p.add_argument("--workers", type=int, default=d_workers,
                   help=f"Concurrent HTTP workers (default: $RAIDERIO_WORKERS or {DEFAULT_WORKERS})")
    p.add_argument("--access-key", default=d_access_key,
                   help="Raider.IO API access key (default: $RAIDERIO_ACCESS_KEY)")
    p.add_argument("--max-age-days", type=int, default=d_max_age,
                   help="Only include runs completed within the last N days "
                        "(default: $RAIDERIO_MAX_AGE_DAYS, else no age filter). "
                        "Useful to focus on runs after a balance patch.")
    return p.parse_args()


def build_page_params(season, pages, access_key=None):
    base = {"season": season}
    if access_key:
        base["access_key"] = access_key
    return [{**base, "page": p} for p in range(1, pages + 1)]


def detect_latest_season(session, expansion_id=None, access_key=None):
    """Return the slug of the most recent main M+ season, or None on failure.

    If expansion_id is given, query just that one. Otherwise walk from
    SEASON_PROBE_CEILING downward and use the highest id that returns any
    seasons — that's the current expansion.

    Main seasons have 3-segment slugs like 'season-mn-1'. Variants
    (-cutoffs, -break-the-meta, -legion-remix, -post, ...) are filtered out.
    """
    ids = [expansion_id] if expansion_id is not None else range(SEASON_PROBE_CEILING, 0, -1)
    seasons = []
    for xid in ids:
        params = {"expansion_id": xid}
        if access_key:
            params["access_key"] = access_key
        try:
            r = session.get(STATIC_DATA_URL, params=params, timeout=30)
            r.raise_for_status()
            payload_seasons = r.json().get("seasons") or []
        except Exception as e:
            print(f"[WARN] static-data expansion_id={xid}: {e}")
            continue
        if payload_seasons:
            seasons = payload_seasons
            break
    main = [s for s in seasons if len(str(s.get("slug") or "").split("-")) == 3]
    if not main:
        return None
    main.sort(key=lambda s: (s.get("starts") or {}).get("us") or "", reverse=True)
    return main[0].get("slug")


# ----------------- Parsing helpers -----------------
def _name_of(v, keys=("name",)):
    """Pull a human-readable string out of 'X' or {'name': X, ...}."""
    if isinstance(v, dict):
        for k in keys:
            if v.get(k):
                return v[k]
        return ""
    return v or ""


def iter_runs(payload):
    """Yield (mythic_level, clear_time_ms, par_time_ms, roster, region_slug, completed_at)."""
    if isinstance(payload, dict) and "rankings" in payload:
        runs = (row.get("run") or {} for row in payload.get("rankings") or [])
    elif isinstance(payload, dict) and "runs" in payload:
        runs = payload.get("runs") or []
    elif isinstance(payload, list):
        runs = payload
    else:
        return
    for run in runs:
        ml = run.get("mythic_level") or run.get("keystone_level")
        ct = run.get("clear_time_ms")
        pt = run.get("keystone_time_ms") or run.get("par_time_ms")
        roster = run.get("roster") or []
        region = str(_name_of(run.get("region"), ("slug", "short_name", "name"))).lower()
        completed_at = run.get("completed_at")
        yield ml, ct, pt, roster, region, completed_at


def parse_completed_at(s):
    """Parse an ISO 8601 timestamp (e.g. '2026-02-10T11:25:59.000Z').

    Returns a timezone-aware datetime, or None if parsing fails.
    """
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def is_timed(ct, pt):
    try:
        return ct is not None and pt is not None and float(ct) <= float(pt)
    except (TypeError, ValueError):
        return False


def role_of(m):
    return str(m.get("role") or (m.get("character") or {}).get("role") or "").lower()


def label_spec_class(m, role):
    ch = m.get("character") or {}
    cls = str(_name_of(ch.get("class") or m.get("class")) or "").strip()
    spec = str(_name_of(ch.get("spec") or m.get("spec") or m.get("spec_name")) or "").strip()
    if spec.lower() in GENERIC_SPECS:
        fallback = HEAL_FALLBACKS if role == "healer" else TANK_FALLBACKS if role == "tank" else {}
        spec = fallback.get(cls.lower(), spec)
    if spec and cls:
        return f"{spec} {cls}"
    return spec or cls or "Unknown"


def identity_tuple(m):
    ch = m.get("character") or {}
    name = str(m.get("name") or ch.get("name") or "").strip().lower()
    realm = str(_name_of(m.get("realm") or ch.get("realm"), ("slug", "name")) or "").strip().lower()
    return (name, realm)


# ----------------- Single-pass roster processing -----------------
def process_roster(roster, counters, unique_buckets, basis_unique):
    """
    Walk the roster once. Update per-role counters and return the comp
    key (tank, heal, d1, d2, d3) if the group is complete, else None.
    """
    tank_label = heal_label = None
    dps_labels = []

    for m in roster or []:
        r = role_of(m)
        if r not in counters:
            continue
        # Only count the first tank/healer encountered (one per group).
        if r == "tank" and tank_label is not None:
            continue
        if r == "healer" and heal_label is not None:
            continue

        label = label_spec_class(m, r)

        if r == "tank":
            tank_label = label
        elif r == "healer":
            heal_label = label
        else:
            dps_labels.append(label)

        if basis_unique:
            ident = identity_tuple(m)
            bucket = unique_buckets[r][label]
            if ident in bucket:
                continue
            bucket.add(ident)
        counters[r][label] += 1

    if tank_label and heal_label and len(dps_labels) >= 3:
        return (tank_label, heal_label, *sorted(dps_labels)[:3])
    return None


# ----------------- HTTP fetching (parallel) -----------------
# Sentinels for fetch_page result
_SKIPPED = object()  # stop flag was set before request fired
_END     = object()  # API returned 400 — no more pages

MAX_RETRIES_429 = 4      # retries on rate-limit per page
RETRY_BACKOFF   = 1.5    # seconds × attempt number


def _safe_err(exc):
    """Strip access_key from exception messages before logging."""
    msg = str(exc)
    import re
    return re.sub(r"access_key=[^&\s]+", "access_key=***", msg)


def fetch_pages(page_params, workers):
    """Fetch page requests concurrently. Stop at first HTTP 400.

    Uses a shared Event so once any worker sees a 400, every queued
    future short-circuits without hitting the network. Max extra calls
    after end-of-data = workers (the in-flight requests).
    Retries 429 (rate limit) up to MAX_RETRIES_429 times with backoff.
    """
    stop = threading.Event()
    with requests.Session() as session, ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {
            ex.submit(_fetch_page, session, p, stop): p.get("page")
            for p in page_params
        }
        end_page = None
        for fut in as_completed(futures):
            page = futures[fut]
            try:
                result = fut.result()
            except Exception as e:
                print(f"[ERR] page {page}: {_safe_err(e)}")
                continue
            if result is _SKIPPED:
                continue
            if result is _END:
                if end_page is None or page < end_page:
                    end_page = page
                continue
            yield page, result
        if end_page is not None:
            print(f"[INFO] End of data reached at page {end_page} (HTTP 400). Stopped.")


def _fetch_page(session, params, stop, timeout=60):
    if stop.is_set():
        return _SKIPPED
    for attempt in range(1, MAX_RETRIES_429 + 2):
        if stop.is_set():
            return _SKIPPED
        r = session.get(API_BASE, params=params, timeout=timeout)
        if r.status_code == 400:
            stop.set()
            return _END
        if r.status_code == 429:
            if attempt > MAX_RETRIES_429:
                r.raise_for_status()
            retry_after = r.headers.get("Retry-After")
            try:
                wait = float(retry_after) if retry_after else RETRY_BACKOFF * attempt
            except ValueError:
                wait = RETRY_BACKOFF * attempt
            time.sleep(wait)
            continue
        r.raise_for_status()
        return r.json()
    return _SKIPPED


# ----------------- Output -----------------
def print_percent_table(title, counter):
    total = sum(counter.values())
    print(f"\n{title}")
    if total == 0:
        print("  (aucun échantillon)")
        return
    pairs = [(k, round(v * 100.0 / total, 1)) for k, v in counter.most_common()]
    longest = max(len(k) for k, _ in pairs)
    for k, p in pairs:
        print(f"{k.ljust(longest)} : {p} %")


def main():
    args = parse_args()
    region_filter = args.region.lower() if args.region else None
    access_key = args.access_key

    max_pages = MAX_PAGES_AUTHED if access_key else MAX_PAGES_UNAUTHED
    pages = args.pages if args.pages is not None else max_pages
    if pages > max_pages:
        print(f"[WARN] --pages {pages} > API ceiling {max_pages}; capping.")
        pages = max_pages

    season = args.season
    if season is None:
        with requests.Session() as s:
            season = detect_latest_season(s, args.expansion_id, access_key) or FALLBACK_SEASON
        print(f"[INFO] Auto-detected latest season: {season}")

    cutoff = None
    if args.max_age_days is not None:
        if args.max_age_days <= 0:
            print(f"[WARN] --max-age-days must be positive; ignoring {args.max_age_days}.")
        else:
            cutoff = datetime.now(timezone.utc) - timedelta(days=args.max_age_days)

    page_params = build_page_params(season, pages, access_key)
    print(f"[INFO] season={season}  min_key={args.min_key}  pages={pages}  "
          f"region={region_filter or 'all'}  workers={args.workers}  "
          f"max_age_days={args.max_age_days if cutoff else 'none'}  "
          f"authed={'yes' if access_key else 'no'}")

    seen = ge = timed_ok = wrong_region = bad_time = too_old = 0
    counters = {r: Counter() for r in ROLES}
    unique_buckets = {r: defaultdict(set) for r in ROLES}
    comp_counts = Counter()

    for page, payload in fetch_pages(page_params, args.workers):
        page_items = 0
        for ml, ct, pt, roster, region, completed_at in iter_runs(payload):
            page_items += 1
            seen += 1

            if region_filter and region != region_filter:
                wrong_region += 1
                continue
            if ml is None or ml < args.min_key:
                continue
            ge += 1
            if TIMED_ONLY and not is_timed(ct, pt):
                bad_time += 1
                continue
            timed_ok += 1
            if cutoff is not None:
                dt = parse_completed_at(completed_at)
                if dt is None or dt < cutoff:
                    too_old += 1
                    continue

            comp_key = process_roster(roster, counters, unique_buckets, BASIS_UNIQUE)
            if comp_key:
                comp_counts[comp_key] += 1
        print(f"[INFO] page={page}  items={page_items}")

    # Résumé filtrage
    print("\n===== SUMMARY (filters) =====")
    print("Runs seen        :", seen)
    print(">= min key       :", ge)
    print("Timed ok         :", timed_ok if TIMED_ONLY else "(not required)")
    print("Wrong region     :", wrong_region)
    print("Bad time disc.   :", bad_time)
    print("Too old          :", too_old if cutoff else "(not required)")

    basis = "joueurs uniques" if BASIS_UNIQUE else "runs"
    age_tag = f", LAST_{args.max_age_days}_DAYS" if cutoff else ""
    header = f"season={season}, basis={basis}, MIN_KEY={args.min_key}, REGION={region_filter or 'all'}{age_tag}"
    print_percent_table(f"HEALER popularity — {header}", counters["healer"])
    print_percent_table(f"TANK   popularity — {header}", counters["tank"])
    print_percent_table(f"DPS    popularity — {header}", counters["dps"])

    if OUTPUT_TOP_COMPS:
        total_comps = sum(comp_counts.values())
        print(f"\nTop {TOP_N_COMPS} compositions — season={season}, base=runs, "
              f"MIN_KEY={args.min_key}, TIMED_ONLY={TIMED_ONLY}, REGION={region_filter or 'all'}")
        if total_comps == 0:
            print("  (aucune compo complète détectée)")
        else:
            for (tank, heal, d1, d2, d3), n in comp_counts.most_common(TOP_N_COMPS):
                pct = round(n * 100.0 / total_comps, 1)
                print(f"{str(pct).rjust(4)}% : {tank} | {heal} | {d1} | {d2} | {d3}")


if __name__ == "__main__":
    main()
