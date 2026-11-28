from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import requests

from bot_logger import get_logger

logger = get_logger("staticManager")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(BASE_DIR, "static_data_cache.json")
API_URL = "https://war-service-live.foxholeservices.com/api"
HEADERS = {"User-Agent": "FoxholeWarBot/4.0 From .colibri"}
REQUEST_TIMEOUT = 10
MAX_WORKERS = 8

_SESSION = requests.Session()
_SESSION.headers.update(HEADERS)


def fetch_map_names():
    """Fetch all hex names from the Foxhole API."""
    try:
        response = _SESSION.get(f"{API_URL}/worldconquest/maps", timeout=REQUEST_TIMEOUT)
        if response.status_code == 200:
            return response.json()
    except requests.RequestException as e:
        logger.error("Error occurred when fetching map names: %s", e)
    return []


def _fetch_single_static(map_name):
    try:
        res = _SESSION.get(f"{API_URL}/worldconquest/maps/{map_name}/static", timeout=REQUEST_TIMEOUT)
        if res.status_code == 200:
            data = res.json()
            # Keep only 'mapTextItems' (town/location names) to keep the cache small
            return map_name, {"mapTextItems": data.get("mapTextItems", [])}
    except requests.RequestException as e:
        logger.warning("Impossible to load %s: %s", map_name, e)
    return map_name, None


def download_and_save_static_data():
    """Download all static map text data concurrently and save it atomically."""
    logger.info("Downloading static data...")

    map_names = [m for m in fetch_map_names() if m not in ("HomeRegionC", "HomeRegionW")]
    if not map_names:
        logger.warning("No map names returned; skipping static data cache write.")
        return {}

    full_static_data = {}
    total = len(map_names)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(_fetch_single_static, name): name for name in map_names}
        for i, future in enumerate(as_completed(futures), start=1):
            map_name, payload = future.result()
            if payload is not None:
                full_static_data[map_name] = payload
                logger.info("[%d/%d] Downloaded %s", i, total, map_name)

    if not full_static_data:
        logger.error("Failed to download any static data.")
        return {}

    tmp_path = f"{CACHE_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(full_static_data, f, ensure_ascii=False)
    os.replace(tmp_path, CACHE_FILE)

    logger.info("Static data saved to %s (%d hexes).", CACHE_FILE, len(full_static_data))
    return full_static_data


def load_static_data():
    """Load static data from JSON cache, or download it if missing/corrupted."""
    if os.path.exists(CACHE_FILE):
        logger.info("Loading static data from cache...")
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data:
                return data
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Static cache corrupted (%s), re-downloading...", e)
    return download_and_save_static_data()
