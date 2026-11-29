from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import time
import requests

from bot_logger import get_logger

logger = get_logger("foxhole_client")

# Config
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WAR_ARCHIVE_DIR = os.path.join(BASE_DIR, "war_archive")
SHARD_URL = "https://war-service-live.foxholeservices.com/api"  # LIVE SHARD
# SHARD_URL3 = "https://war-service-live-3.foxholeservices.com/api" # Charlie SHARD
HEADERS = {"User-Agent": "FoxholeWarBot/4.0 From .colibri"}
REQUEST_TIMEOUT = 5
MAX_WORKERS = 8

IMPORTANT_STRUCTURES = {56, 57, 58, 45, 27}
STRUCTURE_TIER_LABELS = {
    56: "T1",
    57: "T2",
    58: "T3",
    45: "Relic",
    27: "Keep",
}

# Official Foxhole War API iconType IDs for logistical infrastructure & resource fields
ICON_GARAGE = 12
ICON_REFINERY = 17
ICON_STORAGE_DEPOT = 33
ICON_FACTORY = 34
ICON_CONSTRUCTION_YARD = 39
ICON_MPF = 51
ICON_SEAPORT = 52
LOGI_BUILDINGS = {ICON_REFINERY, ICON_FACTORY, ICON_MPF, ICON_SEAPORT}
ALL_LOGI_ICONS = {
    ICON_MPF: ("Mass Production Factory", "🏭"),
    ICON_REFINERY: ("Refinery", "⛽"),
    ICON_FACTORY: ("Factory", "⚙️"),
    ICON_SEAPORT: ("Seaport", "⚓"),
    ICON_STORAGE_DEPOT: ("Storage Depot", "📦"),
    ICON_GARAGE: ("Garage", "🔧"),
    ICON_CONSTRUCTION_YARD: ("Construction Yard", "🏗️"),
}
RESOURCE_FIELD_ICONS = {
    20: ("Salvage Field", "🔩"),
    21: ("Component Field", "🧱"),
    23: ("Sulfur Field", "💛"),
    61: ("Coal Field", "⚫"),
    62: ("Oil Field", "🛢️"),
    41: ("Oil Well", "🛢️"),
}
LOGI_TOWN_RADIUS_SQ = 0.12 * 0.12  # Normalized hex radius linking logi buildings to their Town Hall/Relic
INVASION_DEATH_THRESHOLD = 400     # Minimum hourly deaths in a hex to classify an active border invasion

CACHE_FILE = os.path.join(BASE_DIR, "static_data_cache.json")
_STATIC_DATA_MEMORY = {}

FLAG_VICTORY_BASE = 0x01
FLAG_IS_SCORCHED = 0x10

# Hex grid coordinates (mirrors mapGenerator.WORLD_GRID for adjacency / behind-lines detection)
WORLD_GRID = {
    "OlavisWakeHex": (-2, 2),
    "PariPeakHex": (-1, 1),
    "PalantineBermHex": (-1, 2),
    "OarbreakerHex": (-1, 3),
    "KuuraStrandHex": (0, 1),
    "GutterHex": (0, 2),
    "FishermansRowHex": (0, 3),
    "StemaLandingHex": (0, 4),
    "NevishLineHex": (1, 1),
    "FarranacCoastHex": (1, 2),
    "WestgateHex": (1, 3),
    "OriginHex": (1, 4),
    "CallumsCapeHex": (2, 1),
    "StonecradleHex": (2, 2),
    "KingsCageHex": (2, 3),
    "SableportHex": (2, 4),
    "AshFieldsHex": (2, 5),
    "SpeakingWoodsHex": (3, 0),
    "MooringCountyHex": (3, 1),
    "LinnMercyHex": (3, 2),
    "LochMorHex": (3, 3),
    "HeartlandsHex": (3, 4),
    "RedRiverHex": (3, 5),
    "BasinSionnachHex": (4, 0),
    "ReachingTrailHex": (4, 1),
    "CallahansPassageHex": (4, 2),
    "DeadLandsHex": (4, 3),
    "UmbralWildwoodHex": (4, 4),
    "GreatMarchHex": (4, 5),
    "KalokaiHex": (4, 6),
    "HowlCountyHex": (5, 0),
    "ViperPitHex": (5, 1),
    "MarbanHollow": (5, 2),
    "DrownedValeHex": (5, 3),
    "ShackledChasmHex": (5, 4),
    "AcrithiaHex": (5, 5),
    "ClansheadValleyHex": (6, 1),
    "WeatheredExpanseHex": (6, 2),
    "ClahstraHex": (6, 3),
    "AllodsBightHex": (6, 4),
    "TerminusHex": (6, 5),
    "MorgensCrossingHex": (7, 1),
    "StlicanShelfHex": (7, 2),
    "EndlessShoreHex": (7, 3),
    "ReaversPassHex": (7, 4),
    "GodcroftsHex": (8, 2),
    "TempestIslandHex": (8, 3),
    "WrestaHex": (8, 4),
    "OnyxHex": (8, 5),
    "LykosIsleHex": (9, 2),
    "TheFingersHex": (9, 3),
    "TyrantFoothillsHex": (9, 4),
    "PipersEnclaveHex": (10, 4),
}

_GRID_TO_MAP = {coords: name for name, coords in WORLD_GRID.items()}

# Coastal & island hexes where behind-the-lines captures indicate naval landings / coastal ops
COASTAL_HEXES = {
    "OlavisWakeHex",
    "PariPeakHex",
    "PalantineBermHex",
    "OarbreakerHex",
    "KuuraStrandHex",
    "GutterHex",
    "FishermansRowHex",
    "StemaLandingHex",
    "NevishLineHex",
    "FarranacCoastHex",
    "WestgateHex",
    "OriginHex",
    "CallumsCapeHex",
    "GodcroftsHex",
    "TempestIslandHex",
    "WrestaHex",
    "OnyxHex",
    "LykosIsleHex",
    "TheFingersHex",
    "TyrantFoothillsHex",
    "PipersEnclaveHex",
    "MorgensCrossingHex",
    "StlicanShelfHex",
    "EndlessShoreHex",
    "ReaversPassHex",
    "AllodsBightHex",
    "TerminusHex",
}

_SESSION = requests.Session()
_SESSION.headers.update(HEADERS)


def _atomic_write_json(file_path, payload, indent=2):
    tmp_path = f"{file_path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent, ensure_ascii=False)
        os.replace(tmp_path, file_path)
    except OSError as e:
        logger.error("Error saving %s: %s", file_path, e)


def _read_json(file_path, default):
    if os.path.exists(file_path):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Could not read %s: %s", file_path, e)
    return default


def reload_static_data():
    """Load or reload static map text data into memory."""
    global _STATIC_DATA_MEMORY
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                _STATIC_DATA_MEMORY = json.load(f)
            logger.info("Static Data: %d hexes loaded.", len(_STATIC_DATA_MEMORY))
        except Exception as e:
            logger.error("Impossible to read %s: %s", CACHE_FILE, e)
            _STATIC_DATA_MEMORY = {}
    else:
        logger.warning("Static cache file not found: %s (city names unavailable until downloaded).", CACHE_FILE)
        _STATIC_DATA_MEMORY = {}
    return _STATIC_DATA_MEMORY


reload_static_data()


def get_static_data():
    return _STATIC_DATA_MEMORY


def get_api_url(shard=1):
    # return SHARD_URL3 if shard == 3 else SHARD_URL
    return SHARD_URL


def get_data_file(shard=1):
    # suffix = "-3" if shard == 3 else ""
    # return os.path.join(BASE_DIR, f"war_state{suffix}.json")
    return os.path.join(BASE_DIR, "war_state.json")


def get_memory_file(shard=1):
    # suffix = "-3" if shard == 3 else ""
    # return os.path.join(BASE_DIR, f"war_memory{suffix}.json")
    return os.path.join(BASE_DIR, "war_memory.json")


def load_local_data(shard=1):
    return _read_json(get_data_file(shard), {})


def save_local_data(data, shard=1):
    _atomic_write_json(get_data_file(shard), data, indent=4)


def _empty_daily_log(now_ts=None, vp_warden=0, vp_colonial=0):
    now_ts = now_ts or time.time()
    return {
        "started_ts": now_ts,
        "warden_dead": 0,
        "colonial_dead": 0,
        "hex_casualties": {},
        "events": [],
        "changed_keys": {},
        "vp_start": {"warden": vp_warden, "colonial": vp_colonial},
        "scans": 0,
    }


def _empty_memory(now_ts=None):
    now_ts = now_ts or time.time()
    return {
        "war_number": None,
        "war_start_time": None,
        "last_winner": "NONE",
        "last_scan_ts": None,
        "last_daily_recap_date": None,
        "archived_war_number": None,
        "structures": {},
        "hex_stats": {},
        "hourly_history": [],
        "vp_extremes": {
            "warden_min": None,
            "warden_max": None,
            "colonial_min": None,
            "colonial_max": None,
        },
        "nuke_log": [],
        "daily_log": _empty_daily_log(now_ts),
    }


def load_war_memory(shard=1):
    mem = _read_json(get_memory_file(shard), None)
    if not isinstance(mem, dict):
        return _empty_memory()
    base = _empty_memory()
    base.update(mem)
    if not isinstance(base.get("structures"), dict):
        base["structures"] = {}
    if not isinstance(base.get("hex_stats"), dict):
        base["hex_stats"] = {}
    if not isinstance(base.get("hourly_history"), list):
        base["hourly_history"] = []
    if not isinstance(base.get("vp_extremes"), dict):
        base["vp_extremes"] = _empty_memory()["vp_extremes"]
    if not isinstance(base.get("nuke_log"), list):
        base["nuke_log"] = []
    if not isinstance(base.get("daily_log"), dict):
        base["daily_log"] = _empty_daily_log()
    return base


def save_war_memory(memory, shard=1):
    _atomic_write_json(get_memory_file(shard), memory, indent=2)


def get_map_names(shard=1):
    try:
        url = get_api_url(shard)
        resp = _SESSION.get(f"{url}/worldconquest/maps", timeout=REQUEST_TIMEOUT)
        return resp.json() if resp.status_code == 200 else []
    except requests.RequestException as e:
        logger.error("Error fetching map names: %s", e)
        return []


def get_map_data(map_name, shard=1):
    """Fetch casualties and important structures for a single hex."""
    data = {"casualties": {}, "structures": {}}
    url = get_api_url(shard)
    war_report_ok = False
    dynamic_ok = False

    # 1. War Report
    try:
        resp = _SESSION.get(f"{url}/worldconquest/warReport/{map_name}", timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            r = resp.json()
            data["casualties"] = {
                "warden": r.get("wardenCasualties", 0),
                "colonial": r.get("colonialCasualties", 0),
            }
            war_report_ok = True
    except requests.RequestException:
        pass

    # 2. Dynamic Data
    try:
        resp = _SESSION.get(f"{url}/worldconquest/maps/{map_name}/dynamic/public", timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            items = resp.json().get("mapItems", [])
            logi_items = [
                (item["x"], item["y"], item["iconType"])
                for item in items
                if item.get("iconType") in LOGI_BUILDINGS and item.get("x") is not None and item.get("y") is not None
            ]

            for item in items:
                if item.get("iconType") in IMPORTANT_STRUCTURES:
                    sx, sy = item["x"], item["y"]
                    key = f"{sx:.3f}_{sy:.3f}"
                    flags = item.get("flags", 0)

                    has_mpf = False
                    has_refinery = False
                    has_factory = False
                    has_seaport = False
                    for lx, ly, ltype in logi_items:
                        dx = sx - lx
                        dy = sy - ly
                        if (dx * dx + dy * dy) <= LOGI_TOWN_RADIUS_SQ:
                            if ltype == ICON_MPF:
                                has_mpf = True
                            elif ltype == ICON_REFINERY:
                                has_refinery = True
                            elif ltype == ICON_FACTORY:
                                has_factory = True
                            elif ltype == ICON_SEAPORT:
                                has_seaport = True

                    data["structures"][key] = {
                        "team": item.get("teamId", "NONE"),
                        "type": item["iconType"],
                        "is_vp": (flags & FLAG_VICTORY_BASE) != 0,
                        "is_scorched": (flags & FLAG_IS_SCORCHED) != 0,
                        "has_mpf": has_mpf,
                        "has_refinery": has_refinery,
                        "has_factory": has_factory,
                        "has_seaport": has_seaport,
                    }
            dynamic_ok = True
    except requests.RequestException:
        pass

    if not war_report_ok and not dynamic_ok:
        return None
    data["_partial"] = not (war_report_ok and dynamic_ok)
    return data


def get_war_info(shard=1):
    """Global info of the current war."""
    try:
        url = get_api_url(shard)
        resp = _SESSION.get(f"{url}/worldconquest/war", timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            return resp.json()
    except requests.RequestException as e:
        logger.error("Error fetching war info: %s", e)
    return None


HEX_DISPLAY_NAMES = {
    "OlavisWakeHex": "Olavis Wake",
    "PariPeakHex": "Pari Peak",
    "PalantineBermHex": "Palantine Berm",
    "OarbreakerHex": "Oarbreaker Isles",
    "KuuraStrandHex": "Kuura Strand",
    "GutterHex": "The Gutter",
    "FishermansRowHex": "Fishermans Row",
    "StemaLandingHex": "Stema Landing",
    "NevishLineHex": "Nevish Line",
    "FarranacCoastHex": "Farranac Coast",
    "WestgateHex": "Westgate",
    "OriginHex": "Origin",
    "CallumsCapeHex": "Callums Cape",
    "StonecradleHex": "Stonecradle",
    "KingsCageHex": "Kings Cage",
    "SableportHex": "Sableport",
    "AshFieldsHex": "Ash Fields",
    "SpeakingWoodsHex": "Speaking Woods",
    "MooringCountyHex": "The Moors",
    "LinnMercyHex": "The Linn of Mercy",
    "LochMorHex": "Loch Mór",
    "HeartlandsHex": "The Heartlands",
    "RedRiverHex": "Red River",
    "BasinSionnachHex": "Basin Sionnach",
    "ReachingTrailHex": "Reaching Trail",
    "CallahansPassageHex": "Callahans Passage",
    "DeadLandsHex": "Deadlands",
    "DeadLands": "Deadlands",
    "UmbralWildwoodHex": "Umbral Wildwood",
    "GreatMarchHex": "Great March",
    "KalokaiHex": "Kalokai",
    "HowlCountyHex": "Howl County",
    "ViperPitHex": "Viper Pit",
    "MarbanHollow": "Marban Hollow",
    "DrownedValeHex": "The Drowned Vale",
    "ShackledChasmHex": "Shackled Chasm",
    "AcrithiaHex": "Acrithia",
    "ClansheadValleyHex": "Clanshead Valley",
    "WeatheredExpanseHex": "Weathered Expanse",
    "ClahstraHex": "The Clahstra",
    "AllodsBightHex": "Allods Bight",
    "TerminusHex": "Terminus",
    "MorgensCrossingHex": "Morgens Crossing",
    "StlicanShelfHex": "Stlican Shelf",
    "EndlessShoreHex": "Endless Shore",
    "ReaversPassHex": "Reavers Pass",
    "GodcroftsHex": "Godcrofts",
    "TempestIslandHex": "Tempest Island",
    "WrestaHex": "Wresta",
    "OnyxHex": "Onyx",
    "LykosIsleHex": "Lykos Isle",
    "TheFingersHex": "The Fingers",
    "TyrantFoothillsHex": "Tyrant Foothills",
    "PipersEnclaveHex": "Pipers Enclave",
}


def clean_map_name(map_name):
    if map_name in HEX_DISPLAY_NAMES:
        return HEX_DISPLAY_NAMES[map_name]
    if map_name.endswith("Hex"):
        map_name = map_name[:-3]
    return re.sub(r"(?<!^)(?=[A-Z])", " ", map_name)


def get_location_name(map_name, x, y):
    """Return the closest town/marker name and hex name."""
    if x is None or y is None:
        return clean_map_name(map_name)

    if not _STATIC_DATA_MEMORY or map_name not in _STATIC_DATA_MEMORY:
        return clean_map_name(map_name)

    items = _STATIC_DATA_MEMORY[map_name].get("mapTextItems", [])
    closest_name = "Wilderness"
    min_dist_sq = float("inf")

    for item in items:
        if item.get("mapMarkerType") in ("Major", "Minor") and item.get("x") is not None and item.get("y") is not None:
            dx = x - item["x"]
            dy = y - item["y"]
            dist_sq = dx * dx + dy * dy
            if dist_sq < min_dist_sq:
                min_dist_sq = dist_sq
                closest_name = item["text"]

    return f"{closest_name} (in hex {clean_map_name(map_name)})"


def _location_from_key(map_name, key):
    x_str, y_str = key.split("_")
    return get_location_name(map_name, float(x_str), float(y_str))


def get_hex_neighbors(map_name):
    """Return adjacent hex names on the odd-q vertical offset hex grid."""
    if map_name not in WORLD_GRID:
        return []
    gx, gy = WORLD_GRID[map_name]
    if gx % 2 == 1:
        offsets = [(0, -1), (0, 1), (-1, 0), (-1, 1), (1, 0), (1, 1)]
    else:
        offsets = [(0, -1), (0, 1), (-1, -1), (-1, 0), (1, -1), (1, 0)]
    return [_GRID_TO_MAP[(gx + dx, gy + dy)] for dx, dy in offsets if (gx + dx, gy + dy) in _GRID_TO_MAP]


def format_hold_duration(hours, since_war_start=False):
    """
    Format hold duration with exact days and hours for rich Gemma context.
    Examples: '14 days and 7 hours (since war start)', '9 days and 19 hours', '6 hours and 30 minutes'.
    """
    if hours is None or hours < 0:
        return None

    total_minutes = int(round(hours * 60))
    days, rem_min = divmod(total_minutes, 1440)
    hrs, mins = divmod(rem_min, 60)

    if days >= 1:
        d_label = "day" if days == 1 else "days"
        if hrs > 0:
            h_label = "hour" if hrs == 1 else "hours"
            text = f"{days} {d_label} and {hrs} {h_label}"
        else:
            text = f"{days} {d_label}"
    elif hrs >= 1:
        h_label = "hour" if hrs == 1 else "hours"
        if mins >= 5 and hrs < 6:
            m_label = "minute" if mins == 1 else "minutes"
            text = f"{hrs} {h_label} and {mins} {m_label}"
        else:
            text = f"{hrs} {h_label}"
    else:
        m_label = "minute" if mins == 1 else "minutes"
        text = f"{max(1, mins)} {m_label}"

    if since_war_start:
        text += " (since war start)"
    return text


def _is_frontline_hex(map_name, owner_team, state):
    """
    Return True if a hex is on or adjacent to the active frontline:
    - The hex itself contains structures from both factions, OR
    - At least one adjacent hex contains structures owned by the opposing faction.
    """
    if owner_team not in ("WARDENS", "COLONIALS"):
        return True
    enemy_team = "COLONIALS" if owner_team == "WARDENS" else "WARDENS"

    hex_structs = state.get(map_name, {}).get("structures", {}).values()
    if any(s.get("team") == enemy_team and not s.get("is_scorched") for s in hex_structs):
        return True

    for neighbor in get_hex_neighbors(map_name):
        n_structs = state.get(neighbor, {}).get("structures", {}).values()
        if any(s.get("team") == enemy_team and not s.get("is_scorched") for s in n_structs):
            return True

    return False


def _is_behind_enemy_lines(map_name, captured_key, attacker_team, defender_team, state):
    """
    Detect if a capture happened behind enemy lines (tap OP / partisan op / naval landing):
    - In the target hex (excluding the captured structure), >= 75% of structures belong to the defender.
    - No adjacent hex is predominantly controlled (>= 40% structures) by the attacker.
    """
    if attacker_team not in ("WARDENS", "COLONIALS") or defender_team not in ("WARDENS", "COLONIALS"):
        return False

    hex_structs = state.get(map_name, {}).get("structures", {})
    other_structs = [s for k, s in hex_structs.items() if k != captured_key and not s.get("is_scorched")]
    if len(other_structs) < 2:
        return False

    defender_in_hex = sum(1 for s in other_structs if s.get("team") == defender_team)
    if (defender_in_hex / len(other_structs)) < 0.75:
        return False

    for neighbor in get_hex_neighbors(map_name):
        n_structs = [s for s in state.get(neighbor, {}).get("structures", {}).values() if not s.get("is_scorched")]
        if not n_structs:
            continue
        attacker_ratio = sum(1 for s in n_structs if s.get("team") == attacker_team) / len(n_structs)
        if attacker_ratio >= 0.40:
            return False

    return True


def _team_label(team):
    if team == "WARDENS":
        return "Wardens"
    if team == "COLONIALS":
        return "Colonials"
    return "Neutral"


def _ensure_structure_memory(memory, map_name, key, struct, now_ts, war_start_sec):
    struct_id = f"{map_name}::{key}"
    entry = memory["structures"].get(struct_id)
    if entry is None:
        # First time observing this structure in this war: seed held_since_ts from war start if known
        seed_ts = war_start_sec if war_start_sec else now_ts
        entry = {
            "location": _location_from_key(map_name, key),
            "map_name": map_name,
            "key": key,
            "team": struct["team"],
            "type": struct.get("type", 56),
            "held_since_ts": seed_ts,
            "since_war_start": war_start_sec is not None,
            "initial_team": struct["team"],
            "is_vp": struct["is_vp"],
            "is_scorched": struct["is_scorched"],
            "has_mpf": struct.get("has_mpf", False),
            "has_refinery": struct.get("has_refinery", False),
            "has_factory": struct.get("has_factory", False),
            "has_seaport": struct.get("has_seaport", False),
            "flip_count": 0,
            "last_flipped_ts": None,
            "last_major_fall": None,
        }
        memory["structures"][struct_id] = entry
    else:
        # Keep location name, logistical flags & tier refreshed from live dynamic data
        entry["location"] = _location_from_key(map_name, key)
        if "type" in struct:
            entry["type"] = struct["type"]
        for flag in ("has_mpf", "has_refinery", "has_factory", "has_seaport"):
            if flag in struct:
                entry[flag] = struct[flag]
        if "since_war_start" not in entry:
            entry["since_war_start"] = entry.get("flip_count", 0) == 0 and war_start_sec is not None
    return entry


def _ensure_hex_stats(memory, map_name):
    return memory["hex_stats"].setdefault(
        map_name,
        {
            "total_warden_deaths": 0,
            "total_colonial_deaths": 0,
            "total_deaths": 0,
            "grinder_days": 0,
            "grinder_streak": 0,
            "grinder_dates": [],
            "peak_24h_deaths": 0,
        },
    )


def archive_war_summary(memory, state, winner=None, war_gif_path=None):
    """Persist a finished war's full summary into war_archive/war_<N>.json."""
    war_num = memory.get("war_number")
    if war_num is None:
        return None

    os.makedirs(WAR_ARCHIVE_DIR, exist_ok=True)
    archive_path = os.path.join(WAR_ARCHIVE_DIR, f"war_{war_num}.json")

    vp_w = vp_c = scorched = total_w = total_c = 0
    hex_totals = []
    hex_stats = memory.get("hex_stats", {})

    for map_name, m_info in (state or {}).items():
        w = m_info.get("casualties", {}).get("warden", 0)
        c = m_info.get("casualties", {}).get("colonial", 0)
        total_w += w
        total_c += c
        hex_totals.append({
            "map_name": map_name,
            "clean_name": clean_map_name(map_name),
            "warden": w,
            "colonial": c,
            "total": w + c,
            "grinder_days": hex_stats.get(map_name, {}).get("grinder_days", 0),
        })
        for s in m_info.get("structures", {}).values():
            if s.get("is_scorched"):
                scorched += 1
            elif s.get("is_vp"):
                if s.get("team") == "WARDENS":
                    vp_w += 1
                elif s.get("team") == "COLONIALS":
                    vp_c += 1

    war_start_ms = memory.get("war_start_time")
    duration_days = round(max(0.0, (time.time() - war_start_ms / 1000.0) / 86400.0), 2) if war_start_ms else None

    top_grinders = sorted(
        (
            {
                "map_name": m,
                "clean_name": clean_map_name(m),
                "grinder_days": s.get("grinder_days", 0),
                "total_deaths": s.get("total_deaths", 0),
                "peak_24h_deaths": s.get("peak_24h_deaths", 0),
            }
            for m, s in hex_stats.items()
            if s.get("grinder_days", 0) > 0
        ),
        key=lambda x: (x["grinder_days"], x["total_deaths"]),
        reverse=True,
    )[:5]

    hotspots = sorted(
        (
            {
                "location": e.get("location"),
                "flip_count": e.get("flip_count", 0),
                "final_team": e.get("team"),
            }
            for e in memory.get("structures", {}).values()
            if e.get("flip_count", 0) > 0
        ),
        key=lambda x: x["flip_count"],
        reverse=True,
    )[:5]

    summary = {
        "war_number": war_num,
        "winner": winner or memory.get("last_winner", "NONE"),
        "archived_ts": time.time(),
        "duration_days": duration_days,
        "final_vp": {"warden": vp_w, "colonial": vp_c},
        "vp_extremes": memory.get("vp_extremes", {}),
        "total_casualties": {
            "warden": total_w,
            "colonial": total_c,
            "total": total_w + total_c,
        },
        "scorched_count": scorched,
        "nuke_log": memory.get("nuke_log", []),
        "top_bloodiest_hexes": sorted(hex_totals, key=lambda x: x["total"], reverse=True)[:5],
        "top_grinders": top_grinders,
        "hotspots": hotspots,
        "timelapse_gif": war_gif_path,
    }
    _atomic_write_json(archive_path, summary, indent=2)
    memory["archived_war_number"] = war_num
    logger.info("Archived War #%s summary -> %s", war_num, archive_path)
    return archive_path


def list_archived_wars():
    """Return sorted list of archived war numbers (newest first)."""
    if not os.path.isdir(WAR_ARCHIVE_DIR):
        return []
    wars = []
    for fname in os.listdir(WAR_ARCHIVE_DIR):
        if fname.startswith("war_") and fname.endswith(".json"):
            try:
                wars.append(int(fname[4:-5]))
            except ValueError:
                continue
    return sorted(wars, reverse=True)


def load_archived_war(war_number):
    """Load an archived war summary JSON by war number."""
    path = os.path.join(WAR_ARCHIVE_DIR, f"war_{war_number}.json")
    return _read_json(path, None)


def compute_momentum_context(memory, vp_w, vp_c, current_hourly_dead=0):
    """
    Compute 6h/24h VP velocity, casualty surge vs 24h average, and comeback-war indicators
    from rolling hourly_history + vp_extremes.
    """
    history = memory.get("hourly_history", [])
    extremes = memory.get("vp_extremes", {})
    now_ts = time.time()

    def _point_ago(hours):
        target = now_ts - hours * 3600
        candidates = [p for p in history if p.get("ts", 0) <= target + 1800]
        if not candidates:
            return history[0] if history else None
        return min(candidates, key=lambda p: abs(p.get("ts", 0) - target))

    p6 = _point_ago(6)
    p24 = _point_ago(24)

    vp_w_6h = (vp_w - p6["vp_w"]) if p6 else 0
    vp_c_6h = (vp_c - p6["vp_c"]) if p6 else 0
    vp_w_24h = (vp_w - p24["vp_w"]) if p24 else 0
    vp_c_24h = (vp_c - p24["vp_c"]) if p24 else 0

    recent_24 = [p for p in history if p.get("ts", 0) >= now_ts - 24 * 3600]
    avg_hourly_24h = 0.0
    if recent_24:
        avg_hourly_24h = sum(p.get("w_dead", 0) + p.get("c_dead", 0) for p in recent_24) / len(recent_24)

    surge_ratio = (current_hourly_dead / avg_hourly_24h) if avg_hourly_24h >= 100 else 1.0

    notes = []
    if abs(vp_w_6h) >= 2 or abs(vp_c_6h) >= 2:
        notes.append(f"6h VP momentum: Wardens {vp_w_6h:+d}, Colonials {vp_c_6h:+d}")
    if abs(vp_w_24h) >= 2 or abs(vp_c_24h) >= 2:
        notes.append(f"24h VP swing: Wardens {vp_w_24h:+d}, Colonials {vp_c_24h:+d}")

    if surge_ratio >= 1.8 and current_hourly_dead >= 1500:
        notes.append(f"CASUALTY SURGE: {surge_ratio:.1f}x higher than the 24h hourly average — major OP underway!")
    elif surge_ratio <= 0.45 and avg_hourly_24h >= 1500:
        notes.append("Frontline lull: casualties are less than half the 24h hourly average.")

    # Comeback detector
    comeback_note = None
    w_min = extremes.get("warden_min")
    c_min = extremes.get("colonial_min")
    w_max = extremes.get("warden_max")
    c_max = extremes.get("colonial_max")

    if w_min is not None and c_max is not None and (vp_w - w_min) >= 4 and (c_max - w_min) >= 6:
        comeback_note = f"COMEBACK ALERT: Wardens dropped as low as {w_min} VPs earlier in the war and have clawed back to {vp_w}!"
    elif c_min is not None and w_max is not None and (vp_c - c_min) >= 4 and (w_max - c_min) >= 6:
        comeback_note = f"COMEBACK ALERT: Colonials dropped as low as {c_min} VPs earlier in the war and have clawed back to {vp_c}!"

    if comeback_note:
        notes.append(comeback_note)

    return {
        "vp_w_6h": vp_w_6h,
        "vp_c_6h": vp_c_6h,
        "vp_w_24h": vp_w_24h,
        "vp_c_24h": vp_c_24h,
        "avg_hourly_24h": round(avg_hourly_24h, 1),
        "surge_ratio": round(surge_ratio, 2),
        "comeback_note": comeback_note,
        "notes": notes,
    }


def _update_vp_extremes(memory, vp_w, vp_c):
    if vp_w == 0 and vp_c == 0:
        return
    ext = memory["vp_extremes"]
    ext["warden_min"] = vp_w if ext.get("warden_min") is None else min(ext["warden_min"], vp_w)
    ext["warden_max"] = vp_w if ext.get("warden_max") is None else max(ext["warden_max"], vp_w)
    ext["colonial_min"] = vp_c if ext.get("colonial_min") is None else min(ext["colonial_min"], vp_c)
    ext["colonial_max"] = vp_c if ext.get("colonial_max") is None else max(ext["colonial_max"], vp_c)


def _hex_sole_owner(map_name, state):
    """
    Determine if a single faction owns all non-neutral, non-scorched towns in a hex.
    Neutral ("NONE") towns are deliberately ignored so a neutral city does not block border invasion detection.
    Returns "WARDENS", "COLONIALS", or None (contested / empty).
    """
    structs = state.get(map_name, {}).get("structures", {}).values()
    factions = {
        s.get("team")
        for s in structs
        if not s.get("is_scorched") and s.get("team") in ("WARDENS", "COLONIALS")
    }
    if len(factions) == 1:
        return next(iter(factions))
    return None


def detect_invasions(state, hex_casualties_hourly, min_deaths=INVASION_DEATH_THRESHOLD):
    """
    Detect active border invasions between adjacent opposing hexes:
    - Hex A is solely held by one faction (ignoring neutral towns) and adjacent Hex B is solely held by the other.
    - The hex with the higher hourly death rate (>= min_deaths) is being INVADED from the neighboring hex!
    """
    owners = {m: _hex_sole_owner(m, state) for m in state}
    invasions_by_target = {}

    for hex_a, owner_a in owners.items():
        if not owner_a:
            continue
        deaths_a = hex_casualties_hourly.get(hex_a, {}).get("total", 0)
        for hex_b in get_hex_neighbors(hex_a):
            owner_b = owners.get(hex_b)
            if not owner_b or owner_b == owner_a:
                continue
            deaths_b = hex_casualties_hourly.get(hex_b, {}).get("total", 0)

            # Hex A is being invaded from Hex B if A has the higher casualty rate and meets threshold
            if deaths_a >= min_deaths and deaths_a > deaths_b:
                entry = invasions_by_target.get(hex_a)
                if entry is None:
                    cas_a = hex_casualties_hourly.get(hex_a, {"warden": 0, "colonial": 0, "total": deaths_a})
                    invasions_by_target[hex_a] = {
                        "target_hex": hex_a,
                        "target_clean": clean_map_name(hex_a),
                        "defender": owner_a,
                        "attacker": owner_b,
                        "from_hexes": [hex_b],
                        "from_cleans": [clean_map_name(hex_b)],
                        "warden_dead": cas_a.get("warden", 0),
                        "colonial_dead": cas_a.get("colonial", 0),
                        "total_dead": deaths_a,
                    }
                elif hex_b not in entry["from_hexes"]:
                    entry["from_hexes"].append(hex_b)
                    entry["from_cleans"].append(clean_map_name(hex_b))

    invasions = sorted(invasions_by_target.values(), key=lambda x: x["total_dead"], reverse=True)
    for inv in invasions:
        from_str = " & ".join(inv["from_cleans"])
        inv["summary"] = (
            f"[INVASION] {_team_label(inv['attacker'])} are invading {_team_label(inv['defender'])}-held "
            f"{inv['target_clean']} from {from_str} ({inv['warden_dead']}W / {inv['colonial_dead']}C deaths/h)!"
        )
    return invasions


def get_hex_logi_info(map_name, shard=1):
    """Fetch live logistical buildings and resource fields inside a hex for /logi."""
    url = get_api_url(shard)
    try:
        resp = _SESSION.get(f"{url}/worldconquest/maps/{map_name}/dynamic/public", timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return None
        items = resp.json().get("mapItems", [])
    except requests.RequestException as e:
        logger.error("Error fetching logi info for %s: %s", map_name, e)
        return None

    facilities = []
    fields = []
    for item in items:
        itype = item.get("iconType")
        x, y = item.get("x"), item.get("y")
        if x is None or y is None:
            continue
        town = get_location_name(map_name, x, y).split(" (in hex ")[0]
        if itype in ALL_LOGI_ICONS:
            label, emoji = ALL_LOGI_ICONS[itype]
            facilities.append({
                "type": itype,
                "label": label,
                "emoji": emoji,
                "town": town,
                "team": item.get("teamId", "NONE"),
            })
        elif itype in RESOURCE_FIELD_ICONS:
            label, emoji = RESOURCE_FIELD_ICONS[itype]
            fields.append({
                "type": itype,
                "label": label,
                "emoji": emoji,
                "town": town,
            })

    # Order facilities by importance (MPF -> Refinery -> Seaport -> Factory -> Depot -> Garage -> ConYard)
    priority = {51: 0, 17: 1, 52: 2, 34: 3, 33: 4, 12: 5, 39: 6}
    facilities.sort(key=lambda f: (priority.get(f["type"], 99), f["town"]))
    fields.sort(key=lambda f: (f["label"], f["town"]))

    return {
        "map_name": map_name,
        "clean_name": clean_map_name(map_name),
        "facilities": facilities,
        "fields": fields,
    }


def get_nuke_log(shard=1):
    """Return persistent nuclear strike log + current scorched count."""
    memory = load_war_memory(shard)
    state = load_local_data(shard)
    scorched_now = 0
    for m_info in state.values():
        for s in m_info.get("structures", {}).values():
            if s.get("is_scorched"):
                scorched_now += 1
    return {
        "war_number": memory.get("war_number"),
        "scorched_count": scorched_now,
        "nuke_log": list(memory.get("nuke_log", [])),
    }


def update_war_state(shard=1):
    logger.info("Scanning war state for LIVE shard...")
    now_ts = time.time()

    war_info = get_war_info(shard)
    required_vp = war_info.get("requiredVictoryTowns", 32) if war_info else 32
    winner = war_info.get("winner", "NONE") if war_info else "NONE"
    is_resistance = winner != "NONE"
    war_number = war_info.get("warNumber") if war_info else None
    war_start_ms = war_info.get("conquestStartTime") if war_info else None
    war_start_sec = (war_start_ms / 1000.0) if war_start_ms else None

    old_state = load_local_data(shard)
    memory = load_war_memory(shard)
    war_events = []

    # Detect War Rollover / War End / Resistance End -> New War Start
    prev_war_number = memory.get("war_number")
    prev_winner = memory.get("last_winner", "NONE")
    war_just_reset = False

    if war_number is not None and prev_war_number is not None and war_number != prev_war_number:
        logger.info("New war detected: War #%s -> War #%s! Archiving & resetting war state & memory.", prev_war_number, war_number)
        if memory.get("archived_war_number") != prev_war_number:
            archive_war_summary(memory, old_state)
        war_events.append({
            "type": "new_war",
            "old_war_number": prev_war_number,
            "war_number": war_number,
        })
        old_state = {}
        memory = _empty_memory(now_ts)
        war_just_reset = True
    elif prev_winner != "NONE" and winner == "NONE":
        logger.info("Resistance phase ended! War #%s is now active. Resetting war state & memory.", war_number)
        if prev_war_number is not None and memory.get("archived_war_number") != prev_war_number:
            archive_war_summary(memory, old_state)
        war_events.append({
            "type": "war_active",
            "war_number": war_number,
        })
        old_state = {}
        memory = _empty_memory(now_ts)
        war_just_reset = True
    elif prev_winner == "NONE" and winner != "NONE":
        logger.info("War #%s ended! Winner: %s (entering Resistance Phase).", war_number, winner)
        war_events.append({
            "type": "war_ended",
            "war_number": war_number,
            "winner": winner,
        })

    if war_number is not None:
        memory["war_number"] = war_number
    if war_start_ms is not None:
        memory["war_start_time"] = war_start_ms
    memory["last_winner"] = winner

    maps = get_map_names(shard)
    if not maps:
        logger.warning("Failed to fetch map list from Foxhole API. Aborting update to preserve local state.")
        return None

    active_maps = [m for m in maps if m not in ("HomeRegionC", "HomeRegionW")]

    # Fetch all hexes concurrently with connection pooling
    fetched_maps = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_map = {executor.submit(get_map_data, map_name, shard): map_name for map_name in active_maps}
        for future in as_completed(future_to_map):
            map_name = future_to_map[future]
            try:
                fetched_maps[map_name] = future.result()
            except Exception as e:
                logger.warning("Error fetching %s: %s", map_name, e)
                fetched_maps[map_name] = None

    new_state = {}
    successful_fetches = 0

    for map_name in active_maps:
        map_info = fetched_maps.get(map_name)
        if not map_info:
            logger.warning("No data for %s, preserving previous state.", map_name)
            if map_name in old_state:
                map_info = old_state[map_name]
            else:
                continue
        else:
            successful_fetches += 1
            if map_info.pop("_partial", False) and map_name in old_state:
                if not map_info["casualties"]:
                    map_info["casualties"] = old_state[map_name].get("casualties", {})
                if not map_info["structures"]:
                    map_info["structures"] = old_state[map_name].get("structures", {})
        new_state[map_name] = map_info

    if successful_fetches == 0:
        logger.error("All hex fetches failed. Skipping state save.")
        return None

    # During Resistance Phase, skip logging captures/casualties/memory; only compute snapshot scores for the map
    if is_resistance:
        vp_warden = 0
        vp_colonial = 0
        total_vp_count = 0
        scorched_count = 0
        total_casualties = 0

        for map_info in new_state.values():
            total_casualties += map_info["casualties"].get("warden", 0) + map_info["casualties"].get("colonial", 0)
            for vp_struct in map_info["structures"].values():
                if vp_struct["is_scorched"]:
                    scorched_count += 1
                elif vp_struct["is_vp"]:
                    total_vp_count += 1
                    if vp_struct["team"] == "WARDENS":
                        vp_warden += 1
                    elif vp_struct["team"] == "COLONIALS":
                        vp_colonial += 1

        memory["last_scan_ts"] = now_ts
        war_just_ended = any(e.get("type") == "war_ended" for e in war_events)
        if war_just_ended and war_number is not None and memory.get("archived_war_number") != war_number:
            archive_war_summary(memory, new_state, winner=winner)
        save_war_memory(memory, shard)
        logger.info("Resistance Phase active (War #%s, Winner: %s). Skipping event/memory logging.", war_number, winner)

        return {
            "logs": [],
            "structured_events": [],
            "breaking_events": list(war_events),  # Only emits war_ended on the transition scan
            "warden_dead": 0,
            "colonial_dead": 0,
            "vp_warden": vp_warden,
            "vp_colonial": vp_colonial,
            "vp_total": total_vp_count,
            "vp_target": required_vp,
            "scorched_count": scorched_count,
            "recent_changes": {},
            "hex_casualties_hourly": {},
            "total_casualties": total_casualties,
            "top_bloodiest_hexes": [],
            "invasions": [],
            "momentum": {"notes": [], "comeback_note": None},
            "war_number": war_number,
            "war_start_time": war_start_ms,
            "winner": winner,
            "is_resistance": True,
            "war_just_reset": war_just_reset,
            "war_just_ended": war_just_ended,
        }

    # Analyze casualties, VP counts, scorched sites, and strategic structure events
    changes_log = []
    structured_events = []
    breaking_events = list(war_events)

    total_warden_dead_diff = 0
    total_colonial_dead_diff = 0
    total_casualties = 0

    vp_warden = 0
    vp_colonial = 0
    total_vp_count = 0
    scorched_count = 0

    recent_changes = {}
    hex_casualties_hourly = {}

    daily_log = memory["daily_log"]

    for map_name, map_info in new_state.items():
        for vp_struct in map_info["structures"].values():
            if vp_struct["is_scorched"]:
                scorched_count += 1
            elif vp_struct["is_vp"]:
                total_vp_count += 1
                if vp_struct["team"] == "WARDENS":
                    vp_warden += 1
                elif vp_struct["team"] == "COLONIALS":
                    vp_colonial += 1

        current_w_dead = map_info["casualties"].get("warden", 0)
        current_c_dead = map_info["casualties"].get("colonial", 0)
        total_casualties += current_w_dead + current_c_dead

        # Persist cumulative hex death totals in war_memory.json
        h_stat = _ensure_hex_stats(memory, map_name)
        h_stat["total_warden_deaths"] = current_w_dead
        h_stat["total_colonial_deaths"] = current_c_dead
        h_stat["total_deaths"] = current_w_dead + current_c_dead

        # Seed / inspect structures in memory
        new_structs = map_info["structures"]
        for key, struct in new_structs.items():
            _ensure_structure_memory(memory, map_name, key, struct, now_ts, war_start_sec)

        if map_name not in old_state:
            continue

        old_map = old_state[map_name]
        w_diff = max(0, current_w_dead - old_map.get("casualties", {}).get("warden", 0))
        c_diff = max(0, current_c_dead - old_map.get("casualties", {}).get("colonial", 0))

        total_warden_dead_diff += w_diff
        total_colonial_dead_diff += c_diff

        if w_diff + c_diff > 0:
            hex_casualties_hourly[map_name] = {
                "warden": w_diff,
                "colonial": c_diff,
                "total": w_diff + c_diff,
            }
            daily_hex = daily_log["hex_casualties"].setdefault(map_name, {"warden": 0, "colonial": 0})
            daily_hex["warden"] += w_diff
            daily_hex["colonial"] += c_diff

        if w_diff + c_diff > 1000:
            changes_log.append(f"{clean_map_name(map_name)} : Heavy fighting ({w_diff}W / {c_diff}C deaths/h)")

        old_structs = old_map.get("structures", {})
        for key, struct in new_structs.items():
            if key not in old_structs:
                continue

            old_s = old_structs[key]
            old_team = old_s["team"]
            new_team = struct["team"]
            old_scorched = old_s.get("is_scorched", False)
            new_scorched = struct["is_scorched"]

            mem_entry = _ensure_structure_memory(memory, map_name, key, struct, now_ts, war_start_sec)
            full_loc = mem_entry["location"]
            held_hours = max(0.0, (now_ts - mem_entry["held_since_ts"]) / 3600.0) if mem_entry.get("held_since_ts") else 0.0
            was_since_start = bool(mem_entry.get("since_war_start", False) and mem_entry.get("flip_count", 0) == 0)
            held_str = format_hold_duration(held_hours, since_war_start=was_since_start)

            has_mpf = struct.get("has_mpf", mem_entry.get("has_mpf", False))
            has_refinery = struct.get("has_refinery", mem_entry.get("has_refinery", False))
            has_seaport = struct.get("has_seaport", mem_entry.get("has_seaport", False))
            is_frontline_ref = has_refinery and _is_frontline_hex(map_name, old_team, new_state)

            old_type = old_s.get("type", mem_entry.get("type", 56))
            tier_label = STRUCTURE_TIER_LABELS.get(old_type)
            is_t3_fortress = old_type == 58
            is_t2_town = old_type == 57
            tier_note = " (Tier 3 Fortress Town — full town tech wiped!)" if is_t3_fortress else (" (Tier 2 Town)" if is_t2_town else "")

            logi_notes = []
            if has_mpf:
                logi_notes.append("LOGISTICAL HUB with Mass Production Factory (MPF)")
            elif is_frontline_ref:
                logi_notes.append("FRONTLINE REFINERY town")
            elif has_refinery:
                logi_notes.append("Refinery town")
            if has_seaport:
                logi_notes.append("Seaport")
            logi_suffix = f" [{' & '.join(logi_notes)}]" if logi_notes else ""

            # 1. Nuclear Strike Detection
            if not old_scorched and new_scorched:
                summary = f"NUCLEAR ALERT: {full_loc}{logi_suffix}{tier_note} was LITERALLY NUKED!"
                if held_str and old_team in ("WARDENS", "COLONIALS"):
                    summary += f" (Previously held by {_team_label(old_team)} for {held_str})"
                nuke_tags = ["NUKE"]
                if struct["is_vp"]:
                    nuke_tags.append("VP")
                if is_t3_fortress:
                    nuke_tags.append("TIER_3_FORTRESS_FALL")
                if has_mpf:
                    nuke_tags.append("LOGI_HUB_MPF")
                elif is_frontline_ref:
                    nuke_tags.append("FRONTLINE_REFINERY")
                if was_since_start and held_hours >= 24:
                    nuke_tags.append("HELD_SINCE_WAR_START")
                ev = {
                    "ts": now_ts,
                    "type": "nuke",
                    "map_name": map_name,
                    "key": key,
                    "location": full_loc,
                    "old_team": old_team,
                    "new_team": "SCORCHED",
                    "is_vp": struct["is_vp"],
                    "has_mpf": has_mpf,
                    "has_refinery": has_refinery,
                    "held_hours": round(held_hours, 2),
                    "since_war_start": was_since_start,
                    "tags": nuke_tags,
                    "significance": 100,
                    "summary": summary,
                }
                changes_log.append(summary)
                structured_events.append(ev)
                breaking_events.append(ev)
                daily_log["events"].append(ev)
                memory["nuke_log"].append({
                    "ts": now_ts,
                    "location": full_loc,
                    "map_name": map_name,
                    "former_owner": old_team,
                    "held_str": held_str,
                    "is_vp": struct["is_vp"],
                    "has_mpf": has_mpf,
                    "has_refinery": has_refinery,
                })
                recent_changes.setdefault(map_name, []).append(key)
                daily_log["changed_keys"].setdefault(map_name, [])
                if key not in daily_log["changed_keys"][map_name]:
                    daily_log["changed_keys"][map_name].append(key)
                mem_entry["is_scorched"] = True
                continue

            # 2. Territory / Town Ownership Change
            if not new_scorched and old_team != new_team:
                tags = []
                significance = 10

                if struct["is_vp"]:
                    tags.append("VP")
                    significance += 35

                if is_t3_fortress and old_team in ("WARDENS", "COLONIALS"):
                    tags.append("TIER_3_FORTRESS_FALL")
                    significance += 30
                elif is_t2_town and old_team in ("WARDENS", "COLONIALS"):
                    significance += 10

                if has_mpf:
                    tags.append("LOGI_HUB_MPF")
                    significance += 40
                elif is_frontline_ref:
                    tags.append("FRONTLINE_REFINERY")
                    significance += 25

                if old_team in ("WARDENS", "COLONIALS"):
                    if was_since_start and held_hours >= 24:
                        tags.append("HELD_SINCE_WAR_START")
                        significance += 20
                    if held_hours >= 168:
                        tags.append("HELD_FOR_WEEKS")
                        significance += 45
                    elif held_hours >= 72:
                        tags.append("LONG_HELD")
                        significance += 30
                    elif held_hours >= 24:
                        tags.append("SOLID_HOLD")
                        significance += 15

                behind_lines = False
                if new_team in ("WARDENS", "COLONIALS") and old_team in ("WARDENS", "COLONIALS"):
                    behind_lines = _is_behind_enemy_lines(map_name, key, new_team, old_team, new_state)
                elif new_team == "NONE" and old_team in ("WARDENS", "COLONIALS"):
                    enemy_team = "COLONIALS" if old_team == "WARDENS" else "WARDENS"
                    behind_lines = _is_behind_enemy_lines(map_name, key, enemy_team, old_team, new_state)

                if behind_lines:
                    if map_name in COASTAL_HEXES:
                        tags.append("COASTAL_LANDING")
                    else:
                        tags.append("TAP_OP_BEHIND_LINES")
                    significance += 35

                # Check if this is a recapture shortly after a major stronghold fell!
                recapture_note = ""
                last_major = mem_entry.get("last_major_fall")
                if (
                    last_major
                    and new_team == last_major.get("former_owner")
                    and (now_ts - last_major.get("ts", 0)) <= 24 * 3600
                ):
                    hours_since_fall = max(0.1, (now_ts - last_major["ts"]) / 3600.0)
                    tags.append("RECAPTURE_AFTER_MAJOR_FALL")
                    significance += 20
                    recapture_note = (
                        f" — retaken {format_hold_duration(hours_since_fall)} after losing their "
                        f"{format_hold_duration(last_major['held_hours'], since_war_start=last_major.get('since_war_start', False))} stronghold (town tech was reset!)"
                    )

                tag_prefix = f"[{' | '.join(tags)}] " if tags else ""

                if new_team == "NONE":
                    loser = _team_label(old_team)
                    hold_clause = f" (held for {held_str})" if held_str and held_hours >= 1 else ""
                    summary = f"{tag_prefix}Contested area: {loser} lost {full_loc}{logi_suffix}{tier_note}{hold_clause}."
                    ev_type = "contested"
                else:
                    winner_label = _team_label(new_team)
                    if old_team in ("WARDENS", "COLONIALS") and held_str and held_hours >= 1:
                        hold_clause = f" from {_team_label(old_team)} (held for {held_str})"
                    elif old_team == "NONE":
                        hold_clause = " (rebuilt from contested)"
                    else:
                        hold_clause = ""

                    if struct["is_vp"]:
                        summary = f"{tag_prefix}VICTORY POINT: {winner_label} captured {full_loc}{logi_suffix}{tier_note}{hold_clause}{recapture_note}!"
                    else:
                        summary = f"{tag_prefix}{winner_label} captured {full_loc}{logi_suffix}{tier_note}{hold_clause}{recapture_note}."
                    ev_type = "capture"

                ev = {
                    "ts": now_ts,
                    "type": ev_type,
                    "map_name": map_name,
                    "key": key,
                    "location": full_loc,
                    "old_team": old_team,
                    "new_team": new_team,
                    "is_vp": struct["is_vp"],
                    "has_mpf": has_mpf,
                    "has_refinery": has_refinery,
                    "held_hours": round(held_hours, 2),
                    "since_war_start": was_since_start,
                    "tags": tags,
                    "significance": min(100, significance),
                    "summary": summary,
                }
                changes_log.append(summary)
                structured_events.append(ev)
                daily_log["events"].append(ev)

                # Breaking alerts for VP captures or MPF Logistical Hub captures
                if (struct["is_vp"] or has_mpf) and new_team in ("WARDENS", "COLONIALS"):
                    breaking_events.append(ev)

                recent_changes.setdefault(map_name, []).append(key)
                daily_log["changed_keys"].setdefault(map_name, [])
                if key not in daily_log["changed_keys"][map_name]:
                    daily_log["changed_keys"][map_name].append(key)

                # Record major fall so subsequent rapid recapture still knows how big the tap/fall was!
                if old_team in ("WARDENS", "COLONIALS") and (held_hours >= 48 or behind_lines or has_mpf):
                    mem_entry["last_major_fall"] = {
                        "ts": now_ts,
                        "former_owner": old_team,
                        "held_hours": round(held_hours, 2),
                        "since_war_start": was_since_start,
                        "by": new_team,
                    }

                # Update structure memory for new owner
                mem_entry["team"] = new_team
                mem_entry["held_since_ts"] = now_ts
                mem_entry["since_war_start"] = False
                mem_entry["is_vp"] = struct["is_vp"]
                mem_entry["is_scorched"] = new_scorched
                mem_entry["flip_count"] = mem_entry.get("flip_count", 0) + 1
                mem_entry["last_flipped_ts"] = now_ts

    # Update daily totals, VP extremes, and rolling 72h hourly history
    if daily_log.get("scans", 0) == 0:
        daily_log["vp_start"] = {"warden": vp_warden, "colonial": vp_colonial}
    daily_log["warden_dead"] += total_warden_dead_diff
    daily_log["colonial_dead"] += total_colonial_dead_diff
    daily_log["scans"] = daily_log.get("scans", 0) + 1
    memory["last_scan_ts"] = now_ts

    _update_vp_extremes(memory, vp_warden, vp_colonial)
    momentum = compute_momentum_context(memory, vp_warden, vp_colonial, total_warden_dead_diff + total_colonial_dead_diff)

    memory["hourly_history"].append({
        "ts": now_ts,
        "vp_w": vp_warden,
        "vp_c": vp_colonial,
        "w_dead": total_warden_dead_diff,
        "c_dead": total_colonial_dead_diff,
    })
    # Keep last 72 hours of hourly snapshots
    memory["hourly_history"] = memory["hourly_history"][-72:]

    # Detect active Border Invasions between opposing adjacent hexes (neutral towns ignored)
    invasions = detect_invasions(new_state, hex_casualties_hourly)
    for inv in invasions:
        changes_log.append(inv["summary"])
        inv_ev = {
            "ts": now_ts,
            "type": "invasion",
            "map_name": inv["target_hex"],
            "key": None,
            "location": inv["target_clean"],
            "old_team": inv["defender"],
            "new_team": inv["attacker"],
            "is_vp": False,
            "held_hours": 0,
            "tags": ["INVASION"],
            "significance": 65,
            "summary": inv["summary"],
        }
        structured_events.append(inv_ev)
        daily_log["events"].append(inv_ev)

    # Sort hourly changes by strategic significance so the biggest events appear first in the prompt
    structured_events.sort(key=lambda e: e["significance"], reverse=True)
    top_bloodiest_hexes = sorted(
        (
            {
                "map_name": m,
                "clean_name": clean_map_name(m),
                "warden": c["warden"],
                "colonial": c["colonial"],
                "total": c["total"],
            }
            for m, c in hex_casualties_hourly.items()
        ),
        key=lambda x: x["total"],
        reverse=True,
    )[:5]

    save_local_data(new_state, shard)
    save_war_memory(memory, shard)
    logger.info(
        "Update finished for LIVE shard (War #%s). %dW / %dC deaths detected. %d strategic events.",
        war_number,
        total_warden_dead_diff,
        total_colonial_dead_diff,
        len(structured_events),
    )

    return {
        "logs": changes_log,
        "structured_events": structured_events,
        "breaking_events": breaking_events,
        "warden_dead": total_warden_dead_diff,
        "colonial_dead": total_colonial_dead_diff,
        "vp_warden": vp_warden,
        "vp_colonial": vp_colonial,
        "vp_total": total_vp_count,
        "vp_target": required_vp,
        "scorched_count": scorched_count,
        "recent_changes": recent_changes,
        "hex_casualties_hourly": hex_casualties_hourly,
        "total_casualties": total_casualties,
        "top_bloodiest_hexes": top_bloodiest_hexes,
        "invasions": invasions,
        "momentum": momentum,
        "war_number": war_number,
        "war_start_time": war_start_ms,
        "winner": winner,
        "is_resistance": is_resistance,
        "war_just_reset": war_just_reset,
        "war_just_ended": False,
    }


def build_daily_recap_data(shard=1, latest_report_data=None):
    """Aggregate the last 24h from war_memory.json for the Daily War Chronicle."""
    memory = load_war_memory(shard)
    daily_log = memory.get("daily_log", _empty_daily_log())
    state = load_local_data(shard)

    vp_w = latest_report_data["vp_warden"] if latest_report_data else 0
    vp_c = latest_report_data["vp_colonial"] if latest_report_data else 0
    vp_target = latest_report_data["vp_target"] if latest_report_data else 32
    total_casualties = latest_report_data["total_casualties"] if latest_report_data else 0
    scorched_count = latest_report_data.get("scorched_count", 0) if latest_report_data else 0

    if not latest_report_data and state:
        for m_info in state.values():
            total_casualties += m_info.get("casualties", {}).get("warden", 0) + m_info.get("casualties", {}).get("colonial", 0)
            for s in m_info.get("structures", {}).values():
                if s.get("is_scorched"):
                    scorched_count += 1
                elif s.get("is_vp"):
                    if s.get("team") == "WARDENS":
                        vp_w += 1
                    elif s.get("team") == "COLONIALS":
                        vp_c += 1

    events = list(daily_log.get("events", []))
    # Sort events by strategic significance so long-held falls, tap OPs, landings, and nukes headline!
    events_ranked = sorted(events, key=lambda e: (e.get("significance", 0), e.get("held_hours", 0)), reverse=True)

    # Group events by town so we can report both breakthroughs AND rapid recaptures clearly
    town_stories = {}
    for ev in events:
        loc = ev.get("location", "Unknown")
        town_stories.setdefault(loc, []).append(ev)

    notable_stories = []
    for loc, evs in town_stories.items():
        max_sig = max(e.get("significance", 0) for e in evs)
        if len(evs) == 1:
            notable_stories.append((max_sig, evs[0]["summary"]))
        else:
            first_ev = evs[0]
            last_ev = evs[-1]
            peak_ev = max(evs, key=lambda e: e.get("significance", 0))
            if first_ev.get("old_team") == last_ev.get("new_team") and max_sig >= 40:
                story = (
                    f"[CLASH / TAP & RECAPTURE] {peak_ev['summary']} "
                    f"(Changed hands {len(evs)} times in 24h; currently held by {_team_label(last_ev['new_team'])}, "
                    f"but the initial breakthrough/tap was a major blow!)"
                )
            else:
                story = (
                    f"{peak_ev['summary']} "
                    f"(Fought over {len(evs)} times today; currently {_team_label(last_ev['new_team'])})"
                )
            notable_stories.append((max_sig, story))

    notable_stories.sort(key=lambda x: x[0], reverse=True)

    hex_stats = memory.get("hex_stats", {})
    bloodiest_hexes = sorted(
        (
            {
                "map_name": m,
                "clean_name": clean_map_name(m),
                "warden": c["warden"],
                "colonial": c["colonial"],
                "total": c["warden"] + c["colonial"],
                "war_total_deaths": hex_stats.get(m, {}).get("total_deaths", 0),
                "grinder_days": hex_stats.get(m, {}).get("grinder_days", 0),
            }
            for m, c in daily_log.get("hex_casualties", {}).items()
            if c["warden"] + c["colonial"] > 0
        ),
        key=lambda x: x["total"],
        reverse=True,
    )[:5]

    # Preview Grinder of the Day (including today's title count & streak!)
    grinder_of_the_day = None
    if bloodiest_hexes:
        top = bloodiest_hexes[0]
        top_stat = hex_stats.get(top["map_name"], {})
        grinder_of_the_day = {
            "map_name": top["map_name"],
            "clean_name": top["clean_name"],
            "deaths_24h": top["total"],
            "warden_24h": top["warden"],
            "colonial_24h": top["colonial"],
            "war_total_deaths": top_stat.get("total_deaths", top["total"]),
            "grinder_days": top_stat.get("grinder_days", 0) + 1,
            "grinder_streak": top_stat.get("grinder_streak", 0) + 1,
        }

    vp_start = daily_log.get("vp_start", {"warden": vp_w, "colonial": vp_c})
    momentum = compute_momentum_context(memory, vp_w, vp_c)

    return {
        "war_number": memory.get("war_number"),
        "war_start_time": memory.get("war_start_time"),
        "is_resistance": memory.get("last_winner", "NONE") != "NONE",
        "warden_dead": daily_log.get("warden_dead", 0),
        "colonial_dead": daily_log.get("colonial_dead", 0),
        "total_casualties": total_casualties,
        "vp_warden": vp_w,
        "vp_colonial": vp_c,
        "vp_warden_delta": vp_w - vp_start.get("warden", vp_w),
        "vp_colonial_delta": vp_c - vp_start.get("colonial", vp_c),
        "vp_target": vp_target,
        "scorched_count": scorched_count,
        "bloodiest_hexes": bloodiest_hexes,
        "grinder_of_the_day": grinder_of_the_day,
        "momentum": momentum,
        "events_count": len(events),
        "top_events": [e["summary"] for e in events_ranked[:15]],
        "notable_stories": [s for _, s in notable_stories[:15]],
        "changed_keys": daily_log.get("changed_keys", {}),
        "scans": daily_log.get("scans", 0),
    }


def reset_daily_log(recap_date_str, vp_warden=0, vp_colonial=0, shard=1):
    """Crown Grinder of the Day in hex_stats and reset the 24h accumulator."""
    memory = load_war_memory(shard)
    daily_hexes = memory.get("daily_log", {}).get("hex_casualties", {})

    # Update peak 24h deaths for every hex and determine today's Grinder of the Day
    top_map = None
    top_deaths = 0
    for map_name, c in daily_hexes.items():
        day_total = c.get("warden", 0) + c.get("colonial", 0)
        h_stat = _ensure_hex_stats(memory, map_name)
        if day_total > h_stat.get("peak_24h_deaths", 0):
            h_stat["peak_24h_deaths"] = day_total
        if day_total > top_deaths:
            top_deaths = day_total
            top_map = map_name

    if top_map and top_deaths > 0:
        for map_name, h_stat in memory.get("hex_stats", {}).items():
            if map_name == top_map:
                if recap_date_str not in h_stat.get("grinder_dates", []):
                    h_stat["grinder_days"] = h_stat.get("grinder_days", 0) + 1
                    h_stat["grinder_streak"] = h_stat.get("grinder_streak", 0) + 1
                    h_stat.setdefault("grinder_dates", []).append(recap_date_str)
            else:
                h_stat["grinder_streak"] = 0
        logger.info(
            "Grinder of the Day (%s): %s (%d deaths in 24h, %d total grinder days).",
            recap_date_str,
            clean_map_name(top_map),
            top_deaths,
            memory["hex_stats"][top_map]["grinder_days"],
        )

    memory["last_daily_recap_date"] = recap_date_str
    memory["daily_log"] = _empty_daily_log(time.time(), vp_warden, vp_colonial)
    save_war_memory(memory, shard)


def get_hex_status(map_name, shard=1):
    """Return detailed status for a single hex for the /hex slash command."""
    state = load_local_data(shard)
    memory = load_war_memory(shard)
    now_ts = time.time()

    map_info = state.get(map_name)
    if not map_info:
        map_info = get_map_data(map_name, shard)
        if not map_info:
            return None

    structs = map_info.get("structures", {})
    w_count = c_count = n_count = scorched = vp_w = vp_c = 0
    towns = []

    for key, s in structs.items():
        mem_entry = memory.get("structures", {}).get(f"{map_name}::{key}", {})
        loc = mem_entry.get("location") or _location_from_key(map_name, key)
        town_only = loc.split(" (in hex ")[0]
        held_ts = mem_entry.get("held_since_ts")
        since_start = bool(mem_entry.get("since_war_start", False) and mem_entry.get("flip_count", 0) == 0)
        held_str = format_hold_duration((now_ts - held_ts) / 3600.0, since_war_start=since_start) if held_ts else None

        has_mpf = s.get("has_mpf", mem_entry.get("has_mpf", False))
        has_refinery = s.get("has_refinery", mem_entry.get("has_refinery", False))
        has_seaport = s.get("has_seaport", mem_entry.get("has_seaport", False))
        is_frontline_ref = has_refinery and _is_frontline_hex(map_name, s.get("team", "NONE"), state)

        if s.get("is_scorched"):
            scorched += 1
        else:
            if s.get("team") == "WARDENS":
                w_count += 1
                if s.get("is_vp"):
                    vp_w += 1
            elif s.get("team") == "COLONIALS":
                c_count += 1
                if s.get("is_vp"):
                    vp_c += 1
            else:
                n_count += 1

        towns.append({
            "name": town_only,
            "team": s.get("team", "NONE"),
            "tier": STRUCTURE_TIER_LABELS.get(s.get("type", mem_entry.get("type", 56)), ""),
            "is_vp": s.get("is_vp", False),
            "is_scorched": s.get("is_scorched", False),
            "has_mpf": has_mpf,
            "has_refinery": has_refinery,
            "is_frontline_refinery": is_frontline_ref,
            "has_seaport": has_seaport,
            "held_str": held_str,
            "flips": mem_entry.get("flip_count", 0),
        })

    towns.sort(key=lambda t: (not t["is_vp"], not t["has_mpf"], not t["has_refinery"], not t["is_scorched"], t["name"]))
    daily_hex = memory.get("daily_log", {}).get("hex_casualties", {}).get(map_name, {"warden": 0, "colonial": 0})
    hex_stat = memory.get("hex_stats", {}).get(map_name, {})

    return {
        "map_name": map_name,
        "clean_name": clean_map_name(map_name),
        "casualties_total": map_info.get("casualties", {"warden": 0, "colonial": 0}),
        "casualties_24h": daily_hex,
        "grinder_days": hex_stat.get("grinder_days", 0),
        "grinder_streak": hex_stat.get("grinder_streak", 0),
        "peak_24h_deaths": hex_stat.get("peak_24h_deaths", 0),
        "warden_structures": w_count,
        "colonial_structures": c_count,
        "neutral_structures": n_count,
        "scorched_structures": scorched,
        "vp_warden": vp_w,
        "vp_colonial": vp_c,
        "towns": towns,
    }


def get_war_stats_summary(shard=1):
    """Build live stats summary for the /stats command using local state + memory."""
    state = load_local_data(shard)
    memory = load_war_memory(shard)
    daily_log = memory.get("daily_log", _empty_daily_log())
    hex_stats = memory.get("hex_stats", {})

    vp_w = vp_c = scorched = total_w = total_c = 0
    hex_totals = []

    for map_name, m_info in state.items():
        w = m_info.get("casualties", {}).get("warden", 0)
        c = m_info.get("casualties", {}).get("colonial", 0)
        total_w += w
        total_c += c
        h_stat = hex_stats.get(map_name, {})
        hex_totals.append({
            "map_name": map_name,
            "clean_name": clean_map_name(map_name),
            "warden": w,
            "colonial": c,
            "total": w + c,
            "grinder_days": h_stat.get("grinder_days", 0),
        })
        for s in m_info.get("structures", {}).values():
            if s.get("is_scorched"):
                scorched += 1
            elif s.get("is_vp"):
                if s.get("team") == "WARDENS":
                    vp_w += 1
                elif s.get("team") == "COLONIALS":
                    vp_c += 1

    bloodiest_24h = sorted(
        (
            {
                "clean_name": clean_map_name(m),
                "warden": c["warden"],
                "colonial": c["colonial"],
                "total": c["warden"] + c["colonial"],
                "grinder_days": hex_stats.get(m, {}).get("grinder_days", 0),
            }
            for m, c in daily_log.get("hex_casualties", {}).items()
            if c["warden"] + c["colonial"] > 0
        ),
        key=lambda x: x["total"],
        reverse=True,
    )[:5]

    bloodiest_war = sorted(hex_totals, key=lambda x: x["total"], reverse=True)[:5]

    top_grinders = sorted(
        (
            {
                "map_name": m,
                "clean_name": clean_map_name(m),
                "grinder_days": s.get("grinder_days", 0),
                "grinder_streak": s.get("grinder_streak", 0),
                "total_deaths": s.get("total_deaths", 0),
                "peak_24h_deaths": s.get("peak_24h_deaths", 0),
            }
            for m, s in hex_stats.items()
            if s.get("grinder_days", 0) > 0
        ),
        key=lambda x: (x["grinder_days"], x["total_deaths"]),
        reverse=True,
    )[:5]

    war_start_ms = memory.get("war_start_time")
    war_days = None
    if war_start_ms:
        war_days = max(0.0, (time.time() - (war_start_ms / 1000.0)) / 86400.0)

    # Most contested towns tracked in memory
    hotspots = sorted(
        (
            entry
            for entry in memory.get("structures", {}).values()
            if entry.get("flip_count", 0) > 0
        ),
        key=lambda e: e.get("flip_count", 0),
        reverse=True,
    )[:5]

    return {
        "war_number": memory.get("war_number"),
        "war_days": war_days,
        "is_resistance": memory.get("last_winner", "NONE") != "NONE",
        "winner": memory.get("last_winner", "NONE"),
        "vp_warden": vp_w,
        "vp_colonial": vp_c,
        "scorched_count": scorched,
        "total_warden_casualties": total_w,
        "total_colonial_casualties": total_c,
        "total_casualties": total_w + total_c,
        "daily_warden_dead": daily_log.get("warden_dead", 0),
        "daily_colonial_dead": daily_log.get("colonial_dead", 0),
        "daily_events_count": len(daily_log.get("events", [])),
        "bloodiest_24h": bloodiest_24h,
        "bloodiest_war": bloodiest_war,
        "top_grinders": top_grinders,
        "hotspots": hotspots,
    }


def is_resistance_phase(shard=1):
    """Check if the war is currently in resistance phase."""
    war_info = get_war_info(shard)
    if not war_info:
        return False
    return war_info.get("winner", "NONE") != "NONE"


def get_war_winner(shard=1):
    war_info = get_war_info(shard)
    if not war_info:
        return "NONE"
    return war_info.get("winner", "NONE")
