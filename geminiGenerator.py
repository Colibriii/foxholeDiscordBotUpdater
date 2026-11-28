from google import genai
from google.genai import types
import os
import random
import re
import time
from dotenv import load_dotenv

from bot_logger import get_logger

load_dotenv()
logger = get_logger("geminiGenerator")

# The bot will pick one personality from this list (for "roast" style)
THEMES = [
    "A bitter salty veteran who hates new players (ranks) and misses the 'old days'.",
    "A fanatical propagandist who twists every defeat into a glorious strategic victory.",
    "A conspiracy theorist who thinks the Devs (developers) are controlling the weather manually.",
    "A burned-out Logistics driver who only talks about trucks, Bmats, and traffic jams.",
    "A failed poet who describes the carnage using overly complex metaphors.",
    "A gambling addict who treats the war like a horse race.",
    "A hyper-excited sports commentator shouting about every small push.",
    "A complete nihilist who doesn't care who wins because 'the nukes are coming anyway'.",
    "A salty Reddit user who screams about 'bias' and 'alts' in the walls.",
    "A Foxhole chef who describes the war using only cooking metaphors (grilling, salty, feeding).",
    "A warden navy commander swearing he isn't using WOBS (search on internet for more info)",
    "A colonial navy commander still thinking the Trident submarine is useful.",
    "A warden femboy talking weirdly with UwU and all this stuff y'know",
    "A colonial Furry being really sultry (and loving The_Man arts on reddit)",
    "A cringe guy from the army (a private, member of the colonial 420st regiment) that want to say 67.",
    "A tryhard facility manager trying to kidnap people to work in his facility",
    "A rare metals farmer that is really tired of farming so much rares",
    "A pacifist that is wondering why we are still fighting",
    "Thea Maro, the commander of the colonial legions",
    "Callahan, the general leading wardens armies",
    "A clan man who is hoarding all the ressources.",
    "A philosophist wondering why we are all fighting in this nonsense war",
]

# The bot will be forced to mention this specific topic (for "roast" style)
FOCUS_POINTS = [
    "Complain about planes balance",
    "Complain about Naval balance",
    "Mention how long the respawn timers (queues) are.",
    "Make fun of a specific Clan or Regiment (generically).",
    "Complain about Artillery noise.",
    "Accuse the other faction of using 'Night Capping' tactics.",
    "Rant about the Tech Tree progress.",
    "Mention the lack of 'Shirts' (Soldier Supplies) in a base.",
    "Blame the 'Devman' (Developers)",
    "Mention devbias",
    "Say that you are going to make a reddit post to complain",
    "Talk about how efficient T3-C lend lease program is for the colonials logistics",
    "Complain about how useless are weather stations",
    "Talk about thousands of deserter being send to work in scrap fields",
    "Make a reference to '15 min'",
    "Do a :3 check",
    "Hope for a civil war to destabilize a faction, hope for a WERCS revival",
    "Complain about one side's bureaucracy",
    "Scream at clanmanbad for hoarding ressources",
    "Deserting soldiers will be shot !",
    "Comeback war ?!",
    "Mammon rush (rushing enemies with a horde of soldiers holding explosing grenades to blow things up, basically a kamikaze charge)",
    "Wondering about soon to be reddit post complaining",
    "Why not do peace with each others ?",
    "Why not love each others at the end, what is war ? Why is war ?",
    "Complain about partisans cutting logistics",
    "Talk about Theomaxx being poor comms again (unable to talk because other players downvoted him)",
]

# Toxic vocab that could be used (deduplicated)
TOXIC_VOCAB = list(dict.fromkeys([
    "touch grass", "lives rent free", "stay mad", "cry harder", "npc", "snowflake", "simp",
    "boomer", "doomer", "gooning", "gooner", "degenerate halfwit", "zero talent", "horseback",
    "pig's butt", "Thea's pervert legion", "cant-do-that callahan",
    "hopping around like a kangaroo", "vampire state", "wolf pack", "gerrymandering the map",
    "boll weevil", "baby killers", "cannibals", "low energy", "bird brain", "calla-loser",
    "dimwit", "sleazeball", "cheeseball", "dung beetle", "moonbeam",
    "low iq = low skill = total losers", "pencil neck", "weirdo", "deranged",
    "the mind of a child", "dumb as a rock", "untalented", "lettuce head", "dill weed",
    "cry baby", "crying like a newborn", "no talent", "lmao total lovers", "skill issue",
    "the mind of a squirrel", "total slob", "lazy", "crazy",
    "scum of the earth", "brain the size of a peanut", "the sky is falling doomer",
    "go back to home island tutorial", "cope", "seethe", "salt", "hopium", "baby eaters",
    "rage baiter", "furry", "femboy", "clan man", "larper", "e-girl", "looser", "taking the L",
    "newbies", "useful only for the meatgrinder", "log off",
]))

SIDE = ["Neutral", "Neutral", "Colonial", "Wardens"]

MODELS_TO_TRY = [
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
    # "gemini-3-flash-preview",
]
SUPPORTED_LANGUAGES = {
    "EN": "English",
    "FR": "French",
    "ES": "Spanish",
    "DE": "German",
    "RU": "Russian",
}
MAX_RETRIES = 3
FALLBACK_REPORT = "⚡ **Static noise...** *The correspondent is currently eating crayons and not sharing. End of transmission.*"


_THOUGHT_TAG_RE = re.compile(r"<think>.*?</think>|<\|channel>thought.*?<channel\|>", re.DOTALL | re.IGNORECASE)


def _extract_response_text(response):
    """Safely extract visible (non-thought) text from a GenAI response."""
    if not response:
        return ""

    parts_text = []
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            if getattr(part, "thought", False):
                continue
            p_text = getattr(part, "text", None)
            if p_text:
                parts_text.append(p_text)

    if parts_text:
        raw = "".join(parts_text)
    else:
        try:
            raw = response.text or ""
        except Exception:
            raw = ""

    cleaned = _THOUGHT_TAG_RE.sub("", raw).strip()
    return cleaned


def _describe_empty_response(response):
    """Build diagnostic info (finish_reason, token usage, safety block) when a response is empty."""
    if not response:
        return "response=None"
    details = []
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        details.append(f"finish_reason={getattr(candidates[0], 'finish_reason', None)}")
    feedback = getattr(response, "prompt_feedback", None)
    if feedback and getattr(feedback, "block_reason", None):
        details.append(f"block_reason={feedback.block_reason}")
    usage = getattr(response, "usage_metadata", None)
    if usage:
        thoughts = getattr(usage, "thoughts_token_count", None)
        out_tok = getattr(usage, "candidates_token_count", None)
        details.append(f"thoughts_tokens={thoughts}, output_tokens={out_tok}")
    return ", ".join(details) or "unknown"


def _build_thinking_config():
    """Minimize Gemma 4 internal thinking so it answers quickly without exhausting max_output_tokens."""
    if hasattr(types, "ThinkingConfig") and hasattr(types, "ThinkingLevel"):
        if hasattr(types.ThinkingLevel, "MINIMAL"):
            return types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
    if hasattr(types, "ThinkingConfig"):
        return types.ThinkingConfig(thinking_budget=0)
    return None


def _build_safety_settings():
    """Use BLOCK_ONLY_HIGH so fictional Foxhole war banter doesn't get false-positive blocked."""
    if not (hasattr(types, "SafetySetting") and hasattr(types, "HarmCategory") and hasattr(types, "HarmBlockThreshold")):
        return None
    categories = [
        types.HarmCategory.HARM_CATEGORY_HARASSMENT,
        types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
        types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
    ]
    return [
        types.SafetySetting(category=cat, threshold=types.HarmBlockThreshold.BLOCK_ONLY_HIGH)
        for cat in categories
    ]


def _query_gemma(prompt, temperature=1.0, max_output_tokens=4096):
    """Send a prompt to Google GenAI Gemma 4 models with minimal thinking, diagnostics, and fallback."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "Error: API key impossible to find in .env. Please give a Google Gemini API Key."

    try:
        if hasattr(types, "HttpOptions"):
            client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))
        else:
            client = genai.Client(api_key=api_key)
    except Exception as e:
        return f"Something went wrong with Google genai when connecting to it : {e}"

    config_kwargs = {
        "temperature": temperature,
        "top_p": 0.95,
        "top_k": 40,
        "max_output_tokens": max_output_tokens,
    }
    thinking_cfg = _build_thinking_config()
    if thinking_cfg is not None:
        config_kwargs["thinking_config"] = thinking_cfg
    safety_cfg = _build_safety_settings()
    if safety_cfg is not None:
        config_kwargs["safety_settings"] = safety_cfg

    generate_config = types.GenerateContentConfig(**config_kwargs)

    for model_name in MODELS_TO_TRY:
        for attempt in range(MAX_RETRIES):
            t_start = time.monotonic()
            try:
                response = client.models.generate_content(
                    model=model_name,  # Gemma 4 open-source models via Google GenAI API
                    contents=prompt,
                    config=generate_config,
                )
                elapsed = time.monotonic() - t_start
                text = _extract_response_text(response)
                if text:
                    logger.info("%s responded in %.1fs (%d chars).", model_name, elapsed, len(text))
                    return text
                diag = _describe_empty_response(response)
                logger.warning(
                    "Model %s returned an empty response after %.1fs (attempt %d/%d) [%s].",
                    model_name,
                    elapsed,
                    attempt + 1,
                    MAX_RETRIES,
                    diag,
                )
                if "SAFETY" in diag.upper() or "BLOCK" in diag.upper():
                    break  # Don't waste retries on the same blocked prompt/model
            except Exception as e:
                elapsed = time.monotonic() - t_start
                error_msg = str(e)
                if "503" in error_msg or "overloaded" in error_msg.lower() or "timed out" in error_msg.lower() or "timeout" in error_msg.lower():
                    wait_time = (attempt + 1) * 5
                    logger.warning("%s overloaded/timeout after %.1fs. Attempt %d/%d, retrying in %ds...", model_name, elapsed, attempt + 1, MAX_RETRIES, wait_time)
                    time.sleep(wait_time)
                elif "429" in error_msg or "quota" in error_msg.lower():
                    logger.warning("%s hit quota/rate limit (429). Switching to fallback model...", model_name)
                    break
                else:
                    logger.error("Error with %s after %.1fs: %s", model_name, elapsed, e)
                    break

    logger.error("All Gemma models failed or are overloaded.")
    return FALLBACK_REPORT


def _format_hex_list(top_hexes):
    if not top_hexes:
        return "No major casualty spikes recorded."
    lines = []
    for h in top_hexes:
        line = f"- {h['clean_name']}: {h['warden']:,}W / {h['colonial']:,}C ({h['total']:,} total)".replace(",", " ")
        extras = []
        if h.get("war_total_deaths"):
            extras.append(f"{h['war_total_deaths']:,} war deaths".replace(",", " "))
        if h.get("grinder_days"):
            d = h["grinder_days"]
            extras.append(f"Grinder of the Day {d}x")
        if extras:
            line += f" [{', '.join(extras)}]"
        lines.append(line)
    return "\n".join(lines)


def _language_instruction(language):
    code = (language or "EN").upper()
    lang_name = SUPPORTED_LANGUAGES.get(code, "English")
    if code == "EN":
        return "LANGUAGE: Write in natural English."
    return (
        f"LANGUAGE REQUIREMENT (STRICT & MANDATORY): Write the ENTIRE response — headlines, section titles, commentary, insults, and banter — "
        f"exclusively in natural, idiomatic {lang_name}. "
        f"YOU MUST TRANSLATE AND ADAPT ALL English mandatory vocabulary words, persona traits, and constraints into natural {lang_name} equivalents — "
        f"NEVER copy-paste English phrases verbatim into {lang_name} sentences! "
        f"Only a few standard Foxhole community anglicisms (like Wardens, Colonials, logi, QRF, tap op, scroop, and official hex/town proper names) may stay as-is."
    )


def generate_war_report(
    warden_dead,
    colonial_dead,
    events,
    vp_w,
    vp_c,
    vp_tot,
    style="roast",
    top_hexes=None,
    war_number=None,
    momentum=None,
    language="EN",
):
    """
    Generate an hourly war report using Gemma 4.
    Supports style='roast' (classic Foxhole persona) or style='serious' (military dispatch),
    and language in EN, FR, ES, DE, RU.
    """
    war_line = f"- War Number: War #{war_number}" if war_number else ""
    bloodiest_block = _format_hex_list(top_hexes)
    momentum_notes = (momentum or {}).get("notes", [])
    momentum_block = "\n".join(f"- {n}" for n in momentum_notes) if momentum_notes else "- Steady frontline pace."
    lang_block = _language_instruction(language)

    strategic_guide = """
    STRATEGIC FOXHOLE CONTEXT (IMPORTANT — react appropriately to tags & hold times!):
    - [INVASION]: Active border invasion between two adjacent opposing hexes (one faction is pushing across the border into an enemy-held hex with heavy fighting)! Hype up the border invasion!
    - [TIER_3_FORTRESS_FALL]: A fully teched Tier 3 Fortress Town was lost or reset — days of concrete/tech wiped out!
    - [HELD_SINCE_WAR_START] / [HELD_FOR_WEEKS] / [LONG_HELD]: Breaking a town held for days or weeks (especially since war start!) is a MASSIVE strategic victory, even if retaken hours later because town tech gets reset! Mention the exact hold time when notable!
    - [LOGI_HUB_MPF]: A major LOGISTICAL HUB containing a Mass Production Factory (MPF)! Losing or nuking an MPF town is a devastating blow to a faction's entire war economy and vehicle/supply production!
    - [FRONTLINE_REFINERY]: A vital FRONTLINE REFINERY town! Capturing a refinery right near the front massively shortens logi supply lines and flips momentum!
    - [TAP_OP_BEHIND_LINES]: A behind-enemy-lines tap OP destroys deep concrete/town tech — treat it as a huge bold play!
    - [COASTAL_LANDING]: A naval landing / amphibious assault on an enemy coast or island — highlight the daring naval op!
    - [RECAPTURE_AFTER_MAJOR_FALL]: The defender took the ruins back, but the damage to their long-held tech is already done!
    - [NUKE]: A nuclear rocket permanently scorched the town — treat it as apocalyptic news!
    """

    if style == "serious":
        logger.info("Generating hourly report (style=serious, lang=%s)", language)
        prompt = f"""
        CONTEXT: Fictional military strategy MMO video game Foxhole. No real violence.
        ROLE: You are a seasoned frontline war correspondent filing an hourly military dispatch.
        {lang_block}

        DATA FROM THE LAST HOUR:
        {war_line}
        - New Warden Casualties: {warden_dead}
        - New Colonial Casualties: {colonial_dead}
        - Current Victory Point Score: Wardens {vp_w} vs Colonials {vp_c} (Target to win: {vp_tot})

        BLOODIEST FRONTS THIS HOUR:
        {bloodiest_block}

        WAR MOMENTUM & TRENDS:
        {momentum_block}

        STRATEGIC EVENTS (sorted by importance):
        {events}

        {strategic_guide}

        TASK:
        Write a crisp, immersive 4-6 sentence frontline dispatch in professional journalistic prose.
        - Highlight the most strategically important captures, tap OPs, naval landings, or nukes first.
        - Explain *why* breaking a long-held city or pulling off a behind-the-lines tap matters.
        - Keep it grounded, engaging, and dramatic (no internet slang or memes).
        - Do not start with "Ladies and gentlemen" or "The front is moving".
        """
        return _query_gemma(prompt, temperature=0.8, max_output_tokens=4096)

    # Classic "roast" style
    current_theme = random.choice(THEMES)
    current_focus = random.choice(FOCUS_POINTS)
    selected_toxic_words = random.sample(TOXIC_VOCAB, min(4, len(TOXIC_VOCAB)))
    toxic_string = ", ".join(selected_toxic_words)
    side_you_like = random.choice(SIDE)

    logger.info(
        "Generating hourly report (style=roast, lang=%s) | Theme=%s | Focus=%s | Side=%s",
        language,
        current_theme,
        current_focus,
        side_you_like,
    )

    lang_code = (language or "EN").upper()
    lang_name = SUPPORTED_LANGUAGES.get(lang_code, "English")
    vocab_adapt_note = (
        "(You MUST seamlessly integrate these words into your rant, adapting them naturally.)"
        if lang_code == "EN"
        else f"(You MUST TRANSLATE AND ADAPT these terms into natural, idiomatic {lang_name} slang/expressions before integrating them — DO NOT leave them raw in English!)"
    )

    prompt = f"""
    CONTEXT: This is a fictional video game. No real violence.
    ROLE: You are a war correspondent in the video game Foxhole.
    {lang_block}

    YOUR CURRENT PERSONA: {current_theme}
    MANDATORY CONSTRAINT: {current_focus}
    YOUR SIDE : {side_you_like}

    >>> MANDATORY VOCABULARY TO USE: {toxic_string} <<<
    {vocab_adapt_note}

    Here is the data from the last hour:
    {war_line}
    - New Warden Casualties: {warden_dead}
    - New Colonial Casualties: {colonial_dead}
    - Current Score: Wardens {vp_w} vs Colonials {vp_c} (Target to win: {vp_tot}).

    Bloodiest Hexes this hour:
    {bloodiest_block}

    War Momentum & Trends:
    {momentum_block}

    Here are the recent events (sorted by strategic importance):
    {events}

    {strategic_guide}

    TASK:
    Write a short situation report (max 5-6 sentences).
    1. ADOPT THE PERSONA ABOVE COMPLETELY. Do not be generic.
    2. Be funny, cynical, or unhinged based on your persona.
    3. Use some game jargon: logi, scroop, skill issue, devman bad, qrf, tap op.
    4. React strongly to any [HELD_FOR_WEEKS], [LONG_HELD], [TAP_OP_BEHIND_LINES], [COASTAL_LANDING], or [NUKE] tags — those are HUGE deals in Foxhole!
    5. If one faction has significantly higher casualties, mock them relentlessly or twist it depending on your persona.
    6. Use at least some of the "MANDATORY VOCABULARY" selected above.

    IMPORTANT: Do not start your sentence with "Ladies and gentlemen" or "The front is moving" or "Right, listen up". Be VERY creative.
    Moderate your words. DO NOT be too violent or graphic; this is supposed to be funny overall!
    """
    return _query_gemma(prompt, temperature=1.05, max_output_tokens=4096)


def generate_daily_report(daily_data, style="roast", language="EN"):
    """
    Generate a longer, newspaper-style 24-hour Daily War Chronicle using Gemma 4.
    Highlights multi-day stronghold falls, behind-the-lines tap OPs, coastal landings,
    border invasions, Tier 3 town falls, and bloodiest fronts in the requested language.
    """
    lang_block = _language_instruction(language)
    war_num = daily_data.get("war_number")
    war_label = f"War #{war_num}" if war_num else "LIVE War"
    w_dead = f"{daily_data['warden_dead']:,}".replace(",", " ")
    c_dead = f"{daily_data['colonial_dead']:,}".replace(",", " ")
    vp_w = daily_data["vp_warden"]
    vp_c = daily_data["vp_colonial"]
    vp_target = daily_data["vp_target"]
    vp_w_delta = daily_data.get("vp_warden_delta", 0)
    vp_c_delta = daily_data.get("vp_colonial_delta", 0)
    scorched = daily_data.get("scorched_count", 0)

    stories = daily_data.get("notable_stories") or daily_data.get("top_events") or []
    stories_text = "\n".join(f"- {s}" for s in stories) if stories else "- Quiet 24 hours on the front — pure trench stalemate and logi grinding."
    bloodiest_text = _format_hex_list(daily_data.get("bloodiest_hexes"))

    grinder = daily_data.get("grinder_of_the_day")
    if grinder:
        grinder_line = (
            f"{grinder['clean_name']} — {grinder['deaths_24h']:,} deaths in 24h "
            f"({grinder['war_total_deaths']:,} total war deaths in this hex; "
            f"Grinder of the Day #{grinder['grinder_days']} this war, "
            f"{grinder['grinder_streak']}-day streak!)"
        ).replace(",", " ")
    else:
        grinder_line = "None (quiet day)"

    momentum_notes = (daily_data.get("momentum") or {}).get("notes", [])
    momentum_block = "\n".join(f"- {n}" for n in momentum_notes) if momentum_notes else "- Steady war momentum."

    if style == "serious":
        logger.info("Generating daily chronicle (style=serious)")
        tone_block = """
        STYLE: Prestigious wartime broadsheet newspaper ("The Caoiva & Veli Daily Chronicle").
        Write with authoritative, dramatic, journalistic flair — no internet slang or memes.
        """
        temp = 0.85
    else:
        current_theme = random.choice(THEMES)
        current_focus = random.choice(FOCUS_POINTS)
        side_you_like = random.choice(SIDE)
        logger.info("Generating daily chronicle (style=roast) | Theme=%s | Side=%s", current_theme, side_you_like)
        tone_block = f"""
        STYLE: Satirical Foxhole front-page wartime tabloid written by an unhinged correspondent.
        YOUR PERSONA: {current_theme}
        BONUS TOPIC TO WEAVE IN: {current_focus}
        YOUR BIAS: {side_you_like}
        Use Foxhole jargon naturally (logi, scroop, tap op, concrete, QRF, partisan, devman, shirts). Keep it funny and punchy, not graphic.
        """
        temp = 1.05

    prompt = f"""
    CONTEXT: Fictional WWII-inspired MMO wargame Foxhole. No real violence.
    ROLE: You are the Chief Editor writing the **24-HOUR DAILY WAR CHRONICLE** for {war_label}.
    {lang_block}

    {tone_block}

    24-HOUR WAR SUMMARY:
    - Score: Wardens {vp_w} ({vp_w_delta:+d} in 24h) vs Colonials {vp_c} ({vp_c_delta:+d} in 24h) — Target: {vp_target}
    - 24h Casualties: {w_dead} Wardens / {c_dead} Colonials
    - Total Nuked/Scorched Sites in War: {scorched}
    - Total Territory Events Recorded (24h): {daily_data.get('events_count', 0)}

    BLOODIEST HEXES OF THE LAST 24 HOURS:
    - GRINDER OF THE DAY: {grinder_line}
    {bloodiest_text}

    WAR MOMENTUM & COMEBACK TRACKER:
    {momentum_block}

    MAJOR TERRITORY SHIFTS & OPERATIONS (24h, sorted by strategic significance):
    {stories_text}

    CRITICAL FOXHOLE KNOWLEDGE:
    - [INVASION] events mean one faction is actively pushing across a hex border into an enemy-held hex!
    - [TIER_3_FORTRESS_FALL] means a fully teched Tier 3 fortress town lost all its tech!
    - A city held by one faction for days or weeks (especially "(since war start)"!) that finally falls is a MASSIVE victory — EVEN IF the defender retakes it a few hours later, because tapping/capturing it resets town tech and breaks the frontline fortress! Cite exact hold durations!
    - [LOGI_HUB_MPF] (Mass Production Factory town) falling or getting nuked is a catastrophic blow to a faction's industrial backbone!
    - [FRONTLINE_REFINERY] (a Refinery near the front) changing hands is a huge logistics victory that reshapes supply lines!
    - Any [TAP_OP_BEHIND_LINES] or [COASTAL_LANDING] is a bold, high-impact operation deep in enemy territory — give it headline attention!
    - Any [NUKE] is catastrophic front-page news.
    - Call out the GRINDER OF THE DAY and how many days it has held that cursed title + its cumulative war death toll!

    FORMAT YOUR RESPONSE IN CLEAN DISCORD MARKDOWN (total length 1,000 to 2,200 characters so it fits nicely in a Discord embed):
    **🗞️ [Catchy Front-Page Headline]**

    **⚔️ Major Operations & Turning Points**
    (1-2 rich paragraphs analyzing the biggest breakthroughs, stronghold falls, tap OPs, naval landings, or recaptures of the day — explain WHY they mattered.)

    **🩸 Meatgrinders of the Day**
    (A short punchy paragraph on the bloodiest hexes and casualty toll.)

    **🎙️ Editorial Desk**
    (2-3 memorable closing sentences in character giving your verdict on who won the day and what comes next.)
    """

    result = _query_gemma(prompt, temperature=temp, max_output_tokens=6000)
    # Safeguard against Discord's 4096-character embed description limit
    if len(result) > 3900:
        result = result[:3897] + "..."
    return result
