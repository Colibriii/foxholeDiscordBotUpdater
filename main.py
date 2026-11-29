import asyncio
import datetime
import io
import json
import os
import unicodedata
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from bot_logger import get_logger
import foxhole_client
import geminiGenerator
import mapGenerator
import staticManager

# Config. Make sure to have a correct discord bot token in .env
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
DAILY_RECAP_HOUR_EUW = int(os.getenv("DAILY_RECAP_HOUR_EUW", "9"))  # 09:00 AM EUW (CET/CEST)

logger = get_logger("main")


def get_euw_now():
    """Return current time in EUW (Europe/Paris CET/CEST) without requiring tzdata on Windows."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Europe/Paris"))
    except Exception:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        year = now_utc.year
        # Last Sunday of March 01:00 UTC -> Last Sunday of October 01:00 UTC is CEST (UTC+2)
        mar_31 = datetime.datetime(year, 3, 31, 1, 0, tzinfo=datetime.timezone.utc)
        dst_start = mar_31 - datetime.timedelta(days=(mar_31.weekday() + 1) % 7)
        oct_31 = datetime.datetime(year, 10, 31, 1, 0, tzinfo=datetime.timezone.utc)
        dst_end = oct_31 - datetime.timedelta(days=(oct_31.weekday() + 1) % 7)
        offset = datetime.timedelta(hours=2 if dst_start <= now_utc < dst_end else 1)
        return now_utc.astimezone(datetime.timezone(offset))

# Base directory & files
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CHANNELS_FILE = os.path.join(BASE_DIR, "channels.json")
LATEST_REPORTS_FILE = os.path.join(BASE_DIR, "latest_reports.json")
PFP_FILE = os.path.join(BASE_DIR, "pfp.jpg")
DEV_SERVER_ID = 1469077454546276571
OWNER_ID = 485452483041165342
MAX_CHANNEL_FAILURES = 5
LANE_CASUALTY_ALERT_THRESHOLD = 1500
BOT_START_TIME = datetime.datetime.now(datetime.timezone.utc)

DEFAULT_CHANNEL_CONFIG = {
    "schedule": "hourly",  # "hourly" | "daily" | "both" | "none" (watch-only)
    "style": "roast",      # "roast" | "serious"
    "language": "EN",      # "EN" | "FR" | "ES" | "DE" | "RU"
    "alerts": True,        # Breaking alerts for Nukes / VPs / MPFs / War start-end
    "watched_hexes": {},   # {raw_map_name: {"threshold": 1500, "role_id": None}}
    "fail_count": 0,       # Consecutive permanent delivery failures (auto-pruned at MAX_CHANNEL_FAILURES)
}

UI_STRINGS = {
    "EN": {
        "hourly_title": "📡 WAR REPORT OF THE LAST HOUR",
        "daily_title": "🗞️ DAILY WAR CHRONICLE (24H)",
        "resistance_title": "🏳️ RESISTANCE PHASE",
        "score": "🏆 SCORE",
        "score_24h": "🏆 SCORE (24h change)",
        "objective": "Objective",
        "cas_1h": "☠️ CASUALTIES (Last hour)",
        "cas_24h": "☠️ CASUALTIES (24h)",
        "cas_total": "Total war casualties",
        "war_totals": "🌍 WAR TOTALS",
        "hottest_1h": "🩸 Hottest Fronts (1h)",
        "bloodiest_24h": "🩸 Bloodiest Hexes (Last 24h)",
        "grinder": "🏆 Grinder of the Day",
        "invasions": "⚔️ Active Border Invasions",
    },
    "FR": {
        "hourly_title": "📡 RAPPORT DE GUERRE DE LA DERNIÈRE HEURE",
        "daily_title": "🗞️ CHRONIQUE QUOTIDIENNE DE LA GUERRE (24H)",
        "resistance_title": "🏳️ PHASE DE RÉSISTANCE",
        "score": "🏆 SCORE",
        "score_24h": "🏆 SCORE (évolution 24h)",
        "objective": "Objectif",
        "cas_1h": "☠️ PERTES (Dernière heure)",
        "cas_24h": "☠️ PERTES (24h)",
        "cas_total": "Pertes totales de la guerre",
        "war_totals": "🌍 BILAN GLOBAL",
        "hottest_1h": "🩸 Fronts les plus chauds (1h)",
        "bloodiest_24h": "🩸 Hex les plus sanglants (24h)",
        "grinder": "🏆 Boucherie du jour",
        "invasions": "⚔️ Invasions frontalières actives",
    },
    "ES": {
        "hourly_title": "📡 INFORME DE GUERRA DE LA ÚLTIMA HORA",
        "daily_title": "🗞️ CRÓNICA DIARIA DE GUERRA (24H)",
        "resistance_title": "🏳️ FASE DE RESISTENCIA",
        "score": "🏆 PUNTUACIÓN",
        "score_24h": "🏆 PUNTUACIÓN (cambio 24h)",
        "objective": "Objetivo",
        "cas_1h": "☠️ BAJAS (Última hora)",
        "cas_24h": "☠️ BAJAS (24h)",
        "cas_total": "Bajas totales de la guerra",
        "war_totals": "🌍 TOTALES DE GUERRA",
        "hottest_1h": "🩸 Frentes más calientes (1h)",
        "bloodiest_24h": "🩸 Sectores más sangrientos (24h)",
        "grinder": "🏆 Carnicería del día",
        "invasions": "⚔️ Invasiones fronterizas activas",
    },
    "DE": {
        "hourly_title": "📡 KRIEGSBERICHT DER LETZTEN STUNDE",
        "daily_title": "🗞️ TÄGLICHE KRIEGSCHRONIK (24H)",
        "resistance_title": "🏳️ WIDERSTANDSPHASE",
        "score": "🏆 PUNKTESTAND",
        "score_24h": "🏆 PUNKTESTAND (24h-Trend)",
        "objective": "Ziel",
        "cas_1h": "☠️ VERLUSTE (Letzte Stunde)",
        "cas_24h": "☠️ VERLUSTE (24h)",
        "cas_total": "Gesamtverluste im Krieg",
        "war_totals": "🌍 KRIEGSBILANZ",
        "hottest_1h": "🩸 Heißeste Fronten (1h)",
        "bloodiest_24h": "🩸 Blutigste Sektoren (24h)",
        "grinder": "🏆 Fleischwolf des Tages",
        "invasions": "⚔️ Aktive Grenzinvasionen",
    },
    "RU": {
        "hourly_title": "📡 ВОЕННАЯ СВОДКА ЗА ПОСЛЕДНИЙ ЧАС",
        "daily_title": "🗞️ ЕЖЕДНЕВНАЯ ВОЕННАЯ ХРОНИКА (24Ч)",
        "resistance_title": "🏳️ ФАЗА СОПРОТИВЛЕНИЯ",
        "score": "🏆 СЧЁТ",
        "score_24h": "🏆 СЧЁТ (за 24ч)",
        "objective": "Цель",
        "cas_1h": "☠️ ПОТЕРИ (за час)",
        "cas_24h": "☠️ ПОТЕРИ (за 24ч)",
        "cas_total": "Всего потерь в войне",
        "war_totals": "🌍 ИТОГИ ВОЙНЫ",
        "hottest_1h": "🩸 Самые горячие фронты (1ч)",
        "bloodiest_24h": "🩸 Самые кровавые гексы (24ч)",
        "grinder": "🏆 Мясорубка дня",
        "invasions": "⚔️ Активные вторжения",
    },
}


def _ui(lang):
    return UI_STRINGS.get((lang or "EN").upper(), UI_STRINGS["EN"])

# Declaration of intents (must also be enabled in the Discord Developer Portal)
intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents, owner_id=OWNER_ID)
bot._initialized = False

# In-memory cache of latest embeds (persisted to latest_reports.json across restarts)
# Shard 1 = LIVE (formerly ABLE); Shard 3 = CHARLIE (commented out)
latest_reports = {
    "hourly": {},  # style -> {"embed": dict, "files": [path, ...]}
    "daily": {},   # style -> {"embed": dict, "files": [path, ...]}
}


def _atomic_write_json(file_path, payload):
    tmp_path = f"{file_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, file_path)


def _format_number(value):
    return f"{int(value):,}".replace(",", " ")


def _footer_icon_url():
    return "attachment://pfp.jpg" if os.path.exists(PFP_FILE) else None


############################################
# Management of subscribed channels (backward compatible with legacy ID list)


def get_channels_file(shard=1):
    # suffix = "" if shard == 1 else f"-{shard}"
    # return os.path.join(BASE_DIR, f"channels{suffix}.json")
    return CHANNELS_FILE


def _normalize_watched_hexes(raw_watched):
    """Normalize watched_hexes into {map_name: {'threshold': int, 'role_id': Optional[int]}}."""
    result = {}
    if isinstance(raw_watched, list):
        for m in raw_watched:
            result[str(m)] = {"threshold": LANE_CASUALTY_ALERT_THRESHOLD, "role_id": None}
    elif isinstance(raw_watched, dict):
        for m, info in raw_watched.items():
            if isinstance(info, dict):
                result[str(m)] = {
                    "threshold": int(info.get("threshold", LANE_CASUALTY_ALERT_THRESHOLD)),
                    "role_id": info.get("role_id"),
                }
            else:
                result[str(m)] = {"threshold": LANE_CASUALTY_ALERT_THRESHOLD, "role_id": None}
    return result


def load_channel_configs(shard=1):
    """
    Return dict[str(channel_id), config].
    Automatically upgrades legacy list format [id1, id2, ...] and legacy watched_hexes lists.
    """
    file_path = get_channels_file(shard)
    if not os.path.exists(file_path):
        return {}

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Error reading %s: %s", file_path, e)
        return {}

    if isinstance(raw, list):
        return {
            str(cid): {**DEFAULT_CHANNEL_CONFIG, "watched_hexes": {}}
            for cid in raw
        }

    if isinstance(raw, dict):
        normalized = {}
        for cid, cfg in raw.items():
            merged = dict(DEFAULT_CHANNEL_CONFIG)
            merged["watched_hexes"] = {}
            if isinstance(cfg, dict):
                merged.update(cfg)
                merged["watched_hexes"] = _normalize_watched_hexes(cfg.get("watched_hexes"))
                lang = str(merged.get("language", "EN")).upper()
                merged["language"] = lang if lang in geminiGenerator.SUPPORTED_LANGUAGES else "EN"
            normalized[str(cid)] = merged
        return normalized

    return {}


def save_channel_configs(configs, shard=1):
    _atomic_write_json(get_channels_file(shard), configs)


def set_channel_config(channel_id, schedule="hourly", style="roast", alerts=True, language="EN", shard=1):
    configs = load_channel_configs(shard)
    key = str(channel_id)
    existing = configs.get(key)
    existed = existing is not None
    watched = _normalize_watched_hexes(existing.get("watched_hexes")) if existing else {}
    lang_code = str(language or "EN").upper()
    if lang_code not in geminiGenerator.SUPPORTED_LANGUAGES:
        lang_code = "EN"
    configs[key] = {
        "schedule": schedule,
        "style": style,
        "language": lang_code,
        "alerts": bool(alerts),
        "watched_hexes": watched,
        "fail_count": 0,
    }
    save_channel_configs(configs, shard)
    return not existed


def add_watched_hex(channel_id, map_name, threshold=LANE_CASUALTY_ALERT_THRESHOLD, role_id=None, shard=1):
    configs = load_channel_configs(shard)
    key = str(channel_id)
    if key not in configs:
        cfg = dict(DEFAULT_CHANNEL_CONFIG)
        cfg["schedule"] = "none"  # Watch-only channel unless /set_display is also used
        cfg["alerts"] = False
        cfg["watched_hexes"] = {}
        configs[key] = cfg
    watched = _normalize_watched_hexes(configs[key].get("watched_hexes"))
    existed = map_name in watched
    watched[map_name] = {
        "threshold": max(100, int(threshold)),
        "role_id": int(role_id) if role_id else None,
    }
    configs[key]["watched_hexes"] = watched
    save_channel_configs(configs, shard)
    return not existed


def remove_watched_hex(channel_id, map_name=None, shard=1):
    """Remove a specific hex (or all watched hexes if map_name is None)."""
    configs = load_channel_configs(shard)
    key = str(channel_id)
    if key not in configs:
        return False
    watched = _normalize_watched_hexes(configs[key].get("watched_hexes"))
    if map_name is None:
        if not watched:
            return False
        watched = {}
    elif map_name in watched:
        del watched[map_name]
    else:
        return False

    configs[key]["watched_hexes"] = watched
    # Clean up watch-only entries with no remaining watches
    if configs[key].get("schedule") == "none" and not configs[key].get("alerts") and not watched:
        del configs[key]
    save_channel_configs(configs, shard)
    return True


def record_channel_delivery(channel_id, success, permanent_error=False, shard=1):
    """
    Track consecutive permanent delivery failures (NotFound/Forbidden) per channel.
    Automatically prunes dead channels once fail_count reaches MAX_CHANNEL_FAILURES.
    """
    configs = load_channel_configs(shard)
    key = str(channel_id)
    if key not in configs:
        return False

    if success:
        if configs[key].get("fail_count", 0) != 0:
            configs[key]["fail_count"] = 0
            save_channel_configs(configs, shard)
        return False

    if permanent_error:
        fails = configs[key].get("fail_count", 0) + 1
        if fails >= MAX_CHANNEL_FAILURES:
            del configs[key]
            save_channel_configs(configs, shard)
            logger.warning("Auto-pruned dead channel %s after %d consecutive permanent failures.", channel_id, fails)
            return True
        configs[key]["fail_count"] = fails
        save_channel_configs(configs, shard)
    return False


def remove_channel(channel_id, shard=1):
    configs = load_channel_configs(shard)
    key = str(channel_id)
    if key in configs:
        del configs[key]
        save_channel_configs(configs, shard)
        return True
    return False


############################################
# Persisting latest /report embeds across restarts


def load_latest_reports():
    global latest_reports
    if not os.path.exists(LATEST_REPORTS_FILE):
        return
    try:
        with open(LATEST_REPORTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            latest_reports["hourly"] = data.get("hourly", {})
            latest_reports["daily"] = data.get("daily", {})
            logger.info("Loaded persisted reports from %s.", LATEST_REPORTS_FILE)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Could not load %s: %s", LATEST_REPORTS_FILE, e)


def save_latest_reports():
    try:
        _atomic_write_json(LATEST_REPORTS_FILE, latest_reports)
    except OSError as e:
        logger.warning("Could not save %s: %s", LATEST_REPORTS_FILE, e)


load_latest_reports()


############################################
# Helper for safe Discord channel delivery


async def _get_or_fetch_channel(channel_id, shard=1):
    channel = bot.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(channel_id))
        except (discord.NotFound, discord.Forbidden) as e:
            logger.warning("Permanent access error on channel %s: %s", channel_id, e)
            record_channel_delivery(channel_id, success=False, permanent_error=True, shard=shard)
            return None
        except discord.HTTPException as e:
            logger.warning("Transient HTTP error fetching channel %s: %s", channel_id, e)
            return None
    return channel


async def _send_embed_with_files(channel, embed, file_paths, shard=1, view=None, content=None, allowed_mentions=None):
    files = [discord.File(p) for p in file_paths if p and os.path.exists(p)]
    kwargs = {"embed": embed}
    if files:
        kwargs["files"] = files
    if view is not None:
        kwargs["view"] = view
    if content:
        kwargs["content"] = content
    if allowed_mentions is not None:
        kwargs["allowed_mentions"] = allowed_mentions
    try:
        await channel.send(**kwargs)
        record_channel_delivery(channel.id, success=True, shard=shard)
        return True
    except (discord.NotFound, discord.Forbidden) as e:
        logger.warning("Permanent send error on channel %s: %s", channel.id, e)
        record_channel_delivery(channel.id, success=False, permanent_error=True, shard=shard)
        return False
    except Exception as e:
        logger.error("Error sending to %s: %s", channel.id, e)
        return False


def _embed_color_for_score(vp_w, vp_c):
    if vp_w > vp_c:
        return 0x2C558F
    if vp_c > vp_w:
        return 0x516C4B
    return 0x2F3136


############################################
# Breaking News Alert Builder


def _build_breaking_alert_embed(breaking_events, war_number=None):
    if not breaking_events:
        return None

    has_nuke = any(e.get("type") == "nuke" for e in breaking_events)
    has_war_change = any(e.get("type") in ("new_war", "war_ended", "war_active") for e in breaking_events)

    if has_nuke:
        title = "☢️ BREAKING NEWS: NUCLEAR STRIKE DETECTED!"
        color = 0xE74C3C
    elif has_war_change:
        title = "🎺 BREAKING NEWS: WAR STATUS CHANGE!"
        color = 0xF1C40F
    elif any("LOGI_HUB_MPF" in e.get("tags", []) for e in breaking_events):
        title = "🏭 BREAKING NEWS: LOGISTICAL HUB (MPF) CAPTURED!"
        color = 0xD35400
    else:
        title = "🚨 BREAKING NEWS: VICTORY POINT CAPTURED!"
        color = 0xE67E22

    lines = []
    for ev in breaking_events:
        ev_type = ev.get("type")
        if ev_type == "new_war":
            lines.append(f"⚔️ **War #{ev['war_number']} has begun!** (Previous: War #{ev.get('old_war_number')}) — War state & memory reset.")
        elif ev_type == "war_ended":
            winner_name = "Wardens 🔵" if ev.get("winner") == "WARDENS" else "Colonials 🟢"
            lines.append(f"🏆 **War #{ev.get('war_number')} HAS ENDED!** Victory goes to the **{winner_name}**! Resistance phase is now active.")
        elif ev_type == "war_active":
            lines.append(f"🔥 **Resistance Phase has ended!** War #{ev.get('war_number')} is now LIVE!")
        elif ev_type == "nuke":
            lines.append(f"☢️ **{ev['summary']}**")
        else:
            lines.append(f"🚩 {ev['summary']}")

    embed = discord.Embed(
        title=title,
        description="\n".join(lines)[:4000],
        color=color,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    war_tag = f"War #{war_number} • LIVE" if war_number else "LIVE"
    embed.set_footer(text=f"Foxhole War Correspondent • Breaking Alert ({war_tag})")
    return embed


############################################
# Bot startup


@bot.event
async def on_ready():
    logger.info("Connected as %s", bot.user.name)

    if bot._initialized:
        return
    bot._initialized = True

    # Register persistent interactive report buttons so they survive bot restarts
    bot.add_view(ReportActionView())

    # Clear any old guild-scoped duplicate commands on the dev server, then sync globally
    dev_server = discord.Object(id=DEV_SERVER_ID)
    try:
        bot.tree.clear_commands(guild=dev_server)
        await bot.tree.sync(guild=dev_server)
        logger.info("Cleared guild-scoped commands on dev server to avoid duplicates.")
    except Exception as e:
        logger.warning("Dev server command clear skipped/failed: %s", e)

    try:
        synced = await bot.tree.sync()
        logger.info("%d global commands synchronised.", len(synced))
    except Exception as e:
        logger.error("Error during global synchronisation: %s", e)

    activity = discord.Activity(
        type=discord.ActivityType.watching,
        name="The vision ! /help",
    )
    await bot.change_presence(status=discord.Status.online, activity=activity)

    # Ensure static city data is downloaded and loaded into foxhole_client memory
    await bot.loop.run_in_executor(None, staticManager.load_static_data)
    await bot.loop.run_in_executor(None, foxhole_client.reload_static_data)

    if not background_generator.is_running():
        background_generator.start()


############################################
# Hourly Routine


async def routine(shard=1, check_daily=True):
    # shard_name = "ABLE" if shard == 1 else f"CHARLIE (Shard {shard})"
    # suffix = "" if shard == 1 else f"-{shard}"
    shard_name = "LIVE"
    suffix = ""

    logger.info("=" * 30)
    logger.info("Analysing the front - %s", shard_name)

    report_data = await bot.loop.run_in_executor(None, foxhole_client.update_war_state, shard)
    if not report_data:
        logger.warning("Skipping broadcast for %s: failed to fetch war state.", shard_name)
        return

    if report_data.get("war_just_reset"):
        await bot.loop.run_in_executor(None, mapGenerator.clear_timelapse_frames)
        await bot.loop.run_in_executor(None, mapGenerator.clear_war_frames)

    is_resistance = report_data.get("is_resistance", False)
    winner = report_data.get("winner", "NONE")
    momentum = report_data.get("momentum") or {}

    warden_dead_num = report_data["warden_dead"]
    colonial_dead_num = report_data["colonial_dead"]
    warden_dead = _format_number(warden_dead_num)
    colonial_dead = _format_number(colonial_dead_num)
    total_casualties = _format_number(report_data["total_casualties"])

    vp_w = report_data["vp_warden"]
    vp_c = report_data["vp_colonial"]
    vp_target = report_data["vp_target"]
    changes = report_data["recent_changes"]
    war_number = report_data.get("war_number")
    top_hexes = report_data.get("top_bloodiest_hexes", [])
    invasions = report_data.get("invasions", [])

    # Determine unique (style, language) pairs needed across hourly-subscribed channels
    channel_configs = load_channel_configs(shard)
    hourly_targets = {
        cid: cfg for cid, cfg in channel_configs.items()
        if cfg.get("schedule", "hourly") in ("hourly", "both")
    }
    needed_variants = {("roast", "EN")} | {
        (cfg.get("style", "roast"), cfg.get("language", "EN"))
        for cfg in hourly_targets.values()
    }

    reports_by_variant = {}
    if is_resistance:
        winner_text = "Wardens 🔵" if winner == "WARDENS" else ("Colonials 🟢" if winner == "COLONIALS" else winner)
        res_msg = (
            f"🏳️ **Resistance Phase is active!** (War #{war_number} Winner: **{winner_text}**)\n"
            "Detailed event & casualty logging is paused until the next war begins."
            if war_number else
            "🏳️ **Resistance Phase is active!** Detailed logging is paused until the next war begins."
        )
        for variant in needed_variants:
            reports_by_variant[variant] = res_msg
    else:
        structured = report_data.get("structured_events", [])
        events_list = [e["summary"] for e in structured] if structured else report_data["logs"]
        events_text = "\n".join(events_list) if events_list else "No territory changes. Just maximum larp."
        logger.info("Result: %sW / %sC deaths. %d events. %d active invasions.", warden_dead, colonial_dead, len(events_list), len(invasions))

        for style, lang in sorted(needed_variants):
            logger.info("Asking GEMMA (hourly, style=%s, lang=%s)...", style, lang)
            reports_by_variant[(style, lang)] = await bot.loop.run_in_executor(
                None,
                geminiGenerator.generate_war_report,
                warden_dead,
                colonial_dead,
                events_text,
                vp_w,
                vp_c,
                vp_target,
                style,
                top_hexes,
                war_number,
                momentum,
                lang,
            )

    # Generate hourly world map (with 3-tone shading, invasion arrows, legend bar & timelapse frame)
    map_subtitle = f"RESISTANCE PHASE • WAR #{war_number}" if (is_resistance and war_number) else ("RESISTANCE PHASE" if is_resistance else None)
    map_path = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_world_map(
            vp_w,
            vp_c,
            vp_target,
            changes,
            shard=shard,
            war_number=war_number,
            subtitle=map_subtitle,
            save_frame=not is_resistance,
            recency_mode="hourly",
            invasions=invasions,
        ),
    )
    if not map_path:
        map_path = os.path.join(BASE_DIR, f"world_map_hex{suffix}.png")

    embed_color = _embed_color_for_score(vp_w, vp_c)
    war_suffix = f" (War #{war_number})" if war_number else ""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    file_list = [p for p in (map_path, PFP_FILE) if p and os.path.exists(p)]

    embeds_by_variant = {}
    for (style, lang), report_text in reports_by_variant.items():
        u = _ui(lang)
        title = (
            f"{u['resistance_title']} - {shard_name}{war_suffix}"
            if is_resistance else
            f"{u['hourly_title']} - {shard_name}{war_suffix}"
        )
        embed = discord.Embed(
            title=title,
            description=report_text,
            color=embed_color,
            timestamp=now_utc,
        )
        embed.add_field(
            name=u["score"],
            value=f"🔵 **{vp_w}** vs **{vp_c}** 🟢\n*({u['objective']} : {vp_target})*",
            inline=True,
        )
        if not is_resistance:
            embed.add_field(
                name=u["cas_1h"],
                value=f"🔵 `{warden_dead}`\n🟢 `{colonial_dead}`",
                inline=True,
            )
        embed.add_field(
            name=u["cas_total"],
            value=f"{total_casualties}",
            inline=True,
        )
        if invasions and not is_resistance:
            inv_lines = "\n".join(
                f"• **{'🔵 Wardens' if inv['attacker'] == 'WARDENS' else '🟢 Colonials'}** → **{inv['target_clean']}** "
                f"*(from {' & '.join(inv['from_cleans'])} • {_format_number(inv['total_dead'])}/h)*"
                for inv in invasions[:4]
            )
            embed.add_field(name=u["invasions"], value=inv_lines, inline=False)

        if top_hexes and not is_resistance:
            top_lines = "\n".join(
                f"• **{h['clean_name']}**: 🔵 {_format_number(h['warden'])} / 🟢 {_format_number(h['colonial'])}"
                for h in top_hexes[:3]
            )
            embed.add_field(name=u["hottest_1h"], value=top_lines, inline=False)

        style_badge = "Military Dispatch" if style == "serious" else "War Correspondent"
        embed.set_footer(text=f"Foxhole {style_badge} Bot [{lang}]", icon_url=_footer_icon_url())
        embeds_by_variant[(style, lang)] = embed
        latest_reports["hourly"][f"{style}:{lang}"] = {
            "embed": embed.to_dict(),
            "files": file_list,
        }

    save_latest_reports()
    logger.info("Hourly report generated. Broadcasting to %d channels...", len(hourly_targets))

    action_view = ReportActionView()
    for cid, cfg in hourly_targets.items():
        channel = await _get_or_fetch_channel(cid, shard=shard)
        if not channel:
            continue
        variant = (cfg.get("style", "roast"), cfg.get("language", "EN"))
        embed = embeds_by_variant.get(variant) or embeds_by_variant[("roast", "EN")]
        if await _send_embed_with_files(channel, embed, file_list, shard=shard, view=action_view):
            guild_name = getattr(channel.guild, "name", "DM") if hasattr(channel, "guild") else "DM"
            logger.info("   -> hourly sent in %s / #%s (%s/%s)", guild_name, getattr(channel, "name", cid), variant[0], variant[1])

    # Full-War Victory Timelapse GIF when a war just ended!
    victory_gif_path = None
    if report_data.get("war_just_ended"):
        if os.path.exists(map_path):
            await bot.loop.run_in_executor(
                None, mapGenerator.save_war_daily_frame, map_path, f"{get_euw_now().strftime('%Y%m%d')}_final"
            )
        victory_gif_path = await bot.loop.run_in_executor(
            None, mapGenerator.generate_full_war_timelapse_gif, war_number
        )
        if victory_gif_path and war_number is not None:
            # Update the war archive JSON with the victory timelapse GIF path
            mem_arc = foxhole_client.load_war_memory(shard)
            state_arc = foxhole_client.load_local_data(shard)
            foxhole_client.archive_war_summary(mem_arc, state_arc, winner=winner, war_gif_path=victory_gif_path)

    # Breaking News Alerts (Nukes, VP/MPF captures, War Start/End + Full-War Victory Timelapse!)
    breaking_events = report_data.get("breaking_events", [])
    if breaking_events:
        alert_embed = _build_breaking_alert_embed(breaking_events, war_number=war_number)
        alert_targets = [cid for cid, cfg in channel_configs.items() if cfg.get("alerts", True)]
        alert_files = [victory_gif_path] if (victory_gif_path and os.path.exists(victory_gif_path)) else []
        if alert_embed and alert_targets:
            logger.info("Broadcasting breaking alert (%d events) to %d channels...", len(breaking_events), len(alert_targets))
            for cid in alert_targets:
                channel = await _get_or_fetch_channel(cid, shard=shard)
                if not channel:
                    continue
                await _send_embed_with_files(channel, alert_embed, alert_files, shard=shard)

    # Regiment Lane Watchlist Alerts (per-hex alerts for captures/nukes/heavy casualties)
    if not is_resistance:
        await _dispatch_lane_alerts(report_data, channel_configs, shard=shard)

    # Update Discord status (LIVE shard)
    if shard == 1:
        if is_resistance:
            new_status = f"🏳️ Resistance Phase | 🔵{vp_w} vs 🟢{vp_c}"
        else:
            total_hourly = warden_dead_num + colonial_dead_num
            new_status = f"🔵{vp_w} vs 🟢{vp_c} | ☠️ {_format_number(total_hourly)}/h"
        await bot.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name=new_status)
        )
        logger.info("Status updated: %s", new_status)

    # Check if it's time for the Daily War Chronicle (09:00 AM EUW — quietest front hour; skipped during Resistance Phase)
    if check_daily and not is_resistance:
        now_euw = get_euw_now()
        today_euw_str = now_euw.strftime("%Y-%m-%d")
        memory = foxhole_client.load_war_memory(shard)
        if now_euw.hour == DAILY_RECAP_HOUR_EUW and memory.get("last_daily_recap_date") != today_euw_str:
            await daily_routine(shard=shard, latest_report_data=report_data)

    logger.info("End of hourly routine for %s.", shard_name)
    logger.info("=" * 30)


async def _dispatch_lane_alerts(report_data, channel_configs, shard=1):
    """Send targeted hex alerts (with optional @Role QRF pings & custom casualty thresholds) to watching channels."""
    watchers_by_hex = {}
    for cid, cfg in channel_configs.items():
        for h, wcfg in _normalize_watched_hexes(cfg.get("watched_hexes")).items():
            watchers_by_hex.setdefault(h, []).append((cid, wcfg))

    if not watchers_by_hex:
        return

    events_by_hex = {}
    for ev in report_data.get("structured_events", []):
        m = ev.get("map_name")
        if m in watchers_by_hex:
            events_by_hex.setdefault(m, []).append(ev)

    invasions_by_hex = {inv["target_hex"]: inv for inv in report_data.get("invasions", [])}
    hourly_cas = report_data.get("hex_casualties_hourly", {})
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    for map_name, target_entries in watchers_by_hex.items():
        hex_events = events_by_hex.get(map_name, [])
        invasion = invasions_by_hex.get(map_name)
        cas = hourly_cas.get(map_name, {"warden": 0, "colonial": 0, "total": 0})
        cas_total = cas.get("total", 0)

        # Determine which channels watching this hex should be alerted based on their custom threshold
        triggered_targets = [
            (cid, wcfg)
            for cid, wcfg in target_entries
            if hex_events or invasion or cas_total >= wcfg.get("threshold", LANE_CASUALTY_ALERT_THRESHOLD)
        ]
        if not triggered_targets:
            continue

        clean = foxhole_client.clean_map_name(map_name)
        lines = []
        if invasion:
            lines.append(f"⚔️ **{invasion['summary']}**")
        lines.extend(f"• {e['summary']}" for e in hex_events[:8] if e.get("type") != "invasion")
        if cas_total > 0:
            lines.append(
                f"🩸 **Hourly Casualties:** 🔵 `{_format_number(cas['warden'])}` / "
                f"🟢 `{_format_number(cas['colonial'])}` (`{_format_number(cas_total)}` total)"
            )

        embed = discord.Embed(
            title=f"{'⚔️ INVASION' if invasion else '🎯 LANE'} ALERT — {clean}",
            description="\n".join(lines)[:4000],
            color=0xE74C3C if invasion else (0xE67E22 if hex_events else 0xC0392B),
            timestamp=now_utc,
        )
        embed.set_footer(text=f"Regiment Watchlist • {clean} (LIVE)")

        tile_bytes = None
        if hex_events or invasion:
            tile = await bot.loop.run_in_executor(
                None,
                lambda mn=map_name: mapGenerator.generate_single_hex(
                    mn,
                    radius=220,
                    return_image=True,
                    highlight_list=report_data.get("recent_changes", {}).get(mn, []),
                    show_town_labels=True,
                    recency_mode="hourly",
                ),
            )
            if tile:
                buf = io.BytesIO()
                tile.save(buf, format="PNG")
                tile_bytes = buf.getvalue()
                embed.set_image(url=f"attachment://{map_name}.png")

        for cid, wcfg in triggered_targets:
            channel = await _get_or_fetch_channel(cid, shard=shard)
            if not channel:
                continue
            role_id = wcfg.get("role_id")
            ping_content = f"<@&{role_id}>" if role_id else None
            allowed = discord.AllowedMentions(roles=True) if role_id else discord.AllowedMentions.none()
            try:
                if tile_bytes:
                    await channel.send(
                        content=ping_content,
                        embed=embed,
                        file=discord.File(io.BytesIO(tile_bytes), filename=f"{map_name}.png"),
                        allowed_mentions=allowed,
                    )
                else:
                    await channel.send(content=ping_content, embed=embed, allowed_mentions=allowed)
                record_channel_delivery(channel.id, success=True, shard=shard)
            except (discord.NotFound, discord.Forbidden) as e:
                logger.warning("Permanent error on watched channel %s: %s", cid, e)
                record_channel_delivery(channel.id, success=False, permanent_error=True, shard=shard)
            except Exception as e:
                logger.error("Error sending lane alert to %s: %s", cid, e)


############################################
# Daily War Chronicle Routine


async def daily_routine(shard=1, latest_report_data=None):
    logger.info("#" * 30)
    logger.info("Generating 24-HOUR DAILY WAR CHRONICLE - LIVE")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_str = get_euw_now().strftime("%Y-%m-%d")

    daily_data = await bot.loop.run_in_executor(
        None, foxhole_client.build_daily_recap_data, shard, latest_report_data
    )

    channel_configs = load_channel_configs(shard)
    daily_targets = {
        cid: cfg for cid, cfg in channel_configs.items()
        if cfg.get("schedule", "hourly") in ("daily", "both")
    }
    needed_variants = {("roast", "EN")} | {
        (cfg.get("style", "roast"), cfg.get("language", "EN"))
        for cfg in daily_targets.values()
    }

    war_number = daily_data.get("war_number")
    vp_w = daily_data["vp_warden"]
    vp_c = daily_data["vp_colonial"]
    vp_target = daily_data["vp_target"]

    # Generate 24h territory-diff map AND 24h animated timelapse GIF
    subtitle = f"24H RECAP • WAR #{war_number}" if war_number else f"24H RECAP • {today_str}"
    daily_map_path = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_world_map(
            vp_w,
            vp_c,
            vp_target,
            daily_data.get("changed_keys", {}),
            shard=shard,
            war_number=war_number,
            subtitle=subtitle,
            output_filename="world_map_daily.png",
            save_frame=False,
            recency_mode="daily",
        ),
    )
    gif_path = await bot.loop.run_in_executor(None, mapGenerator.generate_daily_timelapse_gif)

    # Save 1 snapshot per day into war_frames/ for the Full-War Victory Timelapse GIF
    if daily_map_path and os.path.exists(daily_map_path) and not daily_data.get("is_resistance"):
        await bot.loop.run_in_executor(
            None, mapGenerator.save_war_daily_frame, daily_map_path, today_str.replace("-", "")
        )

    # Attach 24h diff map, (if available) 24h timelapse GIF, and footer icon pfp.jpg
    daily_files = [p for p in (daily_map_path, gif_path, PFP_FILE) if p and os.path.exists(p)]

    chronicles_by_variant = {}
    if daily_data.get("is_resistance"):
        for variant in needed_variants:
            chronicles_by_variant[variant] = "**🗞️ Resistance Phase Continues**\nThe war has concluded and soldiers are blowing off steam in Resistance Phase while awaiting the next conflict."
    else:
        for style, lang in sorted(needed_variants):
            logger.info("Asking GEMMA (daily chronicle, style=%s, lang=%s)...", style, lang)
            chronicles_by_variant[(style, lang)] = await bot.loop.run_in_executor(
                None, geminiGenerator.generate_daily_report, daily_data, style, lang
            )

    embed_color = _embed_color_for_score(vp_w, vp_c)
    war_suffix = f" — War #{war_number}" if war_number else ""
    vp_w_delta = daily_data.get("vp_warden_delta", 0)
    vp_c_delta = daily_data.get("vp_colonial_delta", 0)

    embeds_by_variant = {}
    for (style, lang), chronicle_text in chronicles_by_variant.items():
        u = _ui(lang)
        embed = discord.Embed(
            title=f"{u['daily_title']} - LIVE{war_suffix}",
            description=chronicle_text,
            color=embed_color,
            timestamp=now_utc,
        )
        embed.add_field(
            name=u["score_24h"],
            value=f"🔵 **{vp_w}** (`{vp_w_delta:+d}`) vs **{vp_c}** (`{vp_c_delta:+d}`) 🟢\n*({u['objective']} : {vp_target})*",
            inline=True,
        )
        embed.add_field(
            name=u["cas_24h"],
            value=f"🔵 `{_format_number(daily_data['warden_dead'])}`\n🟢 `{_format_number(daily_data['colonial_dead'])}`",
            inline=True,
        )
        embed.add_field(
            name=u["war_totals"],
            value=f"☠️ `{_format_number(daily_data['total_casualties'])}`\n☢️ `{daily_data['scorched_count']}` nuked",
            inline=True,
        )

        grinder = daily_data.get("grinder_of_the_day")
        if grinder:
            embed.add_field(
                name=u["grinder"],
                value=(
                    f"**{grinder['clean_name']}** — `{_format_number(grinder['deaths_24h'])}` deaths in 24h\n"
                    f"*(Title #{grinder['grinder_days']} this war • {grinder['grinder_streak']}-day streak • "
                    f"`{_format_number(grinder['war_total_deaths'])}` total hex deaths)*"
                ),
                inline=False,
            )

        bloodiest = daily_data.get("bloodiest_hexes", [])
        if bloodiest:
            b_lines = "\n".join(
                f"**{i}. {h['clean_name']}** — 🔵 {_format_number(h['warden'])} / 🟢 {_format_number(h['colonial'])} "
                f"*(War total: {_format_number(h.get('war_total_deaths', 0))})*"
                for i, h in enumerate(bloodiest[:5], start=1)
            )
            embed.add_field(name=u["bloodiest_24h"], value=b_lines, inline=False)

        if daily_map_path and os.path.exists(daily_map_path):
            embed.set_image(url=f"attachment://{os.path.basename(daily_map_path)}")

        embed.set_footer(
            text=f"Foxhole Daily Chronicle [{lang}] • {daily_data.get('events_count', 0)} territory shifts recorded",
            icon_url=_footer_icon_url(),
        )
        embeds_by_variant[(style, lang)] = embed
        latest_reports["daily"][f"{style}:{lang}"] = {
            "embed": embed.to_dict(),
            "files": daily_files,
        }

    save_latest_reports()
    logger.info("Daily Chronicle generated. Broadcasting to %d channels...", len(daily_targets))

    action_view = ReportActionView()
    for cid, cfg in daily_targets.items():
        channel = await _get_or_fetch_channel(cid, shard=shard)
        if not channel:
            continue
        variant = (cfg.get("style", "roast"), cfg.get("language", "EN"))
        embed = embeds_by_variant.get(variant) or embeds_by_variant[("roast", "EN")]
        if await _send_embed_with_files(channel, embed, daily_files, shard=shard, view=action_view):
            guild_name = getattr(channel.guild, "name", "DM") if hasattr(channel, "guild") else "DM"
            logger.info("   -> daily sent in %s / #%s (%s/%s)", guild_name, getattr(channel, "name", cid), variant[0], variant[1])

    foxhole_client.reset_daily_log(today_str, vp_w, vp_c, shard)
    logger.info("Daily War Chronicle complete and 24h accumulator reset.")
    logger.info("#" * 30)


############################################
# Hourly Scheduler


@tasks.loop(minutes=60)
async def background_generator():
    try:
        await routine(1)  # LIVE
    except Exception as e:
        logger.exception("Unhandled error in LIVE routine: %s", e)

    # await asyncio.sleep(10)
    #
    # await routine(3) # Charlie


@background_generator.error
async def background_generator_error(error):
    logger.exception("Background generator task error: %s", error)


@background_generator.before_loop
async def before_bg():
    await bot.wait_until_ready()

    now = datetime.datetime.now()
    next_hour = now.replace(minute=0, second=0, microsecond=0) + datetime.timedelta(hours=1)
    delta = (next_hour - now).total_seconds()
    logger.info("Synchronisation: sleeping %d min until %s...", int(delta // 60), next_hour.strftime("%H:%M"))
    await asyncio.sleep(delta)


############################################
# Shared Embed Builders & Interactive Discord UI Views


async def _build_hex_payload(map_name):
    """Build (embed, discord.File | None, HexNavView) for /hex and interactive buttons."""
    hex_status = await bot.loop.run_in_executor(None, foxhole_client.get_hex_status, map_name, 1)
    tile = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_single_hex(
            map_name,
            radius=240,
            return_image=True,
            show_town_labels=True,
        ),
    )
    if not hex_status:
        return None, None, None

    w_s = hex_status["warden_structures"]
    c_s = hex_status["colonial_structures"]
    embed = discord.Embed(
        title=f"🗺️ HEX INTEL — {hex_status['clean_name']} (LIVE)",
        color=_embed_color_for_score(w_s, c_s),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.add_field(
        name="🏰 Structures",
        value=f"🔵 Wardens: **{w_s}**\n🟢 Colonials: **{c_s}**\n⚪ Neutral: **{hex_status['neutral_structures']}** | ☢️ **{hex_status['scorched_structures']}**",
        inline=True,
    )
    tot = hex_status["casualties_total"]
    d24 = hex_status["casualties_24h"]
    total_hex_deaths = tot.get("warden", 0) + tot.get("colonial", 0)
    grinder_line = (
        f"\n🏆 Grinder of the Day: **{hex_status['grinder_days']}x**"
        + (f" ({hex_status['grinder_streak']}-day streak)" if hex_status.get("grinder_streak", 0) > 1 else "")
        if hex_status.get("grinder_days", 0) > 0
        else ""
    )
    embed.add_field(
        name="☠️ Casualties (War / 24h)",
        value=(
            f"🔵 `{_format_number(tot.get('warden', 0))}` (`+{_format_number(d24.get('warden', 0))}`)\n"
            f"🟢 `{_format_number(tot.get('colonial', 0))}` (`+{_format_number(d24.get('colonial', 0))}`)\n"
            f"Total: `{_format_number(total_hex_deaths)}`{grinder_line}"
        ),
        inline=True,
    )

    town_lines = []
    for t in hex_status["towns"][:12]:
        icon = "☢️" if t["is_scorched"] else ("🔵" if t["team"] == "WARDENS" else ("🟢" if t["team"] == "COLONIALS" else "⚪"))
        tier_str = f" `[{t['tier']}]`" if t.get("tier") else ""
        badges = ""
        if t["is_vp"]:
            badges += " ⭐"
        if t.get("has_mpf"):
            badges += " 🏭"
        elif t.get("is_frontline_refinery"):
            badges += " ⛽🔥"
        elif t.get("has_refinery"):
            badges += " ⛽"
        if t.get("has_seaport"):
            badges += " ⚓"
        held = f" *(held {t['held_str']})*" if t["held_str"] and not t["is_scorched"] else ""
        flips = f" • {t['flips']} flips" if t["flips"] > 0 else ""
        town_lines.append(f"{icon} **{t['name']}**{tier_str}{badges}{held}{flips}")

    if town_lines:
        embed.add_field(name="📍 Key Towns & Relics", value="\n".join(town_lines)[:1024], inline=False)

    dfile = None
    if tile:
        buf = io.BytesIO()
        tile.save(buf, format="PNG")
        buf.seek(0)
        filename = f"{map_name}.png"
        embed.set_image(url=f"attachment://{filename}")
        dfile = discord.File(buf, filename=filename)

    return embed, dfile, HexNavView(map_name)


async def _build_stats_embed():
    stats = await bot.loop.run_in_executor(None, foxhole_client.get_war_stats_summary, 1)
    war_title = f"War #{stats['war_number']}" if stats.get("war_number") else "LIVE War"
    day_str = f"Day {stats['war_days']:.1f}" if stats.get("war_days") is not None else "Active"
    status_str = f"Resistance Phase (Winner: {stats['winner']})" if stats["is_resistance"] else f"Ongoing ({day_str})"

    embed = discord.Embed(
        title=f"📊 FOXHOLE WAR DASHBOARD — {war_title}",
        description=f"**Status:** {status_str}",
        color=_embed_color_for_score(stats["vp_warden"], stats["vp_colonial"]),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.add_field(
        name="🏆 Victory Points",
        value=f"🔵 **{stats['vp_warden']}** vs **{stats['vp_colonial']}** 🟢\n☢️ Nuked sites: **{stats['scorched_count']}**",
        inline=True,
    )
    embed.add_field(
        name="☠️ Total War Casualties",
        value=(
            f"🔵 `{_format_number(stats['total_warden_casualties'])}`\n"
            f"🟢 `{_format_number(stats['total_colonial_casualties'])}`\n"
            f"Total: `{_format_number(stats['total_casualties'])}`"
        ),
        inline=True,
    )
    embed.add_field(
        name="📅 Last 24h Activity",
        value=(
            f"🔵 `+{_format_number(stats['daily_warden_dead'])}`\n"
            f"🟢 `+{_format_number(stats['daily_colonial_dead'])}`\n"
            f"Events: **{stats['daily_events_count']}**"
        ),
        inline=True,
    )

    if stats["bloodiest_24h"]:
        b24 = "\n".join(
            f"**{i}. {h['clean_name']}** — 🔵 {_format_number(h['warden'])} / 🟢 {_format_number(h['colonial'])}"
            for i, h in enumerate(stats["bloodiest_24h"], start=1)
        )
        embed.add_field(name="🩸 Bloodiest Hexes (Last 24h)", value=b24, inline=False)
    elif stats["bloodiest_war"]:
        bwar = "\n".join(
            f"**{i}. {h['clean_name']}** — {_format_number(h['total'])} total"
            for i, h in enumerate(stats["bloodiest_war"], start=1)
        )
        embed.add_field(name="🩸 Bloodiest Hexes (War Total)", value=bwar, inline=False)

    if stats.get("top_grinders"):
        gr = "\n".join(
            f"**{i}. {g['clean_name']}** — **{g['grinder_days']}** day(s) 🏆 "
            f"(`{_format_number(g['total_deaths'])}` total war deaths)"
            for i, g in enumerate(stats["top_grinders"], start=1)
        )
        embed.add_field(name="🏆 Most Days as Grinder of the Day", value=gr, inline=False)

    if stats["hotspots"]:
        hs = "\n".join(
            f"• **{e['location']}** — `{e['flip_count']}` flips"
            for e in stats["hotspots"]
        )
        embed.add_field(name="🔥 Most Contested Towns", value=hs, inline=False)

    embed.set_footer(text="Foxhole War Correspondent Bot • LIVE")
    return embed


async def _build_graph_payload():
    memory = await bot.loop.run_in_executor(None, foxhole_client.load_war_memory, 1)
    history = memory.get("hourly_history", [])
    war_num = memory.get("war_number")

    chart = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_war_graph(history, war_number=war_num),
    )
    buf = io.BytesIO()
    chart.save(buf, format="PNG")
    buf.seek(0)

    vp_w = history[-1]["vp_w"] if history else 0
    vp_c = history[-1]["vp_c"] if history else 0
    momentum = foxhole_client.compute_momentum_context(memory, vp_w, vp_c)

    desc_lines = momentum.get("notes") or ["Collecting hourly war trend data..."]
    embed = discord.Embed(
        title=f"📈 72-HOUR WAR TREND — {'War #' + str(war_num) if war_num else 'LIVE'}",
        description="\n".join(f"• {n}" for n in desc_lines),
        color=_embed_color_for_score(vp_w, vp_c),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_image(url="attachment://war_trend_72h.png")
    embed.set_footer(text=f"Based on {len(history)} hourly scan(s)")
    return embed, discord.File(buf, filename="war_trend_72h.png")


class _NeighborHexButton(discord.ui.Button):
    def __init__(self, target_map):
        super().__init__(
            label=foxhole_client.clean_map_name(target_map)[:80],
            style=discord.ButtonStyle.secondary,
            emoji="🧭",
        )
        self.target_map = target_map

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        embed, dfile, nav_view = await _build_hex_payload(self.target_map)
        if not embed:
            await interaction.followup.send(f"⚠️ Could not load **{self.label}**.", ephemeral=True)
            return
        if dfile:
            await interaction.edit_original_response(embed=embed, attachments=[dfile], view=nav_view)
        else:
            await interaction.edit_original_response(embed=embed, attachments=[], view=nav_view)


class HexNavView(discord.ui.View):
    """Interactive neighbor buttons allowing players to navigate across adjacent hexes."""

    def __init__(self, map_name):
        super().__init__(timeout=300)
        for neighbor in foxhole_client.get_hex_neighbors(map_name)[:6]:
            self.add_item(_NeighborHexButton(neighbor))


class ReportActionView(discord.ui.View):
    """Persistent quick-action buttons attached to Hourly & Daily reports."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Zoom Hottest Hex", emoji="🩸", style=discord.ButtonStyle.danger, custom_id="foxhole:hottest_hex")
    async def hottest_hex_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        memory = await bot.loop.run_in_executor(None, foxhole_client.load_war_memory, 1)
        daily_hexes = memory.get("daily_log", {}).get("hex_casualties", {})
        target = None
        if daily_hexes:
            target = max(daily_hexes.items(), key=lambda kv: kv[1].get("warden", 0) + kv[1].get("colonial", 0))[0]
        else:
            state = foxhole_client.load_local_data(1)
            if state:
                target = max(state.items(), key=lambda kv: kv[1].get("casualties", {}).get("warden", 0) + kv[1].get("casualties", {}).get("colonial", 0))[0]

        if not target:
            await interaction.followup.send("⏳ No hex casualty data available yet.", ephemeral=True)
            return

        embed, dfile, nav_view = await _build_hex_payload(target)
        if not embed:
            await interaction.followup.send("⚠️ Could not load hottest hex.", ephemeral=True)
            return
        if dfile:
            await interaction.followup.send(embed=embed, file=dfile, view=nav_view, ephemeral=True)
        else:
            await interaction.followup.send(embed=embed, view=nav_view, ephemeral=True)

    @discord.ui.button(label="72h Trend", emoji="📈", style=discord.ButtonStyle.primary, custom_id="foxhole:trend_graph")
    async def trend_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        embed, dfile = await _build_graph_payload()
        await interaction.followup.send(embed=embed, file=dfile, ephemeral=True)

    @discord.ui.button(label="War Stats", emoji="📊", style=discord.ButtonStyle.secondary, custom_id="foxhole:war_stats")
    async def stats_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = await _build_stats_embed()
        await interaction.response.send_message(embed=embed, ephemeral=True)


############################################
# SLASH COMMANDS


@bot.tree.command(name="report", description="Display the latest hourly or daily Foxhole LIVE war report.")
@app_commands.describe(
    period="Show the latest hourly report or the 24h Daily Chronicle.",
    style="Optional style override (roast or serious).",
    language="Optional language override (EN, FR, ES, DE, RU).",
)
async def rapport(
    interaction: discord.Interaction,
    period: Literal["hourly", "daily"] = "hourly",
    style: Optional[Literal["roast", "serious"]] = None,
    language: Optional[Literal["EN", "FR", "ES", "DE", "RU"]] = None,
):
    configs = load_channel_configs(1)
    channel_cfg = configs.get(str(interaction.channel_id), DEFAULT_CHANNEL_CONFIG)
    chosen_style = style or channel_cfg.get("style", "roast")
    chosen_lang = (language or channel_cfg.get("language", "EN")).upper()

    bucket = latest_reports.get(period, {})
    entry = (
        bucket.get(f"{chosen_style}:{chosen_lang}")
        or bucket.get(f"{chosen_style}:EN")
        or bucket.get(chosen_style)
        or bucket.get("roast:EN")
        or bucket.get("roast")
        or next(iter(bucket.values()), None)
    )

    if not entry:
        label = "Daily Chronicle" if period == "daily" else "Hourly Report"
        await interaction.response.send_message(
            f"⏳ The latest **{label}** for LIVE is not generated yet. Please wait for the next cycle.",
            ephemeral=True,
        )
        return

    embed = discord.Embed.from_dict(entry["embed"])
    files = [discord.File(p) for p in entry.get("files", []) if p and os.path.exists(p)]
    view = ReportActionView()
    if files:
        await interaction.response.send_message(embed=embed, files=files, view=view)
    else:
        await interaction.response.send_message(embed=embed, view=view)


@bot.tree.command(name="set_display", description="Configure automatic Foxhole LIVE updates on this channel.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    schedule="How often to post updates: hourly, daily (24h chronicle), or both.",
    style="Writing style: roast (classic Foxhole humor) or serious (military dispatch).",
    language="Report language: EN, FR, ES, DE, or RU.",
    alerts="Send instant breaking alerts on Nukes, VP/MPF captures, and War Start/End.",
)
async def set_display(
    interaction: discord.Interaction,
    schedule: Literal["hourly", "daily", "both"] = "hourly",
    style: Literal["roast", "serious"] = "roast",
    language: Literal["EN", "FR", "ES", "DE", "RU"] = "EN",
    alerts: bool = True,
):
    is_new = set_channel_config(
        interaction.channel_id,
        schedule=schedule,
        style=style,
        alerts=alerts,
        language=language,
        shard=1,
    )
    action = "subscribed" if is_new else "updated"
    alerts_str = "ON (Nukes, VP/MPF captures, War Start/End)" if alerts else "OFF"
    lang_name = geminiGenerator.SUPPORTED_LANGUAGES.get(language, language)
    await interaction.response.send_message(
        f"✅ Channel <#{interaction.channel_id}> {action} for **LIVE**:\n"
        f"• **Schedule**: `{schedule}` (Daily posts at {DAILY_RECAP_HOUR_EUW:02d}:00 EUW / CET-CEST)\n"
        f"• **Style**: `{style}` | **Language**: `{language}` ({lang_name})\n"
        f"• **Breaking Alerts**: `{alerts_str}`"
    )


@bot.tree.command(name="remove_display", description="Disable automatic updates from this channel.")
@app_commands.default_permissions(administrator=True)
async def remove_display(interaction: discord.Interaction):
    removed = remove_channel(interaction.channel_id, shard=1)
    if removed:
        await interaction.response.send_message(
            f"🚫 This channel (<#{interaction.channel_id}>) has been removed from automatic **LIVE** updates."
        )
    else:
        await interaction.response.send_message(
            "⚠️ Error: This channel was not subscribed to **LIVE**.",
            ephemeral=True,
        )


def _strip_accents(text):
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    ).lower().strip()


def _resolve_hex_name(name):
    if name in foxhole_client.WORLD_GRID:
        return name
    q = _strip_accents(name)
    for m in foxhole_client.WORLD_GRID:
        clean_norm = _strip_accents(foxhole_client.clean_map_name(m))
        clean_no_the = clean_norm[4:] if clean_norm.startswith("the ") else clean_norm
        if q in (clean_norm, clean_no_the, m.lower()):
            return m
    return None


async def _hex_name_autocomplete(interaction: discord.Interaction, current: str):
    q = _strip_accents(current)
    matches = []
    for map_name in sorted(foxhole_client.WORLD_GRID.keys(), key=lambda m: _strip_accents(foxhole_client.clean_map_name(m))):
        clean = foxhole_client.clean_map_name(map_name)
        clean_norm = _strip_accents(clean)
        if not q or q in clean_norm or q in map_name.lower():
            matches.append(app_commands.Choice(name=clean, value=map_name))
        if len(matches) >= 25:
            break
    return matches


@bot.tree.command(name="hex", description="Zoom in on a specific Foxhole hex with live towns, tiers, hold times, and neighbor navigation.")
@app_commands.describe(name="Name of the hex (e.g., Deadlands, Farranac Coast).")
@app_commands.autocomplete(name=_hex_name_autocomplete)
async def hex_cmd(interaction: discord.Interaction, name: str):
    resolved = _resolve_hex_name(name)
    if not resolved:
        await interaction.response.send_message(f"❌ Unknown hex `{name}`. Try picking one from autocomplete!", ephemeral=True)
        return

    await interaction.response.defer()
    embed, dfile, nav_view = await _build_hex_payload(resolved)
    if not embed:
        await interaction.followup.send(f"⚠️ Could not retrieve data for **{foxhole_client.clean_map_name(resolved)}** right now.")
        return

    if dfile:
        await interaction.followup.send(embed=embed, file=dfile, view=nav_view)
    else:
        await interaction.followup.send(embed=embed, view=nav_view)


@bot.tree.command(name="logi", description="List every Refinery, MPF, Factory, Seaport, Depot, Garage, and Resource Field in a hex.")
@app_commands.describe(name="Hex name to inspect for logistics and resource fields.")
@app_commands.autocomplete(name=_hex_name_autocomplete)
async def logi_cmd(interaction: discord.Interaction, name: str):
    resolved = _resolve_hex_name(name)
    if not resolved:
        await interaction.response.send_message(f"❌ Unknown hex `{name}`.", ephemeral=True)
        return

    await interaction.response.defer()
    info = await bot.loop.run_in_executor(None, foxhole_client.get_hex_logi_info, resolved, 1)
    if not info:
        await interaction.followup.send(f"⚠️ Could not fetch logistics data for **{foxhole_client.clean_map_name(resolved)}**.")
        return

    embed = discord.Embed(
        title=f"🏭 LOGISTICS & RESOURCES — {info['clean_name']} (LIVE)",
        color=0x3498DB,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )

    if info["facilities"]:
        fac_lines = []
        for f in info["facilities"]:
            team_dot = "🔵" if f["team"] == "WARDENS" else ("🟢" if f["team"] == "COLONIALS" else "⚪")
            fac_lines.append(f"{f['emoji']} **{f['label']}** — {f['town']} {team_dot}")
        embed.add_field(name="🏗️ Industrial & Logi Facilities", value="\n".join(fac_lines)[:1024], inline=False)
    else:
        embed.add_field(name="🏗️ Industrial & Logi Facilities", value="None in this hex.", inline=False)

    if info["fields"]:
        grouped = {}
        for rf in info["fields"]:
            key = f"{rf['emoji']} **{rf['label']}**"
            grouped.setdefault(key, []).append(rf["town"])
        field_lines = [f"{k} (×{len(towns)}): {', '.join(towns)}" for k, towns in grouped.items()]
        embed.add_field(name="⛏️ Resource Fields", value="\n".join(field_lines)[:1024], inline=False)
    else:
        embed.add_field(name="⛏️ Resource Fields", value="No resource fields found.", inline=False)

    embed.set_footer(text=f"Foxhole Logistics Scout • {info['clean_name']}")
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="heatmap", description="Display a full-world casualty intensity heatmap (1h, 24h, or War total).")
@app_commands.describe(period="Time period for casualty intensity: 24h (default), hourly, or war.")
async def heatmap_cmd(
    interaction: discord.Interaction,
    period: Literal["24h", "hourly", "war"] = "24h",
):
    await interaction.response.defer()
    memory = await bot.loop.run_in_executor(None, foxhole_client.load_war_memory, 1)
    state = await bot.loop.run_in_executor(None, foxhole_client.load_local_data, 1)
    war_num = memory.get("war_number")
    online_maps = set(state.keys()) if state else None

    if period == "war":
        cas_map = {m: info.get("casualties", {}) for m, info in state.items()}
        label = "WAR TOTAL"
    elif period == "hourly":
        # Approximate from latest hourly history or fall back to 24h if no hourly cache
        cas_map = memory.get("daily_log", {}).get("hex_casualties", {})
        label = "RECENT FRONT"
    else:
        cas_map = memory.get("daily_log", {}).get("hex_casualties", {})
        label = "LAST 24H"

    hmap = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_heatmap(cas_map, period_label=label, war_number=war_num, online_maps=online_maps),
    )
    buf = io.BytesIO()
    hmap.save(buf, format="PNG")
    buf.seek(0)

    embed = discord.Embed(
        title=f"🔥 CASUALTY HEATMAP ({label}) — {'War #' + str(war_num) if war_num else 'LIVE'}",
        color=0xE74C3C,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_image(url="attachment://heatmap.png")
    await interaction.followup.send(embed=embed, file=discord.File(buf, filename="heatmap.png"))


@bot.tree.command(name="frontline", description="Zoom in on ONLY the active contested & frontline-bordering hexes.")
async def frontline_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    stats = await bot.loop.run_in_executor(None, foxhole_client.get_war_stats_summary, 1)
    memory = await bot.loop.run_in_executor(None, foxhole_client.load_war_memory, 1)
    state = await bot.loop.run_in_executor(None, foxhole_client.load_local_data, 1)
    daily_hex_cas = memory.get("daily_log", {}).get("hex_casualties", {})
    invasions = foxhole_client.detect_invasions(
        state,
        {m: {"warden": c.get("warden", 0), "colonial": c.get("colonial", 0), "total": c.get("warden", 0) + c.get("colonial", 0)} for m, c in daily_hex_cas.items()},
    )
    fmap = await bot.loop.run_in_executor(
        None,
        lambda: mapGenerator.generate_frontline_map(
            vp_w=stats["vp_warden"],
            vp_c=stats["vp_colonial"],
            vp_target=32,
            recent_changes=memory.get("daily_log", {}).get("changed_keys", {}),
            shard=1,
            war_number=stats.get("war_number"),
            invasions=invasions,
        ),
    )
    if not fmap:
        await interaction.followup.send("⚠️ Could not generate frontline map right now (no active frontline data).")
        return

    buf = io.BytesIO()
    fmap.save(buf, format="PNG")
    buf.seek(0)
    embed = discord.Embed(
        title=f"⚔️ ACTIVE FRONTLINE ZOOM — {'War #' + str(stats['war_number']) if stats.get('war_number') else 'LIVE'}",
        color=_embed_color_for_score(stats["vp_warden"], stats["vp_colonial"]),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_image(url="attachment://frontline.png")
    await interaction.followup.send(embed=embed, file=discord.File(buf, filename="frontline.png"))


@bot.tree.command(name="stats", description="Show live Foxhole War # dashboard, bloodiest hexes, and contested hotspots.")
async def stats_cmd(interaction: discord.Interaction):
    embed = await _build_stats_embed()
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="watch_hex", description="Subscribe this channel to instant alerts for a specific Foxhole hex (regiment lane).")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    name="Hex to watch for captures, invasions, nukes, and heavy fighting.",
    threshold="Hourly death threshold to trigger heavy fighting alerts (default: 1500).",
    role="Optional Discord role to ping (e.g. @QRF) on lane alerts.",
)
@app_commands.autocomplete(name=_hex_name_autocomplete)
async def watch_hex_cmd(
    interaction: discord.Interaction,
    name: str,
    threshold: int = LANE_CASUALTY_ALERT_THRESHOLD,
    role: Optional[discord.Role] = None,
):
    resolved = _resolve_hex_name(name)
    if not resolved:
        await interaction.response.send_message(f"❌ Unknown hex `{name}`.", ephemeral=True)
        return

    is_new = add_watched_hex(
        interaction.channel_id,
        resolved,
        threshold=threshold,
        role_id=role.id if role else None,
        shard=1,
    )
    clean = foxhole_client.clean_map_name(resolved)
    action = "now watching" if is_new else "updated watch settings for"
    role_str = f" • Role ping: {role.mention}" if role else ""
    await interaction.response.send_message(
        f"🎯 <#{interaction.channel_id}> is {action} **{clean}** "
        f"(Captures, Invasions, Nukes, or ≥`{_format_number(max(100, threshold))}` deaths/h{role_str}).",
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="unwatch_hex", description="Stop watching a specific hex (or leave blank to clear all watched hexes).")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(name="Hex to stop watching (leave empty to clear all watched hexes).")
@app_commands.autocomplete(name=_hex_name_autocomplete)
async def unwatch_hex_cmd(interaction: discord.Interaction, name: Optional[str] = None):
    if not name:
        removed = remove_watched_hex(interaction.channel_id, None, shard=1)
        if removed:
            await interaction.response.send_message(f"🚫 Cleared all hex lane watches for <#{interaction.channel_id}>.")
        else:
            await interaction.response.send_message("⚠️ This channel was not watching any hexes.", ephemeral=True)
        return

    resolved = name if name in foxhole_client.WORLD_GRID else None
    if not resolved:
        for m in foxhole_client.WORLD_GRID:
            if foxhole_client.clean_map_name(m).lower() == name.lower().strip():
                resolved = m
                break

    removed = remove_watched_hex(interaction.channel_id, resolved or name, shard=1)
    if removed:
        label = foxhole_client.clean_map_name(resolved) if resolved else name
        await interaction.response.send_message(f"🚫 <#{interaction.channel_id}> is no longer watching **{label}**.")
    else:
        await interaction.response.send_message(f"⚠️ This channel was not watching `{name}`.", ephemeral=True)


@bot.tree.command(name="graph", description="Plot the last 72 hours of Victory Points and hourly casualties.")
async def graph_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    embed, dfile = await _build_graph_payload()
    await interaction.followup.send(embed=embed, file=dfile)


@bot.tree.command(name="nukes", description="Show the current war's nuclear strike graveyard.")
async def nukes_cmd(interaction: discord.Interaction):
    data = await bot.loop.run_in_executor(None, foxhole_client.get_nuke_log, 1)
    war_num = data.get("war_number")
    log = data.get("nuke_log", [])
    scorched = data.get("scorched_count", 0)

    embed = discord.Embed(
        title=f"☢️ NUCLEAR GRAVEYARD — {'War #' + str(war_num) if war_num else 'LIVE'}",
        color=0xE74C3C if scorched > 0 else 0x2F3136,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )

    if log:
        lines = []
        for idx, entry in enumerate(log[-15:], start=1):
            ts = entry.get("ts")
            dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%d %b %H:%M UTC") if ts else "?"
            owner = "🔵 Wardens" if entry.get("former_owner") == "WARDENS" else ("🟢 Colonials" if entry.get("former_owner") == "COLONIALS" else "⚪ Neutral")
            badges = ""
            if entry.get("is_vp"):
                badges += " ⭐"
            if entry.get("has_mpf"):
                badges += " 🏭"
            held = f" *(held {entry['held_str']})*" if entry.get("held_str") else ""
            lines.append(f"**{idx}. {entry['location']}**{badges}\n   ↳ `{dt}` • Formerly {owner}{held}")
        embed.description = "\n".join(lines)[:4000]
    elif scorched > 0:
        embed.description = f"☢️ **{scorched}** scorched site(s) currently exist on the map (nuked before the bot began tracking this war)."
    else:
        embed.description = "🕊️ No nuclear strikes have been recorded yet in this war."

    embed.set_footer(text=f"Total scorched structures on map: {scorched}")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="history", description="Inspect archived summaries of past Foxhole wars.")
@app_commands.describe(war_number="War number to inspect (leave blank for the most recent archived war).")
async def history_cmd(interaction: discord.Interaction, war_number: Optional[int] = None):
    wars = await bot.loop.run_in_executor(None, foxhole_client.list_archived_wars)
    if not wars:
        await interaction.response.send_message(
            "📜 No archived wars yet! A war is archived automatically when it ends (or when a new war begins).",
            ephemeral=True,
        )
        return

    target = war_number if war_number is not None else wars[0]
    archive = await bot.loop.run_in_executor(None, foxhole_client.load_archived_war, target)
    if not archive:
        available = ", ".join(f"#{w}" for w in wars[:10])
        await interaction.response.send_message(
            f"❌ War #{target} is not archived. Available archived wars: {available}",
            ephemeral=True,
        )
        return

    winner = archive.get("winner", "NONE")
    winner_str = "🔵 Wardens" if winner == "WARDENS" else ("🟢 Colonials" if winner == "COLONIALS" else "Unfinished / Unknown")
    dur = f"{archive['duration_days']:.1f} days" if archive.get("duration_days") is not None else "Unknown"
    fvp = archive.get("final_vp", {"warden": 0, "colonial": 0})
    cas = archive.get("total_casualties", {"warden": 0, "colonial": 0, "total": 0})

    embed = discord.Embed(
        title=f"📜 WAR ARCHIVE — WAR #{archive['war_number']}",
        description=f"**Winner:** {winner_str}\n**Duration:** {dur}\n**Archived Wars:** {', '.join(f'#{w}' for w in wars[:8])}",
        color=_embed_color_for_score(fvp.get("warden", 0), fvp.get("colonial", 0)),
    )
    embed.add_field(
        name="🏆 Final Score",
        value=f"🔵 **{fvp.get('warden', 0)}** vs **{fvp.get('colonial', 0)}** 🟢\n☢️ Nuked sites: **{archive.get('scorched_count', 0)}**",
        inline=True,
    )
    embed.add_field(
        name="☠️ Total Casualties",
        value=(
            f"🔵 `{_format_number(cas.get('warden', 0))}`\n"
            f"🟢 `{_format_number(cas.get('colonial', 0))}`\n"
            f"Total: `{_format_number(cas.get('total', 0))}`"
        ),
        inline=True,
    )

    grinders = archive.get("top_grinders", [])
    if grinders:
        g_lines = "\n".join(
            f"**{i}. {g['clean_name']}** — **{g['grinder_days']}** day(s) 🏆 (`{_format_number(g['total_deaths'])}` deaths)"
            for i, g in enumerate(grinders[:3], start=1)
        )
        embed.add_field(name="🏆 Top Meatgrinder Hexes", value=g_lines, inline=False)

    hotspots = archive.get("hotspots", [])
    if hotspots:
        h_lines = "\n".join(f"• **{h['location']}** — `{h['flip_count']}` flips" for h in hotspots[:3])
        embed.add_field(name="🔥 Most Contested Towns", value=h_lines, inline=False)

    gif_path = archive.get("timelapse_gif")
    if gif_path and os.path.exists(gif_path):
        await interaction.response.send_message(embed=embed, file=discord.File(gif_path))
    else:
        await interaction.response.send_message(embed=embed)


@bot.tree.command(name="status", description="Show bot uptime, last API scan, schedule countdown, and health stats.")
async def status_cmd(interaction: discord.Interaction):
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    uptime = now_utc - BOT_START_TIME
    u_days = uptime.days
    u_hours, rem = divmod(uptime.seconds, 3600)
    u_mins = rem // 60

    memory = await bot.loop.run_in_executor(None, foxhole_client.load_war_memory, 1)
    configs = load_channel_configs(1)

    hourly_cnt = sum(1 for c in configs.values() if c.get("schedule") in ("hourly", "both"))
    daily_cnt = sum(1 for c in configs.values() if c.get("schedule") in ("daily", "both"))
    watch_cnt = sum(1 for c in configs.values() if c.get("watched_hexes"))

    last_scan_ts = memory.get("last_scan_ts")
    if last_scan_ts:
        ago_min = int(max(0, (now_utc.timestamp() - last_scan_ts) // 60))
        last_scan_str = f"{ago_min} min ago (War #{memory.get('war_number')})"
    else:
        last_scan_str = "Not scanned yet"

    now_euw = get_euw_now()
    next_daily = now_euw.replace(hour=DAILY_RECAP_HOUR_EUW, minute=0, second=0, microsecond=0)
    if next_daily <= now_euw:
        next_daily += datetime.timedelta(days=1)
    daily_delta = next_daily - now_euw
    d_hrs, d_rem = divmod(int(daily_delta.total_seconds()), 3600)
    d_mins = d_rem // 60

    hourly_frames = len(os.listdir(mapGenerator.FRAMES_DIR)) if os.path.isdir(mapGenerator.FRAMES_DIR) else 0
    war_frames = len(os.listdir(mapGenerator.WAR_FRAMES_DIR)) if os.path.isdir(mapGenerator.WAR_FRAMES_DIR) else 0

    embed = discord.Embed(
        title="🩺 BOT HEALTH & STATUS",
        color=0x2ECC71,
        timestamp=now_utc,
    )
    embed.add_field(name="⏱️ Uptime", value=f"`{u_days}d {u_hours}h {u_mins}m`", inline=True)
    embed.add_field(name="📡 Last Scan", value=last_scan_str, inline=True)
    embed.add_field(name="🗞️ Next Daily Recap", value=f"In `{d_hrs}h {d_mins}m` ({DAILY_RECAP_HOUR_EUW:02d}:00 EUW)", inline=True)
    embed.add_field(
        name="📢 Subscriptions",
        value=f"Servers: **{len(bot.guilds)}** | Hourly: **{hourly_cnt}** | Daily: **{daily_cnt}** | Lane Watches: **{watch_cnt}**",
        inline=False,
    )
    embed.add_field(
        name="🤖 AI & Media",
        value=(
            f"Models: `{' → '.join(geminiGenerator.MODELS_TO_TRY)}`\n"
            f"Timelapse Frames: `{hourly_frames}/24` (24h) • `{war_frames}` (Full War)"
        ),
        inline=False,
    )
    embed.set_footer(text=f"Loop running: {background_generator.is_running()} • Latency: {round(bot.latency * 1000)}ms")
    await interaction.response.send_message(embed=embed, ephemeral=True)


HELP_TRANSLATIONS = {
    "EN": {
        "title": "📚 Help - Foxhole War Correspondent",
        "description": (
            "I am a bot tracking the Foxhole **LIVE** war in real-time.\n"
            "I post hourly front roasts/dispatches, a 24-hour Daily War Chronicle (09:00 EUW with timelapse GIF), breaking alerts, and regiment lane watches.\n\n"
            "Developed by `.colibri` — reach out for support!\n"
            "Discord: https://discord.gg/B4hCxyfUyN\n"
            "GitHub: https://github.com/Colibriii/foxholeDiscordBotUpdater"
        ),
        "pub_name": "📢 Public Commands",
        "pub_val": (
            "**/report [hourly|daily] [style] [language]** : Latest Hourly Report or 24h Daily Chronicle.\n"
            "**/hex <name>** : Zoomed hex map, T1–T3 tiers, hold times, & clickable neighbor navigation.\n"
            "**/logi <name>** : Lists all MPFs, Refineries, Factories, Seaports, Depots, & Resource Fields.\n"
            "**/heatmap [24h|hourly|war]** : Full-world casualty intensity heatmap.\n"
            "**/frontline** : Zoomed-in map of ONLY the active frontline & invasions.\n"
            "**/stats** : Live War Dashboard (bloodiest hexes, Grinder of the Day, contested hotspots).\n"
            "**/graph** : 72-hour Victory Points & hourly casualties trend chart.\n"
            "**/nukes** : Current war's nuclear strike graveyard.\n"
            "**/history [war_number]** : Archived summaries & full-war timelapses of past wars.\n"
            "**/status** : Bot uptime, next daily countdown, and health status.\n"
            "**/help [EN|FR|ES|DE|RU]** : Displays this help message in the chosen language."
        ),
        "adm_name": "⚙️ Administration (Admin Only)",
        "adm_val": (
            "**/set_display [schedule] [style] [language] [alerts]** : Configure updates (`hourly`/`daily`/`both`, `roast`/`serious`, `EN`/`FR`/`ES`/`DE`/`RU`, breaking alerts).\n"
            "**/remove_display** : Stops all automatic updates in this channel.\n"
            "**/watch_hex <name> [threshold] [role]** / **/unwatch_hex [name]** : Regiment lane alerts with custom threshold & `@Role` QRF ping."
        ),
        "leg_name": "🗺️ Map Legend (3-Tone Shading)",
        "leg_val": (
            "🔵 **Light Blue / Green**: Stable Territory (Hourly: ≥24h | Daily: ≥3 days).\n"
            "🔷 **Medium Blue / Green**: Recent Territory (Hourly: 1h–24h | Daily: 1–3 days).\n"
            "🟦 **Dark Blue / Green**: **Fresh Capture** (Hourly: <1h | Daily: <24h).\n"
            "⚪ **Light Grey**: Neutral / Contested Zone.\n"
            "⬛ **Dark Grey**: Offline / Inactive Hex.\n"
            "⭐ **Gold Star**: Victory Point (VP) Town.\n"
            "🔴 **Red Cross / Dark Red Zone**: Nuked / Scorched Site.\n"
            "🟠 **Orange Arrow**: Active Border Invasion."
        ),
        "footer": "Developed for the Foxhole community • Powered by Google Gemma 4.",
    },
    "FR": {
        "title": "📚 Aide - Foxhole War Correspondent",
        "description": (
            "Je suis un bot qui suit la guerre Foxhole **LIVE** en temps réel.\n"
            "Je publie des rapports horaires (roast ou dispatch militaire), une Chronique Quotidienne 24h (à 09h00 EUW avec GIF timelapse), des alertes flash et le suivi des fronts de régiments.\n\n"
            "Développé par `.colibri` — n'hésitez pas à le contacter en cas de besoin !\n"
            "Discord : https://discord.gg/B4hCxyfUyN\n"
            "GitHub : https://github.com/Colibriii/foxholeDiscordBotUpdater"
        ),
        "pub_name": "📢 Commandes publiques",
        "pub_val": (
            "**/report [hourly|daily] [style] [language]** : Dernier rapport horaire ou Chronique Quotidienne 24h.\n"
            "**/hex <nom>** : Carte zoomée d'un hex, tiers T1–T3, durées de contrôle et boutons de navigation.\n"
            "**/logi <nom>** : Liste les MPF, Raffineries, Usines, Seaports, Dépôts et champs de ressources.\n"
            "**/heatmap [24h|hourly|war]** : Carte de chaleur des pertes sur tout le monde.\n"
            "**/frontline** : Zoom automatique uniquement sur la ligne de front active et les invasions.\n"
            "**/stats** : Tableau de bord de la guerre (hex les plus sanglants, Boucherie du jour, points chauds).\n"
            "**/graph** : Graphique 72h des Points de Victoire et pertes par heure.\n"
            "**/nukes** : Cimetière nucléaire de la guerre en cours.\n"
            "**/history [numéro]** : Archives des guerres passées et leurs timelapses complets.\n"
            "**/status** : Uptime du bot, compte à rebours du rapport quotidien et état du système.\n"
            "**/help [EN|FR|ES|DE|RU]** : Affiche cette aide dans la langue choisie."
        ),
        "adm_name": "⚙️ Administration (Admins uniquement)",
        "adm_val": (
            "**/set_display [schedule] [style] [language] [alerts]** : Configure ce salon (`hourly`/`daily`/`both`, `roast`/`serious`, `EN`/`FR`/`ES`/`DE`/`RU`, alertes flash).\n"
            "**/remove_display** : Désactive toutes les mises à jour automatiques dans ce salon.\n"
            "**/watch_hex <nom> [threshold] [role]** / **/unwatch_hex [nom]** : Alertes de secteur personnalisées avec seuil de pertes et ping `@Role` (QRF)."
        ),
        "leg_name": "🗺️ Légende de la carte (3 nuances)",
        "leg_val": (
            "🔵 **Bleu / Vert clair** : Territoire stable (Horaire : ≥24h | Quotidien : ≥3 jours).\n"
            "🔷 **Bleu / Vert moyen** : Territoire récent (Horaire : 1h–24h | Quotidien : 1–3 jours).\n"
            "🟦 **Bleu / Vert foncé** : **Capture fraîche** (Horaire : <1h | Quotidien : <24h).\n"
            "⚪ **Gris clair** : Zone neutre / contestée.\n"
            "⬛ **Gris foncé** : Hex hors ligne / inactif.\n"
            "⭐ **Étoile dorée** : Ville Point de Victoire (VP).\n"
            "🔴 **Croix rouge / Zone rouge sombre** : Ville rasée par une bombe nucléaire.\n"
            "🟠 **Flèche orange** : Invasion frontalière active."
        ),
        "footer": "Développé pour la communauté Foxhole • Propulsé par Google Gemma 4.",
    },
    "ES": {
        "title": "📚 Ayuda - Foxhole War Correspondent",
        "description": (
            "Soy un bot que sigue la guerra **LIVE** de Foxhole en tiempo real.\n"
            "Publico informes horarios, una Crónica Diaria de 24h (a las 09:00 EUW con GIF timelapse), alertas de última hora y vigilancia de sectores para regimientos.\n\n"
            "Desarrollado por `.colibri` — ¡contáctalo si necesitas ayuda!\n"
            "Discord: https://discord.gg/B4hCxyfUyN\n"
            "GitHub: https://github.com/Colibriii/foxholeDiscordBotUpdater"
        ),
        "pub_name": "📢 Comandos públicos",
        "pub_val": (
            "**/report [hourly|daily] [style] [language]** : Último informe horario o Crónica Diaria 24h.\n"
            "**/hex <nombre>** : Mapa ampliado de un sector, niveles T1–T3, tiempos de control y navegación vecina.\n"
            "**/logi <nombre>** : Lista todas las MPF, Refinerías, Fábricas, Puertos, Depósitos y campos de recursos.\n"
            "**/heatmap [24h|hourly|war]** : Mapa de calor de bajas en todo el mapa.\n"
            "**/frontline** : Mapa ampliado solo del frente activo e invasiones.\n"
            "**/stats** : Panel de guerra (sectores más sangrientos, Carnicería del día, zonas calientes).\n"
            "**/graph** : Gráfico de 72h de Puntos de Victoria y bajas por hora.\n"
            "**/nukes** : Cementerio nuclear de la guerra actual.\n"
            "**/history [número]** : Resúmenes archivados y timelapses completos de guerras pasadas.\n"
            "**/status** : Tiempo activo del bot, cuenta atrás diaria y estado del sistema.\n"
            "**/help [EN|FR|ES|DE|RU]** : Muestra esta ayuda en el idioma elegido."
        ),
        "adm_name": "⚙️ Administración (Solo admins)",
        "adm_val": (
            "**/set_display [schedule] [style] [language] [alerts]** : Configura actualizaciones (`hourly`/`daily`/`both`, `roast`/`serious`, `EN`/`FR`/`ES`/`DE`/`RU`, alertas).\n"
            "**/remove_display** : Detiene las actualizaciones automáticas en este canal.\n"
            "**/watch_hex <nombre> [threshold] [role]** / **/unwatch_hex [nombre]** : Alertas de sector con umbral personalizado y ping a `@Rol`."
        ),
        "leg_name": "🗺️ Leyenda del mapa (3 tonos)",
        "leg_val": (
            "🔵 **Azul / Verde claro**: Territorio estable (Horario: ≥24h | Diario: ≥3 días).\n"
            "🔷 **Azul / Verde medio**: Territorio reciente (Horario: 1h–24h | Diario: 1–3 días).\n"
            "🟦 **Azul / Verde oscuro**: **Captura reciente** (Horario: <1h | Diario: <24h).\n"
            "⚪ **Gris claro**: Zona neutral / disputada.\n"
            "⬛ **Gris oscuro**: Sector inactivo / desconectado.\n"
            "⭐ **Estrella dorada**: Ciudad de Punto de Victoria (VP).\n"
            "🔴 **Cruz roja / Zona roja oscura**: Ciudad arrasada por bomba nuclear.\n"
            "🟠 **Flecha naranja**: Invasión fronteriza activa."
        ),
        "footer": "Desarrollado para la comunidad de Foxhole • Impulsado por Google Gemma 4.",
    },
    "DE": {
        "title": "📚 Hilfe - Foxhole War Correspondent",
        "description": (
            "Ich bin ein Bot, der den Foxhole **LIVE**-Krieg in Echtzeit verfolgt.\n"
            "Ich poste stündliche Frontberichte, eine 24h-Tageschronik (09:00 EUW inkl. Zeitraffer-GIF), Eilmeldungen und Sektor-Alarme für Regimenter.\n\n"
            "Entwickelt von `.colibri` — melde dich bei Fragen!\n"
            "Discord: https://discord.gg/B4hCxyfUyN\n"
            "GitHub: https://github.com/Colibriii/foxholeDiscordBotUpdater"
        ),
        "pub_name": "📢 Öffentliche Befehle",
        "pub_val": (
            "**/report [hourly|daily] [style] [language]** : Neuester Stundenbericht oder 24h-Tageschronik.\n"
            "**/hex <Name>** : Gezoomte Sektorkarte, T1–T3 Stufen, Haltezeiten & Nachbar-Buttons.\n"
            "**/logi <Name>** : Zeigt alle MPFs, Raffinerien, Fabriken, Seehäfen, Depots & Rohstofffelder.\n"
            "**/heatmap [24h|hourly|war]** : Weltweite Verlust-Heatmap.\n"
            "**/frontline** : Gezoomte Karte nur der aktiven Frontlinie & Invasionen.\n"
            "**/stats** : Live-Kriegsdashboard (blutigste Sektoren, Fleischwolf des Tages, Hotspots).\n"
            "**/graph** : 72h-Diagramm der Siegpunkte und stündlichen Verluste.\n"
            "**/nukes** : Nuklear-Friedhof des aktuellen Krieges.\n"
            "**/history [Nummer]** : Archivierte Zusammenfassungen & Zeitraffer vergangener Kriege.\n"
            "**/status** : Bot-Laufzeit, Countdown zum Tagesbericht & Systemstatus.\n"
            "**/help [EN|FR|ES|DE|RU]** : Zeigt diese Hilfe in der gewählten Sprache."
        ),
        "adm_name": "⚙️ Administration (Nur Admins)",
        "adm_val": (
            "**/set_display [schedule] [style] [language] [alerts]** : Kanal konfigurieren (`hourly`/`daily`/`both`, `roast`/`serious`, `EN`/`FR`/`ES`/`DE`/`RU`, Eilmeldungen).\n"
            "**/remove_display** : Stoppt alle automatischen Updates in diesem Kanal.\n"
            "**/watch_hex <Name> [threshold] [role]** / **/unwatch_hex [Name]** : Sektor-Alarme mit eigenem Schwellenwert & `@Rolle` QRF-Ping."
        ),
        "leg_name": "🗺️ Kartenlegende (3 Farbstufen)",
        "leg_val": (
            "🔵 **Hellblau / Hellgrün**: Stabiles Gebiet (Stündlich: ≥24h | Täglich: ≥3 Tage).\n"
            "🔷 **Mittelblau / Mittelgrün**: Kürzlich erobert (Stündlich: 1–24h | Täglich: 1–3 Tage).\n"
            "🟦 **Dunkelblau / Dunkelgrün**: **Frische Eroberung** (Stündlich: <1h | Täglich: <24h).\n"
            "⚪ **Hellgrau**: Neutrales / umkämpftes Gebiet.\n"
            "⬛ **Dunkelgrau**: Offline / inaktiver Sektor.\n"
            "⭐ **Goldener Stern**: Siegpunkt-Stadt (VP).\n"
            "🔴 **Rotes Kreuz / Dunkelrot**: Durch Atomrakete zerstört.\n"
            "🟠 **Oranger Pfeil**: Aktive Grenzinvasion."
        ),
        "footer": "Entwickelt für die Foxhole-Community • Powered by Google Gemma 4.",
    },
    "RU": {
        "title": "📚 Помощь - Foxhole War Correspondent",
        "description": (
            "Я бот, отслеживающий войну Foxhole **LIVE** в реальном времени.\n"
            "Я публикую ежечасные сводки, ежедневную 24-часовую хронику (в 09:00 EUW с таймлапс-GIF), срочные оповещения и мониторинг гексов для полков.\n\n"
            "Разработчик: `.colibri` — обращайтесь за поддержкой!\n"
            "Discord: https://discord.gg/B4hCxyfUyN\n"
            "GitHub: https://github.com/Colibriii/foxholeDiscordBotUpdater"
        ),
        "pub_name": "📢 Общие команды",
        "pub_val": (
            "**/report [hourly|daily] [style] [language]** : Последняя часовая сводка или 24ч хроника.\n"
            "**/hex <название>** : Увеличенная карта гекса, уровни T1–T3, время удержания и кнопки соседних гексов.\n"
            "**/logi <название>** : Список всех MPF, НПЗ, фабрик, портов, складов и ресурсных полей.\n"
            "**/heatmap [24h|hourly|war]** : Тепловая карта потерь по всему миру.\n"
            "**/frontline** : Увеличенная карта только активной линии фронта и вторжений.\n"
            "**/stats** : Панель войны (самые кровавые гексы, Мясорубка дня, горячие точки).\n"
            "**/graph** : График очков победы и потерь в час за последние 72 часа.\n"
            "**/nukes** : Список всех ядерных ударов текущей войны.\n"
            "**/history [номер]** : Архивы прошлых войн и их полные таймлапсы.\n"
            "**/status** : Время работы бота, отсчёт до ежедневной хроники и состояние.\n"
            "**/help [EN|FR|ES|DE|RU]** : Показать эту справку на выбранном языке."
        ),
        "adm_name": "⚙️ Администрирование (Только админы)",
        "adm_val": (
            "**/set_display [schedule] [style] [language] [alerts]** : Настройка канала (`hourly`/`daily`/`both`, `roast`/`serious`, `EN`/`FR`/`ES`/`DE`/`RU`, срочные тревоги).\n"
            "**/remove_display** : Отключить автоматические обновления в этом канале.\n"
            "**/watch_hex <название> [threshold] [role]** / **/unwatch_hex [название]** : Оповещения по гексу со своим порогом потерь и пингом `@Роли` (QRF)."
        ),
        "leg_name": "🗺️ Легенда карты (3 оттенка)",
        "leg_val": (
            "🔵 **Светло-синий / зелёный**: Стабильная территория (Час: ≥24ч | День: ≥3 дн.).\n"
            "🔷 **Средне-синий / зелёный**: Недавний захват (Час: 1–24ч | День: 1–3 дн.).\n"
            "🟦 **Тёмно-синий / зелёный**: **Свежий захват** (Час: <1ч | День: <24ч).\n"
            "⚪ **Светло-серый**: Нейтральная / спорная зона.\n"
            "⬛ **Тёмно-серый**: Отключённый / неактивный гекс.\n"
            "⭐ **Золотая звезда**: Город Очка Победы (VP).\n"
            "🔴 **Красный крест / тёмно-красная зона**: Уничтожено ядерным ударом.\n"
            "🟠 **Оранжевая стрелка**: Активное вторжение через границу."
        ),
        "footer": "Создано для сообщества Foxhole • На базе Google Gemma 4.",
    },
}


@bot.tree.command(name="help", description="Displays the list of commands, map legend, and setup guide.")
@app_commands.describe(language="Language for the help guide (defaults to English: EN, FR, ES, DE, RU).")
async def help_cmd(
    interaction: discord.Interaction,
    language: Literal["EN", "FR", "ES", "DE", "RU"] = "EN",
):
    h = HELP_TRANSLATIONS.get(language, HELP_TRANSLATIONS["EN"])
    embed = discord.Embed(
        title=h["title"],
        description=h["description"],
        color=0xFF9900,
    )
    embed.add_field(name=h["pub_name"], value=h["pub_val"], inline=False)
    embed.add_field(name=h["adm_name"], value=h["adm_val"], inline=False)
    embed.add_field(name=h["leg_name"], value=h["leg_val"], inline=False)
    embed.set_footer(text=h["footer"])
    await interaction.response.send_message(embed=embed, ephemeral=True)


# OWNER-ONLY DEV TOOL #################################################
# Usage: !force (hourly), !force daily (24h chronicle), !force archive (archive current war snapshot)
@bot.command(name="force")
@commands.is_owner()
async def force(ctx, mode: str = "hourly"):
    # shard = 1
    # if shard not in [1, 3]:
    #     await ctx.send("❌ Shard invalid. Use `!force 1` (Able) or `!force 3` (Charlie).")
    #     return

    await ctx.send(f"🔄 Forcing **LIVE** (`{mode}`)...")
    try:
        m = mode.lower()
        if m == "daily":
            await daily_routine(1)
        elif m == "archive":
            mem = foxhole_client.load_war_memory(1)
            st = foxhole_client.load_local_data(1)
            gif = await bot.loop.run_in_executor(None, mapGenerator.generate_full_war_timelapse_gif, mem.get("war_number"))
            path = foxhole_client.archive_war_summary(mem, st, war_gif_path=gif)
            await ctx.send(f"📜 Archived war snapshot -> `{os.path.basename(path) if path else 'none'}`")
            return
        else:
            await routine(1, check_daily=False)
        await ctx.send(f"✅ Forced `{mode}` complete.")
    except Exception as e:
        logger.exception("Error in !force %s: %s", mode, e)
        await ctx.send(f"⚠️ Problem: {e}")


@force.error
async def force_error(ctx, error):
    if isinstance(error, commands.NotOwner):
        await ctx.send("⛔ This command is restricted to the bot owner.")
    else:
        logger.error("Error in !force: %s", error)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN is missing from .env!")
    logger.info("Starting Foxhole War Correspondent Bot...")
    bot.run(TOKEN)
