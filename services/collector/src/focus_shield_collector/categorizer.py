from __future__ import annotations

from focus_shield.contracts import ActivityCategory

DEFAULT_APP_CATEGORIES: dict[str, ActivityCategory] = {
    # Productivity & Engineering
    "antigravity": ActivityCategory.PRODUCTIVITY,
    "visual studio code": ActivityCategory.PRODUCTIVITY,
    "code": ActivityCategory.PRODUCTIVITY,
    "cursor": ActivityCategory.PRODUCTIVITY,
    "windsurf": ActivityCategory.PRODUCTIVITY,
    "zed": ActivityCategory.PRODUCTIVITY,
    "claude": ActivityCategory.PRODUCTIVITY,
    "chatgpt": ActivityCategory.PRODUCTIVITY,
    "gemini": ActivityCategory.PRODUCTIVITY,
    "geminimacos": ActivityCategory.PRODUCTIVITY,
    "codex": ActivityCategory.PRODUCTIVITY,
    "dockerdesktop": ActivityCategory.PRODUCTIVITY,
    "xcode": ActivityCategory.PRODUCTIVITY,
    "terminal": ActivityCategory.PRODUCTIVITY,
    "iterm2": ActivityCategory.PRODUCTIVITY,
    "warp": ActivityCategory.PRODUCTIVITY,
    "ghostty": ActivityCategory.PRODUCTIVITY,
    "pycharm": ActivityCategory.PRODUCTIVITY,
    "intellij idea": ActivityCategory.PRODUCTIVITY,
    "notion": ActivityCategory.PRODUCTIVITY,
    "obsidian": ActivityCategory.PRODUCTIVITY,
    "figma": ActivityCategory.PRODUCTIVITY,
    "linear": ActivityCategory.PRODUCTIVITY,
    "docker desktop": ActivityCategory.PRODUCTIVITY,
    "tableplus": ActivityCategory.PRODUCTIVITY,
    "datagrip": ActivityCategory.PRODUCTIVITY,
    "postman": ActivityCategory.PRODUCTIVITY,
    "microsoft excel": ActivityCategory.PRODUCTIVITY,
    "microsoft word": ActivityCategory.PRODUCTIVITY,
    "keynote": ActivityCategory.PRODUCTIVITY,
    "notes": ActivityCategory.PRODUCTIVITY,
    "calendar": ActivityCategory.PRODUCTIVITY,
    "mail": ActivityCategory.PRODUCTIVITY,
    "apple mail": ActivityCategory.PRODUCTIVITY,
    "gmail": ActivityCategory.PRODUCTIVITY,
    "outlook": ActivityCategory.PRODUCTIVITY,
    "microsoft outlook": ActivityCategory.PRODUCTIVITY,
    "spark": ActivityCategory.PRODUCTIVITY,
    "thunderbird": ActivityCategory.PRODUCTIVITY,
    # Communication
    "slack": ActivityCategory.COMMUNICATION,
    "discord": ActivityCategory.COMMUNICATION,
    "zoom.us": ActivityCategory.COMMUNICATION,
    "microsoft teams": ActivityCategory.COMMUNICATION,
    "messages": ActivityCategory.COMMUNICATION,
    "line": ActivityCategory.COMMUNICATION,
    "telegram": ActivityCategory.COMMUNICATION,
    "whatsapp": ActivityCategory.COMMUNICATION,
    # Entertainment
    "spotify": ActivityCategory.ENTERTAINMENT,
    "music": ActivityCategory.ENTERTAINMENT,
    "tv": ActivityCategory.ENTERTAINMENT,
    "vlc": ActivityCategory.ENTERTAINMENT,
    "steam": ActivityCategory.ENTERTAINMENT,
    "jptt": ActivityCategory.ENTERTAINMENT,
    "dcard": ActivityCategory.ENTERTAINMENT,
    # Social
    "twitter": ActivityCategory.SOCIAL,
    "x": ActivityCategory.SOCIAL,
    "threads": ActivityCategory.SOCIAL,
    "facebook": ActivityCategory.SOCIAL,
    "instagram": ActivityCategory.SOCIAL,
    "messenger": ActivityCategory.SOCIAL,
    # Reading
    "preview": ActivityCategory.READING,
    "books": ActivityCategory.READING,
    "kindle": ActivityCategory.READING,
    # Utilities
    "finder": ActivityCategory.UTILITIES,
    "system settings": ActivityCategory.UTILITIES,
    "system preferences": ActivityCategory.UTILITIES,
    "activity monitor": ActivityCategory.UTILITIES,
    "google chrome": ActivityCategory.UTILITIES,
    "safari": ActivityCategory.UTILITIES,
}

DEFAULT_DOMAIN_CATEGORIES: dict[str, ActivityCategory] = {
    # Entertainment (triggers doomscrolling_streak in M7 AlertEngine)
    "youtube.com": ActivityCategory.ENTERTAINMENT,
    "m.youtube.com": ActivityCategory.ENTERTAINMENT,
    "youtu.be": ActivityCategory.ENTERTAINMENT,
    "netflix.com": ActivityCategory.ENTERTAINMENT,
    "twitch.tv": ActivityCategory.ENTERTAINMENT,
    "disneyplus.com": ActivityCategory.ENTERTAINMENT,
    "bilibili.com": ActivityCategory.ENTERTAINMENT,
    "open.spotify.com": ActivityCategory.ENTERTAINMENT,
    "dcard.tw": ActivityCategory.ENTERTAINMENT,
    "ptt.cc": ActivityCategory.ENTERTAINMENT,
    # Social (triggers doomscrolling_streak & late_night_guard)
    "x.com": ActivityCategory.SOCIAL,
    "twitter.com": ActivityCategory.SOCIAL,
    "instagram.com": ActivityCategory.SOCIAL,
    "instagr.am": ActivityCategory.SOCIAL,
    "threads.com": ActivityCategory.SOCIAL,
    "threads.net": ActivityCategory.SOCIAL,
    "reddit.com": ActivityCategory.SOCIAL,
    "old.reddit.com": ActivityCategory.SOCIAL,
    "facebook.com": ActivityCategory.SOCIAL,
    "fb.com": ActivityCategory.SOCIAL,
    "messenger.com": ActivityCategory.SOCIAL,
    "tiktok.com": ActivityCategory.SOCIAL,
    "linkedin.com": ActivityCategory.SOCIAL,
    # Productivity (engineering, cloud/AWS, mail, job search)
    "github.com": ActivityCategory.PRODUCTIVITY,
    "github.io": ActivityCategory.PRODUCTIVITY,
    "gitlab.com": ActivityCategory.PRODUCTIVITY,
    "stackoverflow.com": ActivityCategory.PRODUCTIVITY,
    "docs.python.org": ActivityCategory.PRODUCTIVITY,
    "aws.amazon.com": ActivityCategory.PRODUCTIVITY,
    "console.aws.amazon.com": ActivityCategory.PRODUCTIVITY,
    "ap-southeast-2.console.aws.amazon.com": ActivityCategory.PRODUCTIVITY,
    "signin.aws": ActivityCategory.PRODUCTIVITY,
    "awsapps.com": ActivityCategory.PRODUCTIVITY,
    "notion.so": ActivityCategory.PRODUCTIVITY,
    "linear.app": ActivityCategory.PRODUCTIVITY,
    "figma.com": ActivityCategory.PRODUCTIVITY,
    "calendar.google.com": ActivityCategory.PRODUCTIVITY,
    "docs.google.com": ActivityCategory.PRODUCTIVITY,
    "drive.google.com": ActivityCategory.PRODUCTIVITY,
    "mail.google.com": ActivityCategory.PRODUCTIVITY,
    "outlook.live.com": ActivityCategory.PRODUCTIVITY,
    "outlook.office.com": ActivityCategory.PRODUCTIVITY,
    "outlook.office365.com": ActivityCategory.PRODUCTIVITY,
    "mail.yahoo.com": ActivityCategory.PRODUCTIVITY,
    "mail.proton.me": ActivityCategory.PRODUCTIVITY,
    "mail.ntu.edu.tw": ActivityCategory.PRODUCTIVITY,
    "chatgpt.com": ActivityCategory.PRODUCTIVITY,
    "claude.ai": ActivityCategory.PRODUCTIVITY,
    "gemini.google.com": ActivityCategory.PRODUCTIVITY,
    "104.com.tw": ActivityCategory.PRODUCTIVITY,
    "1111.com.tw": ActivityCategory.PRODUCTIVITY,
    "cake.me": ActivityCategory.PRODUCTIVITY,
    "cakeresume.com": ActivityCategory.PRODUCTIVITY,
    "yourator.co": ActivityCategory.PRODUCTIVITY,
    "indeed.com": ActivityCategory.PRODUCTIVITY,
    "glassdoor.com": ActivityCategory.PRODUCTIVITY,
    "levels.fyi": ActivityCategory.PRODUCTIVITY,
    "leetcode.com": ActivityCategory.PRODUCTIVITY,
    "neetcode.io": ActivityCategory.PRODUCTIVITY,
    "hackerrank.com": ActivityCategory.PRODUCTIVITY,
    "1point3acres.com": ActivityCategory.PRODUCTIVITY,
    "ashbyhq.com": ActivityCategory.PRODUCTIVITY,
    "greenhouse.io": ActivityCategory.PRODUCTIVITY,
    "lever.co": ActivityCategory.PRODUCTIVITY,
    "myworkdayjobs.com": ActivityCategory.PRODUCTIVITY,
    "workday.com": ActivityCategory.PRODUCTIVITY,
    "employeereferrals.com": ActivityCategory.PRODUCTIVITY,
    "smartrecruiters.com": ActivityCategory.PRODUCTIVITY,
    "icims.com": ActivityCategory.PRODUCTIVITY,
    "wellfound.com": ActivityCategory.PRODUCTIVITY,
    # Communication
    "app.slack.com": ActivityCategory.COMMUNICATION,
    "discord.com": ActivityCategory.COMMUNICATION,
    "meet.google.com": ActivityCategory.COMMUNICATION,
    # Reading
    "news.ycombinator.com": ActivityCategory.READING,
    "medium.com": ActivityCategory.READING,
    "substack.com": ActivityCategory.READING,
    "wikipedia.org": ActivityCategory.READING,
    "en.wikipedia.org": ActivityCategory.READING,
    "arxiv.org": ActivityCategory.READING,
    "blog.google": ActivityCategory.READING,
    # Utilities
    "google.com": ActivityCategory.UTILITIES,
}

# Subdomain prefixes that denote job portals or webmail (e.g. jobs.siemens.com, mail.ntu.edu.tw).
_PRODUCTIVITY_DOMAIN_PREFIXES: frozenset[str] = frozenset({"jobs", "careers", "mail", "webmail"})


def _parse_category(raw: str) -> ActivityCategory | None:
    try:
        return ActivityCategory(raw)
    except ValueError:
        for cat in ActivityCategory:
            if cat.value.lower() == raw.strip().lower():
                return cat
        return None


class ActivityCategorizer:
    """Deterministic macOS app and web domain categorizer with user overrides."""

    def __init__(
        self,
        *,
        app_overrides: dict[str, str] | None = None,
        domain_overrides: dict[str, str] | None = None,
    ) -> None:
        self._apps: dict[str, ActivityCategory] = dict(DEFAULT_APP_CATEGORIES)
        for app_key, cat_str in (app_overrides or {}).items():
            parsed = _parse_category(cat_str)
            if parsed is not None:
                self._apps[app_key.strip().lower()] = parsed

        self._domains: dict[str, ActivityCategory] = dict(DEFAULT_DOMAIN_CATEGORIES)
        for dom_key, cat_str in (domain_overrides or {}).items():
            parsed = _parse_category(cat_str)
            if parsed is not None:
                self._domains[dom_key.strip().lower().lstrip(".")] = parsed

    def categorize_app(self, app_name: str) -> ActivityCategory:
        key = app_name.strip().lower()
        return self._apps.get(key, ActivityCategory.OTHER)

    def categorize_domain(self, domain: str) -> ActivityCategory:
        norm = domain.strip().lower().lstrip(".")
        if norm in self._domains:
            return self._domains[norm]
        # Suffix match (e.g. sub.github.com -> github.com, music.youtube.com -> youtube.com)
        parts = norm.split(".")
        for idx in range(1, len(parts) - 1):
            suffix = ".".join(parts[idx:])
            if suffix in self._domains:
                return self._domains[suffix]
        if len(parts) >= 3 and parts[0] in _PRODUCTIVITY_DOMAIN_PREFIXES:
            return ActivityCategory.PRODUCTIVITY
        return ActivityCategory.OTHER
