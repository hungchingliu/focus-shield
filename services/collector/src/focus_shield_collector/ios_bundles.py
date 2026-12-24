from __future__ import annotations

import re

from focus_shield.contracts import ActivityCategory
from focus_shield_collector.categorizer import ActivityCategorizer

# Curated Apple iOS Bundle ID -> (Human App Name, Canonical ActivityCategory).
DEFAULT_IOS_BUNDLES: dict[str, tuple[str, ActivityCategory]] = {
    # Social (feeds doomscrolling_streak & late_night_guard)
    "com.burbn.instagram": ("Instagram", ActivityCategory.SOCIAL),
    "com.burbn.barcelona": ("Threads", ActivityCategory.SOCIAL),
    "com.facebook.facebook": ("Facebook", ActivityCategory.SOCIAL),
    "com.atebits.tweetie2": ("X", ActivityCategory.SOCIAL),
    "com.zhiliaoapp.musically": ("TikTok", ActivityCategory.SOCIAL),
    "com.reddit.reddit": ("Reddit", ActivityCategory.SOCIAL),
    "com.linkedin.linkedin": ("LinkedIn", ActivityCategory.SOCIAL),
    "com.toyopagroup.picaboo": ("Snapchat", ActivityCategory.SOCIAL),
    "com.facebook.orca": ("Messenger", ActivityCategory.SOCIAL),
    "com.facebook.messenger": ("Messenger", ActivityCategory.SOCIAL),
    "com.xingin.discover": ("Xiaohongshu", ActivityCategory.SOCIAL),
    "com.pinterest": ("Pinterest", ActivityCategory.SOCIAL),
    # Entertainment (feeds doomscrolling_streak & late_night_guard)
    "com.google.ios.youtube": ("YouTube", ActivityCategory.ENTERTAINMENT),
    "com.google.ios.youtubemusic": ("YouTube Music", ActivityCategory.ENTERTAINMENT),
    "com.netflix.netflix": ("Netflix", ActivityCategory.ENTERTAINMENT),
    "com.spotify.client": ("Spotify", ActivityCategory.ENTERTAINMENT),
    "tv.twitch": ("Twitch", ActivityCategory.ENTERTAINMENT),
    "com.disney.disneyplus": ("Disney+", ActivityCategory.ENTERTAINMENT),
    "com.apple.tv": ("Apple TV", ActivityCategory.ENTERTAINMENT),
    "com.apple.music": ("Apple Music", ActivityCategory.ENTERTAINMENT),
    "com.apple.podcasts": ("Podcasts", ActivityCategory.ENTERTAINMENT),
    "com.bilibili.app.in": ("Bilibili", ActivityCategory.ENTERTAINMENT),
    "com.joshua.jptt": ("JPTT", ActivityCategory.ENTERTAINMENT),
    "com.dcard.dcard": ("Dcard", ActivityCategory.ENTERTAINMENT),
    # Communication
    "jp.naver.line": ("LINE", ActivityCategory.COMMUNICATION),
    "com.tinyspeck.chatlyio": ("Slack", ActivityCategory.COMMUNICATION),
    "com.hammerandchisel.discord": ("Discord", ActivityCategory.COMMUNICATION),
    "net.whatsapp.whatsapp": ("WhatsApp", ActivityCategory.COMMUNICATION),
    "ph.telegra.telegraph": ("Telegram", ActivityCategory.COMMUNICATION),
    "com.apple.mobilesms": ("Messages", ActivityCategory.COMMUNICATION),
    "com.apple.facetime": ("FaceTime", ActivityCategory.COMMUNICATION),
    "com.apple.mobilephone": ("Phone", ActivityCategory.COMMUNICATION),
    "com.apple.incallservice": ("Phone", ActivityCategory.COMMUNICATION),
    "us.zoom.videomeetings": ("Zoom", ActivityCategory.COMMUNICATION),
    "com.microsoft.skype.teams": ("Microsoft Teams", ActivityCategory.COMMUNICATION),
    # Productivity
    "com.google.gmail": ("Gmail", ActivityCategory.PRODUCTIVITY),
    "com.apple.mobilemail": ("Mail", ActivityCategory.PRODUCTIVITY),
    "com.microsoft.office.outlook": ("Outlook", ActivityCategory.PRODUCTIVITY),
    "notion.id": ("Notion", ActivityCategory.PRODUCTIVITY),
    "md.obsidian": ("Obsidian", ActivityCategory.PRODUCTIVITY),
    "com.google.calendar": ("Google Calendar", ActivityCategory.PRODUCTIVITY),
    "com.apple.mobilecal": ("Calendar", ActivityCategory.PRODUCTIVITY),
    "com.apple.mobilenotes": ("Notes", ActivityCategory.PRODUCTIVITY),
    "com.apple.reminders": ("Reminders", ActivityCategory.PRODUCTIVITY),
    "com.github.stormcolor": ("GitHub", ActivityCategory.PRODUCTIVITY),
    "com.openai.chat": ("ChatGPT", ActivityCategory.PRODUCTIVITY),
    "com.anthropic.claude": ("Claude", ActivityCategory.PRODUCTIVITY),
    "com.google.gemini": ("Gemini", ActivityCategory.PRODUCTIVITY),
    "com.google.docs": ("Google Docs", ActivityCategory.PRODUCTIVITY),
    "com.google.sheets": ("Google Sheets", ActivityCategory.PRODUCTIVITY),
    "com.google.drive": ("Google Drive", ActivityCategory.PRODUCTIVITY),
    # Reading
    "com.amazon.lassen": ("Kindle", ActivityCategory.READING),
    "com.apple.ibooks": ("Apple Books", ActivityCategory.READING),
    "com.medium.reader": ("Medium", ActivityCategory.READING),
    "com.substack.app": ("Substack", ActivityCategory.READING),
    "org.wikimedia.wikipedia": ("Wikipedia", ActivityCategory.READING),
    "com.apple.news": ("Apple News", ActivityCategory.READING),
    # Utilities
    "com.apple.mobilesafari": ("Safari", ActivityCategory.UTILITIES),
    "com.google.chrome.ios": ("Chrome", ActivityCategory.UTILITIES),
    "com.apple.preferences": ("Settings", ActivityCategory.UTILITIES),
    "com.apple.maps": ("Apple Maps", ActivityCategory.UTILITIES),
    "com.google.maps": ("Google Maps", ActivityCategory.UTILITIES),
    "com.apple.camera": ("Camera", ActivityCategory.UTILITIES),
    "com.apple.mobileslideshow": ("Photos", ActivityCategory.UTILITIES),
    "com.apple.weather": ("Weather", ActivityCategory.UTILITIES),
    "com.apple.passbook": ("Wallet", ActivityCategory.UTILITIES),
    "com.apple.passbookuiservice": ("Wallet", ActivityCategory.UTILITIES),
    "com.apple.control-center": ("Control Center", ActivityCategory.UTILITIES),
    "com.apple.appstore": ("App Store", ActivityCategory.UTILITIES),
    "com.apple.health": ("Health", ActivityCategory.UTILITIES),
    "com.apple.mobiletimer": ("Clock", ActivityCategory.UTILITIES),
}

# Common Apple hardware identifiers from CoreDuet ZSYNCPEER.ZMODEL.
DEFAULT_IOS_MODELS: dict[str, str] = {
    "iPhone14,2": "iPhone 13 Pro",
    "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,5": "iPhone 13",
    "iPhone14,7": "iPhone 14",
    "iPhone15,2": "iPhone 14 Pro",
    "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,1": "iPhone 16 Pro",
    "iPhone17,2": "iPhone 16 Pro Max",
    "iPhone17,3": "iPhone 16",
    "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,5": "iPhone 16e",
    "iPhone18,1": "iPhone 17 Pro",
    "iPhone18,2": "iPhone 17 Pro Max",
    "iPhone18,3": "iPhone 17",
    "iPhone18,4": "iPhone 17 Air",
}

# Sensitive iOS bundle IDs skipped automatically alongside denylist_apps.
DEFAULT_DENIED_IOS_BUNDLES: frozenset[str] = frozenset(
    {
        "com.agilebits.onepassword-ios",
        "com.1password.1password",
        "com.8bit.bitwarden",
        "com.apple.springboard",
        "com.apple.loginui",
        "com.apple.passwords",
    }
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _parse_category(raw: str) -> ActivityCategory | None:
    try:
        return ActivityCategory(raw)
    except ValueError:
        for cat in ActivityCategory:
            if cat.value.lower() == raw.strip().lower():
                return cat
        return None


def humanize_bundle_id(bundle_id: str) -> str:
    """Turn an unknown reverse-DNS bundle ID into a clean readable app name."""
    cleaned = bundle_id.strip()
    if not cleaned:
        return "Unknown App"
    tail = cleaned.split(".")[-1]
    words = [w for w in re.split(r"[-_]+", tail) if w]
    if not words:
        return cleaned[:64]
    return " ".join(w.capitalize() if w.islower() else w for w in words)[:64]


def resolve_ios_device_identity(
    raw_device_id: str,
    model: str | None = None,
    name_overrides: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Return canonical (device_id, device_name) for a synced iOS CoreDuet device."""
    short = _NON_ALNUM_RE.sub("", raw_device_id.lower())[:12] or "device"
    model_str = (model or "").strip()

    if name_overrides and raw_device_id in name_overrides:
        friendly = name_overrides[raw_device_id].strip()
    elif model_str in DEFAULT_IOS_MODELS:
        friendly = DEFAULT_IOS_MODELS[model_str]
    elif model_str.lower().startswith("ipad"):
        friendly = f"iPad ({model_str})"
    elif model_str.lower().startswith("iphone"):
        friendly = f"iPhone ({model_str})"
    else:
        friendly = f"iOS Device ({short[:6]})"

    prefix = "ipad" if "ipad" in friendly.lower() else "iphone"
    device_id = f"{prefix}-{short}"
    return device_id, friendly


class IosBundleResolver:
    """Maps iOS bundle identifiers to canonical FocusShield (app_name, ActivityCategory)."""

    def __init__(
        self,
        *,
        categorizer: ActivityCategorizer,
        bundle_overrides: dict[str, dict[str, str]] | None = None,
    ) -> None:
        self._categorizer = categorizer
        self._overrides: dict[str, tuple[str, ActivityCategory]] = {}
        for bundle_id, spec in (bundle_overrides or {}).items():
            norm = bundle_id.strip().lower()
            if not norm:
                continue
            app_name = str(spec.get("app_name", "")).strip() or humanize_bundle_id(bundle_id)
            cat = _parse_category(str(spec.get("category", ""))) or ActivityCategory.OTHER
            self._overrides[norm] = (app_name, cat)

    def resolve(self, bundle_id: str) -> tuple[str, ActivityCategory]:
        norm = bundle_id.strip().lower()
        if norm in self._overrides:
            return self._overrides[norm]
        if norm in DEFAULT_IOS_BUNDLES:
            return DEFAULT_IOS_BUNDLES[norm]
        human = humanize_bundle_id(bundle_id)
        return (human, self._categorizer.categorize_app(human))
