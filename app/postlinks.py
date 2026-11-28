"""Reading the link of a post that was just published, and telling the operator what to do when posting fails."""
import re

PATTERNS = {
    "tiktok": [r"https?://(?:www\.)?tiktok\.com/@[\w.\-]+/video/\d+", r"https?://(?:vm|vt)\.tiktok\.com/[\w\-]+/?"],
    "youtube": [r"https?://(?:www\.)?youtube\.com/shorts/[\w\-]{6,}", r"https?://youtu\.be/[\w\-]{6,}",
                r"https?://(?:www\.)?youtube\.com/watch\?v=[\w\-]{6,}"],
    "instagram": [r"https?://(?:www\.)?instagram\.com/(?:reel|reels|p)/[\w\-]+/?"],
}
YT_STUDIO = re.compile(r"https?://studio\.youtube\.com/video/([\w\-]{11})")


def find_link(platform: str, *texts: str) -> str:
    """First post link for this platform found in the given texts (page address, result text, page links), or ''."""
    for t in texts:
        t = t or ""
        for pat in PATTERNS.get(platform, []):
            m = re.search(pat, t)
            if m:
                return m.group(0).rstrip("/.,;)")
        if platform == "youtube":
            m = YT_STUDIO.search(t)
            if m:
                return f"https://www.youtube.com/shorts/{m.group(1)}"
    return ""


def find_link_in_list(platform: str, items: list[str]) -> str:
    for i in items or []:
        link = find_link(platform, i)
        if link:
            return link
    return ""


def advice(error: str, key: str = "", method: str = "") -> str:
    """What the operator can do about a failed post, in plain words."""
    e = (error or "").lower()
    if "italy box" in e or "isn't on the italy" in e or "held:" in e:
        return "Open Setup check and fix the Italy box (and the phone's Tailscale exit node). Nothing posts until the traffic leaves from the right country."
    if "paused" in e:
        return "Autopilot is paused. Press Resume on the Autopilot page."
    if "doesn't allow" in e:
        return "This campaign doesn't pay on that platform. Post the clip to a platform the campaign allows."
    if "edits isn't installed" in e or "no phone" in e or "usb debugging" in e or "adb" in e:
        return "Open Setup check and fix the phone items (cable, USB debugging, the Edits app)."
    if "busy" in e:
        return "Another task was using it. Press Retry in a minute."
    if any(w in e for w in ("log in", "login", "captcha", "verification", "verify", "sign in", "password")):
        return f"Open {key or 'the account'}'s tab in the Browser window, log in or solve the check yourself, then press Retry."
    if "too many steps" in e or "couldn't finish" in e or "failed" in e:
        where = "the phone" if method == "phone" else f"{key or 'the account'}'s tab in the Browser window"
        return (f"The screen didn't look the way the crew expected (the site may have changed). Open {where}: your video is already there or ready to "
                "drop in. Finish the post by hand, then press 'Mark posted'. If it keeps happening, tell the Agent which screen it got stuck on.")
    return "Press Retry. If it fails again, open the account's tab, post it by hand, then press 'Mark posted'."


def is_transient(error: str) -> bool:
    e = (error or "").lower()
    return any(w in e for w in ("too many steps", "busy", "timeout", "timed out", "connection"))
