from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
import glob
import io
import math
import os
import time
import requests
from PIL import Image, ImageDraw, ImageFont

from bot_logger import get_logger
import foxhole_client

logger = get_logger("mapGenerator")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRAMES_DIR = os.path.join(BASE_DIR, "map_frames")
WAR_FRAMES_DIR = os.path.join(BASE_DIR, "war_frames")
WAR_ARCHIVE_DIR = os.path.join(BASE_DIR, "war_archive")
TERRAIN_DIR = os.path.join(BASE_DIR, "map_terrain")
WORLD_BG_FILE = os.path.join(TERRAIN_DIR, "world_map_bg.png")
MAX_TIMELAPSE_FRAMES = 24
MAX_WAR_TIMELAPSE_FRAMES = 120

HEX_RADIUS = 100
VORONOI_SCALE = 2  # Render Voronoi at 1/2 resolution then upscale; borders/dots/text stay full-res

# Terrain overlay opacity (0.0 = pure terrain, 1.0 = solid faction colors)
TERRAIN_OVERLAY_OPACITY = float(os.getenv("MAP_OVERLAY_OPACITY", "0.58"))
OFFLINE_OVERLAY_OPACITY = 0.80

# 3-tone faction palettes: Stable (Light) -> Recent (Medium) -> Fresh Capture (Dark)
COLOR_WARDEN = (64, 118, 184)
COLOR_WARDEN_MID = (34, 72, 130)
COLOR_WARDEN_DARK = (14, 34, 78)

COLOR_COLONIAL = (102, 138, 92)
COLOR_COLONIAL_MID = (62, 92, 54)
COLOR_COLONIAL_DARK = (28, 52, 24)

COLOR_NEUTRAL = (200, 200, 200)
COLOR_OFFLINE = (48, 50, 56)
COLOR_SCORCHED = (78, 34, 34)
COLOR_VP_GOLD = (255, 215, 64)
COLOR_NUKE_RED = (235, 64, 52)

FLAG_VICTORY_BASE = 0x01
FLAG_IS_SCORCHED = 0x10

API_URL = "https://war-service-live.foxholeservices.com/api"  # LIVE
# API_URL_3 = "https://war-service-live-3.foxholeservices.com/api" # Charlie

# Public community Foxhole terrain tile set (Kastow/Foxhole-Map-Tiles zoom level 3 = 8x8 tiles -> 2048x2048)
KASTOW_TILE_URL = "https://raw.githubusercontent.com/Kastow/Foxhole-Map-Tiles/master/Tiles/{z}/{z}_{x}_{y}.png"
KASTOW_ZOOM = 3

HEADERS = {"User-Agent": "FoxholeWarBot/4.0 From .colibri"}
REQUEST_TIMEOUT = 5
MAX_WORKERS = 8
IMPORTANT_STRUCTURES = {56, 57, 58, 45, 27}

_SESSION = requests.Session()
_SESSION.headers.update(HEADERS)

_FONT_CACHE = {}
_HEX_MASK_CACHE = {}
_WORLD_BG_CACHE = None
_WORLD_BG_CHECKED = False
_TERRAIN_INDEX = None

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)

WORLD_GRID = foxhole_client.WORLD_GRID

# Precompute full-grid coordinate bounds across ALL hexes in WORLD_GRID
_ALL_XS = [pos[0] for pos in WORLD_GRID.values()]
_ALL_YS = [pos[1] for pos in WORLD_GRID.values()]
_GRID_MIN_X, _GRID_MAX_X = min(_ALL_XS), max(_ALL_XS)
_GRID_MIN_Y, _GRID_MAX_Y = min(_ALL_YS), max(_ALL_YS)


def _load_font(size):
    """Load a bold TrueType font across Linux/Windows with caching and fallback."""
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]

    font = None
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                break
            except OSError:
                continue

    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()

    _FONT_CACHE[size] = font
    return font


def get_api_url(shard=1):
    # return API_URL_3 if shard == 3 else API_URL
    return API_URL


def get_data(map_name, type_data, shard=1):
    try:
        url_base = get_api_url(shard)
        url = f"{url_base}/worldconquest/maps/{map_name}/{type_data}"
        resp = _SESSION.get(url, timeout=REQUEST_TIMEOUT)
        return resp.json() if resp.status_code == 200 else None
    except requests.RequestException:
        return None


def create_hex_mask(radius):
    """Create and cache a hexagon alpha mask and its border vertices."""
    if radius in _HEX_MASK_CACHE:
        return _HEX_MASK_CACHE[radius]

    hex_width = 2 * radius
    hex_height = math.sqrt(3) * radius

    w = int(math.ceil(hex_width))
    h = int(math.ceil(hex_height))

    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)

    center_x = w / 2
    center_y = h / 2

    points = []
    for i in range(6):
        angle_rad = math.radians(60 * i)
        x = center_x + (radius - 1) * math.cos(angle_rad)
        y = center_y + (radius - 1) * math.sin(angle_rad)
        points.append((x, y))

    draw.polygon(points, fill=255)
    closed_points = points + [points[0]]

    result = (mask, w, h, closed_points)
    _HEX_MASK_CACHE[radius] = result
    return result


############################################
# Game Terrain Map Underlay Loader & Cache


def _scan_local_terrain_files():
    """Index any per-hex terrain PNG/TGA/WebP files placed in map_terrain/."""
    global _TERRAIN_INDEX
    index = {}
    if os.path.isdir(TERRAIN_DIR):
        for fname in os.listdir(TERRAIN_DIR):
            lower = fname.lower()
            if lower.endswith((".png", ".tga", ".webp", ".jpg", ".jpeg")) and lower != "world_map_bg.png":
                stem = os.path.splitext(lower)[0]
                index[stem] = os.path.join(TERRAIN_DIR, fname)
    _TERRAIN_INDEX = index
    return index


def _find_per_hex_terrain_file(map_name):
    index = _TERRAIN_INDEX if _TERRAIN_INDEX is not None else _scan_local_terrain_files()
    base = map_name.lower()
    candidates = [base, f"map{base}"]
    if base.endswith("hex"):
        candidates.extend([base[:-3], f"map{base[:-3]}"])
    for key in candidates:
        if key in index:
            return index[key]
    return None


def _download_kastow_world_bg():
    """Download & stitch the Foxhole world terrain map once from Kastow/Foxhole-Map-Tiles."""
    grid_n = 2 ** KASTOW_ZOOM  # 8x8 at zoom 3
    logger.info("Downloading Foxhole terrain map tiles (zoom %d, %dx%d)...", KASTOW_ZOOM, grid_n, grid_n)

    def fetch_tile(coords):
        x, y = coords
        url = KASTOW_TILE_URL.format(z=KASTOW_ZOOM, x=x, y=y)
        try:
            resp = _SESSION.get(url, timeout=8)
            if resp.status_code == 200:
                return x, y, Image.open(io.BytesIO(resp.content)).convert("RGBA")
        except Exception:
            pass
        return x, y, None

    coords_list = [(x, y) for x in range(grid_n) for y in range(grid_n)]
    tiles = {}
    tile_size = None

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        for x, y, im in executor.map(fetch_tile, coords_list):
            if im is not None:
                tiles[(x, y)] = im
                if tile_size is None:
                    tile_size = im.size[0]

    if len(tiles) < (grid_n * grid_n) // 2 or not tile_size:
        logger.warning("Could not download enough terrain tiles (%d/%d). Proceeding without terrain underlay.", len(tiles), grid_n * grid_n)
        return None

    full = Image.new("RGBA", (grid_n * tile_size, grid_n * tile_size), (0, 0, 0, 0))
    for (x, y), im in tiles.items():
        full.paste(im, (x * tile_size, y * tile_size))

    # Crop to the exact non-transparent bounding box of the Foxhole hex cluster
    bbox = full.getbbox()
    if bbox:
        full = full.crop(bbox)

    try:
        os.makedirs(TERRAIN_DIR, exist_ok=True)
        tmp_path = f"{WORLD_BG_FILE}.tmp"
        full.save(tmp_path, "PNG", optimize=True)
        os.replace(tmp_path, WORLD_BG_FILE)
        logger.info("Cached Foxhole world terrain map at %s (%dx%d).", WORLD_BG_FILE, full.width, full.height)
    except OSError as e:
        logger.warning("Could not cache world terrain map to disk: %s", e)

    return full


def get_world_terrain_image(allow_download=True):
    """Return cached full-world Foxhole terrain RGBA image, downloading once if needed."""
    global _WORLD_BG_CACHE, _WORLD_BG_CHECKED
    if _WORLD_BG_CACHE is not None:
        return _WORLD_BG_CACHE

    if os.path.exists(WORLD_BG_FILE):
        try:
            with Image.open(WORLD_BG_FILE) as im:
                _WORLD_BG_CACHE = im.convert("RGBA")
                _WORLD_BG_CHECKED = True
                return _WORLD_BG_CACHE
        except OSError as e:
            logger.warning("Could not read %s: %s", WORLD_BG_FILE, e)

    if allow_download and not _WORLD_BG_CHECKED:
        _WORLD_BG_CHECKED = True
        _WORLD_BG_CACHE = _download_kastow_world_bg()
        return _WORLD_BG_CACHE

    return None


def _get_hex_geometry_in_world(radius=HEX_RADIUS):
    """Return exact hex layout dimensions for the full WORLD_GRID bounding box."""
    hex_w = int(2 * radius)
    hex_h = int(math.sqrt(3) * radius)
    col_step = int(hex_w * 0.75)
    row_step = hex_h

    positions = {}
    min_px = float("inf")
    min_py = float("inf")
    max_px = 0
    max_py = 0

    for map_name, (gx, gy) in WORLD_GRID.items():
        dx = gx - _GRID_MIN_X
        dy = gy - _GRID_MIN_Y
        offset_y = (hex_h // 2) if (gx % 2 == 1) else 0
        px = dx * col_step
        py = dy * row_step + offset_y
        positions[map_name] = (px, py)
        min_px = min(min_px, px)
        min_py = min(min_py, py)
        max_px = max(max_px, px + hex_w)
        max_py = max(max_py, py + hex_h)

    total_w = int(max_px - min_px)
    total_h = int(max_py - min_py)
    norm_positions = {m: (int(px - min_px), int(py - min_py)) for m, (px, py) in positions.items()}
    return norm_positions, total_w, total_h, hex_w, hex_h


def _get_hex_terrain_crop(map_name, target_w, target_h, world_bg=None):
    """
    Return an RGB terrain image resized to (target_w, target_h) for map_name, or None.
    Prefers per-hex files in map_terrain/, otherwise slices from world_map_bg.png.
    """
    per_hex_path = _find_per_hex_terrain_file(map_name)
    if per_hex_path:
        try:
            with Image.open(per_hex_path) as im:
                return im.convert("RGB").resize((target_w, target_h), resample=Image.Resampling.LANCZOS)
        except OSError as e:
            logger.warning("Could not load per-hex terrain %s: %s", per_hex_path, e)

    if world_bg is None:
        world_bg = get_world_terrain_image(allow_download=True)
    if world_bg is None or map_name not in WORLD_GRID:
        return None

    positions, total_w, total_h, hex_w, hex_h = _get_hex_geometry_in_world(HEX_RADIUS)
    px, py = positions[map_name]

    sx = world_bg.width / float(total_w)
    sy = world_bg.height / float(total_h)
    box = (
        max(0, int(round(px * sx))),
        max(0, int(round(py * sy))),
        min(world_bg.width, int(round((px + hex_w) * sx))),
        min(world_bg.height, int(round((py + hex_h) * sy))),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return None

    crop = world_bg.crop(box).convert("RGB")
    return crop.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)


############################################
# 3-Tone Recency Shading & Vector Markers


def _recency_tier(map_name, key, highlight_set, structure_memory, now_ts, recency_mode="hourly"):
    """
    Determine territory color tone:
      - 2 (Dark / Fresh):
          hourly -> held < 1h (or in highlight_set)
          daily  -> held < 24h (or in highlight_set)
      - 1 (Medium / Mid):
          hourly -> held 1h .. 24h
          daily  -> held 24h .. 72h (1 to 3 days)
      - 0 (Light / Stable):
          hourly -> held >= 24h (or never flipped since war start)
          daily  -> held >= 72h (or never flipped since war start)
    """
    if key in highlight_set:
        return 2

    if not structure_memory:
        return 0

    entry = structure_memory.get(f"{map_name}::{key}")
    if not entry:
        return 0

    # Unflipped starting towns remain Stable even during Day 1 of a new war
    if entry.get("since_war_start", False) and entry.get("flip_count", 0) == 0:
        return 0

    held_ts = entry.get("held_since_ts")
    if not held_ts:
        return 0

    held_hours = max(0.0, (now_ts - held_ts) / 3600.0)
    if recency_mode == "daily":
        if held_hours < 24.0:
            return 2
        if held_hours < 72.0:
            return 1
        return 0
    else:
        if held_hours < 1.0:
            return 2
        if held_hours < 24.0:
            return 1
        return 0


def _base_color(team, tier, is_scorched):
    if is_scorched:
        return COLOR_SCORCHED
    if team == "WARDENS":
        if tier == 2:
            return COLOR_WARDEN_DARK
        if tier == 1:
            return COLOR_WARDEN_MID
        return COLOR_WARDEN
    if team == "COLONIALS":
        if tier == 2:
            return COLOR_COLONIAL_DARK
        if tier == 1:
            return COLOR_COLONIAL_MID
        return COLOR_COLONIAL
    return COLOR_NEUTRAL


def _draw_star(draw, cx, cy, outer_r, inner_r, fill, outline="black"):
    points = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = outer_r if i % 2 == 0 else inner_r
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=fill, outline=outline)


def _draw_nuke_marker(draw, cx, cy, r):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=COLOR_NUKE_RED, outline="black", width=2)
    cross = r * 0.55
    draw.line((cx - cross, cy - cross, cx + cross, cy + cross), fill="black", width=2)
    draw.line((cx - cross, cy + cross, cx + cross, cy - cross), fill="black", width=2)


_HEX_INITIALS_OVERRIDES = {
    "MooringCountyHex": "MO",
    "OarbreakerHex": "OI",
    "DeadLandsHex": "DL",
    "LinnMercyHex": "LM",
}


def _hex_initials(map_name):
    if map_name in _HEX_INITIALS_OVERRIDES:
        return _HEX_INITIALS_OVERRIDES[map_name]
    clean_name = map_name.replace("Hex", "")
    initials = "".join(c for c in clean_name if c.isupper())
    if len(initials) == 1 and len(clean_name) > 1:
        initials = clean_name[:2].upper()
    return initials


def generate_offline_hex(map_name, radius=HEX_RADIUS, world_bg=None):
    """Render an offline/inactive hex in dark grey (with subtle terrain underlay if available)."""
    mask, w, h, closed_points = create_hex_mask(radius)
    overlay_rgb = Image.new("RGB", (w, h), COLOR_OFFLINE)

    terrain_rgb = _get_hex_terrain_crop(map_name, w, h, world_bg=world_bg)
    if terrain_rgb is not None:
        blended = Image.blend(terrain_rgb, overlay_rgb, alpha=OFFLINE_OVERLAY_OPACITY)
    else:
        blended = overlay_rgb

    img = blended.convert("RGBA")
    draw = ImageDraw.Draw(img)
    border_width = max(3, int(radius / 33))
    draw.line(closed_points, fill="black", width=border_width)

    font = _load_font(40)
    draw.text(
        (w / 2, h / 2),
        _hex_initials(map_name),
        font=font,
        anchor="mm",
        fill=(135, 140, 150),
        stroke_width=2,
        stroke_fill="black",
    )

    img.putalpha(mask)
    return img


def generate_single_hex(
    map_name,
    radius=HEX_RADIUS,
    return_image=False,
    highlight_list=None,
    shard=1,
    dynamic=None,
    show_town_labels=False,
    output_path=None,
    recency_mode="hourly",
    structure_memory=None,
    world_bg=None,
    overlay_opacity=None,
):
    mask, w, h, closed_points = create_hex_mask(radius)

    if dynamic is None:
        dynamic = get_data(map_name, "dynamic/public", shard)
    if not dynamic:
        return None

    if structure_memory is None:
        structure_memory = foxhole_client.load_war_memory(shard).get("structures", {})

    now_ts = time.time()
    highlight_set = set(highlight_list) if highlight_list else set()
    bases = []
    for item in dynamic.get("mapItems", []):
        if item.get("iconType") in IMPORTANT_STRUCTURES:
            key = f"{item['x']:.3f}_{item['y']:.3f}"
            flags = item.get("flags", 0)
            is_vp = (flags & FLAG_VICTORY_BASE) != 0
            is_scorched = (flags & FLAG_IS_SCORCHED) != 0
            team = item.get("teamId", "NONE")
            tier = _recency_tier(map_name, key, highlight_set, structure_memory, now_ts, recency_mode=recency_mode)
            bases.append((
                item["x"],
                item["y"],
                team,
                _base_color(team, tier, is_scorched),
                is_vp,
                is_scorched,
            ))

    if bases:
        vw = max(1, w // VORONOI_SCALE)
        vh = max(1, h // VORONOI_SCALE)
        small_img = Image.new("RGB", (vw, vh), COLOR_NEUTRAL)
        small_pixels = small_img.load()

        aspect_sq = (w / h) ** 2
        inv_vw = 1.0 / vw
        inv_vh = 1.0 / vh

        for py in range(vh):
            ny = (py + 0.5) * inv_vh
            for px in range(vw):
                nx = (px + 0.5) * inv_vw
                closest_dist = float("inf")
                closest_col = COLOR_NEUTRAL
                for bx, by, _, col, _, _ in bases:
                    dx = nx - bx
                    dy = ny - by
                    dist = dx * dx * aspect_sq + dy * dy
                    if dist < closest_dist:
                        closest_dist = dist
                        closest_col = col
                small_pixels[px, py] = closest_col

        voronoi_rgb = small_img.resize((w, h), resample=Image.Resampling.NEAREST)
    else:
        voronoi_rgb = Image.new("RGB", (w, h), COLOR_NEUTRAL)

    # Composite in-game terrain map underneath with configurable opacity
    alpha = TERRAIN_OVERLAY_OPACITY if overlay_opacity is None else overlay_opacity
    terrain_rgb = _get_hex_terrain_crop(map_name, w, h, world_bg=world_bg)
    if terrain_rgb is not None:
        blended_rgb = Image.blend(terrain_rgb, voronoi_rgb, alpha=max(0.0, min(1.0, alpha)))
    else:
        blended_rgb = voronoi_rgb

    img = blended_rgb.convert("RGBA")
    draw = ImageDraw.Draw(img)
    border_width = max(3, int(radius / 33))
    draw.line(closed_points, fill="black", width=border_width)

    scale = radius / 100.0
    for bx_norm, by_norm, team, _, is_vp, is_scorched in bases:
        bx, by = bx_norm * w, by_norm * h
        if is_scorched:
            _draw_nuke_marker(draw, bx, by, max(6, int(7 * scale)))
        elif is_vp:
            _draw_star(draw, bx, by, max(7, int(9 * scale)), max(3, int(4 * scale)), fill=COLOR_VP_GOLD, outline="black")
        else:
            r = max(3, int(3.5 * scale))
            fill = "white"
            if team == "WARDENS":
                fill = (180, 220, 255)
            elif team == "COLONIALS":
                fill = (200, 255, 180)
            draw.ellipse((bx - r, by - r, bx + r, by + r), fill=fill, outline="black")

    if show_town_labels:
        # Zoomed /hex view: smaller crisp labels with lighter contour + overlap avoidance; hex title ABOVE the hex
        static_mem = foxhole_client.get_static_data()
        text_items = static_mem.get(map_name, {}).get("mapTextItems", []) if static_mem else []
        town_font = _load_font(max(10, int(11 * scale / 2.2)))
        major_items = [
            t for t in text_items
            if t.get("mapMarkerType") == "Major" and t.get("x") is not None and t.get("y") is not None
        ]
        # Place top-to-bottom for deterministic, clean spacing
        major_items.sort(key=lambda t: (t["y"], t["x"]))

        placed_boxes = []
        base_offset = max(7, int(8 * scale / 2.2))
        nudge_step = max(12, int(14 * scale / 2.2))

        def _overlaps(box):
            x0, y0, x1, y1 = box
            for px0, py0, px1, py1 in placed_boxes:
                if x0 < px1 + 3 and x1 + 3 > px0 and y0 < py1 + 2 and y1 + 2 > py0:
                    return True
            return False

        for t_item in major_items:
            label = t_item["text"]
            cx = t_item["x"] * w
            cy = t_item["y"] * h

            # Candidate placements: above dot, below dot, higher above, lower below
            candidates = [
                (cx, cy - base_offset, "mb"),
                (cx, cy + base_offset, "mt"),
                (cx, cy - base_offset - nudge_step, "mb"),
                (cx, cy + base_offset + nudge_step, "mt"),
            ]

            chosen = candidates[0]
            chosen_box = None
            for tx, ty, anchor in candidates:
                bbox = draw.textbbox((tx, ty), label, font=town_font, anchor=anchor, stroke_width=1)
                # Keep label horizontally within canvas bounds
                bw = bbox[2] - bbox[0]
                if bbox[0] < 8:
                    tx += 8 - bbox[0]
                    bbox = draw.textbbox((tx, ty), label, font=town_font, anchor=anchor, stroke_width=1)
                elif bbox[2] > w - 8:
                    tx -= bbox[2] - (w - 8)
                    bbox = draw.textbbox((tx, ty), label, font=town_font, anchor=anchor, stroke_width=1)
                if not _overlaps(bbox):
                    chosen = (tx, ty, anchor)
                    chosen_box = bbox
                    break

            if chosen_box is None:
                tx, ty, anchor = chosen
                chosen_box = draw.textbbox((tx, ty), label, font=town_font, anchor=anchor, stroke_width=1)

            placed_boxes.append(chosen_box)
            draw.text(
                (chosen[0], chosen[1]),
                label,
                font=town_font,
                anchor=chosen[2],
                fill="white",
                stroke_width=1,
                stroke_fill="black",
            )

        img.putalpha(mask)

        # Add a clean top header banner above the hex so the hex title never obstructs terrain/towns
        header_h = max(56, int(68 * scale / 2.4))
        framed = Image.new("RGBA", (w, h + header_h), (0, 0, 0, 0))
        framed.alpha_composite(img, (0, header_h))
        header_draw = ImageDraw.Draw(framed)
        title_font = _load_font(max(26, int(32 * scale / 2.4)))
        header_draw.text(
            (w / 2, header_h / 2),
            foxhole_client.clean_map_name(map_name).upper(),
            font=title_font,
            anchor="mm",
            fill="white",
            stroke_width=2,
            stroke_fill="black",
        )
        img = framed
    else:
        font = _load_font(40)
        draw.text((w / 2, h / 2), _hex_initials(map_name), font=font, anchor="mm", fill="white", stroke_width=2, stroke_fill="black")
        img.putalpha(mask)

    if return_image:
        return img

    if output_path:
        filename = output_path
    else:
        # suffix = "-3" if shard == 3 else ""
        # filename = os.path.join(BASE_DIR, f"{map_name}_hex{suffix}.png")
        filename = os.path.join(BASE_DIR, f"{map_name}_hex.png")

    tmp_path = f"{filename}.tmp"
    img.save(tmp_path, "PNG")
    os.replace(tmp_path, filename)
    return filename


def _save_timelapse_frame(world_img):
    """Persist a resized snapshot for the 24-hour animated timelapse GIF."""
    try:
        os.makedirs(FRAMES_DIR, exist_ok=True)
        frame = world_img.copy()
        if frame.width > 900:
            ratio = 900 / frame.width
            frame = frame.resize((900, int(frame.height * ratio)), resample=Image.Resampling.BILINEAR)

        bg = Image.new("RGBA", frame.size, (32, 34, 37, 255))
        bg.alpha_composite(frame)
        ts_name = datetime.datetime.now(datetime.timezone.utc).strftime("frame_%Y%m%d_%H%M%S.png")
        frame_path = os.path.join(FRAMES_DIR, ts_name)
        bg.convert("RGB").save(frame_path, "PNG", optimize=True)

        frames = sorted(glob.glob(os.path.join(FRAMES_DIR, "frame_*.png")))
        for old_frame in frames[:-MAX_TIMELAPSE_FRAMES]:
            try:
                os.remove(old_frame)
            except OSError:
                pass
    except Exception as e:
        logger.warning("Failed to save timelapse frame: %s", e)


def clear_timelapse_frames():
    """Remove all saved timelapse frames (called when a new war begins)."""
    if not os.path.isdir(FRAMES_DIR):
        return
    removed = 0
    for path in glob.glob(os.path.join(FRAMES_DIR, "frame_*.png")):
        try:
            os.remove(path)
            removed += 1
        except OSError:
            pass
    if removed:
        logger.info("Cleared %d old timelapse frames for the new war.", removed)


def save_war_daily_frame(world_img_or_path, date_str=None):
    """Save 1 snapshot per day into war_frames/ for the Full-War Victory Timelapse GIF."""
    try:
        os.makedirs(WAR_FRAMES_DIR, exist_ok=True)
        if isinstance(world_img_or_path, str):
            if not os.path.exists(world_img_or_path):
                return None
            with Image.open(world_img_or_path) as im:
                frame = im.convert("RGBA")
        else:
            frame = world_img_or_path.copy()

        if frame.width > 900:
            ratio = 900 / frame.width
            frame = frame.resize((900, int(frame.height * ratio)), resample=Image.Resampling.BILINEAR)

        bg = Image.new("RGBA", frame.size, (32, 34, 37, 255))
        bg.alpha_composite(frame)
        stamp = date_str or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        frame_path = os.path.join(WAR_FRAMES_DIR, f"war_frame_{stamp}.png")
        bg.convert("RGB").save(frame_path, "PNG", optimize=True)

        frames = sorted(glob.glob(os.path.join(WAR_FRAMES_DIR, "war_frame_*.png")))
        for old_frame in frames[:-MAX_WAR_TIMELAPSE_FRAMES]:
            try:
                os.remove(old_frame)
            except OSError:
                pass
        return frame_path
    except Exception as e:
        logger.warning("Failed to save war daily frame: %s", e)
        return None


def clear_war_frames():
    """Remove all saved full-war timelapse frames (called when a new war begins)."""
    if not os.path.isdir(WAR_FRAMES_DIR):
        return
    removed = 0
    for path in glob.glob(os.path.join(WAR_FRAMES_DIR, "war_frame_*.png")):
        try:
            os.remove(path)
            removed += 1
        except OSError:
            pass
    if removed:
        logger.info("Cleared %d old full-war timelapse frames for the new war.", removed)


def generate_full_war_timelapse_gif(war_number=None, output_filename=None):
    """Build a Full-War Victory Timelapse GIF from daily war_frames/."""
    frames_paths = sorted(glob.glob(os.path.join(WAR_FRAMES_DIR, "war_frame_*.png")))[-MAX_WAR_TIMELAPSE_FRAMES:]
    if len(frames_paths) < 2:
        logger.info("Not enough war frames (%d) to generate a full-war timelapse GIF.", len(frames_paths))
        return None

    os.makedirs(WAR_ARCHIVE_DIR, exist_ok=True)
    default_name = f"war_{war_number}_timelapse.gif" if war_number else "full_war_timelapse.gif"
    target = output_filename or os.path.join(WAR_ARCHIVE_DIR, default_name)
    tmp_path = f"{target}.tmp"

    images = []
    base_size = None
    for path in frames_paths:
        try:
            with Image.open(path) as im:
                rgb = im.convert("RGB")
                if base_size is None:
                    base_size = rgb.size
                elif rgb.size != base_size:
                    rgb = rgb.resize(base_size, resample=Image.Resampling.BILINEAR)
                images.append(rgb.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
        except OSError as e:
            logger.warning("Skipping unreadable war frame %s: %s", path, e)

    if len(images) < 2:
        return None

    durations = [320] * (len(images) - 1) + [2600]
    images[0].save(
        tmp_path,
        format="GIF",
        save_all=True,
        append_images=images[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    os.replace(tmp_path, target)
    logger.info("Full-war timelapse GIF generated with %d frames -> %s", len(images), target)
    return target


def generate_war_graph(hourly_history, war_number=None, vp_target=32):
    """
    Render a pure-Pillow dark-themed 72-hour VP & Hourly Casualties trend chart.
    Returns a PIL Image (RGBA) ready to be sent via Discord /graph.
    """
    width, height = 1040, 660
    img = Image.new("RGBA", (width, height), (30, 33, 38, 255))
    draw = ImageDraw.Draw(img)

    title_font = _load_font(28)
    sub_font = _load_font(18)
    small_font = _load_font(14)

    war_tag = f"WAR #{war_number}" if war_number else "LIVE WAR"
    draw.text((28, 20), f"FOXHOLE {war_tag} — 72H TREND", font=title_font, fill="white")

    if not hourly_history or len(hourly_history) < 2:
        draw.text((width // 2, height // 2), "Not enough hourly data collected yet (need >= 2 scans).", font=sub_font, fill=(180, 185, 195), anchor="mm")
        return img

    points = hourly_history[-72:]
    n = len(points)

    # Legend top-right
    draw.rectangle((width - 290, 26, width - 274, 42), fill=COLOR_WARDEN)
    draw.text((width - 266, 25), "Wardens", font=sub_font, fill="white")
    draw.rectangle((width - 155, 26, width - 139, 42), fill=COLOR_COLONIAL)
    draw.text((width - 131, 25), "Colonials", font=sub_font, fill="white")

    # ---- Panel 1: Victory Points (top) ----
    p1_x0, p1_y0, p1_x1, p1_y1 = 80, 75, width - 40, 330
    draw.rectangle((p1_x0, p1_y0, p1_x1, p1_y1), fill=(22, 24, 28, 255), outline=(65, 70, 80, 255), width=2)
    draw.text((p1_x0 + 10, p1_y0 + 8), "VICTORY POINTS", font=small_font, fill=(175, 180, 195))

    max_vp = max(vp_target, max(max(p.get("vp_w", 0), p.get("vp_c", 0)) for p in points) + 2, 10)
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = int(p1_y1 - frac * (p1_y1 - p1_y0 - 28) - 8)
        val = int(round(frac * max_vp))
        draw.line((p1_x0, y, p1_x1, y), fill=(44, 48, 56, 255), width=1)
        draw.text((p1_x0 - 10, y), str(val), font=small_font, fill=(155, 160, 170), anchor="rm")

    # VP Target dashed reference line
    if vp_target <= max_vp:
        yt = int(p1_y1 - (vp_target / max_vp) * (p1_y1 - p1_y0 - 28) - 8)
        for sx in range(p1_x0 + 4, p1_x1 - 4, 14):
            draw.line((sx, yt, min(sx + 7, p1_x1 - 4), yt), fill=COLOR_VP_GOLD, width=2)
        draw.text((p1_x1 - 8, yt - 6), f"Target {vp_target}", font=small_font, fill=COLOR_VP_GOLD, anchor="rb")

    def _vp_xy(idx, val):
        x = p1_x0 + 10 + (idx / max(1, n - 1)) * (p1_x1 - p1_x0 - 20)
        y = p1_y1 - 8 - (val / max(1, max_vp)) * (p1_y1 - p1_y0 - 28)
        return (x, y)

    w_pts = [_vp_xy(i, p.get("vp_w", 0)) for i, p in enumerate(points)]
    c_pts = [_vp_xy(i, p.get("vp_c", 0)) for i, p in enumerate(points)]
    draw.line(w_pts, fill=(90, 155, 235), width=4)
    draw.line(c_pts, fill=(130, 185, 115), width=4)

    # Current VP dot markers
    for pt, col in ((w_pts[-1], (90, 155, 235)), (c_pts[-1], (130, 185, 115))):
        draw.ellipse((pt[0] - 5, pt[1] - 5, pt[0] + 5, pt[1] + 5), fill=col, outline="white", width=2)

    # ---- Panel 2: Hourly Casualties (bottom) ----
    p2_x0, p2_y0, p2_x1, p2_y1 = 80, 370, width - 40, 610
    draw.rectangle((p2_x0, p2_y0, p2_x1, p2_y1), fill=(22, 24, 28, 255), outline=(65, 70, 80, 255), width=2)
    draw.text((p2_x0 + 10, p2_y0 + 8), "HOURLY CASUALTIES (WARDENS + COLONIALS)", font=small_font, fill=(175, 180, 195))

    max_dead = max(max((p.get("w_dead", 0) + p.get("c_dead", 0)) for p in points), 500)
    for frac in (0.0, 0.5, 1.0):
        y = int(p2_y1 - frac * (p2_y1 - p2_y0 - 30) - 6)
        val = int(round(frac * max_dead))
        draw.line((p2_x0, y, p2_x1, y), fill=(44, 48, 56, 255), width=1)
        lbl = f"{val / 1000:.1f}k" if val >= 1000 else str(val)
        draw.text((p2_x0 - 10, y), lbl, font=small_font, fill=(155, 160, 170), anchor="rm")

    usable_w = p2_x1 - p2_x0 - 20
    bar_slot = usable_w / max(1, n)
    bar_w = max(3, int(bar_slot * 0.72))

    for i, p in enumerate(points):
        w_d = p.get("w_dead", 0)
        c_d = p.get("c_dead", 0)
        bx0 = int(p2_x0 + 10 + i * bar_slot)
        bx1 = bx0 + bar_w
        h_scale = (p2_y1 - p2_y0 - 30) / max(1, max_dead)
        w_h = int(w_d * h_scale)
        c_h = int(c_d * h_scale)
        base_y = p2_y1 - 6
        if w_h > 0:
            draw.rectangle((bx0, base_y - w_h, bx1, base_y), fill=COLOR_WARDEN)
        if c_h > 0:
            draw.rectangle((bx0, base_y - w_h - c_h, bx1, base_y - w_h), fill=COLOR_COLONIAL)

    # X-axis timestamps (start, mid, latest)
    for idx in sorted({0, n // 2, n - 1}):
        ts = points[idx].get("ts")
        if ts:
            dt_str = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%d %b %H:%M UTC")
            x = int(p2_x0 + 10 + (idx / max(1, n - 1)) * (p2_x1 - p2_x0 - 20))
            anchor = "la" if idx == 0 else ("ra" if idx == n - 1 else "ma")
            draw.text((x, p2_y1 + 10), dt_str, font=small_font, fill=(165, 170, 180), anchor=anchor)

    return img


def generate_daily_timelapse_gif(output_filename=None):
    """Build an animated 24-hour war timelapse GIF from saved hourly map frames."""
    frames_paths = sorted(glob.glob(os.path.join(FRAMES_DIR, "frame_*.png")))[-MAX_TIMELAPSE_FRAMES:]
    if len(frames_paths) < 2:
        logger.info("Not enough frames (%d) to generate a timelapse GIF yet.", len(frames_paths))
        return None

    target = output_filename or os.path.join(BASE_DIR, "world_map_daily_timelapse.gif")
    tmp_path = f"{target}.tmp"

    images = []
    base_size = None
    for path in frames_paths:
        try:
            with Image.open(path) as im:
                rgb = im.convert("RGB")
                if base_size is None:
                    base_size = rgb.size
                elif rgb.size != base_size:
                    rgb = rgb.resize(base_size, resample=Image.Resampling.BILINEAR)
                images.append(rgb.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
        except OSError as e:
            logger.warning("Skipping unreadable frame %s: %s", path, e)

    if len(images) < 2:
        return None

    durations = [450] * (len(images) - 1) + [2200]
    images[0].save(
        tmp_path,
        format="GIF",
        save_all=True,
        append_images=images[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    os.replace(tmp_path, target)
    logger.info("Daily timelapse GIF generated with %d frames -> %s", len(images), target)
    return target


def _draw_invasion_arrow(draw, x1, y1, x2, y2, attacker_team):
    """Draw a bold directional arrow across the hex border from attacker hex toward invaded hex."""
    dx = x2 - x1
    dy = y2 - y1
    dist = math.hypot(dx, dy)
    if dist < 1:
        return
    ux, uy = dx / dist, dy / dist
    # Shorten so arrow spans the shared border cleanly without covering hex initials
    sx = x1 + ux * (dist * 0.28)
    sy = y1 + uy * (dist * 0.28)
    ex = x1 + ux * (dist * 0.72)
    ey = y1 + uy * (dist * 0.72)

    fill = (255, 165, 30) if attacker_team == "WARDENS" else (255, 120, 40)
    # Black outer outline then bright fill
    draw.line((sx, sy, ex, ey), fill="black", width=11)
    draw.line((sx, sy, ex, ey), fill=fill, width=6)

    head_len = 22
    head_w = 13
    px, py = -uy, ux
    tip = (ex + ux * 6, ey + uy * 6)
    left = (ex - ux * head_len + px * head_w, ey - uy * head_len + py * head_w)
    right = (ex - ux * head_len - px * head_w, ey - uy * head_len - py * head_w)
    draw.polygon([tip, left, right], fill=fill, outline="black")


def _append_legend_bar(world_img, recency_mode="hourly"):
    """Append a compact, self-explanatory legend bar along the bottom edge of the world map."""
    bar_h = 54
    out = Image.new("RGBA", (world_img.width, world_img.height + bar_h), (0, 0, 0, 0))
    out.alpha_composite(world_img, (0, 0))

    draw = ImageDraw.Draw(out)
    y0 = world_img.height
    draw.rectangle((0, y0, out.width, out.height), fill=(24, 26, 31, 240))
    draw.line((0, y0, out.width, y0), fill=(70, 75, 85, 255), width=2)

    font = _load_font(18)
    cy = y0 + bar_h // 2
    x = 24

    if recency_mode == "daily":
        t_fresh, t_mid, t_stable = "<24h", "1-3d", ">=3d"
    else:
        t_fresh, t_mid, t_stable = "<1h", "1-24h", ">=24h"

    def _swatch_group(title, cols):
        nonlocal x
        draw.text((x, cy), title, font=font, fill="white", anchor="lm")
        x += int(draw.textlength(title, font=font)) + 10
        for col, lbl in cols:
            draw.rectangle((x, cy - 9, x + 18, cy + 9), fill=col, outline="black", width=1)
            x += 23
            draw.text((x, cy), lbl, font=font, fill=(210, 215, 225), anchor="lm")
            x += int(draw.textlength(lbl, font=font)) + 14
        x += 12

    _swatch_group("W:", [(COLOR_WARDEN_DARK, t_fresh), (COLOR_WARDEN_MID, t_mid), (COLOR_WARDEN, t_stable)])
    _swatch_group("C:", [(COLOR_COLONIAL_DARK, t_fresh), (COLOR_COLONIAL_MID, t_mid), (COLOR_COLONIAL, t_stable)])

    # Offline swatch
    draw.rectangle((x, cy - 9, x + 18, cy + 9), fill=COLOR_OFFLINE, outline="black", width=1)
    x += 23
    draw.text((x, cy), "Offline", font=font, fill=(180, 185, 195), anchor="lm")
    x += int(draw.textlength("Offline", font=font)) + 22

    # VP Gold Star
    _draw_star(draw, x + 8, cy, 10, 5, fill=COLOR_VP_GOLD, outline="black")
    x += 24
    draw.text((x, cy), "VP", font=font, fill="white", anchor="lm")
    x += int(draw.textlength("VP", font=font)) + 22

    # Nuke Red Cross
    _draw_nuke_marker(draw, x + 8, cy, 8)
    x += 24
    draw.text((x, cy), "Nuked", font=font, fill="white", anchor="lm")
    x += int(draw.textlength("Nuked", font=font)) + 22

    # Invasion indicator
    draw.line((x, cy, x + 18, cy), fill=(255, 145, 35), width=5)
    draw.polygon([(x + 24, cy), (x + 15, cy - 7), (x + 15, cy + 7)], fill=(255, 145, 35), outline="black")
    x += 30
    draw.text((x, cy), "Invasion", font=font, fill="white", anchor="lm")

    return out


def _heat_color(ratio):
    """Interpolate casualty intensity (0.0 -> 1.0) from cool slate -> amber -> orange -> blazing crimson."""
    r = max(0.0, min(1.0, ratio))
    stops = [
        (0.00, (38, 52, 74)),
        (0.25, (56, 115, 155)),
        (0.50, (225, 165, 38)),
        (0.75, (235, 92, 28)),
        (1.00, (215, 24, 34)),
    ]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if r <= t1:
            f = (r - t0) / max(1e-6, t1 - t0)
            return (
                int(c0[0] + (c1[0] - c0[0]) * f),
                int(c0[1] + (c1[1] - c0[1]) * f),
                int(c0[2] + (c1[2] - c0[2]) * f),
            )
    return stops[-1][1]


def generate_heatmap(casualties_by_hex, period_label="24H", war_number=None, online_maps=None):
    """Render a full-world casualty intensity heatmap across ALL hexes in WORLD_GRID."""
    positions, total_w, total_h, hex_w, hex_h = _get_hex_geometry_in_world(HEX_RADIUS)
    margin = 60
    world_img = Image.new("RGBA", (total_w + 2 * margin, total_h + 2 * margin), (20, 22, 26, 255))
    world_bg = get_world_terrain_image(allow_download=True)
    mask, w, h, closed_points = create_hex_mask(HEX_RADIUS)

    totals = {}
    for m, c in (casualties_by_hex or {}).items():
        if isinstance(c, dict):
            totals[m] = c.get("total", c.get("warden", 0) + c.get("colonial", 0))
        else:
            totals[m] = int(c)

    max_deaths = max(totals.values(), default=0)
    num_font = _load_font(26)
    init_font = _load_font(30)

    for map_name in WORLD_GRID:
        px, py = positions[map_name]
        is_offline = online_maps is not None and map_name not in online_maps
        deaths = totals.get(map_name, 0)

        if is_offline:
            tile = generate_offline_hex(map_name, radius=HEX_RADIUS, world_bg=world_bg)
        else:
            ratio = math.sqrt(deaths / max_deaths) if max_deaths > 0 and deaths > 0 else 0.0
            col = _heat_color(ratio) if deaths > 0 else (36, 42, 54)
            overlay_rgb = Image.new("RGB", (w, h), col)
            terrain_rgb = _get_hex_terrain_crop(map_name, w, h, world_bg=world_bg)
            blended = Image.blend(terrain_rgb, overlay_rgb, alpha=0.66) if terrain_rgb is not None else overlay_rgb
            tile = blended.convert("RGBA")
            tdraw = ImageDraw.Draw(tile)
            tdraw.line(closed_points, fill="black", width=3)

            tdraw.text((w / 2, h / 2 - 14), _hex_initials(map_name), font=init_font, anchor="mm", fill="white", stroke_width=2, stroke_fill="black")
            if deaths > 0:
                lbl = f"{deaths / 1000:.1f}k" if deaths >= 1000 else str(deaths)
                tdraw.text((w / 2, h / 2 + 20), lbl, font=num_font, anchor="mm", fill=(255, 240, 180), stroke_width=2, stroke_fill="black")
            tile.putalpha(mask)

        world_img.alpha_composite(tile, (px + margin, py + margin))

    draw = ImageDraw.Draw(world_img)
    title_font = _load_font(52)
    sub_font = _load_font(28)
    war_tag = f"WAR #{war_number} • " if war_number else ""
    draw.text((30, 26), "CASUALTY HEATMAP", font=title_font, fill=(255, 110, 60), anchor="la", stroke_width=4, stroke_fill="black")
    draw.text((32, 88), f"{war_tag}{period_label} DEATH INTENSITY", font=sub_font, fill="white", anchor="la", stroke_width=3, stroke_fill="black")

    # Heat scale legend bottom-right
    bar_w, bar_h = 340, 22
    bx0 = world_img.width - bar_w - 40
    by0 = world_img.height - 54
    for i in range(bar_w):
        draw.line((bx0 + i, by0, bx0 + i, by0 + bar_h), fill=_heat_color(i / max(1, bar_w - 1)))
    draw.rectangle((bx0, by0, bx0 + bar_w, by0 + bar_h), outline="white", width=2)
    s_font = _load_font(18)
    draw.text((bx0, by0 - 8), "Quiet", font=s_font, fill=(180, 190, 205), anchor="lb")
    max_lbl = f"Peak: {max_deaths:,}".replace(",", " ") if max_deaths > 0 else "No deaths"
    draw.text((bx0 + bar_w, by0 - 8), max_lbl, font=s_font, fill=(255, 200, 140), anchor="rb")

    if world_img.width > 1800:
        ratio = 1800 / world_img.width
        world_img = world_img.resize((1800, int(world_img.height * ratio)), resample=Image.Resampling.BILINEAR)
    return world_img


def generate_frontline_map(vp_w=0, vp_c=0, vp_target=32, recent_changes=None, shard=1, war_number=None, invasions=None):
    """
    Auto-detect contested & frontline-bordering hexes and render a high-res zoomed frontline strip
    with major town labels, VP stars, scorched markers, 3-tone shading, and invasion arrows.
    """
    state = foxhole_client.load_local_data(shard)
    if not state:
        return None

    # Find all hexes that are contested OR border an enemy-held hex OR are under invasion
    frontline_set = set()
    invaded_hexes = {inv["target_hex"] for inv in (invasions or [])}
    frontline_set.update(invaded_hexes)
    for inv in (invasions or []):
        frontline_set.update(inv.get("from_hexes", []))

    for map_name, m_info in state.items():
        if map_name not in WORLD_GRID:
            continue
        teams = {
            s.get("team")
            for s in m_info.get("structures", {}).values()
            if not s.get("is_scorched") and s.get("team") in ("WARDENS", "COLONIALS")
        }
        if len(teams) >= 2:
            frontline_set.add(map_name)
        elif len(teams) == 1:
            owner = next(iter(teams))
            if foxhole_client._is_frontline_hex(map_name, owner, state):
                frontline_set.add(map_name)

    frontline_maps = [m for m in WORLD_GRID if m in frontline_set]
    if not frontline_maps:
        return None

    radius = 140
    hex_w = int(2 * radius)
    hex_h = int(math.sqrt(3) * radius)
    col_step = int(hex_w * 0.75)
    row_step = hex_h

    xs = [WORLD_GRID[m][0] for m in frontline_maps]
    ys = [WORLD_GRID[m][1] for m in frontline_maps]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    canvas_w = int((max_x - min_x + 2) * col_step) + hex_w
    canvas_h = int((max_y - min_y + 2) * row_step) + hex_h
    img = Image.new("RGBA", (canvas_w, canvas_h), (20, 22, 26, 255))

    structure_memory = foxhole_client.load_war_memory(shard).get("structures", {})
    world_bg = get_world_terrain_image(allow_download=True)
    recent_changes = recent_changes or {}

    dynamic_by_map = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(get_data, m, "dynamic/public", shard): m for m in frontline_maps}
        for future in as_completed(futures):
            mn = futures[future]
            try:
                dynamic_by_map[mn] = future.result()
            except Exception:
                dynamic_by_map[mn] = None

    centers = {}
    for map_name in frontline_maps:
        dyn = dynamic_by_map.get(map_name)
        if not dyn:
            continue
        tile = generate_single_hex(
            map_name,
            radius=radius,
            return_image=True,
            highlight_list=recent_changes.get(map_name, []),
            shard=shard,
            dynamic=dyn,
            recency_mode="hourly",
            structure_memory=structure_memory,
            world_bg=world_bg,
        )
        if tile:
            gx, gy = WORLD_GRID[map_name]
            offset_y = (hex_h // 2) if (gx % 2 == 1) else 0
            px = (gx - min_x) * col_step + 80
            py = (gy - min_y) * row_step + offset_y + 110
            img.alpha_composite(tile, (px, py))
            centers[map_name] = (px + hex_w / 2, py + hex_h / 2)

    # Draw invasion arrows on frontline zoom
    draw = ImageDraw.Draw(img)
    for inv in (invasions or []):
        tgt = inv["target_hex"]
        if tgt not in centers:
            continue
        tx, ty = centers[tgt]
        for src in inv.get("from_hexes", []):
            if src in centers:
                sx, sy = centers[src]
                _draw_invasion_arrow(draw, sx, sy, tx, ty, inv["attacker"])

    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
        pad = 70
        padded = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad + 60), (20, 22, 26, 255))
        padded.alpha_composite(img, (pad, pad + 60))
        img = padded

    draw = ImageDraw.Draw(img)
    title_font = _load_font(44)
    sub_font = _load_font(26)
    war_tag = f"WAR #{war_number} • " if war_number else ""
    draw.text((28, 22), "ACTIVE FRONTLINE ZOOM", font=title_font, fill="white", anchor="la", stroke_width=3, stroke_fill="black")
    draw.text((30, 74), f"{war_tag}{len(frontline_maps)} Frontline Hexes • 🔵 {vp_w} vs {vp_c} 🟢 (Target {vp_target})", font=sub_font, fill=(210, 215, 225), anchor="la", stroke_width=2, stroke_fill="black")

    if img.width > 1900:
        ratio = 1900 / img.width
        img = img.resize((1900, int(img.height * ratio)), resample=Image.Resampling.BILINEAR)
    return _append_legend_bar(img, recency_mode="hourly")


def generate_world_map(
    vp_w=0,
    vp_c=0,
    vp_target=32,
    recent_changes=None,
    shard=1,
    war_number=None,
    subtitle=None,
    output_filename=None,
    save_frame=False,
    recency_mode="hourly",
    invasions=None,
):
    logger.info("Generating map for LIVE shard (mode=%s)!", recency_mode)

    if recent_changes is None:
        recent_changes = {}

    url_base = get_api_url(shard)
    try:
        resp = _SESSION.get(f"{url_base}/worldconquest/maps", timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            logger.error("Error fetching map list for generation (HTTP %s).", resp.status_code)
            return None
        online_maps = {m for m in resp.json() if m not in ("HomeRegionC", "HomeRegionW")}
    except requests.RequestException as e:
        logger.error("Error fetching map list for generation: %s", e)
        return None

    # Load war memory once (for 3-tone recency shading) and world terrain underlay once
    structure_memory = foxhole_client.load_war_memory(shard).get("structures", {})
    world_bg = get_world_terrain_image(allow_download=True)

    # Compute full canvas layout across ALL hexes in WORLD_GRID (online + offline)
    positions, total_w, total_h, hex_w, hex_h = _get_hex_geometry_in_world(HEX_RADIUS)
    margin = 60
    world_img = Image.new("RGBA", (total_w + 2 * margin, total_h + 2 * margin), (0, 0, 0, 0))

    # Fetch dynamic map data concurrently for online hexes
    online_grid_maps = [m for m in WORLD_GRID if m in online_maps]
    dynamic_by_map = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(get_data, m, "dynamic/public", shard): m for m in online_grid_maps}
        for future in as_completed(futures):
            map_name = futures[future]
            try:
                dynamic_by_map[map_name] = future.result()
            except Exception as e:
                logger.warning("Error fetching dynamic data for %s: %s", map_name, e)
                dynamic_by_map[map_name] = None

    # Render EVERY hex in WORLD_GRID — online hexes with 3-tone territory, offline hexes in dark grey
    for map_name in WORLD_GRID:
        px, py = positions[map_name]
        if map_name in online_maps and dynamic_by_map.get(map_name):
            map_highlights = recent_changes.get(map_name, [])
            tile = generate_single_hex(
                map_name,
                radius=HEX_RADIUS,
                return_image=True,
                highlight_list=map_highlights,
                shard=shard,
                dynamic=dynamic_by_map[map_name],
                recency_mode=recency_mode,
                structure_memory=structure_memory,
                world_bg=world_bg,
            )
        else:
            tile = generate_offline_hex(map_name, radius=HEX_RADIUS, world_bg=world_bg)

        if tile:
            world_img.alpha_composite(tile, (px + margin, py + margin))

    draw = ImageDraw.Draw(world_img)

    # Draw active border invasion arrows across shared hex borders
    for inv in (invasions or []):
        tgt = inv.get("target_hex")
        if tgt not in positions:
            continue
        tx, ty = positions[tgt][0] + margin + hex_w / 2, positions[tgt][1] + margin + hex_h / 2
        for src in inv.get("from_hexes", []):
            if src in positions:
                sx, sy = positions[src][0] + margin + hex_w / 2, positions[src][1] + margin + hex_h / 2
                _draw_invasion_arrow(draw, sx, sy, tx, ty, inv.get("attacker"))

    label_font = _load_font(40)
    number_font = _load_font(65)
    sub_font = _load_font(30)

    text_w = f"{vp_w} / {vp_target}"
    x_w = world_img.width - 30
    y_w = 30

    draw.text((x_w, y_w), "WARDENS", font=label_font, fill=COLOR_WARDEN, anchor="ra", stroke_width=3, stroke_fill="black")
    draw.text((x_w, y_w + 50), text_w, font=number_font, fill="white", anchor="ra", stroke_width=4, stroke_fill="black")
    draw.rectangle((x_w + 10, y_w, x_w + 25, y_w + 125), fill=COLOR_WARDEN, outline="black")

    text_c = f"{vp_c} / {vp_target}"
    x_c = 30
    y_c = world_img.height - 30

    draw.text((x_c, y_c - 20), text_c, font=number_font, fill="white", anchor="lb", stroke_width=4, stroke_fill="black")
    draw.text((x_c, y_c - 95), "COLONIALS", font=label_font, fill=COLOR_COLONIAL, anchor="lb", stroke_width=3, stroke_fill="black")
    draw.rectangle((x_c - 25, y_c - 135, x_c - 10, y_c), fill=COLOR_COLONIAL, outline="black")

    # shard_name = "ABLE" if shard == 1 else "CHARLIE"
    shard_name = "LIVE"

    if vp_w > vp_c:
        shard_color = COLOR_WARDEN
    elif vp_c > vp_w:
        shard_color = COLOR_COLONIAL
    else:
        shard_color = COLOR_NEUTRAL

    draw.text((30, 30), shard_name, font=number_font, fill=shard_color, anchor="la", stroke_width=4, stroke_fill="black")

    utc_now = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M UTC")
    if subtitle:
        header_sub = subtitle
    elif war_number:
        header_sub = f"WAR #{war_number} • {utc_now}"
    else:
        header_sub = utc_now
    draw.text((32, 102), header_sub, font=sub_font, fill="white", anchor="la", stroke_width=3, stroke_fill="black")

    if world_img.width > 2000:
        ratio = 2000 / world_img.width
        new_h = int(world_img.height * ratio)
        world_img = world_img.resize((2000, new_h), resample=Image.Resampling.BILINEAR)

    world_img = _append_legend_bar(world_img, recency_mode=recency_mode)

    if output_filename:
        filename = output_filename if os.path.isabs(output_filename) else os.path.join(BASE_DIR, output_filename)
    else:
        # suffix = "-3" if shard == 3 else ""
        # filename = os.path.join(BASE_DIR, f"world_map_hex{suffix}.png")
        filename = os.path.join(BASE_DIR, "world_map_hex.png")

    tmp_path = f"{filename}.tmp"
    world_img.save(tmp_path, "PNG")
    os.replace(tmp_path, filename)
    logger.info("Map generated and saved as %s", filename)

    if save_frame:
        _save_timelapse_frame(world_img)

    return filename


# Local testing
if __name__ == "__main__":
    generate_world_map(16, 16)
