from __future__ import annotations

from focus_shield.contracts import ActivityCategory
from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import TitleMode
from focus_shield_collector.privacy import PrivacyFilter, extract_domain, sanitize_title


def test_extract_domain_strips_paths_queries_and_internal_schemes() -> None:
    assert extract_domain("https://www.YouTube.com/watch?v=dQw4w9WgXcQ&t=42s") == "youtube.com"
    assert extract_domain("https://user:pass@sub.github.com/org/repo#readme") == "sub.github.com"
    assert extract_domain("reddit.com/r/programming") == "reddit.com"
    assert extract_domain("chrome://extensions") is None
    assert extract_domain("chrome-extension://abcdef/popup.html") is None
    assert extract_domain("about:blank") is None
    assert extract_domain("file:///Users/robin/secret.pdf") is None
    assert extract_domain("") is None


def test_sanitize_title_modes() -> None:
    hashed = sanitize_title("Confidential Q4 Roadmap - Notion", TitleMode.HASH)
    assert hashed.startswith("sha256:")
    assert len(hashed) == len("sha256:") + 12
    assert hashed == sanitize_title("Confidential Q4 Roadmap - Notion", TitleMode.HASH)
    assert sanitize_title("Confidential", TitleMode.REDACT) == ""
    assert sanitize_title("  Public Doc  ", TitleMode.RAW) == "Public Doc"


def test_privacy_filter_denylists_apps_and_subdomains() -> None:
    pf = PrivacyFilter(
        denylist_apps=["1Password", "Keychain Access"],
        denylist_domains=["accounts.google.com", "bank.example.com"],
        title_mode=TitleMode.HASH,
    )
    assert pf.is_app_denied("1password")
    assert pf.is_app_denied("Keychain Access")
    assert not pf.is_app_denied("Visual Studio Code")

    assert pf.is_domain_denied("accounts.google.com")
    assert pf.is_domain_denied("login.bank.example.com")
    assert not pf.is_domain_denied("youtube.com")


def test_categorizer_maps_apps_domains_and_user_overrides() -> None:
    cat = ActivityCategorizer(
        app_overrides={"CustomApp": "Reading"},
        domain_overrides={"internal.corp": "Productivity"},
    )
    assert cat.categorize_app("Visual Studio Code") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_app("Antigravity") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_app("Mail") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_app("Slack") == ActivityCategory.COMMUNICATION
    assert cat.categorize_app("Instagram") == ActivityCategory.SOCIAL
    assert cat.categorize_app("Facebook") == ActivityCategory.SOCIAL
    assert cat.categorize_app("Threads") == ActivityCategory.SOCIAL
    assert cat.categorize_app("Messenger") == ActivityCategory.SOCIAL
    assert cat.categorize_app("JPTT") == ActivityCategory.ENTERTAINMENT
    assert cat.categorize_app("Dcard") == ActivityCategory.ENTERTAINMENT
    assert cat.categorize_app("CustomApp") == ActivityCategory.READING
    assert cat.categorize_app("UnknownTool") == ActivityCategory.OTHER

    assert cat.categorize_domain("youtube.com") == ActivityCategory.ENTERTAINMENT
    assert cat.categorize_domain("music.youtube.com") == ActivityCategory.ENTERTAINMENT
    assert cat.categorize_domain("dcard.tw") == ActivityCategory.ENTERTAINMENT
    assert cat.categorize_domain("x.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("threads.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("threads.net") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("facebook.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("m.facebook.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("fb.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("instagram.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("messenger.com") == ActivityCategory.SOCIAL
    assert cat.categorize_domain("aws.amazon.com") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("us-east-1.signin.aws") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("mail.google.com") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("mail.ntu.edu.tw") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("jobs.ashbyhq.com") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("jobs.siemens.com") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("104.com.tw") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("guide.1111.com.tw") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("levels.fyi") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("internal.corp") == ActivityCategory.PRODUCTIVITY
    assert cat.categorize_domain("random-unlisted-site.xyz") == ActivityCategory.OTHER
