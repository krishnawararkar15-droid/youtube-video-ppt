from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, render_template_string, request, jsonify
from urllib.parse import urlparse, parse_qs, unquote
import ipaddress
import json
import os
import re
import socket
import requests

app = Flask(__name__)
application = app
handler = app

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

SHORTENER_DOMAINS = {
    "shorturl.at", "bit.ly", "tinyurl.com", "t.ly", "cutt.ly", "rb.gy",
    "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly", "tiny.cc",
    "s.id", "short.io", "bl.ink", "lnkd.in", "shrtco.de", "amzn.to",
    "v.gd", "clk.sh", "ouo.io", "dl.pw", "pw.live", "physicswallah.live",
    "unacademy.com", "tinyurl.is", "dub.sh", "urlz.fr", "short.gy",
}

DOC_DOMAINS = {
    "drive.google.com", "docs.google.com", "dropbox.com", "www.dropbox.com",
    "dl.dropboxusercontent.com", "1drv.ms", "onedrive.live.com", "sharepoint.com",
    "mediafire.com", "www.mediafire.com", "mega.nz", "box.com", "app.box.com",
    "notion.so", "www.notion.so", "notion.site", "scribd.com", "www.scribd.com",
    "pdfdrive.com", "www.pdfdrive.com", "archive.org", "slideshare.net",
    "www.slideshare.net", "speakerdeck.com", "academia.edu", "researchgate.net",
    "classroom.google.com", "sites.google.com", "docs.microsoft.com",
    "gofile.io", "pixeldrain.com", "files.catbox.moe",
}

COMMUNITY_DOMAINS = {
    "t.me", "telegram.me", "telegram.org", "chat.whatsapp.com", "whatsapp.com",
    "discord.gg", "discord.com", "play.google.com", "apps.apple.com",
    "linktr.ee", "instagram.com", "www.instagram.com", "twitter.com", "x.com",
    "facebook.com", "www.facebook.com", "linkedin.com", "www.linkedin.com",
}

YOUTUBE_DOMAINS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "music.youtube.com", "studio.youtube.com",
}

NOTES_KEYWORDS = re.compile(
    r"\b(pdf|ppt|pptx|slide|slides|note|notes|handwritten|class\s*notes|"
    r"lecture\s*notes|study\s*material|material|dpp|worksheet|formula|"
    r"sheet|module|book|handout|assignment|annotation|annotations|"
    r"annotated|download\s*pdf|get\s*notes|resource|resources|cheatsheet|"
    r"cheat\s*sheet|mind\s*map|mindmap|pyq|pyqs|solutions|solution|"
    r"question\s*bank|ebook|e-book|syllabus|presentation)\b",
    re.IGNORECASE,
)

URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)
CHAPTER_RE = re.compile(
    r"^\s*(?:[-•*>]\s*|\d+[.)]\s+)?((?:\d{1,2}:)?\d{1,2}:\d{2})\s*[-–—:|.]*\s*(.+?)\s*$"
)
HIGH_INTENT_NOTES_RE = re.compile(
    r"\b(pdf|ppt|pptx|slide|slides|note|notes|handwritten|class\s*notes|"
    r"lecture\s*notes|dpp|worksheet|annotated|annotation|annotations|handout)\b",
    re.IGNORECASE,
)
SKIP_LABEL_WORDS = re.compile(r"^(https?://|[-_=•*]+$)", re.IGNORECASE)
FILE_EXT_PDF_RE = re.compile(r"\.pdf(?:[?#].*)?$", re.IGNORECASE)
FILE_EXT_PPT_RE = re.compile(r"\.(?:pptx?|odp|key)(?:[?#].*)?$", re.IGNORECASE)
FILE_EXT_DOC_RE = re.compile(r"\.(?:docx?|rtf|xlsx?|csv|zip)(?:[?#].*)?$", re.IGNORECASE)


def extract_youtube_id(url: str):
    """Extract 11-char YouTube video ID from standard YouTube URL formats."""
    patterns = [
        r"(?:youtube\.com/watch\?(?:.*&)?v=)([0-9A-Za-z_-]{11})(?=[&#?]|$)",
        r"(?:youtu\.be/)([0-9A-Za-z_-]{11})(?=[&#?/]|$)",
        r"(?:youtube\.com/(?:embed|shorts|live|v)/)([0-9A-Za-z_-]{11})(?=[&#?/]|$)",
    ]
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1)
    # Also allow raw 11-char video ID
    if re.fullmatch(r"[0-9A-Za-z_-]{11}", url.strip()):
        return url.strip()
    return None


def format_duration(seconds) -> str:
    try:
        secs = int(seconds)
    except (TypeError, ValueError):
        return ""
    if secs <= 0:
        return ""
    h = secs // 3600
    m = (secs % 3600) // 60
    s = secs % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def timestamp_to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0


def clean_url(raw_url: str) -> str:
    """Strip trailing punctuation commonly glued to URLs in descriptions."""
    return raw_url.rstrip(".,;:!?)'\"]}>")


def get_domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def is_safe_public_url(url: str) -> bool:
    """Prevent SSRF by allowing only public http/https URLs."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = parsed.hostname
        if not host:
            return False
        if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
            return False
        # Resolve host IP and ensure it is public/global
        ip_str = socket.gethostbyname(host)
        ip = ipaddress.ip_address(ip_str)
        return ip.is_global
    except Exception:
        return False


def build_direct_download(url: str):
    """
    Detect Google Drive / Docs / Slides / Dropbox / direct PDF & PPTX links
    and construct a direct download URL when possible.
    Returns dict with keys: kind, badge, direct_download_url, download_label, secondary_download_url
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    qs = parse_qs(parsed.query)

    # 1. Google Drive file
    if host == "drive.google.com":
        m = re.search(r"/file/d/([0-9A-Za-z_-]{10,})", path)
        if m:
            fid = m.group(1)
            return {
                "kind": "gdrive_file",
                "badge": "Google Drive File",
                "direct_download_url": f"https://drive.google.com/uc?export=download&id={fid}",
                "download_label": "Download File",
                "secondary_download_url": None,
            }
        if "/drive/folders/" in path or "/folderview" in path:
            return {
                "kind": "gdrive_folder",
                "badge": "Google Drive Folder",
                "direct_download_url": None,
                "download_label": None,
                "secondary_download_url": None,
            }
        if "id" in qs and qs["id"]:
            fid = qs["id"][0]
            if re.fullmatch(r"[0-9A-Za-z_-]{10,}", fid):
                return {
                    "kind": "gdrive_file",
                    "badge": "Google Drive File",
                    "direct_download_url": f"https://drive.google.com/uc?export=download&id={fid}",
                    "download_label": "Download File",
                    "secondary_download_url": None,
                }
        return {
            "kind": "gdrive",
            "badge": "Google Drive",
            "direct_download_url": None,
            "download_label": None,
            "secondary_download_url": None,
        }

    # 2. Google Slides
    if host == "docs.google.com":
        m_pres = re.search(r"/presentation/d/([0-9A-Za-z_-]{10,})", path)
        if m_pres:
            fid = m_pres.group(1)
            return {
                "kind": "gslides",
                "badge": "Google Slides",
                "direct_download_url": f"https://docs.google.com/presentation/d/{fid}/export/pdf",
                "download_label": "Download PDF",
                "secondary_download_url": f"https://docs.google.com/presentation/d/{fid}/export/pptx",
                "secondary_label": "Download PPTX",
            }
        m_doc = re.search(r"/document/d/([0-9A-Za-z_-]{10,})", path)
        if m_doc:
            fid = m_doc.group(1)
            return {
                "kind": "gdocs",
                "badge": "Google Docs",
                "direct_download_url": f"https://docs.google.com/document/d/{fid}/export?format=pdf",
                "download_label": "Download PDF",
                "secondary_download_url": None,
            }
        m_sheet = re.search(r"/spreadsheets/d/([0-9A-Za-z_-]{10,})", path)
        if m_sheet:
            fid = m_sheet.group(1)
            return {
                "kind": "gsheets",
                "badge": "Google Sheets",
                "direct_download_url": f"https://docs.google.com/spreadsheets/d/{fid}/export?format=pdf",
                "download_label": "Download PDF",
                "secondary_download_url": None,
            }

    # 3. Dropbox direct download
    if host.endswith("dropbox.com") and ("/s/" in path or "/scl/" in path):
        if "dl=1" in url:
            dl_url = url
        elif "dl=0" in url:
            dl_url = url.replace("dl=0", "dl=1")
        else:
            sep = "&" if "?" in url else "?"
            dl_url = f"{url}{sep}dl=1"
        return {
            "kind": "dropbox",
            "badge": "Dropbox File",
            "direct_download_url": dl_url,
            "download_label": "Download File",
            "secondary_download_url": None,
        }

    # 4. Direct PDF URL
    if FILE_EXT_PDF_RE.search(unquote(path)) or FILE_EXT_PDF_RE.search(unquote(url)):
        return {
            "kind": "direct_pdf",
            "badge": "Direct PDF",
            "direct_download_url": url,
            "download_label": "Download PDF",
            "secondary_download_url": None,
        }

    # 5. Direct PPT / PPTX URL
    if FILE_EXT_PPT_RE.search(unquote(path)) or FILE_EXT_PPT_RE.search(unquote(url)):
        return {
            "kind": "direct_ppt",
            "badge": "Direct PPTX",
            "direct_download_url": url,
            "download_label": "Download PPTX",
            "secondary_download_url": None,
        }

    # 6. Direct DOC/ZIP/etc.
    if FILE_EXT_DOC_RE.search(unquote(path)):
        return {
            "kind": "direct_doc",
            "badge": "Direct File",
            "direct_download_url": url,
            "download_label": "Download File",
            "secondary_download_url": None,
        }

    return {
        "kind": "web",
        "badge": None,
        "direct_download_url": None,
        "download_label": None,
        "secondary_download_url": None,
    }


def resolve_redirect_url(url: str, max_hops: int = 4, timeout: float = 2.2):
    """
    Follow redirects safely without downloading response bodies.
    Uses HEAD first for speed, falling back to streamed GET only if needed.
    Returns (final_url, content_type).
    """
    current = url
    content_type = ""
    session = requests.Session()
    session.headers.update(HTTP_HEADERS)

    for _ in range(max_hops):
        if not is_safe_public_url(current):
            break
        try:
            resp = session.head(current, allow_redirects=False, timeout=timeout)
            if resp.status_code in (403, 405, 400, 501):
                resp.close()
                resp = session.get(current, allow_redirects=False, stream=True, timeout=timeout)
            content_type = (resp.headers.get("Content-Type") or "").lower()
            location = resp.headers.get("Location")
            resp.close()

            if resp.status_code in (301, 302, 303, 307, 308) and location:
                next_url = requests.compat.urljoin(current, location)
                if next_url == current:
                    break
                current = next_url
                info = build_direct_download(current)
                if info["kind"] != "web":
                    break
            else:
                break
        except Exception:
            break

    return current, content_type


def parse_iso_duration(iso_str: str) -> int:
    """Convert ISO 8601 duration (e.g. PT1H48M55S) to total seconds."""
    if not iso_str:
        return 0
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_str.strip())
    if not m:
        return 0
    h, mi, s = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mi * 60 + s


def _find_key_recursive(obj, target_key: str, out: list, max_hits: int = 3):
    if len(out) >= max_hits:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target_key:
                out.append(v)
                if len(out) >= max_hits:
                    return
            else:
                _find_key_recursive(v, target_key, out, max_hits)
    elif isinstance(obj, list):
        for item in obj:
            _find_key_recursive(item, target_key, out, max_hits)


def _expand_attributed_description(ad: dict) -> str:
    """
    Reconstruct full untruncated URLs in YouTube's attributedDescription
    using commandRuns (which hold the real URL inside urlEndpoint.url?q=...).
    """
    if not isinstance(ad, dict):
        return ""
    content = ad.get("content") or ""
    if not content:
        return ""
    runs = ad.get("commandRuns") or []
    replacements = []
    for cr in runs:
        start = cr.get("startIndex")
        length = cr.get("length")
        if start is None or not length:
            continue
        raw_url = (
            (((cr.get("onTap") or {}).get("innertubeCommand") or {}).get("urlEndpoint") or {}).get("url")
            or ""
        )
        if not raw_url:
            continue
        # Unwrap youtube.com/redirect?q=<REAL_URL>
        if "youtube.com/redirect" in raw_url:
            qs = parse_qs(urlparse(raw_url).query)
            if qs.get("q"):
                raw_url = qs["q"][0]
        if raw_url.startswith(("http://", "https://")):
            replacements.append((int(start), int(start) + int(length), raw_url))

    # Apply replacements from end to start so character offsets stay valid
    # (YouTube offsets can be UTF-16 code units; guard with slice check)
    try:
        utf16 = content.encode("utf-16-le")
        for s_idx, e_idx, full_url in sorted(replacements, key=lambda x: x[0], reverse=True):
            byte_s, byte_e = s_idx * 2, e_idx * 2
            if 0 <= byte_s < byte_e <= len(utf16):
                orig_slice = utf16[byte_s:byte_e].decode("utf-16-le", errors="ignore")
                if orig_slice.startswith("http") or "..." in orig_slice or "…" in orig_slice or "." in orig_slice:
                    utf16 = utf16[:byte_s] + full_url.encode("utf-16-le") + utf16[byte_e:]
        return utf16.decode("utf-16-le", errors="replace")
    except Exception:
        return content


def _extract_from_next_json(data: dict, vid: str):
    """Extract title, author, and full description from an Innertube /next payload."""
    owners = []
    _find_key_recursive(data, "videoSecondaryInfoRenderer", owners, max_hits=1)
    if not owners:
        return None
    sec = owners[0]
    ad = sec.get("attributedDescription") or {}
    desc = _expand_attributed_description(ad)
    if not desc:
        return None

    owner_runs = (((sec.get("owner") or {}).get("videoOwnerRenderer") or {}).get("title") or {}).get("runs") or []
    author = "".join(x.get("text", "") for x in owner_runs)

    primaries = []
    _find_key_recursive(data, "videoPrimaryInfoRenderer", primaries, max_hits=1)
    title = ""
    if primaries:
        t_runs = (primaries[0].get("title") or {}).get("runs") or []
        title = "".join(x.get("text", "") for x in t_runs)

    return {
        "video_id": vid,
        "title": title or f"YouTube Video ({vid})",
        "author": author,
        "duration_seconds": 0,
        "duration": "",
        "view_count": None,
        "description": desc,
        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        "watch_url": f"https://www.youtube.com/watch?v={vid}",
        "source": "innertube_next",
        "description_unavailable": False,
    }


def fetch_youtube_metadata(vid: str):
    """
    Fetch title, author, duration, description, and thumbnail from YouTube.
    Strategy order:
      1. Official YouTube Data API v3 (if YOUTUBE_API_KEY env var is set) — 100% reliable on Vercel
      2. Innertube /player (WEB, then MWEB)
      3. Innertube /next (parses attributedDescription + commandRuns for full URLs)
      4. Watch page HTML (ytInitialPlayerResponse / ytInitialData)
      5. oEmbed fallback (marks description_unavailable=True so UI never misleads)
    """
    attempts = []

    # Strategy 1: Official YouTube Data API v3
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if api_key:
        try:
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,contentDetails",
                    "id": vid,
                    "key": api_key,
                },
                timeout=5,
            )
            if r.status_code == 200:
                items = r.json().get("items") or []
                if items:
                    snip = items[0].get("snippet") or {}
                    cd = items[0].get("contentDetails") or {}
                    thumbs = snip.get("thumbnails") or {}
                    thumb = (
                        (thumbs.get("maxres") or thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
                        or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    )
                    dur_sec = parse_iso_duration(cd.get("duration", ""))
                    return {
                        "video_id": vid,
                        "title": snip.get("title", ""),
                        "author": snip.get("channelTitle", ""),
                        "duration_seconds": dur_sec,
                        "duration": format_duration(dur_sec),
                        "view_count": None,
                        "description": snip.get("description", "") or "",
                        "thumbnail": thumb,
                        "watch_url": f"https://www.youtube.com/watch?v={vid}",
                        "source": "youtube_data_api",
                        "description_unavailable": False,
                        "attempts": attempts,
                    }
                attempts.append("api:empty")
            else:
                attempts.append(f"api:{r.status_code}")
        except Exception as e:
            attempts.append(f"api:err:{type(e).__name__}")

    # Strategy 2: Innertube Player API (WEB, then MWEB)
    player_clients = [
        ("WEB", "2.20241126.01.00", HTTP_HEADERS["User-Agent"]),
        ("MWEB", "2.20241126.01.00", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"),
    ]
    for cname, cver, ua in player_clients:
        try:
            payload = {
                "context": {
                    "client": {
                        "clientName": cname,
                        "clientVersion": cver,
                        "hl": "en",
                        "gl": "US",
                    }
                },
                "videoId": vid,
            }
            r = requests.post(
                "https://www.youtube.com/youtubei/v1/player",
                json=payload,
                headers={"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9"},
                timeout=4,
            )
            if r.status_code == 200:
                data = r.json()
                vd = data.get("videoDetails") or {}
                desc = vd.get("shortDescription") or ""
                if vd.get("title") and desc:
                    thumbs = (vd.get("thumbnail") or {}).get("thumbnails") or []
                    thumb = thumbs[-1]["url"] if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    return {
                        "video_id": vid,
                        "title": vd.get("title", ""),
                        "author": vd.get("author", ""),
                        "duration_seconds": int(vd.get("lengthSeconds") or 0),
                        "duration": format_duration(vd.get("lengthSeconds")),
                        "view_count": vd.get("viewCount"),
                        "description": desc,
                        "thumbnail": thumb,
                        "watch_url": f"https://www.youtube.com/watch?v={vid}",
                        "source": f"innertube_{cname.lower()}",
                        "description_unavailable": False,
                        "attempts": attempts,
                    }
                pstatus = (data.get("playabilityStatus") or {}).get("status") or "no_desc"
                attempts.append(f"player_{cname.lower()}:{pstatus}")
            else:
                attempts.append(f"player_{cname.lower()}:{r.status_code}")
        except Exception as e:
            attempts.append(f"player_{cname.lower()}:err:{type(e).__name__}")

    # Strategy 3: Innertube /next API (different endpoint; often works when /player is gated)
    try:
        p_next = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": "2.20241126.01.00",
                    "hl": "en",
                    "gl": "US",
                }
            },
            "videoId": vid,
        }
        r = requests.post(
            "https://www.youtube.com/youtubei/v1/next",
            json=p_next,
            headers=HTTP_HEADERS,
            timeout=4.5,
        )
        if r.status_code == 200:
            parsed = _extract_from_next_json(r.json(), vid)
            if parsed:
                parsed["attempts"] = attempts
                return parsed
            attempts.append("next:no_desc")
        else:
            attempts.append(f"next:{r.status_code}")
    except Exception as e:
        attempts.append(f"next:err:{type(e).__name__}")

    # Strategy 4: Watch page HTML scraping ytInitialPlayerResponse / ytInitialData
    try:
        r = requests.get(
            f"https://www.youtube.com/watch?v={vid}",
            headers=HTTP_HEADERS,
            timeout=4.5,
        )
        if r.status_code == 200:
            m = re.search(r"ytInitialPlayerResponse\s*=\s*(\{.+?\});", r.text)
            if m:
                data = json.loads(m.group(1))
                vd = data.get("videoDetails") or {}
                desc = vd.get("shortDescription") or ""
                if vd.get("title") and desc:
                    thumbs = (vd.get("thumbnail") or {}).get("thumbnails") or []
                    thumb = thumbs[-1]["url"] if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    return {
                        "video_id": vid,
                        "title": vd.get("title", ""),
                        "author": vd.get("author", ""),
                        "duration_seconds": int(vd.get("lengthSeconds") or 0),
                        "duration": format_duration(vd.get("lengthSeconds")),
                        "view_count": vd.get("viewCount"),
                        "description": desc,
                        "thumbnail": thumb,
                        "watch_url": f"https://www.youtube.com/watch?v={vid}",
                        "source": "html_player",
                        "description_unavailable": False,
                        "attempts": attempts,
                    }
            m2 = re.search(r"var\s+ytInitialData\s*=\s*(\{.+?\});", r.text)
            if m2:
                parsed = _extract_from_next_json(json.loads(m2.group(1)), vid)
                if parsed:
                    parsed["source"] = "html_initial_data"
                    parsed["attempts"] = attempts
                    return parsed
            attempts.append("html:no_desc")
        else:
            attempts.append(f"html:{r.status_code}")
    except Exception as e:
        attempts.append(f"html:err:{type(e).__name__}")

    # Strategy 5: oEmbed fallback (explicitly marks description_unavailable=True!)
    try:
        r = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
            timeout=3,
        )
        if r.status_code == 200:
            meta = r.json()
            return {
                "video_id": vid,
                "title": meta.get("title", f"YouTube Video ({vid})"),
                "author": meta.get("author_name", ""),
                "duration_seconds": 0,
                "duration": "",
                "view_count": None,
                "description": "",
                "thumbnail": meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "watch_url": f"https://www.youtube.com/watch?v={vid}",
                "source": "oembed",
                "description_unavailable": True,
                "attempts": attempts,
            }
        attempts.append(f"oembed:{r.status_code}")
    except Exception as e:
        attempts.append(f"oembed:err:{type(e).__name__}")

    return None


def _clean_label(text: str) -> str:
    """Clean extracted description text to serve as a readable link label."""
    if not text:
        return ""
    cleaned = re.sub(r"https?://\S+", "", text)
    cleaned = re.sub(r"^[\s\-–—:|>•*📌📎👉🔗⬇️👇📚📝✅✨🔥🎯💡📖📲]+", "", cleaned)
    cleaned = re.sub(r"[\s\-–—:|>👉🔗⬇️👇]+$", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if len(cleaned) > 95:
        cleaned = cleaned[:92].rstrip() + "..."
    return cleaned


def extract_chapters(description: str, vid: str):
    """Extract timestamp chapters from a YouTube video description."""
    chapters = []
    seen = set()
    for line in description.splitlines():
        if "http://" in line or "https://" in line:
            continue
        m = CHAPTER_RE.match(line)
        if not m:
            continue
        ts, title = m.group(1), m.group(2).strip()
        secs = timestamp_to_seconds(ts)
        title = _clean_label(title)
        if not title or len(title) < 2 or secs in seen:
            continue
        seen.add(secs)
        chapters.append({
            "time": ts,
            "seconds": secs,
            "title": title,
            "url": f"https://youtu.be/{vid}?t={secs}",
        })
    return chapters


def classify_link(label: str, original_url: str, resolved_url: str, content_type: str):
    """Assign category ('notes_pdf', 'community', 'youtube', 'other'), score, and badge."""
    domain = get_domain(resolved_url)
    orig_domain = get_domain(original_url)
    dl_info = build_direct_download(resolved_url)

    is_pdf_mime = "application/pdf" in content_type
    is_ppt_mime = (
        "presentationml" in content_type
        or "ms-powerpoint" in content_type
        or "powerpoint" in content_type
    )
    if is_pdf_mime and dl_info["kind"] == "web":
        dl_info = {
            "kind": "direct_pdf",
            "badge": "Direct PDF",
            "direct_download_url": resolved_url,
            "download_label": "Download PDF",
            "secondary_download_url": None,
        }
    elif is_ppt_mime and dl_info["kind"] == "web":
        dl_info = {
            "kind": "direct_ppt",
            "badge": "Direct PPTX",
            "direct_download_url": resolved_url,
            "download_label": "Download PPTX",
            "secondary_download_url": None,
        }

    label_has_notes = bool(NOTES_KEYWORDS.search(label))
    label_high_intent = bool(HIGH_INTENT_NOTES_RE.search(label))
    url_has_notes = bool(NOTES_KEYWORDS.search(resolved_url))
    is_doc_domain = domain in DOC_DOMAINS or any(domain.endswith("." + d) for d in ("dropbox.com", "sharepoint.com", "notion.so", "notion.site"))
    is_yt = domain in YOUTUBE_DOMAINS or orig_domain in YOUTUBE_DOMAINS
    is_community = domain in COMMUNITY_DOMAINS

    if dl_info["kind"] in ("direct_pdf", "direct_ppt", "gslides", "gdocs", "gsheets", "gdrive_file", "dropbox"):
        category = "notes_pdf"
        score = 100
    elif dl_info["kind"] in ("gdrive_folder", "gdrive", "direct_doc") or is_doc_domain:
        category = "notes_pdf"
        score = 90
    elif label_high_intent and not is_yt and not is_community:
        category = "notes_pdf"
        score = 84
    elif label_has_notes and not is_yt and not is_community:
        category = "notes_pdf"
        score = 72
    elif url_has_notes and not is_yt and not is_community:
        category = "notes_pdf"
        score = 65
    elif is_community or ("play.google.com" in resolved_url and label_has_notes):
        category = "community"
        score = 50 if label_has_notes else 30
    elif is_yt:
        category = "youtube"
        score = 20
    else:
        category = "other"
        score = 10

    badge = dl_info.get("badge")
    if not badge:
        if "t.me" in domain or "telegram" in domain:
            badge = "Telegram"
        elif "whatsapp" in domain:
            badge = "WhatsApp"
        elif "discord" in domain:
            badge = "Discord"
        elif "play.google.com" in domain:
            badge = "Google Play App"
        elif "apps.apple.com" in domain:
            badge = "App Store"
        elif is_doc_domain:
            badge = domain
        elif is_yt:
            badge = "Playlist" if "list=" in resolved_url else "YouTube"
        else:
            badge = domain or "External Link"

    return {
        "category": category,
        "score": score,
        "kind": dl_info["kind"],
        "badge": badge,
        "direct_download_url": dl_info.get("direct_download_url"),
        "download_label": dl_info.get("download_label"),
        "secondary_download_url": dl_info.get("secondary_download_url"),
        "secondary_label": dl_info.get("secondary_label"),
    }


def extract_and_resolve_links(description: str):
    """
    Parse every URL in the YouTube description with contextual labels,
    resolve likely shortened/notes links in parallel, and classify them.
    """
    lines = description.splitlines()
    raw_items = {}  # url -> dict

    prev_nonempty_label = ""
    for line in lines:
        stripped = line.strip()
        if not stripped:
            prev_nonempty_label = ""
            continue
        if re.fullmatch(r"[-_=*~]{3,}", stripped):
            prev_nonempty_label = ""
            continue

        matches = [clean_url(u) for u in URL_RE.findall(line)]
        if not matches:
            if not SKIP_LABEL_WORDS.match(stripped) and not CHAPTER_RE.match(stripped):
                prev_nonempty_label = _clean_label(stripped)
            continue

        # Extract label before URL on the same line
        first_pos = line.find(matches[0])
        inline_label = _clean_label(line[:first_pos])
        label = inline_label or prev_nonempty_label

        for url in matches:
            if url not in raw_items:
                raw_items[url] = {
                    "original_url": url,
                    "resolved_url": url,
                    "content_type": "",
                    "label": label or get_domain(url) or "Link",
                    "was_shortened": False,
                }
            elif label and raw_items[url]["label"] in ("Link", get_domain(url)):
                raw_items[url]["label"] = label

        prev_nonempty_label = ""

    items = list(raw_items.values())

    # Pick top candidate shortened/notes URLs to resolve in parallel (stay fast on Vercel)
    to_resolve = []
    for idx, item in enumerate(items):
        orig = item["original_url"]
        dom = get_domain(orig)
        if dom in YOUTUBE_DOMAINS or dom in COMMUNITY_DOMAINS:
            continue
        dl_info = build_direct_download(orig)
        if dl_info["kind"] != "web":
            continue
        is_shortener = dom in SHORTENER_DOMAINS
        has_notes_hint = bool(NOTES_KEYWORDS.search(item["label"]))
        if is_shortener or has_notes_hint:
            # Prioritize notes-hinted links first
            priority = 0 if (is_shortener and has_notes_hint) else (1 if has_notes_hint else 2)
            to_resolve.append((priority, idx, orig))

    to_resolve.sort(key=lambda x: x[0])
    to_resolve = to_resolve[:5]  # Cap at 5 priority links to stay well under Vercel 10s timeout

    if to_resolve:
        pool = ThreadPoolExecutor(max_workers=5)
        try:
            futures = {
                pool.submit(resolve_redirect_url, url, 4, 2.2): idx
                for _, idx, url in to_resolve
            }
            for fut in as_completed(futures, timeout=4.5):
                idx = futures[fut]
                try:
                    final_url, ctype = fut.result()
                    if final_url and final_url != items[idx]["original_url"]:
                        items[idx]["resolved_url"] = final_url
                        items[idx]["was_shortened"] = True
                    if ctype:
                        items[idx]["content_type"] = ctype
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    # Classify & group
    grouped = {
        "notes_pdf": [],
        "community": [],
        "youtube": [],
        "other": [],
    }
    for item in items:
        meta = classify_link(
            item["label"],
            item["original_url"],
            item["resolved_url"],
            item["content_type"],
        )
        enriched = {
            "label": item["label"],
            "url": item["resolved_url"],
            "original_url": item["original_url"],
            "was_shortened": item["was_shortened"],
            "domain": get_domain(item["resolved_url"]),
            **meta,
        }
        grouped[meta["category"]].append(enriched)

    for key in grouped:
        grouped[key].sort(key=lambda x: (-x["score"], x["label"].lower()))

    return grouped


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>SlideGrab — Extract Lecture PDFs & Notes from YouTube</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg: #09090b;
            --surface: rgba(24, 24, 27, 0.78);
            --surface-solid: #111114;
            --surface-hover: #1a1a20;
            --border: rgba(255, 255, 255, 0.08);
            --border-strong: rgba(255, 255, 255, 0.14);
            --text: #fafafa;
            --text-secondary: #a1a1aa;
            --text-muted: #71717a;
            --accent: #6366f1;
            --accent-hover: #818cf8;
            --accent-glow: rgba(99, 102, 241, 0.22);
            --emerald: #10b981;
            --emerald-bg: rgba(16, 185, 129, 0.12);
            --emerald-border: rgba(16, 185, 129, 0.28);
            --amber: #f59e0b;
            --amber-bg: rgba(245, 158, 11, 0.12);
            --amber-border: rgba(245, 158, 11, 0.28);
            --sky: #38bdf8;
            --sky-bg: rgba(56, 189, 248, 0.12);
            --danger: #f43f5e;
            --danger-bg: rgba(244, 63, 94, 0.1);
            --radius: 14px;
            --radius-lg: 20px;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        html, body {
            background-color: var(--bg);
            color: var(--text);
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            min-height: 100vh;
            -webkit-font-smoothing: antialiased;
            line-height: 1.5;
        }

        /* Subtle ambient top glow + fine grid texture */
        .ambient-bg {
            position: fixed;
            inset: 0;
            pointer-events: none;
            z-index: 0;
            background:
                radial-gradient(ellipse 70% 45% at 50% -10%, rgba(99, 102, 241, 0.18), transparent 68%),
                radial-gradient(ellipse 40% 30% at 85% 15%, rgba(16, 185, 129, 0.08), transparent 60%),
                linear-gradient(rgba(255, 255, 255, 0.018) 1px, transparent 1px),
                linear-gradient(90deg, rgba(255, 255, 255, 0.018) 1px, transparent 1px);
            background-size: 100% 100%, 100% 100%, 48px 48px, 48px 48px;
            mask-image: radial-gradient(ellipse 100% 75% at 50% 0%, black 40%, transparent 100%);
        }

        .container {
            position: relative;
            z-index: 1;
            max-width: 920px;
            margin: 0 auto;
            padding: 0 20px;
        }

        /* Navbar */
        .navbar {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 20px 0;
            border-bottom: 1px solid var(--border);
        }

        .brand {
            display: flex;
            align-items: center;
            gap: 10px;
            text-decoration: none;
            color: var(--text);
            font-weight: 700;
            font-size: 1.05rem;
            letter-spacing: -0.02em;
        }

        .brand-mark {
            width: 34px;
            height: 34px;
            border-radius: 10px;
            background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
            display: grid;
            place-items: center;
            box-shadow: 0 4px 16px rgba(99, 102, 241, 0.35);
        }

        .nav-right {
            display: flex;
            align-items: center;
            gap: 10px;
        }

        .nav-pill {
            font-size: 0.72rem;
            font-weight: 600;
            padding: 5px 10px;
            border-radius: 999px;
            background: rgba(16, 185, 129, 0.1);
            color: #34d399;
            border: 1px solid rgba(16, 185, 129, 0.25);
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }

        .nav-pill::before {
            content: "";
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: #10b981;
            box-shadow: 0 0 8px #10b981;
        }

        .gh-link {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 0.82rem;
            font-weight: 500;
            color: var(--text-secondary);
            text-decoration: none;
            padding: 6px 12px;
            border-radius: 9px;
            border: 1px solid var(--border);
            background: rgba(255, 255, 255, 0.02);
            transition: all 0.18s ease;
        }

        .gh-link:hover {
            color: var(--text);
            border-color: var(--border-strong);
            background: rgba(255, 255, 255, 0.05);
        }

        /* Hero */
        .hero {
            text-align: center;
            padding: 56px 0 32px;
        }

        .eyebrow {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            font-size: 0.78rem;
            font-weight: 500;
            color: #c7d2fe;
            background: rgba(99, 102, 241, 0.1);
            border: 1px solid rgba(99, 102, 241, 0.25);
            padding: 6px 14px;
            border-radius: 999px;
            margin-bottom: 22px;
        }

        .hero h1 {
            font-size: clamp(2rem, 5vw, 3.2rem);
            font-weight: 800;
            letter-spacing: -0.04em;
            line-height: 1.08;
            margin-bottom: 16px;
            background: linear-gradient(180deg, #ffffff 30%, #a1a1aa 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .hero p {
            max-width: 560px;
            margin: 0 auto 30px;
            font-size: 1.02rem;
            color: var(--text-secondary);
        }

        /* Search command bar */
        .search-shell {
            max-width: 720px;
            margin: 0 auto;
            background: var(--surface);
            border: 1px solid var(--border-strong);
            border-radius: 16px;
            padding: 8px;
            display: flex;
            align-items: center;
            gap: 8px;
            box-shadow: 0 24px 60px -20px rgba(0, 0, 0, 0.7), 0 0 0 1px rgba(255,255,255,0.03) inset;
            backdrop-filter: blur(16px);
            transition: border-color 0.2s ease, box-shadow 0.2s ease;
        }

        .search-shell:focus-within {
            border-color: rgba(99, 102, 241, 0.65);
            box-shadow: 0 24px 60px -20px rgba(0, 0, 0, 0.7), 0 0 0 4px var(--accent-glow);
        }

        .input-icon {
            padding-left: 12px;
            color: var(--text-muted);
            display: flex;
            align-items: center;
            flex-shrink: 0;
        }

        .url-input {
            flex: 1;
            min-width: 0;
            background: transparent;
            border: none;
            outline: none;
            color: var(--text);
            font-size: 0.96rem;
            font-family: inherit;
            padding: 12px 6px;
        }

        .url-input::placeholder {
            color: var(--text-muted);
        }

        .paste-btn {
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid var(--border);
            color: var(--text-secondary);
            font-size: 0.78rem;
            font-weight: 500;
            padding: 8px 12px;
            border-radius: 10px;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            gap: 5px;
            transition: all 0.15s ease;
            flex-shrink: 0;
        }

        .paste-btn:hover {
            background: rgba(255, 255, 255, 0.1);
            color: var(--text);
        }

        .submit-btn {
            background: linear-gradient(135deg, #6366f1 0%, #4f46e5 100%);
            color: #ffffff;
            border: none;
            font-family: inherit;
            font-size: 0.92rem;
            font-weight: 600;
            padding: 12px 22px;
            border-radius: 11px;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            white-space: nowrap;
            box-shadow: 0 6px 20px -4px rgba(99, 102, 241, 0.55);
            transition: transform 0.15s ease, opacity 0.15s ease, box-shadow 0.15s ease;
            flex-shrink: 0;
        }

        .submit-btn:hover:not(:disabled) {
            transform: translateY(-1px);
            box-shadow: 0 10px 24px -4px rgba(99, 102, 241, 0.7);
        }

        .submit-btn:disabled {
            opacity: 0.65;
            cursor: not-allowed;
        }

        .spinner {
            width: 16px;
            height: 16px;
            border: 2px solid rgba(255, 255, 255, 0.3);
            border-top-color: #fff;
            border-radius: 50%;
            animation: spin 0.7s linear infinite;
        }

        @keyframes spin {
            to { transform: rotate(360deg); }
        }

        .sample-row {
            margin-top: 14px;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            flex-wrap: wrap;
            font-size: 0.8rem;
            color: var(--text-muted);
        }

        .sample-chip {
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid var(--border);
            color: var(--text-secondary);
            font-size: 0.78rem;
            padding: 4px 11px;
            border-radius: 999px;
            cursor: pointer;
            transition: all 0.15s ease;
        }

        .sample-chip:hover {
            color: var(--text);
            border-color: var(--border-strong);
            background: rgba(255, 255, 255, 0.08);
        }

        /* Error Banner */
        .error-box {
            max-width: 720px;
            margin: 22px auto 0;
            padding: 14px 18px;
            border-radius: var(--radius);
            background: var(--danger-bg);
            border: 1px solid rgba(244, 63, 94, 0.3);
            color: #fda4af;
            font-size: 0.9rem;
            display: none;
            align-items: center;
            gap: 10px;
        }

        /* Loading skeleton */
        .loading-box {
            max-width: 720px;
            margin: 34px auto 0;
            padding: 28px;
            border-radius: var(--radius-lg);
            background: var(--surface);
            border: 1px solid var(--border);
            text-align: center;
            display: none;
        }

        .loading-box .loader-ring {
            width: 36px;
            height: 36px;
            border: 3px solid rgba(99, 102, 241, 0.2);
            border-top-color: var(--accent);
            border-radius: 50%;
            margin: 0 auto 14px;
            animation: spin 0.75s linear infinite;
        }

        .loading-title {
            font-weight: 600;
            font-size: 0.98rem;
            margin-bottom: 4px;
        }

        .loading-sub {
            font-size: 0.84rem;
            color: var(--text-muted);
        }

        /* Feature strip shown before first search */
        .features-strip {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 14px;
            margin-top: 48px;
        }

        .feat-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 20px;
            backdrop-filter: blur(12px);
        }

        .feat-icon {
            width: 36px;
            height: 36px;
            border-radius: 10px;
            display: grid;
            place-items: center;
            margin-bottom: 14px;
            background: rgba(99, 102, 241, 0.12);
            border: 1px solid rgba(99, 102, 241, 0.22);
            color: #a5b4fc;
        }

        .feat-icon.green {
            background: var(--emerald-bg);
            border-color: var(--emerald-border);
            color: #34d399;
        }

        .feat-icon.amber {
            background: var(--amber-bg);
            border-color: var(--amber-border);
            color: #fbbf24;
        }

        .feat-card h3 {
            font-size: 0.94rem;
            font-weight: 600;
            margin-bottom: 6px;
        }

        .feat-card p {
            font-size: 0.82rem;
            color: var(--text-secondary);
            line-height: 1.5;
        }

        /* Results container */
        .results {
            margin-top: 32px;
            display: none;
            animation: fadeUp 0.35s ease;
        }

        @keyframes fadeUp {
            from { opacity: 0; transform: translateY(12px); }
            to { opacity: 1; transform: translateY(0); }
        }

        /* Video summary card */
        .video-card {
            display: grid;
            grid-template-columns: 240px 1fr;
            gap: 20px;
            padding: 18px;
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius-lg);
            backdrop-filter: blur(16px);
            margin-bottom: 24px;
        }

        .thumb-wrap {
            position: relative;
            border-radius: 12px;
            overflow: hidden;
            aspect-ratio: 16 / 9;
            background: #18181b;
            border: 1px solid var(--border);
        }

        .thumb-wrap img {
            width: 100%;
            height: 100%;
            object-fit: cover;
            display: block;
        }

        .duration-badge {
            position: absolute;
            right: 8px;
            bottom: 8px;
            background: rgba(0, 0, 0, 0.82);
            color: #fff;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.72rem;
            font-weight: 500;
            padding: 2px 7px;
            border-radius: 6px;
            backdrop-filter: blur(4px);
        }

        .video-meta {
            display: flex;
            flex-direction: column;
            justify-content: center;
            min-width: 0;
        }

        .video-title {
            font-size: 1.12rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            line-height: 1.35;
            margin-bottom: 6px;
        }

        .video-author {
            font-size: 0.86rem;
            color: var(--text-secondary);
            margin-bottom: 14px;
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
        }

        .video-author a {
            color: #a5b4fc;
            text-decoration: none;
        }

        .video-author a:hover {
            text-decoration: underline;
        }

        .stat-pills {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
        }

        .stat-pill {
            font-size: 0.76rem;
            font-weight: 600;
            padding: 5px 11px;
            border-radius: 8px;
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid var(--border);
            color: var(--text-secondary);
        }

        .stat-pill.highlight {
            background: var(--emerald-bg);
            border-color: var(--emerald-border);
            color: #34d399;
        }

        /* Section headers */
        .section-head {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 12px;
            gap: 10px;
        }

        .section-title {
            font-size: 1rem;
            font-weight: 700;
            letter-spacing: -0.015em;
            display: inline-flex;
            align-items: center;
            gap: 8px;
        }

        .count-badge {
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.72rem;
            padding: 2px 8px;
            border-radius: 999px;
            background: rgba(255, 255, 255, 0.06);
            color: var(--text-secondary);
        }

        /* Priority Notes / PDF cards */
        .notes-grid {
            display: flex;
            flex-direction: column;
            gap: 12px;
            margin-bottom: 28px;
        }

        .link-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 18px 20px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
            transition: border-color 0.18s ease, background 0.18s ease, transform 0.18s ease;
        }

        .link-card:hover {
            border-color: var(--border-strong);
            background: var(--surface-hover);
        }

        .link-card.priority {
            border-color: var(--emerald-border);
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.07) 0%, rgba(24, 24, 27, 0.88) 60%);
        }

        .link-card.priority:hover {
            border-color: rgba(16, 185, 129, 0.5);
            transform: translateY(-1px);
        }

        .link-left {
            display: flex;
            align-items: flex-start;
            gap: 14px;
            min-width: 0;
            flex: 1;
        }

        .file-icon {
            width: 42px;
            height: 42px;
            border-radius: 11px;
            display: grid;
            place-items: center;
            flex-shrink: 0;
            background: var(--emerald-bg);
            border: 1px solid var(--emerald-border);
            color: #34d399;
        }

        .file-icon.neutral {
            background: rgba(255, 255, 255, 0.05);
            border-color: var(--border);
            color: var(--text-secondary);
        }

        .file-icon.sky {
            background: var(--sky-bg);
            border-color: rgba(56, 189, 248, 0.25);
            color: #38bdf8;
        }

        .link-info {
            min-width: 0;
            flex: 1;
        }

        .link-label {
            font-weight: 600;
            font-size: 0.95rem;
            color: var(--text);
            margin-bottom: 5px;
            word-break: break-word;
        }

        .link-sub {
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
        }

        .type-badge {
            font-size: 0.7rem;
            font-weight: 600;
            padding: 2px 8px;
            border-radius: 6px;
            background: var(--emerald-bg);
            color: #34d399;
            border: 1px solid var(--emerald-border);
            letter-spacing: 0.01em;
        }

        .type-badge.neutral {
            background: rgba(255, 255, 255, 0.05);
            color: var(--text-secondary);
            border-color: var(--border);
        }

        .type-badge.sky {
            background: var(--sky-bg);
            color: #38bdf8;
            border-color: rgba(56, 189, 248, 0.25);
        }

        .url-preview {
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.74rem;
            color: var(--text-muted);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            max-width: 380px;
        }

        .link-actions {
            display: flex;
            align-items: center;
            gap: 8px;
            flex-shrink: 0;
            flex-wrap: wrap;
        }

        .btn-action {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            text-decoration: none;
            font-size: 0.82rem;
            font-weight: 600;
            padding: 9px 14px;
            border-radius: 10px;
            border: 1px solid var(--border);
            background: rgba(255, 255, 255, 0.05);
            color: var(--text);
            cursor: pointer;
            transition: all 0.15s ease;
            white-space: nowrap;
        }

        .btn-action:hover {
            background: rgba(255, 255, 255, 0.1);
            border-color: var(--border-strong);
        }

        .btn-action.primary {
            background: #10b981;
            border-color: #10b981;
            color: #052e16;
            box-shadow: 0 4px 14px -2px rgba(16, 185, 129, 0.45);
        }

        .btn-action.primary:hover {
            background: #34d399;
            border-color: #34d399;
        }

        .btn-action.icon-only {
            padding: 9px;
            color: var(--text-secondary);
        }

        /* Empty notes notice */
        .empty-state {
            background: var(--surface);
            border: 1px dashed var(--border-strong);
            border-radius: var(--radius);
            padding: 28px 24px;
            text-align: center;
            margin-bottom: 26px;
        }

        .empty-state h4 {
            font-size: 0.98rem;
            font-weight: 600;
            margin-bottom: 6px;
        }

        .empty-state p {
            font-size: 0.86rem;
            color: var(--text-secondary);
            max-width: 520px;
            margin: 0 auto 14px;
        }

        /* Tabs */
        .tabs-bar {
            display: flex;
            gap: 6px;
            padding: 5px;
            background: var(--surface-solid);
            border: 1px solid var(--border);
            border-radius: 12px;
            overflow-x: auto;
            margin-bottom: 14px;
        }

        .tab-btn {
            background: transparent;
            border: none;
            color: var(--text-secondary);
            font-family: inherit;
            font-size: 0.82rem;
            font-weight: 500;
            padding: 8px 14px;
            border-radius: 8px;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            gap: 7px;
            white-space: nowrap;
            transition: all 0.15s ease;
        }

        .tab-btn:hover {
            color: var(--text);
            background: rgba(255, 255, 255, 0.04);
        }

        .tab-btn.active {
            background: rgba(99, 102, 241, 0.16);
            color: #c7d2fe;
            font-weight: 600;
        }

        .tab-panel {
            display: none;
        }

        .tab-panel.active {
            display: block;
        }

        /* Chapter rows */
        .chapter-list {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            overflow: hidden;
        }

        .chapter-row {
            display: flex;
            align-items: center;
            gap: 14px;
            padding: 12px 18px;
            text-decoration: none;
            color: var(--text);
            border-bottom: 1px solid var(--border);
            transition: background 0.15s ease;
        }

        .chapter-row:last-child {
            border-bottom: none;
        }

        .chapter-row:hover {
            background: var(--surface-hover);
        }

        .chapter-time {
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.78rem;
            font-weight: 500;
            color: #a5b4fc;
            background: rgba(99, 102, 241, 0.12);
            border: 1px solid rgba(99, 102, 241, 0.22);
            padding: 3px 9px;
            border-radius: 6px;
            min-width: 62px;
            text-align: center;
            flex-shrink: 0;
        }

        .chapter-title {
            font-size: 0.88rem;
            color: var(--text);
            flex: 1;
        }

        /* Raw description viewer */
        .desc-box {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 20px;
            font-size: 0.85rem;
            color: var(--text-secondary);
            white-space: pre-wrap;
            word-break: break-word;
            max-height: 400px;
            overflow-y: auto;
            line-height: 1.65;
        }

        /* Toast */
        .toast {
            position: fixed;
            bottom: 24px;
            left: 50%;
            transform: translateX(-50%) translateY(20px);
            background: #18181b;
            color: #fafafa;
            border: 1px solid var(--border-strong);
            padding: 10px 18px;
            border-radius: 10px;
            font-size: 0.84rem;
            font-weight: 500;
            box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
            opacity: 0;
            pointer-events: none;
            transition: all 0.22s ease;
            z-index: 100;
        }

        .toast.show {
            opacity: 1;
            transform: translateX(-50%) translateY(0);
        }

        /* Footer */
        footer {
            margin-top: 64px;
            padding: 24px 0 36px;
            border-top: 1px solid var(--border);
            text-align: center;
            font-size: 0.8rem;
            color: var(--text-muted);
        }

        footer a {
            color: var(--text-secondary);
            text-decoration: none;
        }

        footer a:hover {
            color: var(--text);
            text-decoration: underline;
        }

        /* Responsive */
        @media (max-width: 720px) {
            .search-shell {
                flex-wrap: wrap;
                padding: 10px;
            }
            .url-input {
                flex: 1 1 calc(100% - 44px);
            }
            .paste-btn {
                display: none;
            }
            .submit-btn {
                width: 100%;
            }
            .features-strip {
                grid-template-columns: 1fr;
            }
            .video-card {
                grid-template-columns: 1fr;
            }
            .link-card {
                flex-direction: column;
                align-items: stretch;
            }
            .link-actions {
                justify-content: flex-start;
            }
            .url-preview {
                max-width: 240px;
            }
            .nav-pill {
                display: none;
            }
        }
    </style>
</head>
<body>
    <div class="ambient-bg"></div>

    <div class="container">
        <!-- Navbar -->
        <nav class="navbar">
            <a class="brand" href="/">
                <span class="brand-mark">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
                        <polyline points="14 2 14 8 20 8"/>
                        <line x1="8" y1="13" x2="16" y2="13"/>
                        <line x1="8" y1="17" x2="13" y2="17"/>
                    </svg>
                </span>
                SlideGrab
            </a>
            <div class="nav-right">
                <span class="nav-pill">Live Link Extractor</span>
                <a class="gh-link" href="https://github.com/krishnawararkar15-droid/youtube-video-ppt" target="_blank" rel="noopener">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
                        <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.57.1.78-.25.78-.55v-2.13c-3.2.7-3.87-1.36-3.87-1.36-.52-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.76 2.7 1.25 3.36.96.1-.75.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.68 0-1.26.45-2.28 1.19-3.09-.12-.29-.52-1.46.11-3.04 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.78 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.58.23 2.75.11 3.04.74.81 1.19 1.83 1.19 3.09 0 4.41-2.69 5.39-5.25 5.67.41.36.78 1.06.78 2.13v3.16c0 .3.21.66.79.55A11.5 11.5 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5z"/>
                    </svg>
                    GitHub
                </a>
            </div>
        </nav>

        <!-- Hero -->
        <section class="hero">
            <div class="eyebrow">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
                    <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>
                </svg>
                Instant YouTube Description Scanner
            </div>
            <h1>Get Lecture PDFs &amp; Notes<br>in One Click</h1>
            <p>Paste any YouTube lecture URL. We scan its description, unwrap shortened links, and pull out direct PDF, Google Drive, Slides, and chapter jump links.</p>

            <form id="extractForm" class="search-shell">
                <span class="input-icon">
                    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/>
                        <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>
                    </svg>
                </span>
                <input
                    type="text"
                    id="videoUrl"
                    class="url-input"
                    placeholder="https://www.youtube.com/watch?v=... or youtu.be/..."
                    autocomplete="off"
                    required
                />
                <button type="button" id="pasteBtn" class="paste-btn" title="Paste from clipboard">
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <rect x="9" y="9" width="13" height="13" rx="2"/>
                        <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
                    </svg>
                    Paste
                </button>
                <button type="submit" id="submitBtn" class="submit-btn">
                    <span id="submitBtnLabel">Find PDF &amp; Notes</span>
                </button>
            </form>

            <div class="sample-row">
                <span>Try an example:</span>
                <button type="button" class="sample-chip" data-url="https://youtu.be/BhnyTWzIlBA">Ray Optics PDF (Eduniti)</button>
                <button type="button" class="sample-chip" data-url="https://www.youtube.com/live/xya21B_69Xg">JEE Definite Integration (Vora Classes)</button>
            </div>
        </section>

        <!-- Error Banner -->
        <div id="errorBox" class="error-box">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="flex-shrink:0">
                <circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>
            </svg>
            <span id="errorText"></span>
        </div>

        <!-- Loading -->
        <div id="loadingBox" class="loading-box">
            <div class="loader-ring"></div>
            <div class="loading-title">Scanning video description &amp; unwrapping links...</div>
            <div class="loading-sub">Checking for PDFs, Google Drive files, Slides, Telegram links, and chapters.</div>
        </div>

        <!-- Initial Features -->
        <div id="featuresStrip" class="features-strip">
            <div class="feat-card">
                <div class="feat-icon green">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
                        <polyline points="7 10 12 15 17 10"/>
                        <line x1="12" y1="15" x2="12" y2="3"/>
                    </svg>
                </div>
                <h3>Direct PDF &amp; Drive Links</h3>
                <p>Detects Google Drive, Docs, Slides, Dropbox, and direct PDF/PPTX links—with one-click download buttons when available.</p>
            </div>
            <div class="feat-card">
                <div class="feat-icon">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>
                        <polyline points="15 3 21 3 21 9"/>
                        <line x1="10" y1="14" x2="21" y2="3"/>
                    </svg>
                </div>
                <h3>Unwraps Short URLs</h3>
                <p>Automatically follows <code style="font-family:JetBrains Mono,monospace;font-size:0.78rem">shorturl.at</code>, <code style="font-family:JetBrains Mono,monospace;font-size:0.78rem">bit.ly</code>, and other redirects so you see the real destination first.</p>
            </div>
            <div class="feat-card">
                <div class="feat-icon amber">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <circle cx="12" cy="12" r="10"/>
                        <polyline points="12 6 12 12 16 14"/>
                    </svg>
                </div>
                <h3>Chapters &amp; Community</h3>
                <p>Organizes topic timestamps into clickable jump links alongside Telegram groups, apps, and related playlists.</p>
            </div>
        </div>

        <!-- Results -->
        <section id="results" class="results"></section>

        <footer>
            SlideGrab extracts official notes, PDF, and Google Drive links shared in YouTube video descriptions.
            Need screenshot-based slides from a video with no PDF link? Use the open-source local script on
            <a href="https://github.com/krishnawararkar15-droid/youtube-video-ppt" target="_blank" rel="noopener">GitHub</a>.
        </footer>
    </div>

    <div id="toast" class="toast">Link copied to clipboard</div>

    <script>
        const form = document.getElementById('extractForm');
        const urlInput = document.getElementById('videoUrl');
        const submitBtn = document.getElementById('submitBtn');
        const submitBtnLabel = document.getElementById('submitBtnLabel');
        const pasteBtn = document.getElementById('pasteBtn');
        const errorBox = document.getElementById('errorBox');
        const errorText = document.getElementById('errorText');
        const loadingBox = document.getElementById('loadingBox');
        const featuresStrip = document.getElementById('featuresStrip');
        const resultsEl = document.getElementById('results');
        const toastEl = document.getElementById('toast');

        let toastTimer = null;

        function showToast(msg) {
            toastEl.textContent = msg;
            toastEl.classList.add('show');
            clearTimeout(toastTimer);
            toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2200);
        }

        function escapeHtml(str) {
            return String(str ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function safeUrl(url) {
            try {
                const parsed = new URL(url);
                if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
                    return parsed.href;
                }
            } catch (_) {}
            return '#';
        }

        function copyText(text) {
            navigator.clipboard.writeText(text).then(() => {
                showToast('Copied to clipboard');
            }).catch(() => {
                showToast('Could not copy automatically');
            });
        }

        function setLoading(isLoading) {
            submitBtn.disabled = isLoading;
            if (isLoading) {
                submitBtn.innerHTML = '<span class="spinner"></span><span>Scanning...</span>';
                loadingBox.style.display = 'block';
                errorBox.style.display = 'none';
                resultsEl.style.display = 'none';
                featuresStrip.style.display = 'none';
            } else {
                submitBtn.innerHTML = '<span id="submitBtnLabel">Find PDF &amp; Notes</span>';
                loadingBox.style.display = 'none';
            }
        }

        function showError(msg) {
            errorText.textContent = msg;
            errorBox.style.display = 'flex';
            resultsEl.style.display = 'none';
            featuresStrip.style.display = 'grid';
        }

        function iconDownload() {
            return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';
        }

        function iconExternal() {
            return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>';
        }

        function iconCopy() {
            return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
        }

        function iconDoc() {
            return '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>';
        }

        function iconLink() {
            return '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
        }

        function renderLinkCard(item, variant = 'neutral') {
            const url = safeUrl(item.url);
            const dlUrl = item.direct_download_url ? safeUrl(item.direct_download_url) : null;
            const secUrl = item.secondary_download_url ? safeUrl(item.secondary_download_url) : null;
            const isPriority = variant === 'priority';
            const cardCls = isPriority ? 'link-card priority' : 'link-card';
            const iconCls = isPriority ? 'file-icon' : (variant === 'sky' ? 'file-icon sky' : 'file-icon neutral');
            const badgeCls = isPriority ? 'type-badge' : (variant === 'sky' ? 'type-badge sky' : 'type-badge neutral');
            const unwrappedNote = item.was_shortened
                ? `<span class="type-badge neutral" title="Original: ${escapeHtml(item.original_url)}">Unwrapped</span>`
                : '';

            let actionsHtml = '';
            if (dlUrl) {
                actionsHtml += `<a href="${escapeHtml(dlUrl)}" target="_blank" rel="noopener" class="btn-action primary">${iconDownload()} ${escapeHtml(item.download_label || 'Download')}</a>`;
            }
            if (secUrl) {
                actionsHtml += `<a href="${escapeHtml(secUrl)}" target="_blank" rel="noopener" class="btn-action">${iconDownload()} ${escapeHtml(item.secondary_label || 'PPTX')}</a>`;
            }
            if (!dlUrl) {
                actionsHtml += `<a href="${escapeHtml(url)}" target="_blank" rel="noopener" class="btn-action ${isPriority ? 'primary' : ''}">${iconExternal()} Open</a>`;
            } else {
                actionsHtml += `<a href="${escapeHtml(url)}" target="_blank" rel="noopener" class="btn-action">${iconExternal()} View</a>`;
            }
            actionsHtml += `<button type="button" class="btn-action icon-only copy-trigger" data-copy="${escapeHtml(item.url)}" title="Copy URL">${iconCopy()}</button>`;

            return `
                <div class="${cardCls}">
                    <div class="link-left">
                        <div class="${iconCls}">${isPriority ? iconDoc() : iconLink()}</div>
                        <div class="link-info">
                            <div class="link-label">${escapeHtml(item.label)}</div>
                            <div class="link-sub">
                                <span class="${badgeCls}">${escapeHtml(item.badge || 'Link')}</span>
                                ${unwrappedNote}
                                <span class="url-preview" title="${escapeHtml(item.url)}">${escapeHtml(item.url)}</span>
                            </div>
                        </div>
                    </div>
                    <div class="link-actions">${actionsHtml}</div>
                </div>
            `;
        }

        function renderResults(data) {
            const notes = data.links.notes_pdf || [];
            const community = data.links.community || [];
            const youtube = data.links.youtube || [];
            const other = data.links.other || [];
            const chapters = data.chapters || [];
            const totalLinks = notes.length + community.length + youtube.length + other.length;

            // Video Summary Header
            const durationBadge = data.duration
                ? `<span class="duration-badge">${escapeHtml(data.duration)}</span>`
                : '';

            const notesSection = data.description_unavailable
                ? `
                    <div class="empty-state" style="border-color: var(--amber-border); background: var(--amber-bg);">
                        <h4 style="color: #fbbf24;">Could not read this video's description from the cloud server</h4>
                        <p>YouTube temporarily blocked unauthenticated description access from this server's IP — so we could <strong>not</strong> check whether a PDF or Google Drive link is in the description. Add a free <code style="font-family:JetBrains Mono,monospace;font-size:0.8rem">YOUTUBE_API_KEY</code> in Vercel Environment Variables to fix this permanently for every video.</p>
                        <a href="${escapeHtml(safeUrl(data.watch_url))}" target="_blank" rel="noopener" class="btn-action">
                            ${iconExternal()} Open video description on YouTube
                        </a>
                    </div>
                `
                : (notes.length > 0
                ? `
                    <div class="section-head">
                        <div class="section-title">
                            <span>Notes &amp; PDF Links</span>
                            <span class="count-badge">${notes.length}</span>
                        </div>
                    </div>
                    <div class="notes-grid">
                        ${notes.map(item => renderLinkCard(item, 'priority')).join('')}
                    </div>
                `
                : `
                    <div class="empty-state">
                        <h4>No direct PDF or Google Drive link found in this description</h4>
                        <p>Some creators post notes in the <strong>pinned comment</strong>, Telegram channel, or their app instead of the video description.</p>
                        <a href="${escapeHtml(safeUrl(data.watch_url))}" target="_blank" rel="noopener" class="btn-action">
                            ${iconExternal()} Open video to check comments
                        </a>
                    </div>
                `);

            // Build tabs dynamically
            const tabs = [];
            if (chapters.length > 0) {
                tabs.push({ id: 'chapters', label: 'Chapters', count: chapters.length });
            }
            if (community.length > 0) {
                tabs.push({ id: 'community', label: 'Telegram & Apps', count: community.length });
            }
            if (youtube.length + other.length > 0) {
                tabs.push({ id: 'more', label: 'Playlists & More', count: youtube.length + other.length });
            }
            if (data.description) {
                tabs.push({ id: 'desc', label: 'Full Description', count: null });
            }

            let tabsHtml = '';
            if (tabs.length > 0) {
                const buttons = tabs.map((t, i) => `
                    <button type="button" class="tab-btn ${i === 0 ? 'active' : ''}" data-tab="${t.id}">
                        ${escapeHtml(t.label)}
                        ${t.count !== null ? `<span class="count-badge">${t.count}</span>` : ''}
                    </button>
                `).join('');

                const panels = [];
                if (chapters.length > 0) {
                    const active = tabs[0].id === 'chapters' ? 'active' : '';
                    panels.push(`
                        <div class="tab-panel ${active}" id="tab-chapters">
                            <div class="chapter-list">
                                ${chapters.map(c => `
                                    <a href="${escapeHtml(safeUrl(c.url))}" target="_blank" rel="noopener" class="chapter-row">
                                        <span class="chapter-time">${escapeHtml(c.time)}</span>
                                        <span class="chapter-title">${escapeHtml(c.title)}</span>
                                        <span style="color:var(--text-muted)">${iconExternal()}</span>
                                    </a>
                                `).join('')}
                            </div>
                        </div>
                    `);
                }
                if (community.length > 0) {
                    const active = tabs[0].id === 'community' ? 'active' : '';
                    panels.push(`
                        <div class="tab-panel ${active}" id="tab-community">
                            <div class="notes-grid">
                                ${community.map(item => renderLinkCard(item, 'sky')).join('')}
                            </div>
                        </div>
                    `);
                }
                if (youtube.length + other.length > 0) {
                    const active = tabs[0].id === 'more' ? 'active' : '';
                    const combined = [...other, ...youtube];
                    panels.push(`
                        <div class="tab-panel ${active}" id="tab-more">
                            <div class="notes-grid">
                                ${combined.map(item => renderLinkCard(item, 'neutral')).join('')}
                            </div>
                        </div>
                    `);
                }
                if (data.description) {
                    const active = tabs[0].id === 'desc' ? 'active' : '';
                    panels.push(`
                        <div class="tab-panel ${active}" id="tab-desc">
                            <div class="desc-box">${escapeHtml(data.description)}</div>
                        </div>
                    `);
                }

                tabsHtml = `
                    <div class="tabs-bar">${buttons}</div>
                    ${panels.join('')}
                `;
            }

            resultsEl.innerHTML = `
                <div class="video-card">
                    <div class="thumb-wrap">
                        <img src="${escapeHtml(safeUrl(data.thumbnail))}" alt="Video thumbnail" loading="lazy" />
                        ${durationBadge}
                    </div>
                    <div class="video-meta">
                        <h2 class="video-title">${escapeHtml(data.title)}</h2>
                        <div class="video-author">
                            <span>${escapeHtml(data.author || 'YouTube')}</span>
                            <span style="color:var(--text-muted)">•</span>
                            <a href="${escapeHtml(safeUrl(data.watch_url))}" target="_blank" rel="noopener">Watch on YouTube</a>
                        </div>
                        <div class="stat-pills">
                            <span class="stat-pill ${notes.length > 0 ? 'highlight' : ''}">${notes.length} PDF / Notes ${notes.length === 1 ? 'link' : 'links'}</span>
                            <span class="stat-pill">${chapters.length} chapters</span>
                            <span class="stat-pill">${totalLinks} total links</span>
                        </div>
                    </div>
                </div>
                ${notesSection}
                ${tabsHtml}
            `;

            resultsEl.style.display = 'block';

            // Bind tab switching
            resultsEl.querySelectorAll('.tab-btn').forEach(btn => {
                btn.addEventListener('click', () => {
                    resultsEl.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
                    resultsEl.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
                    btn.classList.add('active');
                    const target = document.getElementById('tab-' + btn.dataset.tab);
                    if (target) target.classList.add('active');
                });
            });

            // Bind copy buttons
            resultsEl.querySelectorAll('.copy-trigger').forEach(btn => {
                btn.addEventListener('click', () => copyText(btn.dataset.copy));
            });
        }

        async function runExtract(url) {
            setLoading(true);
            try {
                const res = await fetch('/api/extract', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url })
                });
                const data = await res.json();
                setLoading(false);
                if (!res.ok || data.status !== 'ok') {
                    showError(data.message || 'Could not scan that YouTube video. Please check the URL and try again.');
                    return;
                }
                renderResults(data);
            } catch (err) {
                setLoading(false);
                showError('Network error while scanning the video. Please try again.');
            }
        }

        form.addEventListener('submit', (e) => {
            e.preventDefault();
            const url = urlInput.value.trim();
            if (!url) return;
            runExtract(url);
        });

        pasteBtn.addEventListener('click', async () => {
            try {
                const text = await navigator.clipboard.readText();
                if (text) {
                    urlInput.value = text.trim();
                    urlInput.focus();
                }
            } catch (_) {
                showToast('Press Ctrl+V to paste');
                urlInput.focus();
            }
        });

        document.querySelectorAll('.sample-chip').forEach(chip => {
            chip.addEventListener('click', () => {
                urlInput.value = chip.dataset.url;
                runExtract(chip.dataset.url);
            });
        });
    </script>
</body>
</html>
"""


def extract_video_notes():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify({"status": "error", "message": "Please paste a YouTube video URL."}), 400

    vid = extract_youtube_id(url)
    if not vid:
        return jsonify({
            "status": "error",
            "message": "That doesn't look like a valid YouTube video URL. Try a youtube.com/watch?v=... or youtu.be/... link."
        }), 400

    meta = fetch_youtube_metadata(vid)
    if not meta:
        return jsonify({
            "status": "error",
            "message": "Could not load this YouTube video. It may be private, deleted, or temporarily unreachable."
        }), 502

    description = meta.get("description") or ""
    links = extract_and_resolve_links(description)
    chapters = extract_chapters(description, vid)

    return jsonify({
        "status": "ok",
        **meta,
        "links": links,
        "chapters": chapters,
    })


# Backward compatibility alias for older callers
check_video = extract_video_notes


@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    clean = path.rstrip("/")
    if clean.endswith("extract") or clean.endswith("check"):
        return extract_video_notes()
    return render_template_string(HTML_TEMPLATE)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
