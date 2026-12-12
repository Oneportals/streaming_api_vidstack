import sys
import asyncio
if sys.platform == "win32":
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass
import os
import time
import json
import hmac
import math
import uuid
import random
import shutil
import tempfile
import threading
import base64
import struct
import re
import urllib.parse
import subprocess
import hashlib
import concurrent.futures
from collections import defaultdict
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
try:
    import nacl.secret
except ImportError:
    nacl = None

try:
    from curl_cffi import requests as curl_requests
    HAS_CURL_CFFI = True
except ImportError:
    import requests as curl_requests
    HAS_CURL_CFFI = False

def safe_curl_get(url, **kwargs):
    if not HAS_CURL_CFFI:
        kwargs.pop("impersonate", None)
        return requests.get(url, **kwargs)
    try:
        resp = curl_requests.get(url, **kwargs)
        if resp.status_code in (403, 502, 503):
            fallback_kwargs = dict(kwargs)
            fallback_kwargs.pop("impersonate", None)
            try:
                resp2 = requests.get(url, **fallback_kwargs)
                if resp2.status_code == 200:
                    return resp2
            except Exception:
                pass
        return resp
    except TypeError:
        kwargs.pop("impersonate", None)
        return requests.get(url, **kwargs)

import requests
import uvicorn

app = FastAPI(title="VidFast & VidLink Universal Backend", docs_url=None, redoc_url=None)

app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_base_url(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto")
    if not proto:
        proto = request.headers.get("x-forwarded-scheme")
    if not proto and request.headers.get("x-forwarded-ssl") == "on":
        proto = "https"
    if not proto and request.headers.get("cf-visitor") and '"scheme":"https"' in request.headers.get("cf-visitor", ""):
        proto = "https"
    if not proto:
        proto = request.url.scheme or "http"
    proto = proto.split(",")[0].strip()

    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if host:
        host = host.split(",")[0].strip()
    else:
        host = request.url.netloc

    return f"{proto}://{host}".rstrip("/")


KEY_HEX = "c75136c5668bbfe65a7ecad431a745db68b5f381555b38d8f6c699449cf11fcd"
KEY = bytes.fromhex(KEY_HEX)
BOX = nacl.secret.SecretBox(KEY) if nacl else None
NONCE = bytes(24)

VIDLINK_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36',
    'Origin': 'https://vidlink.pro',
    'Referer': 'https://vidlink.pro/'
}

SUB_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".sub_cache")
os.makedirs(SUB_CACHE_DIR, exist_ok=True)

DURATION_CACHE = {}

INDIAN_LANGUAGES = [
    {"code": "hi", "name": "Hindi", "native": "हिन्दी"},
    {"code": "ta", "name": "Tamil", "native": "தமிழ்"},
    {"code": "te", "name": "Telugu", "native": "తెలుగు"},
    {"code": "ml", "name": "Malayalam", "native": "മലയാളം"},
    {"code": "kn", "name": "Kannada", "native": "ಕನ್ನಡ"},
    {"code": "mr", "name": "Marathi", "native": "मराठी"},
    {"code": "bn", "name": "Bengali", "native": "বাংলা"},
    {"code": "pa", "name": "Punjabi", "native": "ਪੰਜਾਬੀ"},
    {"code": "gu", "name": "Gujarati", "native": "ગુજરાતી"},
    {"code": "ur", "name": "Urdu", "native": "اُردُو"},
]

session = requests.Session()

def encrypt_token(media_id: str) -> str:
    if not BOX:
        return ""
    timestamp = int(time.time() + 480)
    message = str(media_id).encode("utf-8") + struct.pack(">Q", timestamp)
    encrypted = BOX.encrypt(message, NONCE)
    full_payload = NONCE + encrypted.ciphertext
    return base64.urlsafe_b64encode(full_payload).decode("utf-8").rstrip("=")

def _clean_proxy_param(val: str) -> str:
    if not val:
        return val
    if val.lower().startswith(("http%3a", "https%3a")):
        return urllib.parse.unquote(val)
    return val

def get_upstream_headers(target_url: str, referer: str = None, origin: str = None) -> dict:
    headers = {}
    if "zenoak" in target_url or "laserlamp" in target_url or "vidfast" in (referer or ""):
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        headers["Referer"] = "https://vidfast.pro/"
        headers["Origin"] = "https://vidfast.pro"
    elif "freecdn" in target_url or "imgcdn" in target_url or "makhi" in target_url or "subscdn" in target_url or "net89" in (referer or "") or "net52" in (referer or "") or "netmirror" in target_url:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        headers["Referer"] = referer or "https://net89.cc/"
        headers["Origin"] = origin or "https://net89.cc"
    elif "novahd" in (referer or "") or "novahd" in target_url or "edgemaster.site" in target_url:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        headers["Referer"] = referer or "https://novahd.cc/"
        headers["Origin"] = origin or "https://novahd.cc"
    elif "totu.me" in target_url or "hubcloud" in target_url:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        if referer:
            headers["Referer"] = referer
        if origin:
            headers["Origin"] = origin
    elif "filmboom" in (referer or "") or "bcdnxw" in target_url:
        headers["Referer"] = referer or "https://filmboom.top/"
        headers["Origin"] = origin or "https://filmboom.top"
    elif "workers.dev" in target_url or "finalsignal" in target_url:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        headers["Referer"] = referer or "https://vidsrc.pm/"
        headers["Origin"] = origin or "https://vidsrc.pm"
        if "data=" in target_url:
            try:
                raw_data = urllib.parse.parse_qs(urllib.parse.urlparse(target_url).query).get("data", [""])[0]
                if raw_data:
                    decoded_data = base64.b64decode(raw_data).decode("utf-8", errors="ignore")
                    for part in decoded_data.split("|"):
                        if part.startswith("Origin="):
                            headers["Origin"] = part.split("=", 1)[1]
                        elif part.startswith("Referer="):
                            headers["Referer"] = part.split("=", 1)[1]
            except Exception:
                pass
    elif "hakunaymatata" in target_url or "bcdn.hakunaymatata" in target_url:
        headers["Origin"] = "https://vidlink.pro"
    elif referer:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        headers["Referer"] = referer
        if origin:
            headers["Origin"] = origin
    elif "pixeldrain" in target_url or "r2.cloudflarestorage" in target_url or "r2.dev" in target_url or "hubcloud" in target_url:
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    return headers

def srt_to_vtt(srt_text: str) -> str:
    srt_text = srt_text.replace('\r\n', '\n').replace('\r', '\n')
    vtt_text = re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', srt_text)
    return "WEBVTT\n\n" + vtt_text.strip() + "\n"

def get_media_duration(target_url: str, media_id: str) -> float:
    if media_id in DURATION_CACHE:
        return DURATION_CACHE[media_id]
    try:
        ffmpeg_bin = r"C:\ffmpeg\bin\ffprobe.exe" if os.path.exists(r"C:\ffmpeg\bin\ffprobe.exe") else "ffprobe"
        cmd = [ffmpeg_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", target_url]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        dur = float(res.stdout.strip())
        if dur > 0:
            DURATION_CACHE[media_id] = dur
            return dur
    except Exception:
        pass
    return 7200.0

# ==========================================
# Translation Engine for Indian Languages
# ==========================================
def translate_text_chunk(texts: list, target_lang: str) -> list:
    if not texts:
        return []
    delimiter = " <br> "
    joined = delimiter.join(texts)
    url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl={target_lang}&dt=t&q={urllib.parse.quote(joined)}"
    try:
        r = session.get(url, timeout=12)
        if r.status_code == 200:
            res = r.json()
            translated_full = "".join([item[0] for item in res[0]])
            parts = re.split(r"\s*<br>\s*|\s*<BR>\s*", translated_full)
            if len(parts) == len(texts):
                return parts
    except Exception as e:
        print(f"[WARN] Translation chunk failed: {e}")
    return texts

def translate_vtt_or_srt(content_text: str, target_lang: str, out_format: str = "vtt") -> str:
    lines = content_text.splitlines()
    text_indices = []
    texts_to_translate = []

    timestamp_re = re.compile(r'^\d{2}:\d{2}:\d{2}[.,]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[.,]\d{3}')

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.isdigit() or stripped.startswith("WEBVTT") or stripped.startswith("NOTE") or timestamp_re.match(stripped):
            continue
        text_indices.append(idx)
        texts_to_translate.append(stripped)

    if not texts_to_translate:
        return srt_to_vtt(content_text) if out_format == "vtt" else content_text

    chunk_size = 40
    chunks = [texts_to_translate[i:i + chunk_size] for i in range(0, len(texts_to_translate), chunk_size)]

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        translated_chunks = list(executor.map(lambda c: translate_text_chunk(c, target_lang), chunks))

    translated_flat = [item for sublist in translated_chunks for item in sublist]

    if len(translated_flat) == len(text_indices):
        for i, idx in enumerate(text_indices):
            lines[idx] = translated_flat[i]

    result_text = "\n".join(lines)
    if out_format == "vtt":
        return srt_to_vtt(result_text) if not result_text.startswith("WEBVTT") else result_text
    else:
        srt_clean = re.sub(r'WEBVTT(\n|\r\n)+', '', result_text)
        srt_clean = re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d{3})', r'\1,\2', srt_clean)
        return srt_clean.strip() + "\n"

# ==========================================
# 1. Upstream Metadata Fetchers
# ==========================================
@app.get("/movie/{movie_id}")
async def get_movie(movie_id: str):
    token = encrypt_token(movie_id)
    url = f"https://vidlink.pro/api/b/movie/{token}?multiLang=1"
    try:
        response = safe_curl_get(url, headers=VIDLINK_HEADERS, impersonate="chrome110", timeout=10)
        if response.status_code != 200:
            raise HTTPException(status_code=response.status_code, detail="Host server connection rejected.")
        return response.json()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/tv/{tv_id}/{season}/{episode}")
async def get_tv(tv_id: str, season: int, episode: int):
    token = encrypt_token(tv_id)
    url = f"https://vidlink.pro/api/b/tv/{token}/{season}/{episode}?multiLang=1"
    try:
        response = safe_curl_get(url, headers=VIDLINK_HEADERS, impersonate="chrome110", timeout=10)
        if response.status_code != 200:
            raise HTTPException(status_code=response.status_code, detail="Host segment server rejected connection.")
        return response.json()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================
# 2. Subtitle Extraction & Translation Endpoints
# ==========================================
def build_all_subtitles(captions: list, base_server: str) -> list:
    subtitles = []
    seen_langs = set()
    base_en_url = None

    if captions:
        for cap in captions:
            lang = cap.get("language") or "English"
            enc_url = urllib.parse.quote(cap["url"])
            enc_lang = urllib.parse.quote(lang)
            srclang = lang[:2].lower()
            is_default = (lang.lower() == "english")
            seen_langs.add(srclang)
            seen_langs.add(lang.lower())

            if is_default and not base_en_url:
                base_en_url = cap["url"]

            subtitles.append({
                "id": cap.get("id"),
                "language": lang,
                "srclang": srclang,
                "vtt_url": f"{base_server}/proxy/subtitle?url={enc_url}&format=vtt",
                "srt_url": f"{base_server}/proxy/subtitle?url={enc_url}&format=srt",
                "download_url": f"{base_server}/proxy/subtitle?url={enc_url}&format=srt&download=1&lang={enc_lang}",
                "default": is_default,
                "is_translated": False
            })

    if not base_en_url and captions:
        base_en_url = captions[0]["url"]

    if base_en_url:
        enc_base_en = urllib.parse.quote(base_en_url)
        for ind in INDIAN_LANGUAGES:
            code = ind["code"]
            name = ind["name"]
            native = ind["native"]
            if code not in seen_langs and name.lower() not in seen_langs:
                display_label = f"🇮🇳 {name} ({native})"
                enc_name = urllib.parse.quote(name)
                subtitles.append({
                    "id": f"trans_{code}",
                    "language": display_label,
                    "srclang": code,
                    "vtt_url": f"{base_server}/proxy/subtitle/translate?url={enc_base_en}&target={code}&format=vtt",
                    "srt_url": f"{base_server}/proxy/subtitle/translate?url={enc_base_en}&target={code}&format=srt",
                    "download_url": f"{base_server}/proxy/subtitle/translate?url={enc_base_en}&target={code}&format=srt&download=1&lang={enc_name}",
                    "default": False,
                    "is_translated": True
                })

    return subtitles

def _apply_subtitle_preference(items: list, pref_lang: str = None, lang_key: str = "language"):
    if not items or not pref_lang:
        return items
    q = pref_lang.strip().lower()
    if q in ("off", "none", "disable"):
        for it in items:
            it["default"] = False
        return items
    aliases = {
        "hi": ("hi", "hin", "hindi"),
        "en": ("en", "eng", "english"),
        "es": ("es", "spa", "spanish", "español"),
        "fr": ("fr", "fra", "fre", "french", "français"),
        "ta": ("ta", "tam", "tamil"),
        "te": ("te", "tel", "telugu"),
        "ml": ("ml", "mal", "malayalam"),
        "kn": ("kn", "kan", "kannada"),
        "bn": ("bn", "ben", "bengali"),
        "mr": ("mr", "mar", "marathi"),
        "pa": ("pa", "pan", "punjabi"),
        "gu": ("gu", "guj", "gujarati"),
    }
    terms = aliases.get(q, (q,))
    matched_idx = None
    for idx, it in enumerate(items):
        srclang = (it.get("srclang") or "").lower()
        lbl = (it.get(lang_key) or "").lower()
        if srclang == q or any(t == srclang or t in lbl for t in terms):
            matched_idx = idx
            break
    if matched_idx is not None:
        for idx, it in enumerate(items):
            it["default"] = (idx == matched_idx)
        chosen = items.pop(matched_idx)
        items.insert(0, chosen)
    return items

@app.get("/api/subtitles/{movie_id}")
async def get_movie_subtitles(request: Request, movie_id: str, lang: str = None):
    base_server = get_base_url(request)
    captions = []
    try:
        try:
            data = await get_movie(movie_id)
            stream = data.get("stream") if data else None
            captions = list(stream.get("captions", []) if stream else [])
        except Exception as e:
            print(f"[WARN] VidLink subtitle fetch notice for {movie_id}: {e}")
        if not captions:
            mb_data = await asyncio.to_thread(get_moviebox_direct_streams, movie_id, False, 1, 1)
            captions = list((mb_data or {}).get("captions") or [])
        if not captions:
            hp_data = await asyncio.to_thread(get_hdplay4u_direct_streams, movie_id, False, 1, 1)
            captions = list((hp_data or {}).get("captions") or [])
        subtitles = build_all_subtitles(captions, base_server)
        _apply_subtitle_preference(subtitles, lang, lang_key="language")
        return {
            "status": "success",
            "movie_id": movie_id,
            "total": len(subtitles),
            "subtitles": subtitles
        }
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@app.get("/api/subtitles/tv/{tv_id}/{season}/{episode}")
async def get_tv_subtitles(request: Request, tv_id: str, season: int, episode: int, lang: str = None):
    base_server = get_base_url(request)
    captions = []
    try:
        try:
            data = await get_tv(tv_id, season, episode)
            stream = data.get("stream") if data else None
            captions = list(stream.get("captions", []) if stream else [])
        except Exception as e:
            print(f"[WARN] VidLink TV subtitle fetch notice for {tv_id}: {e}")
        if not captions:
            mb_data = await asyncio.to_thread(get_moviebox_direct_streams, tv_id, True, season, episode)
            captions = list((mb_data or {}).get("captions") or [])
        if not captions:
            hp_data = await asyncio.to_thread(get_hdplay4u_direct_streams, tv_id, True, season, episode)
            captions = list((hp_data or {}).get("captions") or [])
        subtitles = build_all_subtitles(captions, base_server)
        _apply_subtitle_preference(subtitles, lang, lang_key="language")
        return {
            "status": "success",
            "tv_id": tv_id,
            "season": season,
            "episode": episode,
            "total": len(subtitles),
            "subtitles": subtitles
        }
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@app.api_route("/proxy/subtitle", methods=["GET", "HEAD"])
async def proxy_subtitle(request: Request, url: str, format: str = "vtt", download: str = None, lang: str = "subtitle"):
    try:
        sub_url = urllib.parse.unquote(url)
        headers = get_upstream_headers(sub_url)

        if request.method == "HEAD":
            media_type = "text/vtt; charset=utf-8" if format == "vtt" else "application/x-subrip; charset=utf-8"
            return Response(
                status_code=200,
                media_type=media_type,
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )

        resp = session.get(sub_url, headers=headers, timeout=12)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail="Subtitle download failed from upstream")

        content_text = resp.text
        if format.lower() == "vtt":
            body = srt_to_vtt(content_text).encode("utf-8")
            media_type = "text/vtt; charset=utf-8"
            ext = "vtt"
        else:
            body = content_text.encode("utf-8")
            media_type = "application/x-subrip; charset=utf-8"
            ext = "srt"

        res_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "*",
            "Content-Length": str(len(body)),
        }
        if download in ["1", "true", "yes"]:
            clean_lang = re.sub(r'[^a-zA-Z0-9_\-]', '', lang) or "subtitle"
            res_headers["Content-Disposition"] = f'attachment; filename="{clean_lang}.{ext}"'
        else:
            res_headers["Content-Disposition"] = "inline"

        return Response(content=body, media_type=media_type, headers=res_headers)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Subtitle proxy error: {e}")

@app.api_route("/proxy/subtitle/translate", methods=["GET", "HEAD"])
async def proxy_subtitle_translate(request: Request, url: str, target: str = "hi", format: str = "vtt", download: str = None, lang: str = "subtitle"):
    try:
        sub_url = urllib.parse.unquote(url)
        target_lang = target.strip().lower()
        out_fmt = format.strip().lower()

        if request.method == "HEAD":
            media_type = "text/vtt; charset=utf-8" if out_fmt == "vtt" else "application/x-subrip; charset=utf-8"
            return Response(
                status_code=200,
                media_type=media_type,
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )

        cache_key = hashlib.md5(f"{sub_url}_{target_lang}_{out_fmt}".encode("utf-8")).hexdigest()
        cache_file = os.path.join(SUB_CACHE_DIR, f"{cache_key}.{out_fmt}")

        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as f:
                content = f.read()
        else:
            headers = get_upstream_headers(sub_url)
            resp = session.get(sub_url, headers=headers, timeout=12)
            if resp.status_code != 200:
                raise HTTPException(status_code=resp.status_code, detail="Base subtitle fetch failed")

            raw_text = resp.text
            content = translate_vtt_or_srt(raw_text, target_lang=target_lang, out_format=out_fmt)
            try:
                with open(cache_file, "w", encoding="utf-8") as f:
                    f.write(content)
            except Exception as e:
                print(f"[WARN] Failed to write sub cache: {e}")

        body = content.encode("utf-8")
        media_type = "text/vtt; charset=utf-8" if out_fmt == "vtt" else "application/x-subrip; charset=utf-8"

        res_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "*",
            "Content-Length": str(len(body)),
        }
        if download in ["1", "true", "yes"]:
            clean_lang = re.sub(r'[^a-zA-Z0-9_\-]', '', lang) or target_lang
            res_headers["Content-Disposition"] = f'attachment; filename="{clean_lang}.{out_fmt}"'
        else:
            res_headers["Content-Disposition"] = "inline"

        return Response(content=body, media_type=media_type, headers=res_headers)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Subtitle translation error: {e}")

# ==========================================
# 3. Source Extraction (Movies & TV Shows)
# ==========================================

# ==========================================
# Direct Mirror Scraper & Hunter Decoder (100% Native - NO IFRAMES)
# ==========================================
class MultiembedHunterDecoder:
    @staticmethod
    def hunter(h: str, u: int, n: str, t: int, e: int, r: int) -> str:
        def hunter_def(d, e_val, f_val) -> int:
            charset = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ+/"
            source_base = charset[0:e_val]
            target_base = charset[0:f_val]
            reversed_input = list(d)[::-1]
            result = 0
            for power, digit in enumerate(reversed_input):
                if digit in source_base:
                    result += source_base.index(digit) * (e_val ** power)
            converted_result = ""
            while result > 0:
                converted_result = target_base[result % f_val] + converted_result
                result = (result - (result % f_val)) // f_val
            return int(converted_result) or 0

        i = 0
        result_str = ""
        while i < len(h):
            j = 0
            s = ""
            while i < len(h) and h[i] != n[e]:
                s += h[i]
                i += 1
            while j < len(n):
                s = s.replace(n[j], str(j))
                j += 1
            if s:
                try:
                    result_str += chr(hunter_def(s, e, 10) - t)
                except Exception:
                    pass
            i += 1
        return result_str

    @classmethod
    def unpack(cls, packed_text: str) -> list:
        hunter_match = re.search(r'eval\(function\(h,u,n,t,e,r\).*?\((.*?)\)\)', packed_text)
        if not hunter_match:
            return []
        args_str = hunter_match.group(1)
        m = re.search(r'^\"(.*?)\",(.*?),(?:\"(.*?)\"|(\[.*?\])),(.*?),(.*?),(.*?)$', args_str)
        if not m:
            return []
        try:
            h = str(m.group(1))
            u = int(m.group(2))
            n = str(m.group(3) or m.group(4))
            t = int(m.group(5))
            e = int(m.group(6))
            r = int(m.group(7))
            unpacked = cls.hunter(h, u, n, t, e, r)
            return re.findall(r'file:\"([^\"]*)\"', unpacked)
        except Exception:
            return []


TMDB_KEYS = [
    "439c478a771f35c05022f9feabcca01c",
    "1865f43a0549ca50d341dd9ab8b29f49",
    "8265bd1679663a7ea12ac168da84d2e8",
    "e49339e830e014e414c2b9a71b2d4f82"
]

NEWTV_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
    "X-Requested-With": "NetmirrorNewTV v1.0",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:136.0) Gecko/20100101 Firefox/136.0 /OS.GatuNewTV v1.0",
    "Accept": "application/json, text/plain, */*"
}

DISCOVERY_DOMAINS = [
    "https://mobiledetects.com",
    "https://mobiledetect.app",
    "https://mobidetect.art",
    "https://mobidetect.cc",
    "https://mobidetect.vip",
    "https://mobidetect.xyz"
]

_NETMIRROR_API_BASE = "https://tv.imgcdn.kim"
_NETMIRROR_RESOLVE_TIME = 0

def resolve_netmirror_api_base() -> str:
    global _NETMIRROR_API_BASE, _NETMIRROR_RESOLVE_TIME
    now = time.time()
    if _NETMIRROR_API_BASE and (now - _NETMIRROR_RESOLVE_TIME < 3600):
        return _NETMIRROR_API_BASE
    for d in DISCOVERY_DOMAINS:
        try:
            r = safe_curl_get(f"{d}/checknewtv.php", headers=NEWTV_HEADERS, impersonate="chrome120", timeout=3)
            if r.status_code == 200:
                data = r.json()
                if "token_hash" in data:
                    decoded = base64.b64decode(data["token_hash"]).decode("utf-8").strip()
                    if decoded.startswith("http"):
                        _NETMIRROR_API_BASE = decoded
                        _NETMIRROR_RESOLVE_TIME = now
                        return _NETMIRROR_API_BASE
        except Exception:
            pass
    return _NETMIRROR_API_BASE or "https://tv.imgcdn.kim"

def get_tmdb_metadata(media_id: str, is_tv: bool = False) -> tuple:
    endpoint = "tv" if is_tv else "movie"
    for key in TMDB_KEYS:
        try:
            url = f"https://api.tmdb.org/3/{endpoint}/{media_id}?api_key={key}"
            r = safe_curl_get(url, impersonate="chrome120", timeout=4)
            if r.status_code == 200:
                data = r.json()
                title = data.get("title") or data.get("name") or data.get("original_title") or ""
                release_date = data.get("release_date") or data.get("first_air_date") or ""
                year = release_date.split("-")[0] if release_date else ""
                if title:
                    return title, year
        except Exception:
            pass
    return "", ""

def _verify_netmirror_playlist(vlink: str, raw_ref: str) -> tuple:
    ref_norm = (raw_ref or "https://net89.cc").rstrip("/") + "/"
    parsed_ref = urllib.parse.urlparse(ref_norm)
    orig_norm = f"{parsed_ref.scheme}://{parsed_ref.netloc}" if parsed_ref.scheme and parsed_ref.netloc else "https://net89.cc"
    hdrs = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Referer": ref_norm,
        "Origin": orig_norm,
    }
    try:
        chk = safe_curl_get(vlink, headers=hdrs, impersonate="chrome120", timeout=5)
        if chk.status_code == 200 and "#EXTM3U" in chk.text:
            return True, ref_norm, orig_norm
    except Exception:
        pass
    # Retry with standard requests directly in case curl_cffi failed
    try:
        chk2 = requests.get(vlink, headers=hdrs, timeout=5)
        if chk2.status_code == 200 and "#EXTM3U" in chk2.text:
            return True, ref_norm, orig_norm
    except Exception:
        pass
    return False, ref_norm, orig_norm

def get_netmirror_direct_stream(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    try:
        title, year = get_tmdb_metadata(media_id, is_tv)
        if not title:
            title = str(media_id)
        api_base = resolve_netmirror_api_base()
        clean_target = re.sub(r'[^a-zA-Z0-9]+', '', title).lower()
        
        ott_list = ["nf", "pv", "hs"]
        for ott in ott_list:
            try:
                search_url = f"{api_base}/newtv/search.php?s={urllib.parse.quote(title)}&t={int(time.time()*1000)}"
                h = dict(NEWTV_HEADERS)
                h["Ott"] = ott
                sr = safe_curl_get(search_url, headers=h, impersonate="chrome120", timeout=5)
                if sr.status_code != 200:
                    continue
                sdata = sr.json()
                results = sdata.get("searchResult", [])
                if not results or not isinstance(results, list):
                    continue
                
                match_item = None
                for r in results:
                    t_norm = re.sub(r'[^a-zA-Z0-9]+', '', r.get("t", "")).lower()
                    if t_norm == clean_target or clean_target in t_norm:
                        match_item = r
                        break
                if not match_item and len(results) == 1:
                    match_item = results[0]
                if not match_item or not match_item.get("id"):
                    continue
                
                item_id = match_item["id"]
                if not is_tv:
                    player_url = f"{api_base}/newtv/player.php?id={item_id}"
                    pr = safe_curl_get(player_url, headers=h, impersonate="chrome120", timeout=5)
                    if pr.status_code == 200:
                        pdata = pr.json()
                        vlink = pdata.get("video_link")
                        if vlink and ".m3u8" in vlink:
                            ok, ref_norm, orig_norm = _verify_netmirror_playlist(vlink, pdata.get("referer", "https://net89.cc"))
                            if ok:
                                return {
                                    "status": "success",
                                    "stream_url": vlink,
                                    "referer": ref_norm,
                                    "origin": orig_norm,
                                    "provider": f"NetMirror Multi-Audio ({ott.upper()})"
                                }
                else:
                    post_url = f"{api_base}/newtv/post.php?id={item_id}"
                    post_r = safe_curl_get(post_url, headers=h, impersonate="chrome120", timeout=5)
                    if post_r.status_code == 200:
                        post_data = post_r.json()
                        seasons = post_data.get("season") or []
                        target_season = None
                        for s in seasons:
                            s_str = str(s.get("s", "")).lower()
                            if f"season {season}" in s_str or f"s{season}" in s_str or s_str == str(season):
                                target_season = s
                                break
                        if not target_season and season <= len(seasons):
                            target_season = seasons[season - 1]
                        
                        if target_season:
                            ep_url = f"{api_base}/newtv/episodes.php?id={target_season.get('id')}"
                            ep_r = safe_curl_get(ep_url, headers=h, impersonate="chrome120", timeout=5)
                            if ep_r.status_code == 200:
                                ep_data = ep_r.json()
                                episodes_list = ep_data.get("episodes") or []
                                match_ep = None
                                for e in episodes_list:
                                    if str(e.get("ep")) == str(episode):
                                        match_ep = e
                                        break
                                if not match_ep and episode <= len(episodes_list):
                                    match_ep = episodes_list[episode - 1]
                                if match_ep and match_ep.get("id"):
                                    ep_player_url = f"{api_base}/newtv/player.php?id={match_ep.get('id')}"
                                    epr = safe_curl_get(ep_player_url, headers=h, impersonate="chrome120", timeout=5)
                                    if epr.status_code == 200:
                                        ep_pdata = epr.json()
                                        vlink = ep_pdata.get("video_link")
                                        if vlink and ".m3u8" in vlink:
                                            ok, ref_norm, orig_norm = _verify_netmirror_playlist(vlink, ep_pdata.get("referer", "https://net89.cc"))
                                            if ok:
                                                return {
                                                    "status": "success",
                                                    "stream_url": vlink,
                                                    "referer": ref_norm,
                                                    "origin": orig_norm,
                                                    "provider": f"NetMirror Multi-Audio ({ott.upper()})"
                                                }
            except Exception as ott_e:
                continue
    except Exception as e:
        print(f"[WARN] NetMirror stream scrape error: {e}")
    return {}

def get_novahd_direct_stream(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    url = f"https://novahd.cc/watch/tv/{media_id}/{season}/{episode}" if is_tv else f"https://novahd.cc/watch/m/{media_id}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://novahd.cc/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
    }
    try:
        r = safe_curl_get(url, headers=headers, impersonate="chrome120", timeout=8)
        if r.status_code == 200:
            html = r.text
            next_data_match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
            if next_data_match:
                try:
                    import json
                    data = json.loads(next_data_match.group(1))
                    page_props = data.get("props", {}).get("pageProps", {})
                    for key in ["stream", "sources", "playlist", "source", "videoUrl"]:
                        val = page_props.get(key)
                        if isinstance(val, str) and (".m3u8" in val or ".mp4" in val):
                            return {"status": "success", "stream_url": val, "referer": "https://novahd.cc/", "origin": "https://novahd.cc"}
                        elif isinstance(val, list) and len(val) > 0:
                            first = val[0]
                            if isinstance(first, dict) and first.get("url"):
                                return {"status": "success", "stream_url": first["url"], "referer": "https://novahd.cc/", "origin": "https://novahd.cc"}
                            elif isinstance(first, str):
                                return {"status": "success", "stream_url": first, "referer": "https://novahd.cc/", "origin": "https://novahd.cc"}
                except Exception:
                    pass
            m3u8_matches = re.findall(r'https?://[a-zA-Z0-9._:/?=&%+#]+\.m3u8[a-zA-Z0-9._:/?=&%+#]*', html)
            if m3u8_matches:
                return {
                    "status": "success",
                    "stream_url": m3u8_matches[0],
                    "referer": "https://novahd.cc/",
                    "origin": "https://novahd.cc"
                }
    except Exception as e:
        print(f"[WARN] NovaHD scrape notice: {e}")
    return {}

def get_screenscape_direct_stream(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    api_url = f"https://totu.me/api/hubcloud?tmdb={media_id}" if not is_tv else f"https://totu.me/api/hubcloud?tmdb={media_id}&s={season}&e={episode}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json"
    }
    try:
        r = safe_curl_get(api_url, headers=headers, impersonate="chrome120", timeout=6)
        if r.status_code == 200:
            data = r.json()
            stream_url = data.get("stream_url") or data.get("url") or (data.get("sources", [{}])[0].get("url") if data.get("sources") else None)
            if stream_url:
                return {
                    "status": "success",
                    "stream_url": stream_url,
                    "referer": "https://totu.me/",
                    "origin": "https://totu.me"
                }
    except Exception as e:
        print(f"[WARN] ScreenScape scrape notice: {e}")
    return {}

def get_multiaudio_hindi_stream(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    # 1. Primary: NetMirror Multi-Audio Engine (Native Hindi + Dual/Multi-Audio tracks)
    data = get_netmirror_direct_stream(media_id, is_tv, season, episode)
    if data and data.get("stream_url"):
        return data
    # 2. Secondary: NovaHD Direct Provider
    data = get_novahd_direct_stream(media_id, is_tv, season, episode)
    if data and data.get("stream_url"):
        return data
    # 3. Tertiary: ScreenScape HubCloud
    data = get_screenscape_direct_stream(media_id, is_tv, season, episode)
    if data and data.get("stream_url"):
        return data
    return {}

def get_vidsrc_direct_stream(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    session_obj = curl_requests.Session()
    embed_url = f"https://vidsrc.pm/embed/tv/{media_id}/{season}-{episode}" if is_tv else f"https://vidsrc.pm/embed/movie/{media_id}"
    api_url = f"https://vidsrc.pm/api/vidora/v1/tv/{media_id}/{season}/{episode}?source=scrapify" if is_tv else f"https://vidsrc.pm/api/vidora/v1/movie/{media_id}?source=scrapify"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": embed_url,
        "Origin": "https://vidsrc.pm",
        "x-player-key": "f3b72e73c80c9a996574379798703796a1936efa3516a7105cb0e43048b46b5a"
    }
    try:
        extra_kwargs = {"impersonate": "chrome120"} if HAS_CURL_CFFI else {}
        session_obj.get(embed_url, headers=headers, timeout=8, **extra_kwargs)
        r = session_obj.get(api_url, headers=headers, timeout=8, **extra_kwargs)
        if r.status_code == 200:
            data = r.json()
            if data.get("result") and data.get("sources"):
                src = data["sources"][0]
                return {
                    "status": "success",
                    "stream_url": src.get("url"),
                    "tracks": src.get("tracks", []),
                    "qualities": src.get("qualities", [])
                }
    except Exception as e:
        print(f"[WARN] Vidsrc direct extractor error: {e}")
    return {}

# ==========================================
# 3B. MovieBox & 4KHDHub Providers (Ported from MovieBox-Tui)
# ==========================================
MOVIEBOX_SECRET_BYTES = b"\xef\xa8\x91\x97\x4e\xec\xd3\x14\x8d\xf6\x3a\xa6\x11\x60\x2d\xef\xd1\x01\x25\x9b\xa5\x21\x02\x2c\x57\xae\x05\x66\xbd\x8e"
MOVIEBOX_CERT_SHA256 = "03d4b741632d136bc23e2de4c6adcdb7712f1980b619c183221801730bbd0410"
MOVIEBOX_HOST_POOL = [
    "https://api6.aoneroom.com",
    "https://api5.aoneroom.com",
    "https://api4.aoneroom.com",
    "https://api4sg.aoneroom.com",
    "https://api3.aoneroom.com",
    "https://api6sg.aoneroom.com",
    "https://api.inmoviebox.com",
]
MOVIEBOX_RETRY_CODES = {403, 406, 407, 429, 500, 502, 503, 504}
MOVIEBOX_STREAM_REFERER = "https://sportslive.wine/"

def _is_moviebox_deprecation_url(url: str) -> bool:
    low = (url or "").lower()
    return (
        "1c7de0bd3393702d9191801f15f88f8d" in low
        or "9a0461bc39da389663bf3dbb17091d3f" in low
        or "b164fbfb4347792950bdfbfb563d39d9" in low
        or "/notice.mp4" in low
        or ("macdn.aoneroom.com" in low and "/other/" in low)
        or "fzmovies." in low
    )

class MovieBoxDirectClient:
    def __init__(self):
        self._lock = threading.Lock()
        self._token = None
        self._token_exp = 0
        self._host_idx = 0
        vc = random.choice([50020117, 50020118, 50020119, 50020120, 50020121])
        self._ua = f"com.community.oneroom/{vc} (Linux; U; Android 12; en_US; 2201117TY; Build/S1B.220414.015; Cronet/135.0.7012.3)"
        self._info = {
            "package_name": "com.community.oneroom",
            "version_name": "4.0.01.0813.03",
            "version_code": vc,
            "os": "android",
            "os_version": "12",
            "install_ch": "ps",
            "device_id": uuid.uuid4().hex,
            "install_store": "ps",
            "gaid": str(uuid.uuid4()),
            "brand": "Redmi",
            "model": "2201117TY",
            "system_language": "en",
            "net": "NETWORK_WIFI",
            "region": "US",
            "timezone": "Asia/Kolkata",
            "sp_code": "40401",
            "X-Play-Mode": "2",
        }
        prefix = random.choice(["103.241", "49.36", "117.195", "106.198", "122.162", "157.32"])
        self._ip = f"{prefix}.{random.randint(1, 254)}.{random.randint(1, 254)}"

    @staticmethod
    def _md5_hex(data: bytes) -> str:
        return hashlib.md5(data).hexdigest()

    @staticmethod
    def _sorted_query(url: str) -> str:
        parsed = urllib.parse.urlparse(url)
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not pairs:
            return ""
        grouped = defaultdict(list)
        for k, v in pairs:
            grouped[k].append(v)
        parts = []
        for k in sorted(grouped.keys()):
            for v in grouped[k]:
                parts.append(f"{k}={v}")
        return "&".join(parts)

    def _signed_headers(self, method: str, url: str, body_str: str = None, token: str = None) -> dict:
        ts = int(time.time() * 1000)
        ts_str = str(ts)
        client_token = f"{ts_str},{self._md5_hex(ts_str[::-1].encode())}"

        stamp = f"{ts // 1000}{ts % 1000:03d}000{random.randint(0, 999)}"
        build_tag = f"{stamp}.{self._md5_hex(f'{MOVIEBOX_CERT_SHA256}oneroom{stamp}'.encode())}"

        parsed = urllib.parse.urlparse(url)
        q = self._sorted_query(url)
        canonical_url = f"{parsed.path}?{q}" if q else parsed.path
        if body_str is not None:
            b = body_str.encode("utf-8")
            body_hash = self._md5_hex(b[:102400])
            body_len = str(len(b))
        else:
            body_hash, body_len = "", ""
        canonical = f"{method.upper()}\napplication/json\napplication/json\n{body_len}\n{ts}\n{body_hash}\n{canonical_url}"
        sig = base64.b64encode(hmac.new(MOVIEBOX_SECRET_BYTES, canonical.encode("utf-8"), hashlib.md5).digest()).decode()

        info = dict(self._info)
        info["X-Client-Build"] = build_tag
        hdrs = {
            "User-Agent": self._ua,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Connection": "keep-alive",
            "x-client-token": client_token,
            "x-tr-signature": f"{ts}|2|{sig}",
            "x-client-build": build_tag,
            "x-client-info": json.dumps(info, separators=(",", ":")),
            "x-client-status": "0",
            "x-forwarded-for": self._ip,
        }
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        return hdrs

    def _request_hosts(self, method: str, path: str, body_str: str = None, token: str = None):
        n = len(MOVIEBOX_HOST_POOL)
        start = self._host_idx
        for i in range(n):
            idx = (start + i) % n
            url = MOVIEBOX_HOST_POOL[idx] + path
            try:
                r = session.request(method, url, headers=self._signed_headers(method, url, body_str, token), data=body_str, timeout=8)
                if r.status_code in MOVIEBOX_RETRY_CODES:
                    self._host_idx = (idx + 1) % n
                    continue
                if r.status_code == 401:
                    return None, 401
                if not r.ok:
                    return None, r.status_code
                self._host_idx = idx
                payload = r.json()
                return payload.get("data", payload), 200
            except Exception:
                self._host_idx = (idx + 1) % n
                continue
        return None, 503

    def _ensure_token(self, force_refresh: bool = False):
        now = time.time()
        if not force_refresh and self._token and now < self._token_exp:
            return self._token
        with self._lock:
            now = time.time()
            if not force_refresh and self._token and now < self._token_exp:
                return self._token
            data, status = self._request_hosts("POST", "/wefeed-mobile-bff/user-api/visitor-login", "{}", None)
            if status == 200 and isinstance(data, dict) and data.get("token"):
                self._token = data["token"]
                self._token_exp = now + 3600
                return self._token
        return None

    def req(self, method: str, path: str, payload: dict = None):
        body_str = json.dumps(payload, separators=(",", ":")) if payload is not None else None
        tok = self._ensure_token()
        if not tok:
            return None
        data, status = self._request_hosts(method, path, body_str, tok)
        if status in (401, 403, 503):
            tok = self._ensure_token(force_refresh=True)
            if tok:
                data, status = self._request_hosts(method, path, body_str, tok)
        return data if status == 200 else None

_MOVIEBOX_CLIENT = MovieBoxDirectClient()

def _clean_match_title(raw: str) -> str:
    no_brackets = re.sub(r'\[[^\]]*\]|\([^)]*\)', '', raw or '')
    return re.sub(r'[^a-zA-Z0-9]+', '', no_brackets).lower()

def _is_url_reachable(url: str, hdrs: dict = None, timeout: float = 3.0) -> bool:
    if not url or _is_moviebox_deprecation_url(url):
        return False
    try:
        h = dict(hdrs or {})
        h["Range"] = "bytes=0-1"
        r = session.get(url, headers=h, stream=True, timeout=timeout)
        ct = r.headers.get("Content-Type", "").lower()
        ok = r.status_code in (200, 206) and "text/html" not in ct and "application/json" not in ct
        r.close()
        return ok
    except Exception:
        return False

def get_moviebox_direct_streams(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    try:
        title, year = get_tmdb_metadata(media_id, is_tv)
        if not title:
            return {}
        sres = _MOVIEBOX_CLIENT.req("POST", "/wefeed-mobile-bff/subject-api/search/v2", {
            "keyword": title, "page": 1, "perPage": 12, "subjectType": 0
        })
        if not isinstance(sres, dict):
            return {}
        results = sres.get("results") or []
        subjects = (results[0].get("subjects") if results and isinstance(results[0], dict) else None) or sres.get("list") or []
        if not subjects:
            return {}

        target_clean = _clean_match_title(title)
        expected_stype = 2 if is_tv else 1

        # Score matching subjects (prefer exact title + matching type + matching year + Hindi dub availability)
        candidates = []
        for s in subjects:
            st = s.get("subjectType") or s.get("stype") or 1
            raw_t = s.get("title") or s.get("name") or ""
            cleaned = _clean_match_title(raw_t)
            if not cleaned:
                continue
            if cleaned != target_clean and target_clean not in cleaned:
                continue
            rel_year = (s.get("releaseDate") or s.get("year") or "")[:4]
            score = 0
            if cleaned == target_clean:
                score += 10
            if st == expected_stype:
                score += 5
            if year and rel_year == year:
                score += 4
            if "[hindi]" in raw_t.lower():
                score += 1
            candidates.append((score, s))
        if not candidates:
            return {}
        candidates.sort(key=lambda x: x[0], reverse=True)
        best_subj = candidates[0][1]
        primary_sid = str(best_subj.get("subjectId") or best_subj.get("id") or "")
        if not primary_sid:
            return {}

        # Fetch details to check dubs & resourceDetectors
        det = _MOVIEBOX_CLIENT.req("GET", f"/wefeed-mobile-bff/subject-api/get?subjectId={primary_sid}") or {}
        dub_targets = []
        seen_sids = set()

        def _add_dub_target(sid_val, lang_label):
            sid_s = str(sid_val or "")
            if sid_s and sid_s not in seen_sids:
                seen_sids.add(sid_s)
                dub_targets.append((sid_s, lang_label))

        raw_title_best = best_subj.get("title") or title
        primary_lang_tag = "Hindi" if "[hindi]" in raw_title_best.lower() else "Original"
        _add_dub_target(primary_sid, primary_lang_tag)

        for d in (det.get("dubs") or []):
            lan_name = (d.get("lanName") or d.get("language") or "").strip()
            lan_code = (d.get("lanCode") or "").lower()
            d_sid = d.get("subjectId") or d.get("id")
            if d_sid and (lan_code == "hi" or "hindi" in lan_name.lower() or d.get("original")):
                lbl = "Hindi Dub" if (lan_code == "hi" or "hindi" in lan_name.lower()) else (lan_name or "Original")
                _add_dub_target(d_sid, lbl)

        # Put Hindi Dub first if present, keep up to 2 dubs to stay fast
        dub_targets.sort(key=lambda x: 0 if "hindi" in x[1].lower() else 1)
        dub_targets = dub_targets[:2]

        streams_out = []
        captions_out = []
        seen_urls = set()
        se_num = season if is_tv else 0
        ep_num = episode if is_tv else 0

        for sid, lang_lbl in dub_targets:
            if is_tv:
                res_path = f"/wefeed-mobile-bff/subject-api/resource/v2?subjectId={sid}&page=1&perPage=20&all=0&startPosition=1&endPosition=1&pagerMode=2&resolution=0&se={se_num}&epFrom={ep_num}&epTo={ep_num}&isVip=true"
                alt_path = f"/wefeed-mobile-bff/subject-api/resource?subjectId={sid}&se={se_num}&ep={ep_num}&page=1&perPage=20"
            else:
                res_path = f"/wefeed-mobile-bff/subject-api/resource/v2?subjectId={sid}&page=1&perPage=20&all=0&startPosition=1&endPosition=1&pagerMode=2&resolution=0&se=0&epFrom=0&epTo=0&isVip=true"
                alt_path = f"/wefeed-mobile-bff/subject-api/resource?subjectId={sid}&page=1&perPage=20"

            res_data = _MOVIEBOX_CLIENT.req("GET", res_path)
            items = list((res_data or {}).get("list") or [])
            if not any(it.get("resourceLink") or it.get("url") for it in items):
                alt_data = _MOVIEBOX_CLIENT.req("GET", alt_path)
                items.extend((alt_data or {}).get("list") or [])

            # Also check detector direct downloadUrl from primary subject details
            if sid == primary_sid:
                for detector in (det.get("resourceDetectors") or []):
                    for r_item in (detector.get("resolutionList") or []):
                        items.append(r_item)
                    dl_u = detector.get("downloadUrl")
                    if dl_u and not _is_moviebox_deprecation_url(dl_u):
                        items.append({
                            "resourceLink": dl_u,
                            "resolution": 480,
                            "codecName": detector.get("codecName") or "hevc",
                            "se": 0, "ep": 0,
                        })

            valid_items = []
            for it in items:
                if is_tv:
                    it_se = int(it.get("se") or 0)
                    it_ep = int(it.get("ep") or it.get("episode") or 0)
                    if (it_se != se_num or it_ep != ep_num):
                        continue
                link = it.get("resourceLink") or it.get("url") or ""
                if not link or not link.startswith("http") or _is_moviebox_deprecation_url(link):
                    continue
                base_link = link.split("?", 1)[0]
                if base_link in seen_urls:
                    continue
                seen_urls.add(base_link)
                res_num = int(it.get("resolution") or 480) if str(it.get("resolution") or "").isdigit() else 480
                dur_val = float(it.get("duration") or 0)
                valid_items.append((res_num, str(it.get("codecName") or "hevc").lower(), link, dur_val, it.get("resourceId")))

            valid_items.sort(key=lambda x: x[0], reverse=True)
            verified_top = False
            for res_num, codec_name, link, dur_val, rid in valid_items[:3]:
                probe_hdrs = {"Origin": "https://vidlink.pro"} if "hakunaymatata" in link else {"Referer": MOVIEBOX_STREAM_REFERER}
                if not verified_top:
                    if not _is_url_reachable(link, probe_hdrs):
                        continue
                    verified_top = True
                streams_out.append({
                    "url": link,
                    "res": res_num,
                    "codec": codec_name,
                    "lang": lang_lbl,
                    "duration": dur_val,
                    "referer": "" if "hakunaymatata" in link else MOVIEBOX_STREAM_REFERER,
                    "origin": "https://vidlink.pro" if "hakunaymatata" in link else "https://sportslive.wine",
                })
                if rid and not captions_out:
                    cap_data = _MOVIEBOX_CLIENT.req("GET", f"/wefeed-mobile-bff/subject-api/get-ext-captions?subjectId={sid}&resourceId={rid}")
                    for cap in ((cap_data or {}).get("extCaptions") or []):
                        cu = cap.get("url") or ""
                        if cu and "aa348f2541d13ffe" not in cu:
                            captions_out.append({
                                "id": str(cap.get("id") or hashlib.md5(cu.encode()).hexdigest()[:10]),
                                "url": cu,
                                "language": cap.get("lanName") or cap.get("lan") or "English",
                            })

        if streams_out:
            return {"status": "success", "streams": streams_out, "captions": captions_out}
    except Exception as e:
        print(f"[WARN] MovieBox direct scrape notice: {e}")
    return {}

FOURKHDHUB_BASE_URL = os.getenv("MOVIEBOX_FOURKHDHUB_URL", "https://4khdhub.one/")
FOURKHDHUB_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

def _decode_greenmotors_payload(html: str) -> str:
    m = re.search(r"s\(\s*['\"]o['\"]\s*,\s*['\"]([^'\"]+)['\"]", html)
    if not m:
        return ""
    try:
        s1 = base64.b64decode(m.group(1)).decode("utf-8")
        s2 = base64.b64decode(s1).decode("utf-8")
        rot = "".join(
            chr((ord(c) - 97 + 13) % 26 + 97) if "a" <= c <= "z"
            else chr((ord(c) - 65 + 13) % 26 + 65) if "A" <= c <= "Z"
            else c
            for c in s2
        )
        s4 = base64.b64decode(rot).decode("utf-8")
        obj = json.loads(s4)
        return base64.b64decode(obj["o"]).decode("utf-8")
    except Exception:
        return ""

def _score_4khdhub_candidate(url: str, label: str) -> int:
    val = f"{url} {label}".lower()
    if any(k in val for k in ["r2.cloudflarestorage.com", "r2.dev", "fsl server", "fslv2", "googleusercontent.com", "googlevideo.com", "watch online"]):
        return 0
    if any(k in val for k in ["storage.googleapis.com", "hubcloud.cx/re/", "hubcloud.fans/re/"]):
        return 1
    if "pixeldrain" in val:
        return 2
    if any(k in val for k in ["pixel.hubcloud", "gpdl.", "workers.dev"]):
        return 3
    return 4

def _resolve_hubcloud_mirror(drive_url: str) -> list:
    cands = []
    try:
        r = session.get(drive_url, headers={"User-Agent": FOURKHDHUB_UA}, timeout=7)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        dl = soup.select_one("a#download, a.btn-primary, a.btn-success, a[href*='/download/'], a[href*='gamerxyt.com'], a[href*='hubcloud.php']")
        if not dl or not dl.get("href") or not dl["href"].startswith("https://"):
            return []
        rr = session.get(dl["href"], headers={"User-Agent": FOURKHDHUB_UA}, timeout=7)
        if not rr.ok:
            return []
        rsoup = BeautifulSoup(rr.text, "html.parser")
        seen = set()
        for a in rsoup.select("a[href]"):
            href = a.get("href") or ""
            lbl = " ".join(a.get_text(" ", strip=True).split()) or "Direct"
            if not href.startswith("https://"):
                continue
            low = href.lower()
            if any(x in low for x in ["login.php", "logout", ".zip", "/drive/", "/tg/", "t.me/", "tinyurl", "google.com/search", "one.one.one.one", "snvhost", "hdhub4u"]):
                continue
            if "pages.dev" in low:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                if qs.get("u"):
                    try:
                        decoded = base64.b64decode(qs["u"][0]).decode("utf-8")
                        if decoded.startswith("https://"):
                            href = decoded
                            lbl = "Watch Online"
                    except Exception:
                        pass
            if "pixeldrain.dev/u/" in href or "pixeldrain.com/u/" in href:
                pid = href.rstrip("/").split("/")[-1]
                host = urllib.parse.urlparse(href).netloc
                href = f"https://{host}/api/file/{pid}?download"
            if href not in seen:
                seen.add(href)
                cands.append((_score_4khdhub_candidate(href, lbl), href, lbl))
    except Exception:
        pass
    cands.sort(key=lambda x: x[0])
    return cands

def _resolve_4khdhub_mirror_url(mirror_url: str) -> list:
    try:
        if "greenmotors." in mirror_url or "greenmountmotors." in mirror_url:
            r = session.get(mirror_url, headers={"User-Agent": FOURKHDHUB_UA}, timeout=7)
            target = _decode_greenmotors_payload(r.text) if r.ok else ""
            if not target:
                return []
            mirror_url = target
        if "hubdrive." in mirror_url and "/file/" in mirror_url:
            r = session.get(mirror_url, headers={"User-Agent": FOURKHDHUB_UA}, timeout=7)
            if r.ok:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.select("a[href]"):
                    h = a.get("href") or ""
                    if "hubcloud." in h and "/drive/" in h:
                        mirror_url = h
                        break
        if "hubcloud." in mirror_url and "/drive/" in mirror_url:
            return _resolve_hubcloud_mirror(mirror_url)
    except Exception:
        pass
    return []

def get_4khdhub_direct_streams(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1, target_quality: str = None) -> dict:
    try:
        title, year = get_tmdb_metadata(media_id, is_tv)
        if not title:
            return {}
        sr = session.get(FOURKHDHUB_BASE_URL, params={"s": title}, headers={"User-Agent": FOURKHDHUB_UA}, timeout=8)
        if not sr.ok:
            return {}
        soup = BeautifulSoup(sr.text, "html.parser")
        target_clean = _clean_match_title(title)
        best_href = None
        best_score = -1
        for card in soup.select("a.movie-card"):
            href = card.get("href") or ""
            is_series_card = "-series-" in href
            if is_tv != is_series_card:
                continue
            ctitle_el = card.select_one(".movie-card-title")
            cmeta_el = card.select_one(".movie-card-meta")
            ctitle = ctitle_el.get_text(" ", strip=True) if ctitle_el else ""
            cmeta = cmeta_el.get_text(" ", strip=True) if cmeta_el else ""
            cleaned = _clean_match_title(ctitle)
            if cleaned != target_clean and target_clean not in cleaned:
                continue
            sc = 10 if cleaned == target_clean else 5
            if year and year in cmeta:
                sc += 5
            if sc > best_score:
                best_score = sc
                best_href = urllib.parse.urljoin(FOURKHDHUB_BASE_URL, href)
        if not best_href:
            return {}

        pr = session.get(best_href, headers={"User-Agent": FOURKHDHUB_UA}, timeout=8)
        if not pr.ok:
            return {}
        psoup = BeautifulSoup(pr.text, "html.parser")
        items = psoup.select("#episodes .episode-download-item") if is_tv else psoup.select(".download-item")

        target_res = None
        if target_quality:
            tq = str(target_quality).strip().lower()
            if "2160" in tq or "4k" in tq or "uhd" in tq:
                target_res = 2160
            elif "1080" in tq:
                target_res = 1080
            elif "720" in tq:
                target_res = 720
            elif "480" in tq:
                target_res = 480

        releases = []
        for item in items:
            ft_el = item.select_one(".episode-file-title" if is_tv else ".file-title")
            fname = ft_el.get_text(" ", strip=True) if ft_el else ""
            low_f = fname.lower()
            if not fname or low_f.endswith(".zip") or "complete season" in low_f:
                continue
            if is_tv:
                m_se = re.search(r"S(\d+)E(\d+)", fname, re.IGNORECASE)
                if not m_se or int(m_se.group(1)) != season or int(m_se.group(2)) != episode:
                    continue
            links = [a.get("href") for a in item.select("a[href]") if (a.get("href") or "").startswith("https://") and "logout" not in a.get("href", "")]
            if not links:
                continue
            # Strip site brand tag (-4khdhub) & DS4K (1080p Downscaled from 4K) before checking resolution
            clean_for_res = re.sub(r"4khdhub|ds4k", "", low_f)
            is_4k_tag = bool(re.search(r"\b(2160p?|uhd)\b|(?<![a-z])4k(?![a-z])", clean_for_res))
            res_num = 2160 if is_4k_tag else (1080 if "1080" in clean_for_res else (720 if "720" in clean_for_res else 480))
            has_hindi = "hindi" in low_f or "hin" in low_f
            is_remux = "remux" in low_f
            is_bluray = "bluray" in low_f or "bdrip" in low_f
            is_dv = bool(re.search(r"\b(dv|dovi|dolby\.?vision)\b", clean_for_res)) and ("sdr" not in low_f)
            is_x264 = ("x264" in low_f or "h264" in low_f or "avc" in low_f)

            if target_res:
                res_pen = 0 if res_num == target_res else (30 + abs(res_num - target_res) // 100)
            else:
                res_pen = 0 if res_num == 2160 else (10 if res_num == 1080 else (20 if res_num == 720 else 30))

            # Prefer lighter WEB-DL/SDR encodes ahead of massive UHD BluRay/REMUX files for faster streaming
            encode_pen = (6 if is_remux else 0) + (2 if is_bluray else 0) + (2 if is_dv else 0) + (0 if is_x264 else 1)
            audio_pen = 0 if has_hindi else 1
            prio = res_pen + encode_pen + audio_pen
            releases.append((prio, res_num, fname, links))

        if not releases:
            return {}
        releases.sort(key=lambda x: x[0])

        # Pick diverse top candidates (prefer best 2160p + best 1080p, or top 3 of target_res)
        candidates = []
        seen_res_counts = {}
        for rel in releases:
            r_num = rel[1]
            limit_for_res = 2 if (target_res == r_num or r_num == 2160) else 1
            if seen_res_counts.get(r_num, 0) < limit_for_res:
                candidates.append(rel)
                seen_res_counts[r_num] = seen_res_counts.get(r_num, 0) + 1
            if len(candidates) >= 4:
                break

        def _resolve_release(rel_tuple):
            _, r_num, f_name, r_links = rel_tuple
            hub_links = [l for l in r_links if "greenmotors" in l or "hubcloud" in l][:1] or r_links[:1]
            cands = _resolve_4khdhub_mirror_url(hub_links[0])
            for _, cand_url, cand_lbl in cands[:4]:
                if _is_url_reachable(cand_url, {"User-Agent": FOURKHDHUB_UA, "Referer": FOURKHDHUB_BASE_URL.rstrip("/")}, timeout=4.0):
                    return {
                        "url": cand_url,
                        "res": r_num,
                        "label": f"{r_num}p {cand_lbl} ({'Hindi/' if 'hindi' in f_name.lower() else ''}MKV->HLS)",
                        "filename": f_name,
                        "referer": FOURKHDHUB_BASE_URL,
                        "origin": FOURKHDHUB_BASE_URL.rstrip("/"),
                    }
            return None

        streams_out = []
        seen_urls = set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            resolved_list = list(ex.map(_resolve_release, candidates))
        for item in resolved_list:
            if item and item["url"] not in seen_urls:
                seen_urls.add(item["url"])
                streams_out.append(item)

        if streams_out:
            return {"status": "success", "streams": streams_out}
    except Exception as e:
        print(f"[WARN] 4KHDHub direct scrape notice: {e}")
    return {}

# ==========================================
# 3B2. HDPlay4u Provider (Hindi Dubbed + Multi-Audio Instant HLS)
# ==========================================
HDPLAY4U_BASE_URL = "https://hdplay4u.tv"
HDPLAY4U_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

def _unseal_hdplay4u_url(val: str, key: str = "pa4u-stream-seal-v1") -> str:
    if not val or not isinstance(val, str):
        return ""
    if not val.startswith("pa!~"):
        return val
    enc = val[4:]
    pad = "=" * ((4 - len(enc) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(enc + pad)
        kb = (key or "pa4u-stream-seal-v1").encode("utf-8")
        return bytes([b ^ kb[i % len(kb)] for i, b in enumerate(raw)]).decode("utf-8", errors="ignore")
    except Exception:
        return ""

def _extract_vtt_from_hls_playlist(sub_pl_url: str, hdrs: dict) -> str:
    try:
        r = session.get(sub_pl_url, headers=hdrs, timeout=6)
        if not r.ok:
            return ""
        for ln in r.text.splitlines():
            s_ln = ln.strip()
            if s_ln and not s_ln.startswith("#"):
                return urllib.parse.urljoin(sub_pl_url, s_ln)
    except Exception:
        pass
    return ""

def get_hdplay4u_direct_streams(media_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> dict:
    hdrs = {"User-Agent": HDPLAY4U_UA, "Referer": HDPLAY4U_BASE_URL + "/", "Origin": HDPLAY4U_BASE_URL}
    try:
        page_html = ""
        if is_tv:
            rtv = session.get(f"{HDPLAY4U_BASE_URL}/series/tmdb-tv-{media_id}", headers=hdrs, timeout=9, allow_redirects=True)
            if rtv.ok and "__PA_PLAY__" in rtv.text:
                base_series = re.sub(r"/s-\d+/ep-\d+.*$", "", str(rtv.url))
                target_ep = f"{base_series}/s-{int(season):02d}/ep-{int(episode):02d}"
                if f"/s-{int(season):02d}/ep-{int(episode):02d}" in str(rtv.url):
                    page_html = rtv.text
                else:
                    rep = session.get(target_ep, headers=hdrs, timeout=9)
                    if rep.ok and "__PA_PLAY__" in rep.text:
                        page_html = rep.text
        else:
            rmov = session.get(f"{HDPLAY4U_BASE_URL}/watch/tmdb-{media_id}", headers=hdrs, timeout=9, allow_redirects=True)
            if rmov.ok and "__PA_PLAY__" in rmov.text:
                page_html = rmov.text

        # Fallback: search via /api/search.php by TMDB title if direct tmdb-{id} route wasn't indexed
        if not page_html:
            title, _ = get_tmdb_metadata(media_id, is_tv)
            if title:
                rs = session.get(f"{HDPLAY4U_BASE_URL}/api/search.php", params={"q": title}, headers=hdrs, timeout=8)
                if rs.ok:
                    items = (rs.json() or {}).get("items") or []
                    clean_target = _clean_match_title(title)
                    chosen = None
                    for it in items:
                        if str(it.get("tmdb_id") or "") == str(media_id):
                            chosen = it
                            break
                        if not chosen and _clean_match_title(it.get("title") or "") == clean_target:
                            chosen = it
                    if chosen and (chosen.get("imdb_id") or chosen.get("watch")):
                        path = (
                            f"/series/{chosen['imdb_id']}/s-{int(season):02d}/ep-{int(episode):02d}"
                            if is_tv and chosen.get("imdb_id")
                            else (chosen.get("watch") or f"/watch/{chosen.get('imdb_id')}")
                        )
                        rp = session.get(urllib.parse.urljoin(HDPLAY4U_BASE_URL, path), headers=hdrs, timeout=9)
                        if rp.ok and "__PA_PLAY__" in rp.text:
                            page_html = rp.text

        if not page_html:
            return {}

        m_key = re.search(r'window\.__PA_SEAL_KEY__\s*=\s*"([^"]+)"', page_html)
        seal_key = m_key.group(1) if m_key else "pa4u-stream-seal-v1"
        m_play = re.search(r"window\.__PA_PLAY__\s*=\s*(\{.*?\});", page_html, re.DOTALL)
        if not m_play:
            return {}
        play_data = json.loads(m_play.group(1))
        if not play_data.get("ok"):
            return {}

        dur_sec = float((play_data.get("item") or {}).get("duration_sec") or 0)
        if dur_sec <= 0:
            dur_sec = float((play_data.get("movie") or {}).get("runtime_minutes") or 0) * 60.0

        streams_out = []
        captions_out = []
        seen_cap_urls = set()

        for st in (play_data.get("streams") or []):
            m3u8_url = _unseal_hdplay4u_url(st.get("m3u8_url") or "", seal_key)
            if not m3u8_url or not m3u8_url.startswith("http"):
                continue

            audio_tracks = []
            max_res = max([int(q.get("height") or 0) for q in (st.get("qualities") or [])] or [1080])
            sub_playlist_jobs = []

            try:
                rm = session.get(m3u8_url, headers=hdrs, timeout=8)
                if rm.ok and "#EXTM3U" in rm.text:
                    for ln in rm.text.splitlines():
                        s_ln = ln.strip()
                        if s_ln.startswith("#EXT-X-MEDIA:") and 'TYPE=AUDIO' in s_ln:
                            m_name = re.search(r'NAME="([^"]+)"', s_ln)
                            m_lang = re.search(r'LANGUAGE="([^"]+)"', s_ln)
                            m_def = re.search(r'DEFAULT=(YES|NO)', s_ln)
                            m_ch = re.search(r'CHANNELS="([^"]+)"', s_ln)
                            a_code = (m_lang.group(1) if m_lang else "und").lower()
                            a_name = m_name.group(1) if m_name else _LANG_NAME_MAP.get(a_code, a_code.upper())
                            ch_val = int(m_ch.group(1)) if m_ch and m_ch.group(1).isdigit() else 2
                            audio_tracks.append({
                                "index": len(audio_tracks),
                                "aidx": len(audio_tracks),
                                "lang": a_code,
                                "label": a_name,
                                "channels": ch_val,
                                "codec": "aac",
                                "default": (m_def.group(1) == "YES") if m_def else (len(audio_tracks) == 0),
                            })
                        elif s_ln.startswith("#EXT-X-MEDIA:") and 'TYPE=SUBTITLES' in s_ln:
                            m_uri = re.search(r'URI="([^"]+)"', s_ln)
                            m_name = re.search(r'NAME="([^"]+)"', s_ln)
                            m_lang = re.search(r'LANGUAGE="([^"]+)"', s_ln)
                            if m_uri:
                                sub_pl = urllib.parse.urljoin(m3u8_url, m_uri.group(1))
                                sub_playlist_jobs.append((
                                    m_name.group(1) if m_name else "English",
                                    (m_lang.group(1) if m_lang else "en").lower(),
                                    sub_pl,
                                ))
                        elif s_ln.startswith("#EXT-X-STREAM-INF:") and "RESOLUTION=" in s_ln:
                            m_res = re.search(r"RESOLUTION=\d+x(\d+)", s_ln)
                            if m_res:
                                max_res = max(max_res, int(m_res.group(1)))

                    # Resolve VTT subtitle URLs from subtitle playlists
                    for s_idx, (s_name, s_code, s_pl) in enumerate(sub_playlist_jobs[:6]):
                        vtt_url = _extract_vtt_from_hls_playlist(s_pl, hdrs)
                        if vtt_url and vtt_url not in seen_cap_urls:
                            seen_cap_urls.add(vtt_url)
                            captions_out.append({
                                "id": f"hp_{s_idx}_{s_code}",
                                "language": s_name,
                                "srclang": s_code,
                                "url": vtt_url,
                            })
            except Exception:
                pass

            if not audio_tracks:
                for l_idx, lg in enumerate(st.get("languages") or []):
                    audio_tracks.append({
                        "index": l_idx,
                        "aidx": l_idx,
                        "lang": (lg.get("code") or "und").lower(),
                        "label": lg.get("name") or lg.get("code") or "Audio",
                        "channels": 2,
                        "codec": "aac",
                        "default": (l_idx == 0),
                    })

            lang_names = "/".join([lg.get("name") or lg.get("code") for lg in (st.get("languages") or [])][:3])
            lbl = f"{max_res}p Instant HLS ({lang_names or 'Hindi/Multi-Audio'})"
            streams_out.append({
                "url": m3u8_url,
                "res": max_res,
                "label": lbl,
                "referer": HDPLAY4U_BASE_URL + "/",
                "origin": HDPLAY4U_BASE_URL,
                "audio_tracks": audio_tracks,
                "version_label": st.get("label") or st.get("print_name") or "",
            })

        if streams_out or captions_out:
            return {
                "status": "success",
                "streams": streams_out,
                "captions": captions_out,
                "duration": dur_sec,
            }
    except Exception as e:
        print(f"[WARN] HDPlay4u direct scrape notice: {e}")
    return {}

# ==========================================
# 3C. Universal VOD-to-HLS Probe & URL Builder
# ==========================================
_VOD_PROBE_CACHE = {}

def _build_ffmpeg_headers_arg(headers: dict) -> str:
    if not headers:
        return ""
    return "".join(f"{k}: {v}\r\n" for k, v in headers.items() if v)

def probe_vod_media(stream_url: str, referer: str = None, origin: str = None, hint_dur: float = 0.0, timeout: int = 10) -> dict:
    now = time.time()
    cached = _VOD_PROBE_CACHE.get(stream_url)
    if cached and (now - cached.get("_ts", 0) < 1800):
        return cached
    info = {
        "duration": float(hint_dur) if hint_dur and float(hint_dur) > 0 else 7200.0,
        "vcodec": "unknown",
        "pix_fmt": "",
        "audio_streams": [{"idx": 0, "codec": "unknown", "channels": 2, "lang": "und", "title": ""}],
        "_ts": now,
    }
    probed_ok = False
    try:
        ffprobe_bin = r"C:\ffmpeg\bin\ffmpeg.exe" if False else (r"C:\ffmpeg\bin\ffprobe.exe" if os.path.exists(r"C:\ffmpeg\bin\ffprobe.exe") else "ffprobe")
        hdrs = get_upstream_headers(stream_url, referer, origin)
        hdrs_str = _build_ffmpeg_headers_arg(hdrs)
        cmd = [ffprobe_bin, "-v", "error", "-probesize", "3000000", "-analyzeduration", "3000000"]
        if hdrs_str:
            cmd += ["-headers", hdrs_str]
        cmd += ["-show_entries", "format=duration:stream=index,codec_type,codec_name,pix_fmt,channels:stream_tags=language,title", "-of", "json", stream_url]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            fmt_dur = float((data.get("format") or {}).get("duration") or 0)
            if fmt_dur > 0:
                info["duration"] = fmt_dur
            a_streams = []
            a_pos = 0
            for st in (data.get("streams") or []):
                st_type = st.get("codec_type")
                if st_type == "video" and info["vcodec"] == "unknown":
                    info["vcodec"] = (st.get("codec_name") or "unknown").lower()
                    info["pix_fmt"] = (st.get("pix_fmt") or "").lower()
                    probed_ok = True
                elif st_type == "audio":
                    tags = st.get("tags") or {}
                    a_streams.append({
                        "idx": a_pos,
                        "codec": (st.get("codec_name") or "unknown").lower(),
                        "channels": int(st.get("channels") or 2),
                        "lang": (tags.get("language") or "und").lower(),
                        "title": (tags.get("title") or "").lower(),
                    })
                    a_pos += 1
            if a_streams:
                info["audio_streams"] = a_streams
    except Exception as e:
        print(f"[WARN] ffprobe VOD notice: {e}")
    # Only cache successful probes so transient HTTP timeouts don't poison 30-min cache
    if probed_ok:
        _VOD_PROBE_CACHE[stream_url] = info
    return info

_LANG_NAME_MAP = {
    "eng": "English", "en": "English",
    "hin": "Hindi", "hi": "Hindi",
    "tam": "Tamil", "ta": "Tamil",
    "tel": "Telugu", "te": "Telugu",
    "mal": "Malayalam", "ml": "Malayalam",
    "kan": "Kannada", "kn": "Kannada",
    "ben": "Bengali", "bn": "Bengali",
    "mar": "Marathi", "mr": "Marathi",
    "pan": "Punjabi", "pa": "Punjabi",
    "guj": "Gujarati", "gu": "Gujarati",
    "spa": "Spanish", "es": "Spanish",
    "fre": "French", "fra": "French", "fr": "French",
    "ger": "German", "deu": "German", "de": "German",
    "jpn": "Japanese", "ja": "Japanese",
    "kor": "Korean", "ko": "Korean",
    "chi": "Chinese", "zho": "Chinese", "zh": "Chinese",
    "und": "Default Audio",
}

def _match_audio_stream_index(a_streams: list, audio_pref: str = None, aidx: int = -1) -> int:
    if not a_streams:
        return 0
    if aidx is not None and int(aidx) >= 0 and int(aidx) < len(a_streams):
        return int(aidx)
    if audio_pref:
        q = audio_pref.strip().lower()
        aliases = {
            "hi": ("hi", "hin", "hindi"),
            "hindi": ("hi", "hin", "hindi"),
            "en": ("en", "eng", "english"),
            "english": ("en", "eng", "english"),
            "ta": ("ta", "tam", "tamil"),
            "te": ("te", "tel", "telugu"),
            "ml": ("ml", "mal", "malayalam"),
            "es": ("es", "spa", "spanish"),
            "fr": ("fr", "fra", "fre", "french"),
        }
        terms = aliases.get(q, (q,))
        for i, st in enumerate(a_streams):
            lang_v = (st.get("lang") or "").lower()
            title_v = (st.get("title") or "").lower()
            if any(t == lang_v or t in title_v for t in terms):
                return i
    else:
        for i, st in enumerate(a_streams):
            if "hin" in (st.get("lang") or "") or "hindi" in (st.get("title") or ""):
                return i
    return 0

def _format_audio_label(st: dict, idx: int) -> str:
    lang_code = (st.get("lang") or "und").lower()
    raw_title = (st.get("title") or "").strip()
    lang_name = _LANG_NAME_MAP.get(lang_code, lang_code.upper() if lang_code != "und" else f"Track {idx + 1}")
    codec = (st.get("codec") or "").upper()
    ch = st.get("channels") or 2
    ch_lbl = "5.1" if int(ch) >= 6 else f"{ch}ch"
    base = raw_title.title() if raw_title and lang_name.lower() not in raw_title.lower() else lang_name
    if raw_title and lang_name.lower() in raw_title.lower():
        base = raw_title.title()
    tech = f"{codec} {ch_lbl}".strip() if codec and codec != "UNKNOWN" else ch_lbl
    return f"{base} ({tech})" if tech else base

def make_vod_hls_url(base_server: str, raw_url: str, referer: str = "", origin: str = "", dur: float = 0.0, aidx: int = -1, max_h: int = 0, audio: str = None) -> str:
    u = f"{base_server}/proxy/vod.m3u8?url={urllib.parse.quote(raw_url)}"
    if referer:
        u += f"&referer={urllib.parse.quote(referer)}"
    if origin:
        u += f"&origin={urllib.parse.quote(origin)}"
    if dur and float(dur) > 0:
        u += f"&dur={int(float(dur))}"
    if aidx is not None and int(aidx) >= 0:
        u += f"&aidx={int(aidx)}"
    if audio:
        u += f"&audio={urllib.parse.quote(str(audio))}"
    if max_h and int(max_h) > 0:
        u += f"&max_h={int(max_h)}"
    return u

def _parse_target_res(quality: str = None):
    if not quality:
        return None
    q = str(quality).strip().lower()
    if "2160" in q or "4k" in q or "uhd" in q:
        return 2160
    if "1080" in q:
        return 1080
    if "720" in q:
        return 720
    if "480" in q:
        return 480
    if "360" in q:
        return 360
    m = re.search(r"(\d{3,4})", q)
    return int(m.group(1)) if m else None

def make_vod_fmp4_url(base_server: str, raw_url: str, referer: str = "", origin: str = "", dur: float = 0.0, aidx: int = -1, audio: str = None) -> str:
    u = f"{base_server}/proxy/vod_fmp4.m3u8?url={urllib.parse.quote(raw_url)}"
    if referer:
        u += f"&referer={urllib.parse.quote(referer)}"
    if origin:
        u += f"&origin={urllib.parse.quote(origin)}"
    if dur and float(dur) > 0:
        u += f"&dur={int(float(dur))}"
    if aidx is not None and int(aidx) >= 0:
        u += f"&aidx={int(aidx)}"
    if audio:
        u += f"&audio={urllib.parse.quote(str(audio))}"
    return u

def build_sources_tracks_servers(
    stream: dict,
    base_server: str,
    media_type: str,
    media_id: str,
    season: int = 1,
    episode: int = 1,
    quality: str = None,
    audio: str = None,
    aidx: int = -1,
    sub: str = None,
    strict_quality: bool = False,
    prefer_h264: bool = False,
):
    sources = []
    tracks = []
    servers = []
    total_dur = 7200.0
    req_res = _parse_target_res(quality)

    # 1. Native Direct Streams (100% Native HTML5 Video & HLS - Zero Iframes)
    servers = [
        {"id": "1", "name": "⚡ Server 1: Ultra HD Direct (VidLink HLS / MP4)", "type": "native"},
        {"id": "2", "name": "🌐 Server 2: Mirror HLS Direct (VidSrc)", "type": "native"},
        {"id": "3", "name": "🎧 Server 3: Multi-Audio / Hindi Dubbed (NetMirror & Nova)", "type": "native"},
        {"id": "4", "name": "🎬 Server 4: MovieBox HLS (Direct + Hindi Dub)", "type": "native"},
        {"id": "5", "name": "💎 Server 5: 4KHDHub HLS (Multi-Audio / MKV->HLS)", "type": "native"},
        {"id": "6", "name": "🚀 Server 6: HDPlay4u Instant HLS (Hindi Dub & Multi-Audio)", "type": "native"}
    ]
    is_tv = (media_type == "tv")

    # Launch fallback & direct providers concurrently so response latency stays fast
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        fut_vidsrc = executor.submit(get_vidsrc_direct_stream, media_id, is_tv, season, episode)
        fut_multi = executor.submit(get_multiaudio_hindi_stream, media_id, is_tv, season, episode)
        fut_moviebox = executor.submit(get_moviebox_direct_streams, media_id, is_tv, season, episode)
        fut_4khdhub = executor.submit(get_4khdhub_direct_streams, media_id, is_tv, season, episode, quality)
        fut_hdplay4u = executor.submit(get_hdplay4u_direct_streams, media_id, is_tv, season, episode)

        try:
            m_data = fut_vidsrc.result(timeout=12)
        except Exception:
            m_data = {}
        try:
            multi_data = fut_multi.result(timeout=12)
        except Exception:
            multi_data = {}
        try:
            mb_data = fut_moviebox.result(timeout=14)
        except Exception:
            mb_data = {}
        try:
            hub_data = fut_4khdhub.result(timeout=16)
        except Exception:
            hub_data = {}
        try:
            hp_data = fut_hdplay4u.result(timeout=12)
        except Exception:
            hp_data = {}

    # 2. Subtitles with Indian Languages (merge MovieBox & HDPlay4u captions if primary has none)
    captions = list(stream.get("captions") or [])
    if not captions and mb_data.get("captions"):
        captions = mb_data["captions"]
    if not captions and hp_data.get("captions"):
        captions = hp_data["captions"]
    elif hp_data.get("captions"):
        seen_cap_langs = {((c.get("language") or "").lower(), (c.get("srclang") or "").lower()) for c in captions}
        for hc in hp_data["captions"]:
            key = ((hc.get("language") or "").lower(), (hc.get("srclang") or "").lower())
            if key not in seen_cap_langs:
                captions.append(hc)
                seen_cap_langs.add(key)
    sub_objs = build_all_subtitles(captions, base_server)
    for s in sub_objs:
        tracks.append({
            "kind": "subtitles",
            "src": s["vtt_url"],
            "download_src": s["download_url"],
            "srclang": s["srclang"],
            "label": s["language"],
            "default": s["default"]
        })
    if sub:
        _apply_subtitle_preference(tracks, sub, lang_key="label")

    # 3. Primary VidLink HLS Playlist
    if stream.get("type") == "hls" or stream.get("playlist"):
        playlist_url = stream.get("playlist") or stream.get("qualities", {}).get("auto", {}).get("url")
        hdrs = stream.get("headers") or {}
        enc_play = urllib.parse.quote(playlist_url)
        proxy_m3u8 = f"{base_server}/proxy/m3u8?url={enc_play}"
        if hdrs.get("referer"):
            proxy_m3u8 += f"&referer={urllib.parse.quote(hdrs['referer'])}"
        if hdrs.get("origin"):
            proxy_m3u8 += f"&origin={urllib.parse.quote(hdrs['origin'])}"
        sources.append({
            "src": proxy_m3u8,
            "type": "application/x-mpegURL",
            "label": "Auto HLS",
            "res": 1080,
            "codec": "h264",
            "server": "1"
        })

    # 4. Primary VidLink Direct Qualities -> HLS streamable for HEVC/desktop codecs, MP4/HLS for H.264
    elif stream.get("qualities"):
        quals = stream["qualities"]
        sorted_keys = sorted(quals.keys(), key=lambda x: int(x) if x.isdigit() else 0, reverse=True)
        top_q = quals[sorted_keys[0]]
        top_raw_url = top_q["url"]
        top_hdrs = top_q.get("headers") or {}
        top_ref = top_hdrs.get("referer") or top_hdrs.get("Referer") or ""
        top_orig = top_hdrs.get("origin") or top_hdrs.get("Origin") or ""

        mp4_reachable = False
        if "fzmovies." not in top_raw_url:
            mp4_reachable = _is_url_reachable(top_raw_url, get_upstream_headers(top_raw_url, top_ref, top_orig), timeout=3.0)

        if mp4_reachable:
            total_dur = get_media_duration(f"{base_server}/proxy/segment?url={urllib.parse.quote(top_raw_url)}", media_id)

            for q in sorted_keys:
                q_obj = quals[q]
                raw_url = q_obj["url"]
                codec_name = q_obj.get("codecName", "unknown").lower()
                hdrs = q_obj.get("headers") or {}
                ref = hdrs.get("referer") or hdrs.get("Referer") or ""
                orig = hdrs.get("origin") or hdrs.get("Origin") or ""
                q_res = int(q) if q.isdigit() else 720

                # Convert HEVC/desktop codecs into HLS streamable H.264/AAC; keep native H.264 MP4 fast proxy too
                if codec_name in ["hevc", "h265", "av1", "vp9"]:
                    vod_hls = make_vod_hls_url(base_server, raw_url, ref, orig, dur=total_dur, aidx=aidx, max_h=q_res, audio=audio)
                    sources.append({
                        "src": vod_hls,
                        "type": "application/x-mpegURL",
                        "label": f"{q}p HLS (Browser H.264 Stream)",
                        "res": q_res,
                        "codec": "h264",
                        "raw_url": raw_url,
                        "referer": ref,
                        "origin": orig,
                        "isVodHls": True,
                        "server": "1"
                    })
                else:
                    enc_url = urllib.parse.quote(raw_url)
                    proxy_url = f"{base_server}/proxy/segment?url={enc_url}"
                    if ref:
                        proxy_url += f"&referer={urllib.parse.quote(ref)}"
                    if orig:
                        proxy_url += f"&origin={urllib.parse.quote(orig)}"
                    sources.append({
                        "src": proxy_url,
                        "type": "video/mp4",
                        "label": f"{q}p HD",
                        "res": q_res,
                        "codec": codec_name,
                        "server": "1"
                    })

    # 5. Server 2: VidSrc Direct Mirror HLS (Zero Iframes)
    try:
        if m_data and m_data.get("stream_url"):
            m_url = m_data["stream_url"]
            enc_m = urllib.parse.quote(m_url)
            p_mirror = f"{base_server}/proxy/m3u8?url={enc_m}&referer=https%3A%2F%2Fvidsrc.pm%2F&origin=https%3A%2F%2Fvidsrc.pm"
            sources.append({
                "src": p_mirror,
                "type": "application/x-mpegURL",
                "label": "Mirror HLS (Direct Scraped Stream)",
                "res": 1080,
                "codec": "h264",
                "isMirror": True,
                "server": "2"
            })
    except Exception as e:
        print(f"[WARN] Mirror stream scrape notice: {e}")

    # 6. Server 3: Multi-Audio / Hindi Dubbed (NetMirror, Nova & ScreenScape)
    try:
        if multi_data and multi_data.get("stream_url"):
            s_url = multi_data["stream_url"]
            enc_s = urllib.parse.quote(s_url)
            ref_param = urllib.parse.quote(multi_data.get("referer", "https://net89.cc/"))
            orig_param = urllib.parse.quote(multi_data.get("origin", "https://net89.cc"))
            p_multiaudio = f"{base_server}/proxy/m3u8?url={enc_s}&referer={ref_param}&origin={orig_param}"
            sources.append({
                "src": p_multiaudio,
                "type": "application/x-mpegURL",
                "label": "🎧 Multi-Audio HLS (Hindi / Dual Audio)",
                "res": 1080,
                "codec": "h264",
                "isMultiAudio": True,
                "server": "3"
            })
    except Exception as e:
        print(f"[WARN] Multi-Audio Server 3 scrape notice: {e}")

    # 7. Server 4: MovieBox Direct (Converted to HLS Streamable H.264/AAC)
    try:
        for mb_s in (mb_data.get("streams") or []):
            dur_s = mb_s.get("duration") or 0
            if dur_s > 0 and total_dur == 7200.0:
                total_dur = float(dur_s)
            mb_ref = mb_s.get("referer", MOVIEBOX_STREAM_REFERER)
            mb_orig = mb_s.get("origin", "https://sportslive.wine")
            mb_res = int(mb_s.get("res") or 480)
            mb_lang = mb_s.get("lang") or "Original Audio"
            mb_hls = make_vod_hls_url(
                base_server,
                mb_s["url"],
                referer=mb_ref,
                origin=mb_orig,
                dur=dur_s,
                aidx=aidx,
                max_h=mb_res,
                audio=audio,
            )
            sources.append({
                "src": mb_hls,
                "type": "application/x-mpegURL",
                "label": f"🎬 MovieBox {mb_res}p HLS ({mb_lang})",
                "res": mb_res,
                "codec": "h264",
                "isMovieBox": True,
                "isVodHls": True,
                "isMultiAudio": ("hindi" in mb_lang.lower()),
                "audio_lang": mb_lang,
                "raw_url": mb_s["url"],
                "referer": mb_ref,
                "origin": mb_orig,
                "dur": dur_s,
                "server": "4"
            })
    except Exception as e:
        print(f"[WARN] MovieBox Server 4 build notice: {e}")

    # 8. Server 5: 4KHDHub Direct (MKV/HEVC/DDP5.1 Converted to HLS Streamable H.264/AAC)
    try:
        hub_streams = hub_data.get("streams") or []
        # Probe top 2 4KHDHub MKV streams concurrently (wait() never raises TimeoutError on partial timeouts)
        hub_probes = {}
        if hub_streams:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pex:
                fmap = {
                    pex.submit(probe_vod_media, hs["url"], hs.get("referer", FOURKHDHUB_BASE_URL), hs.get("origin", FOURKHDHUB_BASE_URL.rstrip("/")), 0.0, 7): hs["url"]
                    for hs in hub_streams[:2]
                }
                done_futs, _ = concurrent.futures.wait(fmap.keys(), timeout=7.5)
                for fut in done_futs:
                    try:
                        hub_probes[fmap[fut]] = fut.result()
                    except Exception:
                        pass

        for h_s in hub_streams:
            h_ref = h_s.get("referer", FOURKHDHUB_BASE_URL)
            h_orig = h_s.get("origin", FOURKHDHUB_BASE_URL.rstrip("/"))
            h_res = int(h_s.get("res") or 1080)
            p_info = hub_probes.get(h_s["url"]) or {}
            h_dur = float(p_info.get("duration") or 0.0)
            if h_dur > 0 and h_dur != 7200.0:
                total_dur = h_dur

            a_streams = p_info.get("audio_streams") or []
            chosen_idx = _match_audio_stream_index(a_streams, audio_pref=audio, aidx=aidx)
            hub_hls = make_vod_hls_url(
                base_server,
                h_s["url"],
                referer=h_ref,
                origin=h_orig,
                dur=h_dur,
                aidx=chosen_idx if a_streams else aidx,
                max_h=h_res,
                audio=audio,
            )

            audio_tracks_meta = []
            for st in a_streams:
                st_idx = int(st.get("idx", 0))
                audio_tracks_meta.append({
                    "index": st_idx,
                    "aidx": st_idx,
                    "lang": st.get("lang") or "und",
                    "label": _format_audio_label(st, st_idx),
                    "codec": st.get("codec") or "unknown",
                    "channels": int(st.get("channels") or 2),
                    "default": (st_idx == chosen_idx),
                    "stream_url": make_vod_hls_url(
                        base_server, h_s["url"], referer=h_ref, origin=h_orig,
                        dur=h_dur, aidx=st_idx, max_h=h_res,
                    ),
                })

            sources.append({
                "src": hub_hls,
                "type": "application/x-mpegURL",
                "label": f"💎 4KHDHub {h_s['label']}",
                "res": h_res,
                "codec": "h264",
                "is4KHDHub": True,
                "isVodHls": True,
                "isMultiAudio": len(audio_tracks_meta) > 1 or ("hindi" in h_s["label"].lower()),
                "audio_tracks": audio_tracks_meta,
                "raw_url": h_s["url"],
                "referer": h_ref,
                "origin": h_orig,
                "dur": h_dur,
                "server": "5"
            })
    except Exception as e:
        print(f"[WARN] 4KHDHub Server 5 build notice: {e}")

    # 8B. Server 6: HDPlay4u Direct (Instant Pre-Encoded Hindi Dub & English Multi-Audio HLS)
    try:
        hp_dur = float(hp_data.get("duration") or 0.0)
        if hp_dur > 0 and total_dur == 7200.0:
            total_dur = hp_dur
        for hp_s in (hp_data.get("streams") or []):
            hp_ref = hp_s.get("referer", HDPLAY4U_BASE_URL + "/")
            hp_orig = hp_s.get("origin", HDPLAY4U_BASE_URL)
            hp_res = int(hp_s.get("res") or 1080)
            enc_hp = urllib.parse.quote(hp_s["url"])
            base_hp_m3u8 = f"{base_server}/proxy/m3u8?url={enc_hp}&referer={urllib.parse.quote(hp_ref)}&origin={urllib.parse.quote(hp_orig)}"
            if audio:
                base_hp_m3u8 += f"&audio={urllib.parse.quote(str(audio))}"

            hp_audio_tracks = []
            for at in (hp_s.get("audio_tracks") or []):
                lang_c = at.get("lang") or "und"
                hp_at = dict(at)
                hp_at["stream_url"] = f"{base_server}/proxy/m3u8?url={enc_hp}&referer={urllib.parse.quote(hp_ref)}&origin={urllib.parse.quote(hp_orig)}&audio={urllib.parse.quote(lang_c)}"
                if audio:
                    q_aud = audio.strip().lower()
                    aliases = ["hi", "hin", "hindi"] if q_aud in ("hi", "hin", "hindi") else [q_aud]
                    hp_at["default"] = any(a in lang_c.lower() or a in (at.get("label") or "").lower() for a in aliases)
                hp_audio_tracks.append(hp_at)

            sources.append({
                "src": base_hp_m3u8,
                "type": "application/x-mpegURL",
                "label": f"🚀 HDPlay4u {hp_s['label']}",
                "res": hp_res,
                "codec": "h264",
                "isHDPlay4u": True,
                "isMultiAudio": len(hp_audio_tracks) > 1 or True,
                "audio_tracks": hp_audio_tracks,
                "server": "6"
            })
    except Exception as e:
        print(f"[WARN] HDPlay4u Server 6 build notice: {e}")

    # 9. Normalize, sort highest quality first (2160p -> 1080p -> 720p -> 480p), and filter if quality requested
    def _audio_pref_bonus(src_item: dict) -> int:
        if not audio:
            return 0
        q_aud = audio.strip().lower()
        lbl_low = (src_item.get("label") or "").lower()
        lang_low = (src_item.get("audio_lang") or "").lower()
        if any(t in lbl_low or t in lang_low for t in ([q_aud] + (["hindi", "hin"] if q_aud in ("hi", "hin", "hindi") else []))):
            return 1
        for at in (src_item.get("audio_tracks") or []):
            if q_aud in (at.get("lang") or "").lower() or q_aud in (at.get("label") or "").lower():
                return 1
        return 0

    for s_idx, s in enumerate(sources):
        if "res" not in s or not s["res"]:
            m_r = re.search(r"(\d{3,4})p", s.get("label") or "")
            s["res"] = int(m_r.group(1)) if m_r else 720

    def _codec_speed_score(s_item: dict) -> int:
        # At 1080p or when HDPlay4u matches, native instant CDN HLS beats live transcode.
        # At 2160p, zero-CPU fMP4 copy beats software H.264 re-encode on Chrome/Edge/Safari.
        if s_item.get("isHDPlay4u"):
            return 3
        if s_item.get("isFmp4Copy"):
            return 1 if prefer_h264 else 4
        if s_item.get("codec") == "h264":
            return 2
        return 1

    sources.sort(
        key=lambda s: (
            int(s.get("res") or 0),
            _audio_pref_bonus(s),
            _codec_speed_score(s),
            1 if s.get("is4KHDHub") else 0,
            1 if s.get("type") == "application/x-mpegURL" else 0,
        ),
        reverse=True,
    )

    if req_res:
        exact_matches = [s for s in sources if int(s.get("res") or 0) == req_res]
        if exact_matches:
            sources = exact_matches
        elif strict_quality:
            sources = []

    # Build unified audio_tracks list for easy frontend audio switcher UI
    combined_audio = []
    seen_audio_keys = set()
    for s_idx, s in enumerate(sources):
        if s.get("audio_tracks"):
            for at in s["audio_tracks"]:
                item = dict(at)
                item["source_index"] = s_idx
                item["quality"] = s.get("res")
                item["server"] = s.get("server")
                key = (item.get("server"), item.get("quality"), item.get("aidx"), item.get("lang"))
                if key not in seen_audio_keys:
                    seen_audio_keys.add(key)
                    combined_audio.append(item)
        elif s.get("audio_lang") or s.get("isMultiAudio"):
            a_lbl = s.get("audio_lang") or ("Hindi / Dual Audio" if s.get("isMultiAudio") else "Default Audio")
            a_lang = "hin" if "hindi" in a_lbl.lower() else ("eng" if "original" in a_lbl.lower() or "eng" in a_lbl.lower() else "und")
            key = (s.get("server"), s.get("res"), a_lbl)
            if key not in seen_audio_keys:
                seen_audio_keys.add(key)
                combined_audio.append({
                    "index": len(combined_audio),
                    "aidx": 0,
                    "lang": a_lang,
                    "label": f"{a_lbl} ({s.get('res', '')}p)",
                    "quality": s.get("res"),
                    "server": s.get("server"),
                    "source_index": s_idx,
                    "default": (len(combined_audio) == 0),
                    "stream_url": s["src"],
                })

    # Clean internal helper fields while keeping audio_tracks & metadata intact
    for s in sources:
        s.pop("raw_url", None)
        s.pop("referer", None)
        s.pop("origin", None)
        s.pop("dur", None)
        s.pop("audio_lang", None)

    return sources, tracks, servers, total_dur, combined_audio

@app.get("/api/debug/{movie_id}")
async def api_debug(movie_id: str):
    res = {
        "has_nacl": nacl is not None,
        "has_curl_cffi": HAS_CURL_CFFI,
    }
    try:
        res["tmdb_meta"] = get_tmdb_metadata(movie_id)
    except Exception as e:
        res["tmdb_meta_error"] = str(e)
    try:
        res["netmirror_base"] = resolve_netmirror_api_base()
    except Exception as e:
        res["netmirror_base_error"] = str(e)
    try:
        title, year = get_tmdb_metadata(movie_id, False)
        api_base = resolve_netmirror_api_base()
        h = dict(NEWTV_HEADERS)
        h["Ott"] = "nf"
        search_url = f"{api_base}/newtv/search.php?s={urllib.parse.quote(title)}&t={int(time.time()*1000)}"
        probe = {}
        try:
            r_req = requests.get(search_url, headers=h, timeout=6)
            probe["requests_status"] = r_req.status_code
            probe["requests_body"] = r_req.text[:250]
        except Exception as re_err:
            probe["requests_err"] = str(re_err)
        if HAS_CURL_CFFI:
            try:
                r_cc = curl_requests.get(search_url, headers=h, impersonate="chrome120", timeout=6)
                probe["curl_cffi_status"] = r_cc.status_code
                probe["curl_cffi_body"] = r_cc.text[:250]
            except Exception as cc_err:
                probe["curl_cffi_err"] = str(cc_err)
        res["netmirror_probe"] = probe
        res["netmirror"] = get_netmirror_direct_stream(movie_id)
    except Exception as e:
        res["netmirror_error"] = str(e)
    try:
        res["vidsrc"] = get_vidsrc_direct_stream(movie_id)
    except Exception as e:
        res["vidsrc_error"] = str(e)
    try:
        res["vidlink"] = await get_movie(movie_id)
    except Exception as e:
        res["vidlink_error"] = str(e)
    try:
        res["moviebox"] = get_moviebox_direct_streams(movie_id)
    except Exception as e:
        res["moviebox_error"] = str(e)
    try:
        res["fourkhdhub"] = get_4khdhub_direct_streams(movie_id)
    except Exception as e:
        res["fourkhdhub_error"] = str(e)
    try:
        res["hdplay4u"] = get_hdplay4u_direct_streams(movie_id)
    except Exception as e:
        res["hdplay4u_error"] = str(e)
    return res

@app.get("/api/source/{movie_id}")
async def api_source_for_videojs(
    request: Request,
    movie_id: str,
    quality: str = None,
    audio: str = None,
    aidx: int = -1,
    sub: str = None,
    strict: int = 0,
):
    base_server = get_base_url(request)
    qp = request.query_params
    quality = quality or qp.get("quality")
    audio = audio or qp.get("audio")
    sub = sub or qp.get("sub") or qp.get("subtitle")
    if aidx < 0 and qp.get("aidx") is not None:
        try:
            aidx = int(qp.get("aidx"))
        except Exception:
            pass
    strict_q = bool(strict or qp.get("strict") in ("1", "true", "yes"))
    ua_hdr = (request.headers.get("user-agent") or "").lower()
    prefer_h264 = ("firefox" in ua_hdr and "chrome" not in ua_hdr)

    stream = {}
    try:
        data = await get_movie(movie_id)
        if data and isinstance(data, dict):
            stream = data.get("stream") or {}
    except Exception as e:
        print(f"[WARN] Primary stream get_movie notice: {e}")
        stream = {}

    try:
        sources, tracks, servers, duration, audio_tracks = await asyncio.to_thread(
            build_sources_tracks_servers,
            stream,
            base_server,
            "movie",
            movie_id,
            1,
            1,
            quality,
            audio,
            aidx,
            sub,
            strict_q,
            prefer_h264,
        )
        if not sources:
            return JSONResponse({"status": "error", "message": "No stream found for this movie ID across any servers"}, status_code=404)

        return {
            "status": "success",
            "type": "movie",
            "movie_id": movie_id,
            "duration": duration,
            "quality": sources[0].get("res") or _parse_target_res(quality),
            "servers": servers,
            "sources": sources,
            "audio_tracks": audio_tracks,
            "tracks": tracks
        }
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@app.get("/api/source/tv/{tv_id}/{season}/{episode}")
async def api_source_for_tv(
    request: Request,
    tv_id: str,
    season: int,
    episode: int,
    quality: str = None,
    audio: str = None,
    aidx: int = -1,
    sub: str = None,
    strict: int = 0,
):
    base_server = get_base_url(request)
    qp = request.query_params
    quality = quality or qp.get("quality")
    audio = audio or qp.get("audio")
    sub = sub or qp.get("sub") or qp.get("subtitle")
    if aidx < 0 and qp.get("aidx") is not None:
        try:
            aidx = int(qp.get("aidx"))
        except Exception:
            pass
    strict_q = bool(strict or qp.get("strict") in ("1", "true", "yes"))
    ua_hdr = (request.headers.get("user-agent") or "").lower()
    prefer_h264 = ("firefox" in ua_hdr and "chrome" not in ua_hdr)

    stream = {}
    try:
        data = await get_tv(tv_id, season, episode)
        if data and isinstance(data, dict):
            stream = data.get("stream") or {}
    except Exception as e:
        print(f"[WARN] Primary stream get_tv notice: {e}")
        stream = {}

    try:
        sources, tracks, servers, duration, audio_tracks = await asyncio.to_thread(
            build_sources_tracks_servers,
            stream,
            base_server,
            "tv",
            tv_id,
            season,
            episode,
            quality,
            audio,
            aidx,
            sub,
            strict_q,
            prefer_h264,
        )
        if not sources:
            return JSONResponse({"status": "error", "message": "No stream found for this TV episode across any servers"}, status_code=404)

        return {
            "status": "success",
            "type": "tv",
            "tv_id": tv_id,
            "season": season,
            "episode": episode,
            "duration": duration,
            "quality": sources[0].get("res") or _parse_target_res(quality),
            "servers": servers,
            "sources": sources,
            "audio_tracks": audio_tracks,
            "tracks": tracks
        }
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@app.get("/api/audio/{movie_id}")
async def api_audio_movie(request: Request, movie_id: str, quality: str = None, audio: str = None):
    res = await api_source_for_videojs(request, movie_id, quality=quality, audio=audio)
    if isinstance(res, JSONResponse):
        return res
    return {
        "status": "success",
        "type": "movie",
        "movie_id": movie_id,
        "quality": res.get("quality"),
        "total": len(res.get("audio_tracks") or []),
        "audio_tracks": res.get("audio_tracks") or [],
    }

@app.get("/api/audio/tv/{tv_id}/{season}/{episode}")
async def api_audio_tv(request: Request, tv_id: str, season: int, episode: int, quality: str = None, audio: str = None):
    res = await api_source_for_tv(request, tv_id, season, episode, quality=quality, audio=audio)
    if isinstance(res, JSONResponse):
        return res
    return {
        "status": "success",
        "type": "tv",
        "tv_id": tv_id,
        "season": season,
        "episode": episode,
        "quality": res.get("quality"),
        "total": len(res.get("audio_tracks") or []),
        "audio_tracks": res.get("audio_tracks") or [],
    }

# ==========================================
# 4. Direct Playable Stream Endpoints
# ==========================================
def pick_playable_stream(sources: list, codec: str = None, transcode: str = None) -> str:
    if not sources:
        return None
    if codec == "h264" or transcode in ["1", "true", "yes"]:
        for s in sources:
            if s.get("codec") == "h264" or s.get("isTranscode"):
                return s["src"]
    if codec in ["raw", "hevc", "h265"]:
        for s in sources:
            if not s.get("isTranscode"):
                return s["src"]
        return sources[0]["src"]
    # Sources are pre-sorted highest resolution first (e.g. 2160p -> 1080p -> 720p)
    for s in sources:
        if not s.get("isTranscode"):
            return s["src"]
    return sources[0]["src"]

@app.api_route("/stream/{movie_id}/{lang}", methods=["GET", "HEAD"])
@app.api_route("/stream/{movie_id}", methods=["GET", "HEAD"])
@app.api_route("/stream/movie/{movie_id}/{lang}", methods=["GET", "HEAD"])
@app.api_route("/stream/movie/{movie_id}", methods=["GET", "HEAD"])
async def direct_stream_redirect(request: Request, movie_id: str, lang: str = None, codec: str = None, transcode: str = None, raw: str = None):
    try:
        if movie_id == "movie" and lang:
            actual_id = lang
            target_lang = request.query_params.get("lang")
        else:
            actual_id = movie_id
            target_lang = lang or request.query_params.get("lang")
        accept_hdr = request.headers.get("accept", "").lower()
        ua = request.headers.get("user-agent", "").lower()

        # 1. If JSON requested or query param ?json=1: return direct API JSON
        if "application/json" in accept_hdr or request.query_params.get("json"):
            source_data = await api_source_for_videojs(request, actual_id)
            if isinstance(source_data, dict) and source_data.get("sources"):
                stream_url = pick_playable_stream(source_data["sources"], codec, transcode)
                base = get_base_url(request)
                return JSONResponse({
                    "status": "success",
                    "media_id": actual_id,
                    "language": target_lang or "english",
                    "direct_stream_url": stream_url,
                    "stream_embed_url": f"{base}/stream/{actual_id}" + (f"/{target_lang}" if target_lang else ""),
                    "player_url": f"{base}/watch/{actual_id}" + (f"?lang={target_lang}" if target_lang else ""),
                    "sources": source_data["sources"],
                    "subtitles": source_data.get("tracks", [])
                })
            raise HTTPException(status_code=404, detail="No stream available for this movie ID")

        # 2. If opened in browser tab or embed player (HTML):
        # Serve our 100% Native Custom Cinema Player with pre-selected language and ZERO IFRAMES!
        if "text/html" in accept_hdr and not raw:
            lang_param = f"&lang={urllib.parse.quote(target_lang)}" if target_lang else ""
            return RedirectResponse(url=f"/embed/movie/{actual_id}?autoplay=1{lang_param}", status_code=307)

        # 3. If requested directly as video stream (e.g. <video src="...">, VLC, ffmpeg, or raw=1):
        source_data = await api_source_for_videojs(request, actual_id)
        if isinstance(source_data, dict) and source_data.get("sources"):
            is_firefox = "firefox" in ua
            if is_firefox and not codec:
                codec = "h264"
            stream_url = pick_playable_stream(source_data["sources"], codec, transcode)
            if stream_url:
                return RedirectResponse(url=stream_url, status_code=307)
        raise HTTPException(status_code=404, detail="No stream available for this movie ID")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.api_route("/stream/tv/{tv_id}/{season}/{episode}/{lang}", methods=["GET", "HEAD"])
@app.api_route("/stream/tv/{tv_id}/{season}/{episode}", methods=["GET", "HEAD"])
async def direct_stream_tv_redirect(request: Request, tv_id: str, season: int, episode: int, lang: str = None, codec: str = None, transcode: str = None, raw: str = None):
    try:
        accept_hdr = request.headers.get("accept", "").lower()
        ua = request.headers.get("user-agent", "").lower()
        target_lang = lang or request.query_params.get("lang")

        if "application/json" in accept_hdr or request.query_params.get("json"):
            source_data = await api_source_for_tv(request, tv_id, season, episode)
            if isinstance(source_data, dict) and source_data.get("sources"):
                stream_url = pick_playable_stream(source_data["sources"], codec, transcode)
                base = get_base_url(request)
                return JSONResponse({
                    "status": "success",
                    "type": "tv",
                    "tv_id": tv_id,
                    "season": season,
                    "episode": episode,
                    "language": target_lang or "english",
                    "direct_stream_url": stream_url,
                    "stream_embed_url": f"{base}/stream/tv/{tv_id}/{season}/{episode}" + (f"/{target_lang}" if target_lang else ""),
                    "player_url": f"{base}/watch/tv/{tv_id}/{season}/{episode}" + (f"?lang={target_lang}" if target_lang else ""),
                    "sources": source_data["sources"],
                    "subtitles": source_data.get("tracks", [])
                })
            raise HTTPException(status_code=404, detail="No stream available for this TV episode")

        if "text/html" in accept_hdr and not raw:
            lang_param = f"&lang={urllib.parse.quote(target_lang)}" if target_lang else ""
            return RedirectResponse(url=f"/embed/tv/{tv_id}/{season}/{episode}?autoplay=1{lang_param}", status_code=307)

        source_data = await api_source_for_tv(request, tv_id, season, episode)
        if isinstance(source_data, dict) and source_data.get("sources"):
            is_firefox = "firefox" in ua
            if is_firefox and not codec:
                codec = "h264"
            stream_url = pick_playable_stream(source_data["sources"], codec, transcode)
            if stream_url:
                return RedirectResponse(url=stream_url, status_code=307)
        raise HTTPException(status_code=404, detail="No stream available for this TV episode")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/stream/{movie_id}/{lang}")
@app.get("/api/stream/{movie_id}")
async def api_direct_stream_json(request: Request, movie_id: str, lang: str = None):
    actual_id = movie_id
    target_lang = lang or request.query_params.get("lang")
    source_data = await api_source_for_videojs(request, actual_id)
    if isinstance(source_data, dict) and source_data.get("sources"):
        stream_url = pick_playable_stream(source_data["sources"])
        base = get_base_url(request)
        matching_sub = next((t for t in source_data.get("tracks", []) if target_lang and (target_lang.lower() in t.get("label", "").lower() or target_lang.lower() == t.get("srclang", "").lower())), None)
        return {
            "status": "success",
            "type": "movie",
            "media_id": actual_id,
            "language": target_lang or "english",
            "direct_stream_url": stream_url,
            "stream_embed_url": f"{base}/stream/{actual_id}" + (f"/{target_lang}" if target_lang else ""),
            "player_url": f"{base}/watch/{actual_id}" + (f"?lang={target_lang}" if target_lang else ""),
            "active_subtitle": matching_sub,
            "all_sources": source_data["sources"],
            "all_subtitles": source_data.get("tracks", [])
        }
    raise HTTPException(status_code=404, detail="Stream not found")



# ==========================================
# 5. HLS & Video Proxy Endpoints (With Instant Seek Support)
# ==========================================
@app.api_route("/proxy/m3u8", methods=["GET", "HEAD"])
async def proxy_m3u8(request: Request, url: str, referer: str = None, origin: str = None, audio: str = None):
    try:
        if request.method == "HEAD":
            return Response(
                status_code=200,
                media_type="application/vnd.apple.mpegurl",
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )

        stream_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)
        headers = get_upstream_headers(stream_url, ref, orig)
        
        try:
            resp = safe_curl_get(stream_url, headers=headers, impersonate="chrome120", timeout=12)
        except Exception as ce:
            resp = session.get(stream_url, headers=headers, timeout=12)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail="Upstream playlist error")
            
        content = resp.text
        base_url = stream_url.rsplit("/", 1)[0] + "/"
        enc_ref = urllib.parse.quote(headers.get("Referer", ""))
        enc_orig = urllib.parse.quote(headers.get("Origin", ""))
        extra_params = f"&referer={enc_ref}" if enc_ref else ""
        if enc_orig:
            extra_params += f"&origin={enc_orig}"

        raw_lines = content.splitlines()

        # If master playlist has TYPE=AUDIO + ?audio= parameter, rewrite DEFAULT=YES onto matching track
        audio_aliases = None
        if audio:
            aq = audio.strip().lower()
            audio_aliases = {
                "hi": ("hi", "hin", "hindi"), "hindi": ("hi", "hin", "hindi"),
                "en": ("en", "eng", "english"), "english": ("en", "eng", "english"),
                "ta": ("ta", "tam", "tamil"), "te": ("te", "tel", "telugu"),
                "ml": ("ml", "mal", "malayalam"), "kn": ("kn", "kan", "kannada"),
                "es": ("es", "spa", "spanish"), "fr": ("fr", "fra", "french"),
            }.get(aq, (aq,))

        has_matching_audio = False
        if audio_aliases:
            for ln in raw_lines:
                st = ln.strip()
                if st.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in st:
                    ml = re.search(r'LANGUAGE="([^"]+)"', st)
                    mn = re.search(r'NAME="([^"]+)"', st)
                    lv = (ml.group(1) if ml else "").lower()
                    nv = (mn.group(1) if mn else "").lower()
                    if any(a == lv or a in nv for a in audio_aliases):
                        has_matching_audio = True
                        break

        rewritten_lines = []
        tag_uri_regex = re.compile(r'URI="([^"]+)"')
        next_is_playlist = False
        matched_default_assigned = False

        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                rewritten_lines.append(line)
                continue

            if stripped.startswith("#EXT-X-MAP") or stripped.startswith("#EXT-X-KEY"):
                def replace_tag_uri(match):
                    target = urllib.parse.urljoin(base_url, match.group(1))
                    enc_target = urllib.parse.quote(target)
                    return f'URI="/proxy/segment?url={enc_target}{extra_params}"'
                rewritten_lines.append(tag_uri_regex.sub(replace_tag_uri, stripped))
            elif stripped.startswith("#EXT-X-MEDIA"):
                # Both TYPE=AUDIO and TYPE=SUBTITLES URI= targets in HLS are child m3u8 playlists (even when disguised as .jpg/.png/.html)
                def replace_media_uri(match):
                    target = urllib.parse.urljoin(base_url, match.group(1))
                    enc_target = urllib.parse.quote(target)
                    return f'URI="/proxy/m3u8?url={enc_target}{extra_params}"'
                updated_line = tag_uri_regex.sub(replace_media_uri, stripped)
                if has_matching_audio and "TYPE=AUDIO" in updated_line:
                    ml = re.search(r'LANGUAGE="([^"]+)"', updated_line)
                    mn = re.search(r'NAME="([^"]+)"', updated_line)
                    lv = (ml.group(1) if ml else "").lower()
                    nv = (mn.group(1) if mn else "").lower()
                    is_match = (not matched_default_assigned) and any(a == lv or a in nv for a in audio_aliases)
                    if is_match:
                        matched_default_assigned = True
                        updated_line = re.sub(r'DEFAULT=(YES|NO)', 'DEFAULT=YES', updated_line)
                    else:
                        updated_line = re.sub(r'DEFAULT=(YES|NO)', 'DEFAULT=NO', updated_line)
                rewritten_lines.append(updated_line)
            elif stripped.startswith("#EXT-X-I-FRAME-STREAM-INF"):
                def replace_iframe_uri(match):
                    target = urllib.parse.urljoin(base_url, match.group(1))
                    enc_target = urllib.parse.quote(target)
                    return f'URI="/proxy/m3u8?url={enc_target}{extra_params}"'
                rewritten_lines.append(tag_uri_regex.sub(replace_iframe_uri, stripped))
            elif stripped.startswith("#EXT-X-STREAM-INF"):
                next_is_playlist = True
                rewritten_lines.append(line)
            elif not stripped.startswith("#"):
                target_url = urllib.parse.urljoin(base_url, stripped)
                enc_target = urllib.parse.quote(target_url)
                if next_is_playlist or ".m3u8" in target_url:
                    rewritten_lines.append(f"/proxy/m3u8?url={enc_target}{extra_params}")
                else:
                    rewritten_lines.append(f"/proxy/segment?url={enc_target}{extra_params}")
                next_is_playlist = False
            else:
                rewritten_lines.append(line)

        manifest_data = "\n".join(rewritten_lines)
        return Response(
            content=manifest_data,
            media_type="application/vnd.apple.mpegurl",
            headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Proxy m3u8 error: {e}")

@app.api_route("/proxy/segment", methods=["GET", "HEAD"])
async def proxy_segment(request: Request, url: str, referer: str = None, origin: str = None):
    try:
        segment_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)
        headers = get_upstream_headers(segment_url, ref, orig)
        
        client_range = request.headers.get("Range")
        if client_range:
            headers["Range"] = client_range

        if request.method == "HEAD":
            upstream_resp = session.head(segment_url, headers=headers, timeout=10)
            res_headers = {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "*",
                "Content-Disposition": "inline",
                "Accept-Ranges": "bytes",
            }
            for k in ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"]:
                if k in upstream_resp.headers:
                    res_headers[k] = upstream_resp.headers[k]
            return Response(
                status_code=upstream_resp.status_code if upstream_resp.status_code in [200, 206] else 200,
                headers=res_headers,
                media_type=upstream_resp.headers.get("Content-Type", "video/mp4")
            )

        upstream_resp = session.get(segment_url, headers=headers, stream=True, timeout=25)
        
        response_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "*",
            "Content-Disposition": "inline",
            "Accept-Ranges": "bytes",
        }
        for k in ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"]:
            if k in upstream_resp.headers:
                response_headers[k] = upstream_resp.headers[k]

        # Peek first chunk to override spoofed Content-Type headers (.jpg/.html/.css/.png -> TS/VTT/MP4)
        chunk_iter = upstream_resp.iter_content(chunk_size=128 * 1024)
        first_chunk = b""
        for c in chunk_iter:
            if c:
                first_chunk = c
                break

        def iter_chunks():
            try:
                if first_chunk:
                    yield first_chunk
                for chunk in chunk_iter:
                    if chunk:
                        yield chunk
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass
            finally:
                upstream_resp.close()

        seg_path = segment_url.split("?", 1)[0].lower()
        seg_type = upstream_resp.headers.get("Content-Type", "video/mp4")
        if first_chunk:
            if first_chunk[0] == 0x47 and (len(first_chunk) < 189 or first_chunk[188] == 0x47):
                seg_type = "video/mp2t"
            elif first_chunk.lstrip()[:6] == b"WEBVTT":
                seg_type = "text/vtt; charset=utf-8"
            elif b"ftyp" in first_chunk[:32] or b"moof" in first_chunk[:32]:
                seg_type = "video/mp4"
        if seg_path.endswith(".ts") or (("freecdn" in segment_url or "makhi" in segment_url) and not seg_path.endswith((".mp4", ".m4s"))):
            seg_type = "video/mp2t"
        response_headers["Content-Type"] = seg_type
        return StreamingResponse(
            iter_chunks(),
            status_code=upstream_resp.status_code,
            headers=response_headers,
            media_type=seg_type
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Segment error: {e}")

# Universal H.264 Transcoding Endpoint with Fast Instant Seek (-ss parameter)
@app.api_route("/proxy/h264", methods=["GET", "HEAD"])
async def proxy_h264(request: Request, url: str, referer: str = None, origin: str = None, ss: float = 0.0):
    try:
        segment_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)

        if request.method == "HEAD":
            return Response(
                status_code=200,
                headers={
                    "Content-Type": "video/mp4",
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Headers": "*",
                    "Accept-Ranges": "none",
                }
            )

        port = os.getenv("PORT", "8000")
        enc_target = urllib.parse.quote(segment_url)
        local_segment_url = f"http://127.0.0.1:{port}/proxy/segment?url={enc_target}"
        if ref:
            local_segment_url += f"&referer={urllib.parse.quote(ref)}"
        if orig:
            local_segment_url += f"&origin={urllib.parse.quote(orig)}"

        ffmpeg_bin = r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else "ffmpeg"
        
        if sys.platform == "win32":
            encoder_args = ["-c:v", "h264_mf", "-b:v", "3000k"]
        else:
            encoder_args = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-b:v", "3000k"]

        cmd = [ffmpeg_bin]
        # Fast input seek before -i allows instant scrubbing to any second!
        if ss and float(ss) > 0:
            cmd += ["-ss", str(float(ss))]

        cmd += [
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
            "-i", local_segment_url,
        ] + encoder_args + [
            "-c:a", "copy",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof",
            "-f", "mp4",
            "pipe:1"
        ]

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        def iter_h264():
            try:
                while True:
                    data = proc.stdout.read(64 * 1024)
                    if not data:
                        break
                    yield data
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass
            finally:
                try:
                    proc.terminate()
                    proc.wait(timeout=1)
                except Exception:
                    proc.kill()

        return StreamingResponse(
            iter_h264(),
            media_type="video/mp4",
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "*",
                "Content-Disposition": "inline"
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"H264 transcode error: {e}")

# Universal On-Demand VOD-to-HLS Playlist & Segment Transcoder (H.264 + AAC MPEG-TS)
@app.api_route("/proxy/vod.m3u8", methods=["GET", "HEAD"])
async def proxy_vod_m3u8(
    request: Request,
    url: str,
    referer: str = None,
    origin: str = None,
    dur: float = 0.0,
    aidx: int = -1,
    max_h: int = 0,
    audio: str = None,
):
    try:
        if request.method == "HEAD":
            return Response(
                status_code=200,
                media_type="application/vnd.apple.mpegurl",
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )
        stream_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)

        info = await asyncio.to_thread(probe_vod_media, stream_url, ref, orig, dur)
        total_dur = max(10.0, float(info.get("duration") or dur or 7200.0))
        vcodec = info.get("vcodec") or "unknown"
        pix_fmt = info.get("pix_fmt") or ""
        a_streams = info.get("audio_streams") or [{"idx": 0, "codec": "unknown", "channels": 2, "lang": "und", "title": ""}]

        chosen_pos = _match_audio_stream_index(a_streams, audio_pref=audio, aidx=aidx)
        chosen_a = a_streams[chosen_pos]

        # 4s segments keep 2160p HEVC->H.264 encoding fast so edge/player timeouts never trigger
        seg_len = 4.0
        enc_u = urllib.parse.quote(stream_url)
        extra = (
            f"&vcodec={urllib.parse.quote(vcodec)}"
            f"&pix_fmt={urllib.parse.quote(pix_fmt)}"
            f"&acodec={urllib.parse.quote(chosen_a['codec'])}"
            f"&ach={chosen_a['channels']}"
            f"&aidx={chosen_a['idx']}"
            f"&max_h={int(max_h)}"
        )
        if ref:
            extra += f"&referer={urllib.parse.quote(ref)}"
        if orig:
            extra += f"&origin={urllib.parse.quote(orig)}"

        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            f"#EXT-X-TARGETDURATION:{int(math.ceil(seg_len))}",
            "#EXT-X-MEDIA-SEQUENCE:0",
            "#EXT-X-PLAYLIST-TYPE:VOD",
        ]
        t = 0.0
        while t < total_dur:
            chunk_d = min(seg_len, total_dur - t)
            if chunk_d < 0.25 and lines[-1].startswith("/proxy/vod_seg.ts"):
                break
            lines.append(f"#EXTINF:{chunk_d:.3f},")
            lines.append(f"/proxy/vod_seg.ts?url={enc_u}&start={t:.3f}&dur={chunk_d:.3f}{extra}")
            t += seg_len
        lines.append("#EXT-X-ENDLIST")

        # Pre-warm continuous background transcode session immediately while returning m3u8
        is_direct_h264 = (vcodec == "h264" and pix_fmt in ("yuv420p", "yuvj420p", "") and (int(max_h) <= 0 or int(max_h) >= 1080))
        if not is_direct_h264 and not request.query_params.get("noprewarm"):
            threading.Thread(
                target=_get_or_spawn_ts_session,
                args=(stream_url, 0.0, vcodec, pix_fmt, chosen_a["codec"], chosen_a["channels"], chosen_a["idx"], max_h, ref, orig),
                daemon=True,
            ).start()

        return Response(
            content="\n".join(lines) + "\n",
            media_type="application/vnd.apple.mpegurl",
            headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Cache-Control": "no-cache"}
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"VOD m3u8 error: {e}")

def _build_vod_ffmpeg_cmd(
    stream_url: str,
    start: float,
    dur: float,
    vcodec: str,
    pix_fmt: str,
    acodec: str,
    ach: int,
    aidx: int,
    max_h: int = 0,
    ref: str = None,
    orig: str = None,
) -> list:
    ffmpeg_bin = r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else "ffmpeg"
    hdrs = get_upstream_headers(stream_url, ref, orig)
    hdrs_str = _build_ffmpeg_headers_arg(hdrs)

    cmd = [
        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
        "-probesize", "1500000", "-analyzeduration", "1500000",
    ]
    if hdrs_str:
        cmd += ["-headers", hdrs_str]
    cmd += [
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "4",
        "-ss", f"{max(0.0, float(start)):.3f}",
        "-i", stream_url,
        "-t", f"{max(0.5, min(20.0, float(dur))):.3f}",
        "-sn", "-dn",
        "-map", "0:v:0",
        "-map", f"0:a:{max(0, int(aidx))}?",
        "-threads", "0",
    ]

    if vcodec == "h264" and pix_fmt in ("yuv420p", "yuvj420p", "") and (int(max_h) <= 0 or int(max_h) >= 1080):
        cmd += ["-c:v", "copy", "-bsf:v", "h264_mp4toannexb"]
    else:
        mh = int(max_h or 0)
        if 0 < mh < 2160:
            max_w = 1920 if mh == 1080 else (1280 if mh == 720 else (854 if mh == 480 else ((mh * 16 // 9) // 2 * 2)))
            cmd += ["-vf", f"scale='min({max_w},iw)':-2"]
        if mh >= 2160 or mh <= 0:
            crf_v, maxrate_v, bufsize_v = "24", "8500k", "17000k"
        elif mh >= 1080:
            crf_v, maxrate_v, bufsize_v = "23", "6000k", "12000k"
        else:
            crf_v, maxrate_v, bufsize_v = "23", "3500k", "7000k"
        cmd += [
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-pix_fmt", "yuv420p", "-profile:v", "main", "-level", "5.1",
            "-crf", crf_v, "-maxrate", maxrate_v, "-bufsize", bufsize_v, "-g", "48", "-sc_threshold", "0"
        ]

    if acodec == "aac" and int(ach) <= 2:
        cmd += ["-c:a", "copy"]
    else:
        cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "128k", "-ar", "48000"]

    cmd += [
        "-output_ts_offset", f"{max(0.0, float(start)):.3f}",
        "-muxdelay", "0",
        "-flush_packets", "1",
        "-f", "mpegts",
        "pipe:1"
    ]
    return cmd

def _start_vod_ffmpeg_proc(cmd: list):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    first_chunk = proc.stdout.read1(32768) if hasattr(proc.stdout, "read1") else proc.stdout.read(8192)
    if not first_chunk:
        err_msg = b""
        try:
            proc.wait(timeout=5)
            err_msg = proc.stderr.read() if proc.stderr else b""
        except Exception:
            proc.kill()
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {err_msg.decode('utf-8', errors='ignore')[:300]}")
    return proc, first_chunk

async def _stream_vod_ffmpeg(proc, first_chunk: bytes):
    try:
        yield first_chunk
        read_fn = proc.stdout.read1 if hasattr(proc.stdout, "read1") else (lambda n: proc.stdout.read(n))
        while True:
            chunk = await asyncio.to_thread(read_fn, 65536)
            if not chunk:
                break
            yield chunk
    finally:
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass
        try:
            if proc.stderr:
                proc.stderr.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 2)
            except Exception:
                proc.kill()

# Persistent Background VOD Muxer Sessions (fMP4 Zero-CPU Copy & Continuous H.264 Lookahead)
VOD_SESS_ROOT = os.path.join(tempfile.gettempdir(), "ai_merged_vod_sessions")
os.makedirs(VOD_SESS_ROOT, exist_ok=True)
_VOD_SESS_LOCK = threading.Lock()
_VOD_FMP4_SESSIONS = {}
_VOD_TS_SESSIONS = {}

def _stop_vod_session_obj(sess: dict):
    proc = sess.get("proc")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    sdir = sess.get("dir")
    if sdir and os.path.isdir(sdir):
        try:
            shutil.rmtree(sdir, ignore_errors=True)
        except Exception:
            pass

def _cleanup_vod_sessions(max_idle: float = 420.0, max_total: int = 4):
    now = time.time()
    for store in (_VOD_FMP4_SESSIONS, _VOD_TS_SESSIONS):
        stale = [k for k, v in store.items() if (now - v.get("last_access", 0)) > max_idle]
        for k in stale:
            _stop_vod_session_obj(store.pop(k))
        if len(store) > max_total:
            oldest = sorted(store.items(), key=lambda kv: kv[1].get("last_access", 0))
            for k, _ in oldest[:len(store) - max_total]:
                _stop_vod_session_obj(store.pop(k))

@app.api_route("/proxy/vod_fmp4.m3u8", methods=["GET", "HEAD"])
async def proxy_vod_fmp4_m3u8(
    request: Request,
    url: str,
    referer: str = None,
    origin: str = None,
    dur: float = 0.0,
    aidx: int = -1,
    audio: str = None,
    seek: float = 0.0,
):
    try:
        if request.method == "HEAD":
            return Response(
                status_code=200,
                media_type="application/vnd.apple.mpegurl",
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )
        stream_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)

        info = await asyncio.to_thread(probe_vod_media, stream_url, ref, orig, dur)
        a_streams = info.get("audio_streams") or [{"idx": 0, "codec": "unknown", "channels": 2, "lang": "und", "title": ""}]
        chosen_pos = _match_audio_stream_index(a_streams, audio_pref=audio, aidx=aidx)
        chosen_a = a_streams[chosen_pos]
        seek_sec = max(0.0, float(seek or 0.0))

        sess_key = hashlib.sha1(f"fmp4|{stream_url}|{chosen_a['idx']}|{int(seek_sec)}".encode("utf-8")).hexdigest()[:16]
        ffmpeg_bin = r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else "ffmpeg"
        hdrs = get_upstream_headers(stream_url, ref, orig)
        hdrs_str = _build_ffmpeg_headers_arg(hdrs)

        with _VOD_SESS_LOCK:
            _cleanup_vod_sessions()
            sess = _VOD_FMP4_SESSIONS.get(sess_key)
            need_start = (sess is None) or (sess["proc"].poll() is not None and not os.path.exists(os.path.join(sess["dir"], "prog.m3u8")))
            if need_start:
                if sess:
                    _stop_vod_session_obj(_VOD_FMP4_SESSIONS.pop(sess_key))
                sess_dir = os.path.join(VOD_SESS_ROOT, f"fmp4_{sess_key}")
                shutil.rmtree(sess_dir, ignore_errors=True)
                os.makedirs(sess_dir, exist_ok=True)
                cmd = [
                    ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                    "-probesize", "1500000", "-analyzeduration", "1500000",
                ]
                if hdrs_str:
                    cmd += ["-headers", hdrs_str]
                cmd += [
                    "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "4",
                    "-ss", f"{seek_sec:.3f}",
                    "-i", stream_url,
                    "-sn", "-dn",
                    "-map", "0:v:0",
                    "-map", f"0:a:{max(0, int(chosen_a['idx']))}?",
                    "-c:v", "copy", "-tag:v", "hvc1",
                ]
                if chosen_a.get("codec") == "aac" and int(chosen_a.get("channels") or 2) <= 2:
                    cmd += ["-c:a", "copy"]
                else:
                    cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "128k", "-ar", "48000"]
                cmd += [
                    "-f", "hls",
                    "-hls_time", "4",
                    "-hls_list_size", "0",
                    "-hls_playlist_type", "event",
                    "-hls_flags", "independent_segments+temp_file",
                    "-hls_segment_type", "fmp4",
                    "-hls_fmp4_init_filename", "init.mp4",
                    "-hls_segment_filename", "seg_%05d.m4s",
                    "prog.m3u8",
                ]
                proc = subprocess.Popen(cmd, cwd=sess_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                sess = {"dir": sess_dir, "proc": proc, "last_access": time.time()}
                _VOD_FMP4_SESSIONS[sess_key] = sess
            sess["last_access"] = time.time()

        sess_dir = sess["dir"]
        proc = sess["proc"]
        pl_path = os.path.join(sess_dir, "prog.m3u8")
        init_path = os.path.join(sess_dir, "init.mp4")

        # Wait asynchronously until init.mp4 and first segment are written to disk
        deadline = time.time() + 35.0
        pl_text = ""
        while time.time() < deadline:
            if os.path.exists(pl_path) and os.path.exists(init_path):
                try:
                    with open(pl_path, "r", encoding="utf-8", errors="ignore") as f:
                        txt = f.read()
                    if ".m4s" in txt:
                        pl_text = txt
                        break
                except Exception:
                    pass
            if proc.poll() is not None and not pl_text:
                err_msg = ""
                try:
                    err_msg = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", errors="ignore")[:300]
                except Exception:
                    pass
                raise RuntimeError(f"fMP4 muxer exited ({proc.returncode}): {err_msg}")
            await asyncio.sleep(0.2)

        if not pl_text:
            raise HTTPException(status_code=504, detail="fMP4 initial segment timeout")

        out_lines = []
        for ln in pl_text.splitlines():
            s_ln = ln.strip()
            if s_ln.startswith("#EXT-X-MAP:"):
                out_lines.append(re.sub(r'URI="([^"]+)"', rf'URI="/proxy/vod_sess/fmp4_{sess_key}/\1"', s_ln))
            elif s_ln and not s_ln.startswith("#"):
                out_lines.append(f"/proxy/vod_sess/fmp4_{sess_key}/{s_ln}")
            else:
                out_lines.append(ln)

        return Response(
            content="\n".join(out_lines) + "\n",
            media_type="application/vnd.apple.mpegurl",
            headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Cache-Control": "no-cache"}
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"VOD fMP4 error: {e}")

@app.api_route("/proxy/vod_sess/{folder}/{filename}", methods=["GET", "HEAD"])
async def proxy_vod_session_file(request: Request, folder: str, filename: str):
    if not re.match(r"^(fmp4|ts)_[a-f0-9]{16}$", folder) or not re.match(r"^[a-zA-Z0-9_.-]+$", filename):
        raise HTTPException(status_code=400, detail="Invalid VOD session path")
    fpath = os.path.join(VOD_SESS_ROOT, folder, filename)
    if not os.path.isfile(fpath):
        raise HTTPException(status_code=404, detail="VOD session segment not found")
    sess_key = folder.split("_", 1)[1]
    with _VOD_SESS_LOCK:
        if folder.startswith("fmp4_") and sess_key in _VOD_FMP4_SESSIONS:
            _VOD_FMP4_SESSIONS[sess_key]["last_access"] = time.time()
        elif folder.startswith("ts_") and sess_key in _VOD_TS_SESSIONS:
            _VOD_TS_SESSIONS[sess_key]["last_access"] = time.time()
    mtype = "video/mp2t" if filename.endswith(".ts") else "video/mp4"
    if request.method == "HEAD":
        return Response(status_code=200, media_type=mtype, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"})
    return FileResponse(fpath, media_type=mtype, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Cache-Control": "public, max-age=300"})

def _get_or_spawn_ts_session(stream_url: str, start: float, vcodec: str, pix_fmt: str, acodec: str, ach: int, aidx: int, max_h: int, ref: str, orig: str):
    start_f = max(0.0, float(start))
    sess_key = hashlib.sha1(f"ts|{stream_url}|{aidx}|{int(max_h)}".encode("utf-8")).hexdigest()[:16]
    ffmpeg_bin = r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else "ffmpeg"
    hdrs = get_upstream_headers(stream_url, ref, orig)
    hdrs_str = _build_ffmpeg_headers_arg(hdrs)

    with _VOD_SESS_LOCK:
        _cleanup_vod_sessions()
        sess = _VOD_TS_SESSIONS.get(sess_key)
        need_respawn = False
        if not sess:
            need_respawn = True
        else:
            rel_idx = int(round((start_f - sess["base_start"]) / 4.0))
            if rel_idx < 0 or rel_idx > sess.get("max_served", 0) + 4:
                seg_candidate = os.path.join(sess["dir"], f"seg_{rel_idx:05d}.ts")
                if rel_idx < 0 or not os.path.exists(seg_candidate):
                    need_respawn = True
            elif sess["proc"].poll() is not None and not os.path.exists(os.path.join(sess["dir"], f"seg_{rel_idx:05d}.ts")):
                need_respawn = True

        if need_respawn:
            if sess:
                _stop_vod_session_obj(_VOD_TS_SESSIONS.pop(sess_key))
            sess_dir = os.path.join(VOD_SESS_ROOT, f"ts_{sess_key}")
            shutil.rmtree(sess_dir, ignore_errors=True)
            os.makedirs(sess_dir, exist_ok=True)
            cmd = [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-probesize", "1500000", "-analyzeduration", "1500000",
            ]
            if hdrs_str:
                cmd += ["-headers", hdrs_str]
            cmd += [
                "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "4",
                "-ss", f"{start_f:.3f}",
                "-i", stream_url,
                "-sn", "-dn",
                "-map", "0:v:0",
                "-map", f"0:a:{max(0, int(aidx))}?",
                "-threads", "0",
            ]
            mh = int(max_h or 0)
            if 0 < mh < 2160:
                max_w = 1920 if mh == 1080 else (1280 if mh == 720 else (854 if mh == 480 else ((mh * 16 // 9) // 2 * 2)))
                cmd += ["-vf", f"scale='min({max_w},iw)':-2"]
            if mh >= 2160 or mh <= 0:
                crf_v, maxrate_v, bufsize_v = "24", "8500k", "17000k"
            elif mh >= 1080:
                crf_v, maxrate_v, bufsize_v = "23", "6000k", "12000k"
            else:
                crf_v, maxrate_v, bufsize_v = "23", "3500k", "7000k"
            cmd += [
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-pix_fmt", "yuv420p", "-profile:v", "main", "-level", "5.1",
                "-crf", crf_v, "-maxrate", maxrate_v, "-bufsize", bufsize_v,
                "-g", "48", "-sc_threshold", "0",
                "-force_key_frames", "expr:gte(t,n_forced*4)",
            ]
            if acodec == "aac" and int(ach) <= 2:
                cmd += ["-c:a", "copy"]
            else:
                cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "128k", "-ar", "48000"]
            cmd += [
                "-output_ts_offset", f"{start_f:.3f}",
                "-muxdelay", "0",
                "-f", "hls",
                "-hls_time", "4",
                "-hls_list_size", "0",
                "-hls_flags", "independent_segments+temp_file",
                "-hls_segment_filename", "seg_%05d.ts",
                "prog.m3u8",
            ]
            proc = subprocess.Popen(cmd, cwd=sess_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            sess = {"dir": sess_dir, "proc": proc, "base_start": start_f, "max_served": 0, "last_access": time.time()}
            _VOD_TS_SESSIONS[sess_key] = sess

        sess["last_access"] = time.time()
        rel_idx = max(0, int(round((start_f - sess["base_start"]) / 4.0)))
        sess["max_served"] = max(sess.get("max_served", 0), rel_idx)
        return sess, rel_idx

@app.api_route("/proxy/vod_seg.ts", methods=["GET", "HEAD"])
async def proxy_vod_segment(
    request: Request,
    url: str,
    start: float = 0.0,
    dur: float = 4.0,
    vcodec: str = "unknown",
    pix_fmt: str = "",
    acodec: str = "unknown",
    ach: int = 2,
    aidx: int = 0,
    max_h: int = 0,
    referer: str = None,
    origin: str = None,
):
    try:
        if request.method == "HEAD":
            return Response(
                status_code=200,
                media_type="video/mp2t",
                headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            )
        stream_url = _clean_proxy_param(url)
        ref = _clean_proxy_param(referer)
        orig = _clean_proxy_param(origin)

        # Use persistent continuous HLS lookahead session when transcoding (eliminates per-segment HTTP/MKV reconnect overhead)
        is_direct_h264_copy = (vcodec == "h264" and pix_fmt in ("yuv420p", "yuvj420p", "") and (int(max_h) <= 0 or int(max_h) >= 1080))
        if not is_direct_h264_copy and abs(float(dur) - 4.0) < 0.5:
            sess, rel_idx = await asyncio.to_thread(
                _get_or_spawn_ts_session, stream_url, start, vcodec, pix_fmt, acodec, ach, aidx, max_h, ref, orig
            )
            seg_path = os.path.join(sess["dir"], f"seg_{rel_idx:05d}.ts")
            deadline = time.time() + 45.0
            while time.time() < deadline:
                if os.path.exists(seg_path) and os.path.getsize(seg_path) > 0:
                    return FileResponse(
                        seg_path,
                        media_type="video/mp2t",
                        headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Cache-Control": "public, max-age=300"}
                    )
                if sess["proc"].poll() is not None and not os.path.exists(seg_path):
                    break
                await asyncio.sleep(0.15)

        cmd = _build_vod_ffmpeg_cmd(stream_url, start, dur, vcodec, pix_fmt, acodec, ach, aidx, max_h, ref, orig)
        proc, first_chunk = await asyncio.to_thread(_start_vod_ffmpeg_proc, cmd)
        return StreamingResponse(
            _stream_vod_ffmpeg(proc, first_chunk),
            media_type="video/mp2t",
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Headers": "*",
                "Cache-Control": "public, max-age=300"
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"VOD segment error: {e}")

# ==========================================
# 6. Standalone Embeddable Player (With Controllable Scrubber & Indian Languages)
# ==========================================

# ==========================================
# 6. Built-in Embed Player (Zero Iframes)
# ==========================================

# ==========================================
# 6. Built-in Embed Player (Zero Iframes)
# ==========================================
EMBED_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="upgrade-insecure-requests">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Universal Stream Embed</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@500;600;700&family=JetBrains+Mono:wght@500;600&display=swap" rel="stylesheet">
  <script src="https://cdn.jsdelivr.net/npm/hls.js@latest"></script>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: 100%; height: 100%;
      background: #000;
      overflow: hidden;
      font-family: 'Plus Jakarta Sans', system-ui, sans-serif;
    }
    .video-container {
      position: relative;
      width: 100vw; height: 100vh;
      display: flex; align-items: center; justify-content: center;
      background: #000;
    }
    video {
      width: 100%; height: 100%;
      object-fit: contain;
      outline: none;
      background: #000;
      cursor: pointer;
    }
    video::cue {
      background: rgba(0, 0, 0, 0.85);
      color: #ffffff;
      font-size: 1.15rem;
      font-family: 'Plus Jakarta Sans', sans-serif;
      text-shadow: 0 2px 4px rgba(0,0,0,0.9);
      border-radius: 4px;
      padding: 3px 8px;
    }
    iframe
    /* Centered Buffering Spinner */
    .buffering-spinner {
      position: absolute;
      top: 50%; left: 50%;
      transform: translate(-50%, -50%);
      display: none;
      flex-direction: column;
      align-items: center;
      gap: 12px;
      z-index: 35;
      pointer-events: none;
    }
    .spinner-ring {
      width: 52px; height: 52px;
      border: 4px solid rgba(255, 255, 255, 0.15);
      border-top-color: #06b6d4;
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
      box-shadow: 0 0 16px rgba(6, 182, 212, 0.5);
    }
    .spinner-text {
      font-size: 0.85rem;
      font-weight: 600;
      color: #e2e8f0;
      text-shadow: 0 2px 4px rgba(0,0,0,0.8);
      letter-spacing: 0.5px;
    }
    @keyframes spin { 100% { transform: rotate(360deg); } }

    /* Center Big Play Button */
    .center-play-btn {
      position: absolute;
      top: 50%; left: 50%;
      transform: translate(-50%, -50%);
      width: 72px; height: 72px;
      background: rgba(15, 23, 42, 0.75);
      backdrop-filter: blur(8px);
      border: 2px solid rgba(255, 255, 255, 0.25);
      border-radius: 50%;
      color: #fff;
      display: flex; align-items: center; justify-content: center;
      cursor: pointer;
      z-index: 30;
      transition: all 0.2s ease;
      box-shadow: 0 4px 20px rgba(0,0,0,0.6);
    }
    .center-play-btn:hover {
      transform: translate(-50%, -50%) scale(1.1);
      background: rgba(99, 102, 241, 0.9);
      border-color: #6366f1;
    }

    /* Floating Controls Bar */
    .custom-controls {
      position: absolute;
      bottom: 0; left: 0; right: 0;
      background: linear-gradient(to top, rgba(10, 15, 30, 0.95) 0%, rgba(10, 15, 30, 0.7) 60%, transparent 100%);
      padding: 18px 22px 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      z-index: 40;
      opacity: 1;
      transition: opacity 0.3s ease;
    }
    .video-container.hide-controls .custom-controls,
    .video-container.hide-controls .center-play-btn {
      opacity: 0;
      pointer-events: none;
    }

    /* Scrubber Track */
    .scrub-container {
      position: relative;
      width: 100%;
      padding: 8px 0;
      cursor: pointer;
    }
    .scrubber-track {
      position: relative;
      width: 100%;
      height: 6px;
      background: rgba(255, 255, 255, 0.22);
      border-radius: 6px;
      transition: height 0.15s ease;
    }
    .scrub-container:hover .scrubber-track,
    .scrub-container.is-dragging .scrubber-track {
      height: 10px;
    }
    .scrubber-buffer {
      position: absolute;
      top: 0; left: 0; height: 100%;
      background: rgba(255, 255, 255, 0.38);
      border-radius: 6px;
      width: 0%;
      pointer-events: none;
    }
    .scrubber-played {
      position: absolute;
      top: 0; left: 0; height: 100%;
      background: linear-gradient(90deg, #6366f1, #06b6d4);
      border-radius: 6px;
      width: 0%;
      pointer-events: none;
    }
    .scrubber-thumb {
      position: absolute;
      top: 50%;
      width: 16px; height: 16px;
      background: #ffffff;
      border-radius: 50%;
      transform: translate(-50%, -50%) scale(0);
      box-shadow: 0 0 10px rgba(6, 182, 212, 0.9), 0 2px 4px rgba(0,0,0,0.6);
      pointer-events: none;
      left: 0%;
      transition: transform 0.15s ease;
    }
    .scrub-container:hover .scrubber-thumb,
    .scrub-container.is-dragging .scrubber-thumb {
      transform: translate(-50%, -50%) scale(1);
    }
    .scrub-tooltip {
      position: absolute;
      bottom: 24px;
      transform: translateX(-50%);
      background: rgba(15, 23, 42, 0.95);
      backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.2);
      color: #38bdf8;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.78rem;
      font-weight: 600;
      padding: 4px 8px;
      border-radius: 6px;
      pointer-events: none;
      display: none;
      white-space: nowrap;
      box-shadow: 0 4px 12px rgba(0,0,0,0.5);
      z-index: 50;
    }

    /* Controls Row */
    .ctrl-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .ctrl-group {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .ctrl-btn {
      background: none;
      border: none;
      color: #f1f5f9;
      cursor: pointer;
      padding: 6px 8px;
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: all 0.15s ease;
    }
    .ctrl-btn:hover {
      background: rgba(255, 255, 255, 0.15);
      color: #38bdf8;
    }
    .time-label {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.82rem;
      color: #cbd5e1;
      margin-left: 4px;
      white-space: nowrap;
    }
    .vol-control {
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .vol-slider {
      width: 70px;
      height: 4px;
      accent-color: #06b6d4;
      cursor: pointer;
      opacity: 0.85;
      transition: opacity 0.2s;
    }
    .vol-slider:hover { opacity: 1; }

    /* Dropdowns */
    .player-select {
      background: rgba(15, 23, 42, 0.85);
      backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.2);
      color: #f8fafc;
      padding: 5px 8px;
      border-radius: 6px;
      font-size: 0.8rem;
      font-weight: 500;
      cursor: pointer;
      outline: none;
      max-width: 180px;
      transition: border-color 0.2s;
    }
    .player-select:focus, .player-select:hover {
      border-color: #6366f1;
    }
    .error-msg {
      position: absolute;
      top: 50%; left: 50%;
      transform: translate(-50%, -50%);
      background: rgba(239, 68, 68, 0.9);
      color: white;
      padding: 14px 20px;
      border-radius: 10px;
      font-size: 0.9rem;
      text-align: center;
      max-width: 80%;
      display: none;
      z-index: 100;
    }
  </style>
</head>
<body>
  <div class="video-container" id="videoContainer">
    <video id="player" playsinline crossorigin="anonymous" preload="metadata" onclick="togglePlay()"></video>
    

    <!-- Center Buffering Spinner -->
    <div id="bufferingSpinner" class="buffering-spinner">
      <div class="spinner-ring"></div>
      <span class="spinner-text">Buffering...</span>
    </div>

    <!-- Center Big Play Button -->
    <button id="centerPlayBtn" class="center-play-btn" onclick="togglePlay()" title="Play/Pause">
      <svg id="centerPlayIcon" width="36" height="36" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>
    </button>

    <!-- Custom Controls Bar -->
    <div id="customControls" class="custom-controls">
      <!-- Full-Width Interactive Scrubber -->
      <div id="scrubContainer" class="scrub-container">
        <div id="scrubTooltip" class="scrub-tooltip">00:00</div>
        <div id="scrubberTrack" class="scrubber-track">
          <div id="scrubberBuffer" class="scrubber-buffer"></div>
          <div id="scrubberPlayed" class="scrubber-played"></div>
          <div id="scrubberThumb" class="scrubber-thumb"></div>
        </div>
      </div>

      <!-- Controls Row -->
      <div class="ctrl-row">
        <!-- Left: Play/Pause, -10s, +10s, Volume, Time -->
        <div class="ctrl-group">
          <button id="playPauseBtn" class="ctrl-btn" title="Play/Pause (Space)" onclick="togglePlay()">
            <svg id="playIcon" width="22" height="22" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"/></svg>
            <svg id="pauseIcon" width="22" height="22" viewBox="0 0 24 24" fill="currentColor" style="display:none;"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>
          </button>

          <button class="ctrl-btn" title="Rewind 10s (Left Arrow)" onclick="seekRelative(-10)">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 17l-5-5 5-5M18 17l-5-5 5-5"/></svg>
            <span style="font-size:0.65rem; font-weight:700; margin-left:-2px;">10</span>
          </button>

          <button class="ctrl-btn" title="Forward 10s (Right Arrow)" onclick="seekRelative(10)">
            <span style="font-size:0.65rem; font-weight:700; margin-right:-2px;">10</span>
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 17l5-5-5-5M6 17l5-5-5-5"/></svg>
          </button>

          <div class="vol-control">
            <button id="muteBtn" class="ctrl-btn" title="Mute/Unmute (M)" onclick="toggleMute()">
              <svg id="volHighIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>
              <svg id="volMuteIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="display:none;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>
            </button>
            <input type="range" id="volumeSlider" class="vol-slider" min="0" max="1" step="0.05" value="1" oninput="setVolume(this.value)">
          </div>

          <span id="timeLabel" class="time-label">0:00 / 0:00</span>
        </div>

        <!-- Right: Server, Quality, Captions, Fullscreen -->
        <div class="ctrl-group">
          <!-- Server Switcher (Native HD vs Hindi Dubbed) -->
          <select id="serverSelect" class="player-select" onchange="switchServer(this.value)" title="Stream Source">
            <option value="1">⚡ Server 1: Ultra HD Direct (VidLink HLS / MP4)</option>
            <option value="2">🌐 Server 2: Mirror HLS Direct (VidSrc)</option>
            <option value="3">🎧 Server 3: Multi-Audio / Hindi Dubbed (NetMirror & Nova)</option>
            <option value="4">🎬 Server 4: MovieBox HLS (Direct + Hindi Dub)</option>
            <option value="5">💎 Server 5: 4KHDHub HLS (Multi-Audio / MKV->HLS)</option>
          </select>
          <select id="audioSelect" class="player-select" onchange="onAudioChange(this.value)" title="Audio Track" style="display: none;"></select>
          <select id="qualitySelect" class="player-select" onchange="onQualityChange(this.value)" title="Quality">
            <option value="">Stream Quality</option>
          </select>
          <select id="captionSelect" class="player-select" onchange="onCaptionChange(this.value)" title="Subtitles">
            <option value="-1">Subtitles: Off</option>
          </select>
          <button class="ctrl-btn" title="Fullscreen (F)" onclick="toggleFullscreen()">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/></svg>
          </button>
        </div>
      </div>
    </div>

    <div id="errorBox" class="error-msg"></div>
  </div>

  <script>
    const MEDIA_TYPE = "__MEDIA_TYPE__";
    const TARGET_LANG = "__TARGET_LANG__";
    const MEDIA_ID = "__MEDIA_ID__";
    const SEASON = "__SEASON__";
    const EPISODE = "__EPISODE__";

    let currentSources = [];
    let currentTracks = [];
    let currentServers = [];
    let currentSourceIdx = 0;
    let totalDuration = 7200;
    let baseOffset = 0;
    let hlsInstance = null;
    let isDragging = false;
    let hideControlsTimeout = null;

    const video = document.getElementById('player');
    const iframe = document.getElementById('embedFrame');
    const qualitySelect = document.getElementById('qualitySelect');
    const captionSelect = document.getElementById('captionSelect');
    const serverSelect = document.getElementById('serverSelect');
    const customControls = document.getElementById('customControls');
    const videoContainer = document.getElementById('videoContainer');
    const errorBox = document.getElementById('errorBox');
    const timeLabel = document.getElementById('timeLabel');
    const playPauseBtn = document.getElementById('playPauseBtn');
    const playIcon = document.getElementById('playIcon');
    const pauseIcon = document.getElementById('pauseIcon');
    const centerPlayBtn = document.getElementById('centerPlayBtn');
    const bufferingSpinner = document.getElementById('bufferingSpinner');
    const volumeSlider = document.getElementById('volumeSlider');
    const volHighIcon = document.getElementById('volHighIcon');
    const volMuteIcon = document.getElementById('volMuteIcon');
    const scrubContainer = document.getElementById('scrubContainer');
    const scrubberTrack = document.getElementById('scrubberTrack');
    const scrubberBuffer = document.getElementById('scrubberBuffer');
    const scrubberPlayed = document.getElementById('scrubberPlayed');
    const scrubberThumb = document.getElementById('scrubberThumb');
    const scrubTooltip = document.getElementById('scrubTooltip');

    function formatTime(sec) {
      if (isNaN(sec) || !isFinite(sec) || sec < 0) sec = 0;
      sec = Math.floor(sec);
      const h = Math.floor(sec / 3600);
      const m = Math.floor((sec % 3600) / 60);
      const s = sec % 60;
      if (h > 0) {
        return `${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
      }
      return `${m}:${s < 10 ? '0' : ''}${s}`;
    }

    function showBuffering(show) {
      bufferingSpinner.style.display = show ? 'flex' : 'none';
    }

    function updatePlayPauseUI(playing) {
      if (playing) {
        playIcon.style.display = 'none';
        pauseIcon.style.display = 'block';
        centerPlayBtn.style.display = 'none';
      } else {
        playIcon.style.display = 'block';
        pauseIcon.style.display = 'none';
        centerPlayBtn.style.display = 'flex';
      }
    }

    function togglePlay() {
      if (video.paused) {
        video.play().catch(() => {});
      } else {
        video.pause();
      }
    }

    function toggleMute() {
      video.muted = !video.muted;
      if (video.muted || video.volume === 0) {
        volHighIcon.style.display = 'none';
        volMuteIcon.style.display = 'block';
      } else {
        volHighIcon.style.display = 'block';
        volMuteIcon.style.display = 'none';
      }
    }

    function setVolume(val) {
      video.volume = parseFloat(val);
      video.muted = (video.volume === 0);
      toggleMute();
      video.muted = (video.volume === 0);
    }

    function toggleFullscreen() {
      if (!document.fullscreenElement) {
        videoContainer.requestFullscreen().catch(err => {
          alert(`Error attempting to enable fullscreen: ${err.message}`);
        });
      } else {
        document.exitFullscreen();
      }
    }

    // Auto-hide controls during playback
    function resetHideControlsTimer() {
      videoContainer.classList.remove('hide-controls');
      clearTimeout(hideControlsTimeout);
      if (!video.paused) {
        hideControlsTimeout = setTimeout(() => {
          if (!video.paused && !isDragging) {
            videoContainer.classList.add('hide-controls');
          }
        }, 3000);
      }
    }
    videoContainer.addEventListener('mousemove', resetHideControlsTimer);
    videoContainer.addEventListener('click', resetHideControlsTimer);

    // Scrubber Logic
    function getScrubFraction(e) {
      const rect = scrubberTrack.getBoundingClientRect();
      const clientX = e.touches && e.touches.length > 0 ? e.touches[0].clientX : e.clientX;
      return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    }

    function updateScrubVisuals(fraction, updateTooltipOnly) {
      const time = fraction * totalDuration;
      const pct = fraction * 100;

      const rect = scrubberTrack.getBoundingClientRect();
      scrubTooltip.style.display = 'block';
      const tooltipX = fraction * rect.width;
      scrubTooltip.style.left = tooltipX + 'px';
      scrubTooltip.textContent = formatTime(time);

      if (!updateTooltipOnly) {
        scrubberPlayed.style.width = pct + '%';
        scrubberThumb.style.left = pct + '%';
        timeLabel.textContent = `${formatTime(time)} / ${formatTime(totalDuration)}`;
      }
    }

    scrubContainer.addEventListener('pointerdown', (e) => {
      isDragging = true;
      scrubContainer.classList.add('is-dragging');
      scrubContainer.setPointerCapture(e.pointerId);
      const frac = getScrubFraction(e);
      updateScrubVisuals(frac, false);
    });

    scrubContainer.addEventListener('pointermove', (e) => {
      const frac = getScrubFraction(e);
      if (isDragging) {
        updateScrubVisuals(frac, false);
      } else {
        updateScrubVisuals(frac, true);
      }
    });

    scrubContainer.addEventListener('pointerup', (e) => {
      if (isDragging) {
        const frac = getScrubFraction(e);
        const target = frac * totalDuration;
        seekTo(target);
        isDragging = false;
        scrubContainer.classList.remove('is-dragging');
      }
    });

    scrubContainer.addEventListener('pointercancel', () => {
      isDragging = false;
      scrubContainer.classList.remove('is-dragging');
      scrubTooltip.style.display = 'none';
    });

    scrubContainer.addEventListener('mouseleave', () => {
      if (!isDragging) {
        scrubTooltip.style.display = 'none';
      }
    });

    function seekTo(targetTime) {
      targetTime = Math.max(0, Math.min(totalDuration, targetTime));
      showBuffering(true);
      const srcObj = currentSources[currentSourceIdx];
      if (srcObj && srcObj.isTranscode) {
        baseOffset = targetTime;
        const cleanUrl = srcObj.src.replace(/&ss=[0-9.]+/, '');
        video.src = `${cleanUrl}&ss=${Math.floor(targetTime)}`;
        video.load();
        video.play().catch(() => {});
      } else {
        baseOffset = 0;
        video.currentTime = targetTime;
      }
      updateScrubUI(targetTime);
    }

    function seekRelative(delta) {
      const cur = baseOffset + video.currentTime;
      seekTo(cur + delta);
    }

    function updateScrubUI(time) {
      if (isDragging || totalDuration <= 0) return;
      const pct = Math.max(0, Math.min(100, (time / totalDuration) * 100));
      scrubberPlayed.style.width = pct + '%';
      scrubberThumb.style.left = pct + '%';
      timeLabel.textContent = `${formatTime(time)} / ${formatTime(totalDuration)}`;
    }

    video.addEventListener('loadedmetadata', function() {
      if (isFinite(video.duration) && video.duration > 0) {
        totalDuration = video.duration;
      }
      updateScrubUI(baseOffset + video.currentTime);
    });

    video.addEventListener('timeupdate', function() {
      if (isDragging) return;
      const cur = baseOffset + video.currentTime;
      if (!totalDuration && isFinite(video.duration) && video.duration > 0) {
        totalDuration = video.duration;
      }
      updateScrubUI(cur);
    });

    video.addEventListener('progress', function() {
      if (totalDuration > 0 && video.buffered.length > 0) {
        const end = baseOffset + video.buffered.end(video.buffered.length - 1);
        const pct = Math.min(100, Math.max(0, (end / totalDuration) * 100));
        scrubberBuffer.style.width = pct + '%';
      }
    });

    video.addEventListener('waiting', () => showBuffering(true));
    video.addEventListener('seeking', () => showBuffering(true));
    video.addEventListener('stalled', () => showBuffering(true));
    video.addEventListener('canplay', () => showBuffering(false));
    video.addEventListener('playing', () => {
      showBuffering(false);
      updatePlayPauseUI(true);
      resetHideControlsTimer();
    });
    video.addEventListener('pause', () => {
      updatePlayPauseUI(false);
      videoContainer.classList.remove('hide-controls');
    });
    video.addEventListener('seeked', () => showBuffering(false));
    video.addEventListener('error', () => {
      if (!hlsInstance && currentSources && currentSources.length > 1 && currentSourceIdx + 1 < currentSources.length) {
        console.warn("Native video error on source", currentSourceIdx, video.error);
        playSource(currentSourceIdx + 1);
      }
    });

    // Keyboard Shortcuts
    window.addEventListener('keydown', (e) => {
      if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
      if (e.code === 'Space' || e.key === 'k') {
        e.preventDefault();
        togglePlay();
      } else if (e.code === 'ArrowLeft' || e.key === 'j') {
        e.preventDefault();
        seekRelative(-10);
      } else if (e.code === 'ArrowRight' || e.key === 'l') {
        e.preventDefault();
        seekRelative(10);
      } else if (e.code === 'ArrowUp') {
        e.preventDefault();
        setVolume(Math.min(1, video.volume + 0.1));
      } else if (e.code === 'ArrowDown') {
        e.preventDefault();
        setVolume(Math.max(0, video.volume - 0.1));
      } else if (e.key === 'm') {
        toggleMute();
      } else if (e.key === 'f') {
        toggleFullscreen();
      }
    });

    async function loadEmbed() {
      try {
        const apiUrl = (MEDIA_TYPE === 'tv') 
          ? `/api/source/tv/${MEDIA_ID}/${SEASON}/${EPISODE}`
          : `/api/source/${MEDIA_ID}`;
        
        const res = await fetch(apiUrl);
        const data = await res.json();
        if (data.status !== 'success' || !data.sources || data.sources.length === 0) {
          showError("No video streams available for this title.");
          return;
        }

        currentSources = data.sources;
        currentTracks = data.tracks || [];
        currentServers = data.servers || [];

        // Mixed-content prevention: upgrade http to https when on https origin
        if (window.location.protocol === "https:") {
          currentSources.forEach(s => {
            if (s.src && s.src.startsWith("http://")) {
              s.src = s.src.replace(/^http:\/\//i, "https://");
            }
          });
          currentTracks.forEach(t => {
            if (t.src && t.src.startsWith("http://")) {
              t.src = t.src.replace(/^http:\/\//i, "https://");
            }
            if (t.download_src && t.download_src.startsWith("http://")) {
              t.download_src = t.download_src.replace(/^http:\/\//i, "https://");
            }
          });
        }
        if (data.duration && data.duration > 0) totalDuration = data.duration;

        qualitySelect.innerHTML = '';
        currentSources.forEach((s, idx) => {
          const opt = document.createElement('option');
          opt.value = idx;
          opt.textContent = s.label || ('Source ' + (idx + 1));
          qualitySelect.appendChild(opt);
        });

        captionSelect.innerHTML = '<option value="-1">Subtitles: Off</option>';
        Array.from(video.querySelectorAll('track')).forEach(t => t.remove());

        let defaultIdx = -1;
        currentTracks.forEach((t, idx) => {
          const opt = document.createElement('option');
          opt.value = idx;
          opt.textContent = t.label + (t.default ? ' (Default)' : '');
          const targetLang = (new URLSearchParams(window.location.search).get('lang') || (typeof TARGET_LANG !== 'undefined' ? TARGET_LANG : '')).toLowerCase();
          const isTargetLang = targetLang && (
            (t.label && t.label.toLowerCase().includes(targetLang)) ||
            (t.srclang && t.srclang.toLowerCase() === targetLang) ||
            (targetLang === 'hindi' && ((t.label && t.label.includes('Hindi')) || t.srclang === 'hi')) ||
            (targetLang === 'tamil' && ((t.label && t.label.includes('Tamil')) || t.srclang === 'ta')) ||
            (targetLang === 'telugu' && ((t.label && t.label.includes('Telugu')) || t.srclang === 'te')) ||
            (targetLang === 'english' && ((t.label && t.label.includes('English')) || t.srclang === 'en'))
          );
          if (isTargetLang && defaultIdx === -1) {
            defaultIdx = idx;
            trackEl.default = true;
          } else if (t.default && defaultIdx === -1) {
            defaultIdx = idx;
            trackEl.default = true;
          }
          captionSelect.appendChild(opt);

          const trackEl = document.createElement('track');
          trackEl.kind = 'subtitles';
          trackEl.label = t.label;
          trackEl.srclang = t.srclang || 'en';
          trackEl.src = t.src;
          if (t.default) trackEl.default = true;
          video.appendChild(trackEl);
        });

        if (defaultIdx !== -1) {
          captionSelect.value = defaultIdx;
          setTimeout(() => setTrackMode(defaultIdx), 400);
        }

        playSource(0);
      } catch (err) {
        showError("Failed to initialize embed player: " + err.message);
      }
    }

    function switchServer(serverNum) {
      if (serverNum === "5") {
        const hubIdx = currentSources.findIndex(s => s.server === "5" || s.is4KHDHub || (s.label && s.label.includes("4KHDHub")));
        if (hubIdx !== -1) {
          playSource(hubIdx);
        } else {
          showError("4KHDHub HLS stream is not available for this specific title.");
        }
      } else if (serverNum === "4") {
        const mbIdx = currentSources.findIndex(s => s.server === "4" || s.isMovieBox || (s.label && s.label.includes("MovieBox")));
        if (mbIdx !== -1) {
          playSource(mbIdx);
        } else {
          showError("MovieBox HLS stream is not available for this specific title.");
        }
      } else if (serverNum === "3") {
        const multiIdx = currentSources.findIndex(s => s.server === "3" || (s.isMultiAudio && !s.isMovieBox) || (s.label && s.label.includes("Multi-Audio")));
        if (multiIdx !== -1) {
          playSource(multiIdx);
        } else {
          showError("Multi-Audio / Hindi stream is not available for this specific title.");
        }
      } else if (serverNum === "2") {
        const mirrorIdx = currentSources.findIndex(s => s.server === "2" || s.isMirror || (s.label && s.label.includes("Mirror")));
        if (mirrorIdx !== -1) {
          playSource(mirrorIdx);
        } else if (currentSources.length > 1) {
          playSource(1);
        }
      } else {
        const primIdx = currentSources.findIndex(s => s.server === "1" || (!s.isMirror && !s.isMultiAudio && !s.isMovieBox && !s.is4KHDHub && s.server !== "3" && s.server !== "4" && s.server !== "5"));
        if (primIdx !== -1) {
          playSource(primIdx);
        } else {
          playSource(0);
        }
      }
    }

    function setupAudioTrackSelector(tracks) {
      const selectors = [document.getElementById('audioSelect'), document.getElementById('audioSelect2')].filter(Boolean);
      const audioGroup = document.getElementById('audioGroup');
      if (!tracks || tracks.length <= 1) {
        selectors.forEach(sel => sel.style.display = 'none');
        if (audioGroup) audioGroup.style.display = 'none';
        return;
      }
      selectors.forEach(sel => {
        sel.innerHTML = '';
        tracks.forEach((t, idx) => {
          const opt = document.createElement('option');
          opt.value = idx;
          const name = t.name || t.lang || `Track ${idx + 1}`;
          opt.textContent = `🔊 ${name}`;
          sel.appendChild(opt);
        });
        sel.style.display = 'inline-block';
        if (hlsInstance) sel.value = hlsInstance.audioTrack;
      });
      if (audioGroup) audioGroup.style.display = 'flex';

      // Auto-select Hindi if requested or if Server 3 (Multi-Audio) is active
      const targetLang = (new URLSearchParams(window.location.search).get('lang') || '').toLowerCase();
      const curServer = (typeof serverSelect !== 'undefined' && serverSelect ? serverSelect.value : '') || (typeof serverSelect2 !== 'undefined' && serverSelect2 ? serverSelect2.value : '');
      if (targetLang === 'hindi' || targetLang === 'hi' || curServer === '3') {
        const hindiIdx = tracks.findIndex(t => (t.name && t.name.toLowerCase().includes('hindi')) || (t.lang && (t.lang.toLowerCase() === 'hi' || t.lang.toLowerCase() === 'hin')));
        if (hindiIdx !== -1 && hlsInstance) {
          hlsInstance.audioTrack = hindiIdx;
          selectors.forEach(sel => sel.value = hindiIdx);
        }
      }
    }

    function onAudioChange(val) {
      if (hlsInstance) {
        hlsInstance.audioTrack = parseInt(val, 10);
        const selectors = [document.getElementById('audioSelect'), document.getElementById('audioSelect2')].filter(Boolean);
        selectors.forEach(sel => sel.value = val);
      }
    }

    function playSource(index) {
      currentSourceIdx = index;
      const source = currentSources[index];
      if (!source) return;
      qualitySelect.value = index;
      baseOffset = 0;

      if (hlsInstance) {
        hlsInstance.destroy();
        hlsInstance = null;
      }

      showBuffering(true);
      if (source.type === 'application/x-mpegURL' && Hls.isSupported()) {
        hlsInstance = new Hls({ debug: false, enableWorker: true, manifestLoadingTimeOut: 30000, fragLoadingTimeOut: 60000, fragLoadingMaxRetry: 6 });
        hlsInstance.loadSource(source.src);
        hlsInstance.attachMedia(video);
        hlsInstance.on(Hls.Events.AUDIO_TRACKS_UPDATED, function(event, data) {
          setupAudioTrackSelector(data.audioTracks);
        });
        hlsInstance.on(Hls.Events.MANIFEST_PARSED, function() {
          if (hlsInstance.audioTracks && hlsInstance.audioTracks.length > 1) {
            setupAudioTrackSelector(hlsInstance.audioTracks);
          }
          video.play().catch(() => {});
        });
        hlsInstance.on(Hls.Events.ERROR, function(event, data) {
          if (data && data.fatal) {
            console.warn("HLS fatal error on source", currentSourceIdx, data);
            if (currentSources.length > 1 && currentSourceIdx + 1 < currentSources.length) {
              const nextIdx = currentSourceIdx + 1;
              console.log("Failing over automatically to source:", nextIdx);
              playSource(nextIdx);
            } else {
              showError("Stream connection interrupted. Try switching servers from the dropdown.");
            }
          }
        });
      } else {
        video.src = source.src;
        video.load();
        video.play().catch(() => {});
      }
    }

    function onQualityChange(val) {
      const idx = parseInt(val, 10);
      if (!isNaN(idx)) playSource(idx);
    }

    function onCaptionChange(val) {
      const idx = parseInt(val, 10);
      setTrackMode(idx);
    }

    function setTrackMode(activeIdx) {
      const textTracks = video.textTracks;
      for (let i = 0; i < textTracks.length; i++) {
        textTracks[i].mode = (i === activeIdx) ? 'showing' : 'disabled';
      }
    }

    function showError(msg) {
      errorBox.textContent = msg;
      errorBox.style.display = 'block';
      showBuffering(false);
    }

    window.addEventListener('DOMContentLoaded', loadEmbed);
  </script>
</body>
</html>
"""

@app.get("/embed/movie/{movie_id}", response_class=HTMLResponse)
@app.get("/embed/movie/{movie_id}/{lang}", response_class=HTMLResponse)
@app.get("/embed/{movie_id}", response_class=HTMLResponse)
@app.get("/embed/{movie_id}/{lang}", response_class=HTMLResponse)
async def embed_movie(request: Request, movie_id: str, lang: str = None):
    if movie_id == "movie" and lang:
        actual_id = lang
        target_lang = request.query_params.get("lang") or ""
    else:
        actual_id = movie_id
        target_lang = lang or request.query_params.get("lang") or ""
    html = EMBED_HTML_TEMPLATE.replace("__MEDIA_TYPE__", "movie")\
                               .replace("__MEDIA_ID__", actual_id)\
                               .replace("__SEASON__", "1")\
                               .replace("__EPISODE__", "1")\
                               .replace("__TARGET_LANG__", target_lang)
    return HTMLResponse(content=html)

@app.get("/embed/tv/{tv_id}/{season}/{episode}", response_class=HTMLResponse)
@app.get("/embed/tv/{tv_id}/{season}/{episode}/{lang}", response_class=HTMLResponse)
async def embed_tv(request: Request, tv_id: str, season: int, episode: int, lang: str = None):
    target_lang = lang or request.query_params.get("lang") or ""
    html = EMBED_HTML_TEMPLATE.replace("__MEDIA_TYPE__", "tv")\
                               .replace("__MEDIA_ID__", tv_id)\
                               .replace("__SEASON__", str(season))\
                               .replace("__EPISODE__", str(episode))\
                               .replace("__TARGET_LANG__", target_lang)
    return HTMLResponse(content=html)

# ==========================================
# 7. Built-in Web Player UI (Zero Iframes)
# ==========================================
PLAYER_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="upgrade-insecure-requests">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Universal Stream Player & Subtitle Extractor</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script src="https://cdn.jsdelivr.net/npm/hls.js@latest"></script>
  <style>
    :root {
      --bg: #090d16;
      --card-bg: rgba(17, 24, 39, 0.75);
      --card-border: rgba(255, 255, 255, 0.08);
      --primary: #6366f1;
      --primary-hover: #4f46e5;
      --accent: #06b6d4;
      --text: #f8fafc;
      --text-muted: #94a3b8;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      background-image: 
        radial-gradient(circle at 15% 20%, rgba(99, 102, 241, 0.12) 0%, transparent 40%),
        radial-gradient(circle at 85% 80%, rgba(6, 182, 212, 0.12) 0%, transparent 40%);
      color: var(--text);
      font-family: 'Plus Jakarta Sans', system-ui, sans-serif;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }
    .container {
      max-width: 1200px;
      margin: 0 auto;
      padding: 24px 20px;
      width: 100%;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }
    /* Header & Navigation */
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 16px;
      padding: 16px 22px;
      background: var(--card-bg);
      backdrop-filter: blur(12px);
      border: 1px solid var(--card-border);
      border-radius: 16px;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
      font-weight: 800;
      font-size: 1.25rem;
      letter-spacing: -0.02em;
    }
    .mode-toggle {
      display: flex;
      background: rgba(0, 0, 0, 0.4);
      padding: 4px;
      border-radius: 12px;
      border: 1px solid var(--card-border);
      gap: 4px;
    }
    .mode-btn {
      background: transparent;
      border: none;
      color: var(--text-muted);
      padding: 6px 14px;
      border-radius: 8px;
      font-size: 0.9rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s;
    }
    .mode-btn.active {
      background: var(--primary);
      color: #fff;
    }
    .search-box { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    .search-input {
      background: rgba(0, 0, 0, 0.4);
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 8px 12px;
      border-radius: 10px;
      font-size: 0.95rem;
      font-family: inherit;
    }
    .search-input:focus { outline: none; border-color: var(--primary); }
    .btn {
      background: var(--primary);
      color: white;
      border: none;
      padding: 8px 16px;
      border-radius: 10px;
      font-weight: 600;
      font-size: 0.95rem;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.2s;
    }
    .btn:hover { background: var(--primary-hover); transform: translateY(-1px); }
    .btn-secondary { background: rgba(255, 255, 255, 0.08); border: 1px solid var(--card-border); }
    .btn-secondary:hover { background: rgba(255, 255, 255, 0.15); }
    .btn-success { background: #10b981; }
    .btn-success:hover { background: #059669; }
    .btn-sm { padding: 4px 10px; font-size: 0.8rem; }

    /* Video Player Card */
    .player-card {
      background: #000;
      border-radius: 16px;
      overflow: hidden;
      border: 1px solid var(--card-border);
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.7);
    }
    .video-wrapper {
      position: relative;
      width: 100%;
      aspect-ratio: 16 / 9;
      background: #000;
      overflow: hidden;
    }
    video {
      width: 100%; height: 100%;
      object-fit: contain;
      background: #000;
      cursor: pointer;
    }
    video::cue {
      background: rgba(0, 0, 0, 0.85);
      color: #ffffff;
      font-size: 1.15rem;
      font-family: 'Plus Jakarta Sans', sans-serif;
      text-shadow: 0 2px 4px rgba(0,0,0,0.9);
      border-radius: 4px;
      padding: 3px 8px;
    }
    iframe
    /* Centered Buffering Spinner */
    .buffering-spinner {
      position: absolute;
      top: 50%; left: 50%;
      transform: translate(-50%, -50%);
      display: none;
      flex-direction: column;
      align-items: center;
      gap: 12px;
      z-index: 35;
      pointer-events: none;
    }
    .spinner-ring {
      width: 54px; height: 54px;
      border: 4px solid rgba(255, 255, 255, 0.15);
      border-top-color: #06b6d4;
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
      box-shadow: 0 0 16px rgba(6, 182, 212, 0.5);
    }
    .spinner-text {
      font-size: 0.88rem;
      font-weight: 600;
      color: #e2e8f0;
      text-shadow: 0 2px 4px rgba(0,0,0,0.8);
      letter-spacing: 0.5px;
    }
    @keyframes spin { 100% { transform: rotate(360deg); } }

    /* Center Big Play Button */
    .center-play-btn {
      position: absolute;
      top: 50%; left: 50%;
      transform: translate(-50%, -50%);
      width: 76px; height: 76px;
      background: rgba(15, 23, 42, 0.75);
      backdrop-filter: blur(8px);
      border: 2px solid rgba(255, 255, 255, 0.25);
      border-radius: 50%;
      color: #fff;
      display: flex; align-items: center; justify-content: center;
      cursor: pointer;
      z-index: 30;
      transition: all 0.2s ease;
      box-shadow: 0 4px 25px rgba(0,0,0,0.6);
    }
    .center-play-btn:hover {
      transform: translate(-50%, -50%) scale(1.1);
      background: rgba(99, 102, 241, 0.9);
      border-color: #6366f1;
    }

    /* Floating Player Controls Bar */
    .custom-controls {
      position: absolute;
      bottom: 0; left: 0; right: 0;
      background: linear-gradient(to top, rgba(10, 15, 30, 0.95) 0%, rgba(10, 15, 30, 0.7) 60%, transparent 100%);
      padding: 18px 22px 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      z-index: 40;
      opacity: 1;
      transition: opacity 0.3s ease;
    }
    .video-wrapper.hide-controls .custom-controls,
    .video-wrapper.hide-controls .center-play-btn {
      opacity: 0;
      pointer-events: none;
    }

    /* Scrubber Track */
    .scrub-container {
      position: relative;
      width: 100%;
      padding: 8px 0;
      cursor: pointer;
    }
    .scrubber-track {
      position: relative;
      width: 100%;
      height: 6px;
      background: rgba(255, 255, 255, 0.22);
      border-radius: 6px;
      transition: height 0.15s ease;
    }
    .scrub-container:hover .scrubber-track,
    .scrub-container.is-dragging .scrubber-track {
      height: 10px;
    }
    .scrubber-buffer {
      position: absolute;
      top: 0; left: 0; height: 100%;
      background: rgba(255, 255, 255, 0.38);
      border-radius: 6px;
      width: 0%;
      pointer-events: none;
    }
    .scrubber-played {
      position: absolute;
      top: 0; left: 0; height: 100%;
      background: linear-gradient(90deg, #6366f1, #06b6d4);
      border-radius: 6px;
      width: 0%;
      pointer-events: none;
    }
    .scrubber-thumb {
      position: absolute;
      top: 50%;
      width: 16px; height: 16px;
      background: #ffffff;
      border-radius: 50%;
      transform: translate(-50%, -50%) scale(0);
      box-shadow: 0 0 10px rgba(6, 182, 212, 0.9), 0 2px 4px rgba(0,0,0,0.6);
      pointer-events: none;
      left: 0%;
      transition: transform 0.15s ease;
    }
    .scrub-container:hover .scrubber-thumb,
    .scrub-container.is-dragging .scrubber-thumb {
      transform: translate(-50%, -50%) scale(1);
    }
    .scrub-tooltip {
      position: absolute;
      bottom: 24px;
      transform: translateX(-50%);
      background: rgba(15, 23, 42, 0.95);
      backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.2);
      color: #38bdf8;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.78rem;
      font-weight: 600;
      padding: 4px 8px;
      border-radius: 6px;
      pointer-events: none;
      display: none;
      white-space: nowrap;
      box-shadow: 0 4px 12px rgba(0,0,0,0.5);
      z-index: 50;
    }

    /* Controls Row */
    .ctrl-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .ctrl-group {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .ctrl-btn {
      background: none;
      border: none;
      color: #f1f5f9;
      cursor: pointer;
      padding: 6px 8px;
      border-radius: 6px;
      display: flex;
      align-items: center;
      justify-content: center;
      transition: all 0.15s ease;
    }
    .ctrl-btn:hover {
      background: rgba(255, 255, 255, 0.15);
      color: #38bdf8;
    }
    .time-label {
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.82rem;
      color: #cbd5e1;
      margin-left: 4px;
      white-space: nowrap;
    }
    .vol-control {
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .vol-slider {
      width: 70px;
      height: 4px;
      accent-color: #06b6d4;
      cursor: pointer;
      opacity: 0.85;
      transition: opacity 0.2s;
    }
    .vol-slider:hover { opacity: 1; }

    .player-select {
      background: rgba(15, 23, 42, 0.85);
      backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.2);
      color: #f8fafc;
      padding: 5px 8px;
      border-radius: 6px;
      font-size: 0.8rem;
      font-weight: 500;
      cursor: pointer;
      outline: none;
      max-width: 180px;
      transition: border-color 0.2s;
    }
    .player-select:focus, .player-select:hover {
      border-color: #6366f1;
    }

    /* Below Player Secondary Bar */
    .controls-bar {
      padding: 16px 20px;
      background: var(--card-bg);
      backdrop-filter: blur(12px);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
    }
    .select-group {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .quality-select {
      background: rgba(0, 0, 0, 0.5);
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 8px 12px;
      border-radius: 10px;
      font-size: 0.9rem;
      font-family: inherit;
      cursor: pointer;
    }
    .quality-select:focus { outline: none; border-color: var(--primary); }

    /* Sections */
    .section-card {
      background: var(--card-bg);
      backdrop-filter: blur(12px);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .section-title {
      font-size: 1.05rem;
      font-weight: 700;
      display: flex;
      align-items: center;
      gap: 8px;
      color: var(--text);
    }
    .url-input {
      width: 100%;
      background: rgba(0, 0, 0, 0.5);
      border: 1px solid var(--card-border);
      color: var(--accent);
      padding: 10px 14px;
      border-radius: 10px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.88rem;
    }
    .url-input:focus { outline: none; border-color: var(--accent); }

    .subtitle-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .sub-chip {
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 0.85rem;
      font-weight: 500;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.2s;
    }
    .sub-chip:hover {
      background: var(--primary);
      color: #fff;
      transform: translateY(-1px);
    }
    .sub-chip.indian-lang {
      border-color: rgba(6, 182, 212, 0.4);
      background: rgba(6, 182, 212, 0.1);
    }
    .sub-chip.indian-lang:hover {
      background: var(--accent);
      color: #000;
    }

    .code-box {
      background: #000;
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 14px;
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.85rem;
      color: #cbd5e1;
      overflow-x: auto;
      white-space: pre;
    }
    .alert {
      background: rgba(239, 68, 68, 0.15);
      border: 1px solid rgba(239, 68, 68, 0.3);
      color: #fca5a5;
      padding: 12px 16px;
      border-radius: 12px;
      font-size: 0.9rem;
      display: none;
    }
  </style>
</head>
<body>
  <div class="container">
    <!-- Header -->
    <div class="header">
      <div class="brand">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#6366f1" stroke-width="2.5"><polygon points="5 3 19 12 5 21 5 3"/></svg>
        Universal Stream Hub
      </div>

      <!-- Mode Toggle -->
      <div class="mode-toggle">
        <button id="modeMovie" class="mode-btn active" onclick="setMode('movie')">🎬 Movie</button>
        <button id="modeTv" class="mode-btn" onclick="setMode('tv')">📺 TV Show</button>
      </div>

      <!-- Search Box -->
      <div class="search-box">
        <input type="text" id="mediaIdInput" class="search-input" style="width: 130px;" placeholder="TMDB ID..." />
        <div id="tvInputs" style="display: none; gap: 6px; align-items: center;">
          <input type="number" id="seasonInput" class="search-input" style="width: 65px;" placeholder="S#" min="1" value="1" />
          <input type="number" id="episodeInput" class="search-input" style="width: 65px;" placeholder="E#" min="1" value="1" />
        </div>
        <button class="btn" onclick="applySearch()">Load Stream</button>
      </div>
    </div>

    <div id="error-box" class="alert"></div>

    <!-- Video Player Card -->
    <div class="player-card">
      <div class="video-wrapper" id="videoWrapper">
        <video id="player" playsinline crossorigin="anonymous" preload="metadata" onclick="togglePlay()"></video>
        

        <!-- Center Buffering Spinner -->
        <div id="bufferingSpinner" class="buffering-spinner">
          <div class="spinner-ring"></div>
          <span class="spinner-text">Buffering...</span>
        </div>

        <!-- Center Big Play Button -->
        <button id="centerPlayBtn" class="center-play-btn" onclick="togglePlay()" title="Play/Pause">
          <svg id="centerPlayIcon" width="38" height="38" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>
        </button>

        <!-- Custom Controls Bar -->
        <div id="customControls" class="custom-controls">
          <!-- Full-Width Interactive Scrubber -->
          <div id="scrubContainer" class="scrub-container">
            <div id="scrubTooltip" class="scrub-tooltip">00:00</div>
            <div id="scrubberTrack" class="scrubber-track">
              <div id="scrubberBuffer" class="scrubber-buffer"></div>
              <div id="scrubberPlayed" class="scrubber-played"></div>
              <div id="scrubberThumb" class="scrubber-thumb"></div>
            </div>
          </div>

          <!-- Controls Row -->
          <div class="ctrl-row">
            <!-- Left: Play/Pause, -10s, +10s, Volume, Time -->
            <div class="ctrl-group">
              <button id="playPauseBtn" class="ctrl-btn" title="Play/Pause (Space)" onclick="togglePlay()">
                <svg id="playIcon" width="22" height="22" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"/></svg>
                <svg id="pauseIcon" width="22" height="22" viewBox="0 0 24 24" fill="currentColor" style="display:none;"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>
              </button>

              <button class="ctrl-btn" title="Rewind 10s (Left Arrow)" onclick="seekRelative(-10)">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 17l-5-5 5-5M18 17l-5-5 5-5"/></svg>
                <span style="font-size:0.65rem; font-weight:700; margin-left:-2px;">10</span>
              </button>

              <button class="ctrl-btn" title="Forward 10s (Right Arrow)" onclick="seekRelative(10)">
                <span style="font-size:0.65rem; font-weight:700; margin-right:-2px;">10</span>
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 17l5-5-5-5M6 17l5-5-5-5"/></svg>
              </button>

              <div class="vol-control">
                <button id="muteBtn" class="ctrl-btn" title="Mute/Unmute (M)" onclick="toggleMute()">
                  <svg id="volHighIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>
                  <svg id="volMuteIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="display:none;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>
                </button>
                <input type="range" id="volumeSlider" class="vol-slider" min="0" max="1" step="0.05" value="1" oninput="setVolume(this.value)">
              </div>

              <span id="timeLabel" class="time-label">0:00 / 0:00</span>
            </div>

            <!-- Right: Server, Quality, Captions, Fullscreen -->
            <div class="ctrl-group">
              <select id="serverSelect" class="player-select" onchange="switchServer(this.value)" title="Stream Source">
            <option value="1">⚡ Server 1: Ultra HD Direct (VidLink HLS / MP4)</option>
            <option value="2">🌐 Server 2: Mirror HLS Direct (VidSrc)</option>
            <option value="3">🎧 Server 3: Multi-Audio / Hindi Dubbed (NetMirror & Nova)</option>
            <option value="4">🎬 Server 4: MovieBox HLS (Direct + Hindi Dub)</option>
            <option value="5">💎 Server 5: 4KHDHub HLS (Multi-Audio / MKV->HLS)</option>
          </select>
          <select id="audioSelect" class="player-select" onchange="onAudioChange(this.value)" title="Audio Track" style="display: none;"></select>
              <select id="qualitySelect" class="player-select" onchange="onQualityChange(this.value)" title="Quality">
                <option value="">Stream Quality</option>
              </select>
              <select id="captionSelect" class="player-select" onchange="onCaptionChange(this.value)" title="Subtitles">
                <option value="-1">Subtitles: Off</option>
              </select>
              <button class="ctrl-btn" title="Fullscreen (F)" onclick="toggleFullscreen()">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/></svg>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Below-Player Secondary Controls Bar -->
    <div id="nativeControlsBar" class="controls-bar">
      <!-- Server Switcher -->
      <div class="select-group">
        <span style="font-size: 0.88rem; color: var(--text-muted); font-weight: 600;">Server / Audio:</span>
        <select id="serverSelect2" class="quality-select" onchange="switchServer(this.value)">
          <option value="1">⚡ Server 1: Ultra HD Direct (VidLink HLS / MP4)</option>
          <option value="2">🌐 Server 2: Mirror HLS Direct (VidSrc)</option>
          <option value="3">🎧 Server 3: Multi-Audio / Hindi Dubbed (NetMirror & Nova)</option>
          <option value="4">🎬 Server 4: MovieBox HLS (Direct + Hindi Dub)</option>
          <option value="5">💎 Server 5: 4KHDHub HLS (Multi-Audio / MKV->HLS)</option>
        </select>
      </div>

      <!-- Multi-Audio Track Selector -->
      <div id="audioGroup" class="select-group" style="display: none;">
        <span style="font-size: 0.88rem; color: var(--text-muted); font-weight: 600;">Audio Language:</span>
        <select id="audioSelect2" class="quality-select" onchange="onAudioChange(this.value)">
          <option value="0">Audio: Default</option>
        </select>
      </div>

      <!-- Quality Selector -->
      <div class="select-group">
        <span style="font-size: 0.88rem; color: var(--text-muted); font-weight: 600;">Stream Quality:</span>
        <select id="qualitySelect2" class="quality-select" onchange="onQualityChange(this.value)">
          <option value="">Loading streams...</option>
        </select>
      </div>

      <!-- Subtitle Selector -->
      <div class="select-group">
        <span style="font-size: 0.88rem; color: var(--text-muted); font-weight: 600;">Subtitles:</span>
        <select id="captionSelect2" class="quality-select" onchange="onCaptionChange(this.value)">
          <option value="-1">Off (No Subtitles)</option>
        </select>
      </div>

      <!-- Action Buttons -->
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button id="downloadSubBtn" class="btn btn-success" onclick="downloadActiveSubtitle()">
          📥 Extract Subtitle (.SRT)
        </button>
        <button class="btn btn-secondary" onclick="openInVlc()">🚀 Open in VLC</button>
      </div>
    </div>

    <!-- Direct Stream & Embed URLs Section -->
    <div class="section-card">
      <div class="section-title">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
        Direct Stream URL & Embed Codes (For Any Website / Player)
      </div>

      <div>
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
          <span style="font-size: 0.85rem; font-weight: 600; color: var(--accent);">Direct Stream URL (Playable in Browser, VLC, Mobile & &lt;video src="..."&gt;):</span>
          <button class="btn btn-secondary btn-sm" onclick="copyDirectStreamUrl()">📋 Copy Stream URL</button>
        </div>
        <input type="text" id="directStreamUrlInput" readonly class="url-input" />
      </div>

      <div>
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
          <span style="font-size: 0.85rem; font-weight: 600; color: var(--accent);">Iframe Embed Code (Drop into Any Website):</span>
          <button class="btn btn-secondary btn-sm" onclick="copyIframeCode()">📋 Copy Iframe Code</button>
        </div>
        <input type="text" id="iframeCodeInput" readonly class="url-input" />
      </div>
    </div>

    <!-- Subtitle Extraction Section (With Indian Languages) -->
    <div class="section-card">
      <div class="section-title">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
        All Available Subtitles & Indian Translations (One-Click Download / Extraction):
      </div>
      <div id="subtitleList" class="subtitle-chips">
        <span style="font-size: 0.85rem; color: var(--text-muted);">Fetching subtitle tracks...</span>
      </div>
    </div>

    <!-- Video.js Integration Code Section -->
    <div class="section-card">
      <div class="section-title">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
        Embed in your External Website (Video.js Player Code with Subtitles):
      </div>
      <div class="code-box" id="embedCode">Loading embed code...</div>
    </div>
  </div>

  <script>
    let currentMode = "__MEDIA_TYPE__";
    let currentMediaId = "__TARGET_ID__";
    let currentSeason = parseInt("__TARGET_SEASON__", 10) || 1;
    let currentEpisode = parseInt("__TARGET_EPISODE__", 10) || 1;
    let currentTargetLang = "__TARGET_LANG__";

    let currentSources = [];
    let currentTracks = [];
    let currentServers = [];
    let currentSourceIdx = 0;
    let totalDuration = 7200;
    let baseOffset = 0;
    let hlsInstance = null;
    let isDragging = false;
    let hideControlsTimeout = null;

    const video = document.getElementById('player');
    const videoWrapper = document.getElementById('videoWrapper');
    const qualitySelect = document.getElementById('qualitySelect');
    const qualitySelect2 = document.getElementById('qualitySelect2');
    const captionSelect = document.getElementById('captionSelect');
    const captionSelect2 = document.getElementById('captionSelect2');
    const serverSelect = document.getElementById('serverSelect');
    const serverSelect2 = document.getElementById('serverSelect2');
    const customControls = document.getElementById('customControls');
    const timeLabel = document.getElementById('timeLabel');
    const playPauseBtn = document.getElementById('playPauseBtn');
    const playIcon = document.getElementById('playIcon');
    const pauseIcon = document.getElementById('pauseIcon');
    const centerPlayBtn = document.getElementById('centerPlayBtn');
    const bufferingSpinner = document.getElementById('bufferingSpinner');
    const volumeSlider = document.getElementById('volumeSlider');
    const volHighIcon = document.getElementById('volHighIcon');
    const volMuteIcon = document.getElementById('volMuteIcon');
    const scrubContainer = document.getElementById('scrubContainer');
    const scrubberTrack = document.getElementById('scrubberTrack');
    const scrubberBuffer = document.getElementById('scrubberBuffer');
    const scrubberPlayed = document.getElementById('scrubberPlayed');
    const scrubberThumb = document.getElementById('scrubberThumb');
    const scrubTooltip = document.getElementById('scrubTooltip');
    const errorBox = document.getElementById('error-box');

    function formatTime(sec) {
      if (isNaN(sec) || !isFinite(sec) || sec < 0) sec = 0;
      sec = Math.floor(sec);
      const h = Math.floor(sec / 3600);
      const m = Math.floor((sec % 3600) / 60);
      const s = sec % 60;
      if (h > 0) {
        return `${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
      }
      return `${m}:${s < 10 ? '0' : ''}${s}`;
    }

    function showBuffering(show) {
      bufferingSpinner.style.display = show ? 'flex' : 'none';
    }

    function updatePlayPauseUI(playing) {
      if (playing) {
        playIcon.style.display = 'none';
        pauseIcon.style.display = 'block';
        centerPlayBtn.style.display = 'none';
      } else {
        playIcon.style.display = 'block';
        pauseIcon.style.display = 'none';
        centerPlayBtn.style.display = 'flex';
      }
    }

    function togglePlay() {
      if (video.paused) {
        video.play().catch(() => {});
      } else {
        video.pause();
      }
    }

    function toggleMute() {
      video.muted = !video.muted;
      if (video.muted || video.volume === 0) {
        volHighIcon.style.display = 'none';
        volMuteIcon.style.display = 'block';
      } else {
        volHighIcon.style.display = 'block';
        volMuteIcon.style.display = 'none';
      }
    }

    function setVolume(val) {
      video.volume = parseFloat(val);
      video.muted = (video.volume === 0);
      toggleMute();
      video.muted = (video.volume === 0);
    }

    function toggleFullscreen() {
      if (!document.fullscreenElement) {
        videoWrapper.requestFullscreen().catch(err => {
          alert(`Error attempting to enable fullscreen: ${err.message}`);
        });
      } else {
        document.exitFullscreen();
      }
    }

    // Auto-hide controls
    function resetHideControlsTimer() {
      videoWrapper.classList.remove('hide-controls');
      clearTimeout(hideControlsTimeout);
      if (!video.paused) {
        hideControlsTimeout = setTimeout(() => {
          if (!video.paused && !isDragging) {
            videoWrapper.classList.add('hide-controls');
          }
        }, 3000);
      }
    }
    videoWrapper.addEventListener('mousemove', resetHideControlsTimer);
    videoWrapper.addEventListener('click', resetHideControlsTimer);

    // Scrubber Logic
    function getScrubFraction(e) {
      const rect = scrubberTrack.getBoundingClientRect();
      const clientX = e.touches && e.touches.length > 0 ? e.touches[0].clientX : e.clientX;
      return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    }

    function updateScrubVisuals(fraction, updateTooltipOnly) {
      const time = fraction * totalDuration;
      const pct = fraction * 100;

      const rect = scrubberTrack.getBoundingClientRect();
      scrubTooltip.style.display = 'block';
      const tooltipX = fraction * rect.width;
      scrubTooltip.style.left = tooltipX + 'px';
      scrubTooltip.textContent = formatTime(time);

      if (!updateTooltipOnly) {
        scrubberPlayed.style.width = pct + '%';
        scrubberThumb.style.left = pct + '%';
        timeLabel.textContent = `${formatTime(time)} / ${formatTime(totalDuration)}`;
      }
    }

    scrubContainer.addEventListener('pointerdown', (e) => {
      isDragging = true;
      scrubContainer.classList.add('is-dragging');
      scrubContainer.setPointerCapture(e.pointerId);
      const frac = getScrubFraction(e);
      updateScrubVisuals(frac, false);
    });

    scrubContainer.addEventListener('pointermove', (e) => {
      const frac = getScrubFraction(e);
      if (isDragging) {
        updateScrubVisuals(frac, false);
      } else {
        updateScrubVisuals(frac, true);
      }
    });

    scrubContainer.addEventListener('pointerup', (e) => {
      if (isDragging) {
        const frac = getScrubFraction(e);
        const target = frac * totalDuration;
        seekTo(target);
        isDragging = false;
        scrubContainer.classList.remove('is-dragging');
      }
    });

    scrubContainer.addEventListener('pointercancel', () => {
      isDragging = false;
      scrubContainer.classList.remove('is-dragging');
      scrubTooltip.style.display = 'none';
    });

    scrubContainer.addEventListener('mouseleave', () => {
      if (!isDragging) {
        scrubTooltip.style.display = 'none';
      }
    });

    function seekTo(targetTime) {
      targetTime = Math.max(0, Math.min(totalDuration, targetTime));
      showBuffering(true);
      const srcObj = currentSources[currentSourceIdx];
      if (srcObj && srcObj.isTranscode) {
        baseOffset = targetTime;
        const cleanUrl = srcObj.src.replace(/&ss=[0-9.]+/, '');
        video.src = `${cleanUrl}&ss=${Math.floor(targetTime)}`;
        video.load();
        video.play().catch(() => {});
      } else {
        baseOffset = 0;
        video.currentTime = targetTime;
      }
      updateScrubUI(targetTime);
    }

    function seekRelative(delta) {
      const cur = baseOffset + video.currentTime;
      seekTo(cur + delta);
    }

    function updateScrubUI(time) {
      if (isDragging || totalDuration <= 0) return;
      const pct = Math.max(0, Math.min(100, (time / totalDuration) * 100));
      scrubberPlayed.style.width = pct + '%';
      scrubberThumb.style.left = pct + '%';
      timeLabel.textContent = `${formatTime(time)} / ${formatTime(totalDuration)}`;
    }

    video.addEventListener('loadedmetadata', function() {
      if (isFinite(video.duration) && video.duration > 0) {
        totalDuration = video.duration;
      }
      updateScrubUI(baseOffset + video.currentTime);
    });

    video.addEventListener('timeupdate', function() {
      if (isDragging) return;
      const cur = baseOffset + video.currentTime;
      if (!totalDuration && isFinite(video.duration) && video.duration > 0) {
        totalDuration = video.duration;
      }
      updateScrubUI(cur);
    });

    video.addEventListener('progress', function() {
      if (totalDuration > 0 && video.buffered.length > 0) {
        const end = baseOffset + video.buffered.end(video.buffered.length - 1);
        const pct = Math.min(100, Math.max(0, (end / totalDuration) * 100));
        scrubberBuffer.style.width = pct + '%';
      }
    });

    video.addEventListener('waiting', () => showBuffering(true));
    video.addEventListener('seeking', () => showBuffering(true));
    video.addEventListener('stalled', () => showBuffering(true));
    video.addEventListener('canplay', () => showBuffering(false));
    video.addEventListener('playing', () => {
      showBuffering(false);
      updatePlayPauseUI(true);
      resetHideControlsTimer();
    });
    video.addEventListener('pause', () => {
      updatePlayPauseUI(false);
      videoWrapper.classList.remove('hide-controls');
    });
    video.addEventListener('seeked', () => showBuffering(false));
    video.addEventListener('error', () => {
      if (!hlsInstance && currentSources && currentSources.length > 1 && currentSourceIdx + 1 < currentSources.length) {
        console.warn("Native video error on source", currentSourceIdx, video.error);
        playSource(currentSourceIdx + 1);
      }
    });

    // Keyboard Shortcuts
    window.addEventListener('keydown', (e) => {
      if (['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
      if (e.code === 'Space' || e.key === 'k') {
        e.preventDefault();
        togglePlay();
      } else if (e.code === 'ArrowLeft' || e.key === 'j') {
        e.preventDefault();
        seekRelative(-10);
      } else if (e.code === 'ArrowRight' || e.key === 'l') {
        e.preventDefault();
        seekRelative(10);
      } else if (e.code === 'ArrowUp') {
        e.preventDefault();
        setVolume(Math.min(1, video.volume + 0.1));
      } else if (e.code === 'ArrowDown') {
        e.preventDefault();
        setVolume(Math.max(0, video.volume - 0.1));
      } else if (e.key === 'm') {
        toggleMute();
      } else if (e.key === 'f') {
        toggleFullscreen();
      }
    });

    // UI Handlers
    function setMode(mode) {
      currentMode = mode;
      document.getElementById('modeMovie').classList.toggle('active', mode === 'movie');
      document.getElementById('modeTv').classList.toggle('active', mode === 'tv');
      document.getElementById('tvInputs').style.display = (mode === 'tv') ? 'flex' : 'none';
      if (mode === 'movie') {
        document.getElementById('mediaIdInput').value = '1148365';
      } else {
        document.getElementById('mediaIdInput').value = '1399';
        document.getElementById('seasonInput').value = '1';
        document.getElementById('episodeInput').value = '1';
      }
    }

    function applySearch() {
      const idVal = document.getElementById('mediaIdInput').value.trim();
      if (!idVal) return;
      currentMediaId = idVal;
      if (currentMode === 'tv') {
        currentSeason = parseInt(document.getElementById('seasonInput').value, 10) || 1;
        currentEpisode = parseInt(document.getElementById('episodeInput').value, 10) || 1;
        window.history.pushState({}, '', `/watch/tv/${currentMediaId}/${currentSeason}/${currentEpisode}`);
      } else {
        window.history.pushState({}, '', `/watch/${currentMediaId}`);
      }
      loadStreams();
    }

    async function loadStreams() {
      try {
        errorBox.style.display = 'none';
        const apiUrl = (currentMode === 'tv')
          ? `/api/source/tv/${currentMediaId}/${currentSeason}/${currentEpisode}`
          : `/api/source/${currentMediaId}`;

        const res = await fetch(apiUrl);
        const data = await res.json();
        if (data.status !== 'success' || !data.sources || data.sources.length === 0) {
          showError(`No video streams found for ${currentMode.toUpperCase()} ID: ${currentMediaId}`);
          return;
        }

        currentSources = data.sources;
        currentTracks = data.tracks || [];
        currentServers = data.servers || [];

        // Mixed-content prevention: upgrade http to https when on https origin
        if (window.location.protocol === "https:") {
          currentSources.forEach(s => {
            if (s.src && s.src.startsWith("http://")) {
              s.src = s.src.replace(/^http:\/\//i, "https://");
            }
          });
          currentTracks.forEach(t => {
            if (t.src && t.src.startsWith("http://")) {
              t.src = t.src.replace(/^http:\/\//i, "https://");
            }
            if (t.download_src && t.download_src.startsWith("http://")) {
              t.download_src = t.download_src.replace(/^http:\/\//i, "https://");
            }
          });
        }
        if (data.duration && data.duration > 0) totalDuration = data.duration;

        // Quality Selectors (both on-player and below-player)
        [qualitySelect, qualitySelect2].forEach(sel => {
          sel.innerHTML = '';
          currentSources.forEach((s, idx) => {
            const opt = document.createElement('option');
            opt.value = idx;
            opt.textContent = s.label || ('Source ' + (idx + 1));
            sel.appendChild(opt);
          });
        });

        // Server Selectors
        [serverSelect, serverSelect2].forEach(sel => {
          sel.value = "1";
        });

        // Subtitles
        populateSubtitles(currentTracks);

        // Update URLs
        updateLinkInputs();
        updateEmbedSnippet(currentSources[0].src, currentTracks);

        // Start playback
        playSource(0);
      } catch (err) {
        showError("Failed to fetch stream data: " + err.message);
      }
    }

    function populateSubtitles(tracks) {
      [captionSelect, captionSelect2].forEach(sel => {
        sel.innerHTML = '<option value="-1">Subtitles: Off</option>';
      });
      const chipList = document.getElementById('subtitleList');
      chipList.innerHTML = '';

      Array.from(video.querySelectorAll('track')).forEach(t => t.remove());

      let defaultIdx = -1;
      tracks.forEach((t, idx) => {
        [captionSelect, captionSelect2].forEach(sel => {
          const opt = document.createElement('option');
          opt.value = idx;
          opt.textContent = t.label + (t.default ? ' (Default)' : '');
          sel.appendChild(opt);
        });

        const trackEl = document.createElement('track');
        trackEl.kind = 'subtitles';
        trackEl.label = t.label;
        trackEl.srclang = t.srclang || 'en';
        trackEl.src = t.src;
        const targetLang = (new URLSearchParams(window.location.search).get('lang') || (typeof currentTargetLang !== 'undefined' ? currentTargetLang : '')).toLowerCase();
        const isTargetLang = targetLang && (
          (t.label && t.label.toLowerCase().includes(targetLang)) ||
          (t.srclang && t.srclang.toLowerCase() === targetLang) ||
          (targetLang === 'hindi' && ((t.label && t.label.includes('Hindi')) || t.srclang === 'hi')) ||
          (targetLang === 'tamil' && ((t.label && t.label.includes('Tamil')) || t.srclang === 'ta')) ||
          (targetLang === 'telugu' && ((t.label && t.label.includes('Telugu')) || t.srclang === 'te')) ||
          (targetLang === 'english' && ((t.label && t.label.includes('English')) || t.srclang === 'en'))
        );
        if (isTargetLang && defaultIdx === -1) {
          trackEl.default = true;
          defaultIdx = idx;
        } else if (t.default && defaultIdx === -1) {
          trackEl.default = true;
          defaultIdx = idx;
        }
        video.appendChild(trackEl);

        // Download Chip
        const chip = document.createElement('a');
        chip.href = t.download_src || t.src;
        chip.className = 'sub-chip';
        const isIndian = ['hi', 'ta', 'te', 'ml', 'kn', 'mr', 'bn', 'pa', 'gu', 'ur'].includes(t.srclang);
        if (isIndian) chip.classList.add('indian-lang');
        chip.textContent = `${t.label} (.SRT)`;
        chipList.appendChild(chip);
      });

      if (defaultIdx !== -1) {
        captionSelect.value = defaultIdx;
        captionSelect2.value = defaultIdx;
        setTimeout(() => setTrackMode(defaultIdx), 400);
      }
    }

    function playSource(index) {
      currentSourceIdx = index;
      const source = currentSources[index];
      if (!source) return;

      qualitySelect.value = index;
      if (typeof qualitySelect2 !== 'undefined' && qualitySelect2) qualitySelect2.value = index;
      baseOffset = 0;
      if (typeof serverSelect !== 'undefined' && serverSelect) {
        let srvVal = source.server || '1';
        if (!source.server) {
          if (source.is4KHDHub || (source.label && source.label.includes('4KHDHub'))) srvVal = '5';
          else if (source.isMovieBox || (source.label && source.label.includes('MovieBox'))) srvVal = '4';
          else if (source.isMultiAudio || (source.label && source.label.includes('Multi-Audio'))) srvVal = '3';
          else if (source.isMirror || (source.label && source.label.includes('Mirror'))) srvVal = '2';
        }
        serverSelect.value = srvVal;
        if (typeof serverSelect2 !== 'undefined' && serverSelect2) serverSelect2.value = srvVal;
      }

      if (hlsInstance) {
        hlsInstance.destroy();
        hlsInstance = null;
      }

      showBuffering(true);
      if (source.type === 'application/x-mpegURL' && Hls.isSupported()) {
        hlsInstance = new Hls({ debug: false, enableWorker: true, manifestLoadingTimeOut: 30000, fragLoadingTimeOut: 60000, fragLoadingMaxRetry: 6 });
        hlsInstance.loadSource(source.src);
        hlsInstance.attachMedia(video);
        hlsInstance.on(Hls.Events.AUDIO_TRACKS_UPDATED, function(event, data) {
          setupAudioTrackSelector(data.audioTracks);
        });
        hlsInstance.on(Hls.Events.MANIFEST_PARSED, function() {
          if (hlsInstance.audioTracks && hlsInstance.audioTracks.length > 1) {
            setupAudioTrackSelector(hlsInstance.audioTracks);
          }
          video.play().catch(() => {});
        });
        hlsInstance.on(Hls.Events.ERROR, function(event, data) {
          if (data && data.fatal) {
            console.warn("HLS fatal error on source", currentSourceIdx, data);
            if (currentSources.length > 1 && currentSourceIdx + 1 < currentSources.length) {
              const nextIdx = currentSourceIdx + 1;
              console.log("Failing over automatically to source:", nextIdx);
              playSource(nextIdx);
            } else {
              showError("Stream connection interrupted. Try switching servers from the dropdown.");
            }
          }
        });
      } else {
        video.src = source.src;
        video.load();
        video.play().catch(() => {});
      }
    }

    function switchServer(serverNum) {
      if (serverNum === "5") {
        const hubIdx = currentSources.findIndex(s => s.server === "5" || s.is4KHDHub || (s.label && s.label.includes("4KHDHub")));
        if (hubIdx !== -1) {
          playSource(hubIdx);
        } else {
          showError("4KHDHub HLS stream is not available for this specific title.");
        }
      } else if (serverNum === "4") {
        const mbIdx = currentSources.findIndex(s => s.server === "4" || s.isMovieBox || (s.label && s.label.includes("MovieBox")));
        if (mbIdx !== -1) {
          playSource(mbIdx);
        } else {
          showError("MovieBox HLS stream is not available for this specific title.");
        }
      } else if (serverNum === "3") {
        const multiIdx = currentSources.findIndex(s => s.server === "3" || (s.isMultiAudio && !s.isMovieBox) || (s.label && s.label.includes("Multi-Audio")));
        if (multiIdx !== -1) {
          playSource(multiIdx);
        } else {
          showError("Multi-Audio / Hindi stream is not available for this specific title.");
        }
      } else if (serverNum === "2") {
        const mirrorIdx = currentSources.findIndex(s => s.server === "2" || s.isMirror || (s.label && s.label.includes("Mirror")));
        if (mirrorIdx !== -1) {
          playSource(mirrorIdx);
        } else if (currentSources.length > 1) {
          playSource(1);
        }
      } else {
        const primIdx = currentSources.findIndex(s => s.server === "1" || (!s.isMirror && !s.isMultiAudio && !s.isMovieBox && !s.is4KHDHub && s.server !== "3" && s.server !== "4" && s.server !== "5"));
        if (primIdx !== -1) {
          playSource(primIdx);
        } else {
          playSource(0);
        }
      }
    }

    function setupAudioTrackSelector(tracks) {
      const selectors = [document.getElementById('audioSelect'), document.getElementById('audioSelect2')].filter(Boolean);
      const audioGroup = document.getElementById('audioGroup');
      if (!tracks || tracks.length <= 1) {
        selectors.forEach(sel => sel.style.display = 'none');
        if (audioGroup) audioGroup.style.display = 'none';
        return;
      }
      selectors.forEach(sel => {
        sel.innerHTML = '';
        tracks.forEach((t, idx) => {
          const opt = document.createElement('option');
          opt.value = idx;
          const name = t.name || t.lang || `Track ${idx + 1}`;
          opt.textContent = `🔊 ${name}`;
          sel.appendChild(opt);
        });
        sel.style.display = 'inline-block';
        if (hlsInstance) sel.value = hlsInstance.audioTrack;
      });
      if (audioGroup) audioGroup.style.display = 'flex';

      // Auto-select Hindi if requested or if Server 3 (Multi-Audio) is active
      const targetLang = (new URLSearchParams(window.location.search).get('lang') || '').toLowerCase();
      const curServer = (typeof serverSelect !== 'undefined' && serverSelect ? serverSelect.value : '') || (typeof serverSelect2 !== 'undefined' && serverSelect2 ? serverSelect2.value : '');
      if (targetLang === 'hindi' || targetLang === 'hi' || curServer === '3') {
        const hindiIdx = tracks.findIndex(t => (t.name && t.name.toLowerCase().includes('hindi')) || (t.lang && (t.lang.toLowerCase() === 'hi' || t.lang.toLowerCase() === 'hin')));
        if (hindiIdx !== -1 && hlsInstance) {
          hlsInstance.audioTrack = hindiIdx;
          selectors.forEach(sel => sel.value = hindiIdx);
        }
      }
    }

    function onAudioChange(val) {
      if (hlsInstance) {
        hlsInstance.audioTrack = parseInt(val, 10);
        const selectors = [document.getElementById('audioSelect'), document.getElementById('audioSelect2')].filter(Boolean);
        selectors.forEach(sel => sel.value = val);
      }
    }

    function onQualityChange(val) {
      const idx = parseInt(val, 10);
      if (!isNaN(idx)) playSource(idx);
    }

    function onCaptionChange(val) {
      const idx = parseInt(val, 10);
      captionSelect.value = idx;
      captionSelect2.value = idx;
      setTrackMode(idx);
    }

    function setTrackMode(activeIdx) {
      const textTracks = video.textTracks;
      for (let i = 0; i < textTracks.length; i++) {
        textTracks[i].mode = (i === activeIdx) ? 'showing' : 'disabled';
      }
    }

    function downloadActiveSubtitle() {
      const idx = parseInt(captionSelect.value, 10);
      if (idx === -1 || !currentTracks[idx]) {
        alert("Please select a subtitle track from the dropdown first.");
        return;
      }
      const sub = currentTracks[idx];
      window.location.href = sub.download_src || sub.src;
    }

    function openInVlc() {
      const srcObj = currentSources[currentSourceIdx] || currentSources[0];
      if (!srcObj) return;
      window.location.href = `vlc://${srcObj.src}`;
    }

    function updateLinkInputs() {
      const host = window.location.origin;
      const directUrl = (currentMode === 'tv')
        ? `${host}/stream/tv/${currentMediaId}/${currentSeason}/${currentEpisode}`
        : `${host}/stream/${currentMediaId}`;
      const embedUrl = (currentMode === 'tv')
        ? `${host}/embed/tv/${currentMediaId}/${currentSeason}/${currentEpisode}`
        : `${host}/embed/movie/${currentMediaId}`;
      const iframeCode = `<iframe src="${embedUrl}" width="100%" height="100%" frameborder="0" allowfullscreen allow="autoplay; encrypted-media; fullscreen; picture-in-picture"></iframe>`;

      document.getElementById('directStreamUrlInput').value = directUrl;
      document.getElementById('iframeCodeInput').value = iframeCode;
    }

    function copyDirectStreamUrl() {
      const el = document.getElementById('directStreamUrlInput');
      el.select();
      navigator.clipboard.writeText(el.value).then(() => alert("Direct Stream URL copied!"));
    }

    function copyIframeCode() {
      const el = document.getElementById('iframeCodeInput');
      el.select();
      navigator.clipboard.writeText(el.value).then(() => alert("Iframe embed code copied!"));
    }

    function updateEmbedSnippet(videoSrc, tracks) {
      let snippet = `<video id="my-video" class="video-js vjs-big-play-centered" controls preload="auto" width="640" height="360" crossorigin="anonymous">\n`;
      snippet += `  <source src="${videoSrc}" type="video/mp4" />\n`;
      tracks.forEach(t => {
        snippet += `  <track kind="subtitles" src="${t.src}" srclang="${t.srclang}" label="${t.label}" ${t.default ? 'default' : ''} />\n`;
      });
      snippet += `</video>\n<script src="https://vjs.zencdn.net/8.10.0/video.min.js"><\/script>`;
      document.getElementById('embedCode').textContent = snippet;
    }

    function showError(msg) {
      errorBox.textContent = msg;
      errorBox.style.display = 'block';
      showBuffering(false);
    }

    window.addEventListener('DOMContentLoaded', () => {
      document.getElementById('mediaIdInput').value = currentMediaId;
      if (currentMode === 'tv') {
        document.getElementById('seasonInput').value = currentSeason;
        document.getElementById('episodeInput').value = currentEpisode;
        setMode('tv');
      } else {
        setMode('movie');
      }
      loadStreams();
    });
  </script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
@app.get("/watch", response_class=HTMLResponse)
@app.get("/watch/{movie_id}", response_class=HTMLResponse)
@app.get("/watch/{movie_id}/{lang}", response_class=HTMLResponse)
@app.get("/watch/movie/{movie_id}", response_class=HTMLResponse)
@app.get("/watch/movie/{movie_id}/{lang}", response_class=HTMLResponse)
@app.get("/player", response_class=HTMLResponse)
@app.get("/player/{movie_id}", response_class=HTMLResponse)
@app.get("/player/{movie_id}/{lang}", response_class=HTMLResponse)
async def watch_movie_player(request: Request, movie_id: str = None, id: str = None, lang: str = None):
    if movie_id == "movie" and lang:
        target_id = lang
        target_lang = request.query_params.get("lang") or ""
    else:
        target_id = movie_id or id or request.query_params.get("id") or "1148365"
        target_lang = lang or request.query_params.get("lang") or ""
    html = PLAYER_HTML_TEMPLATE.replace("__MEDIA_TYPE__", "movie")\
                               .replace("__TARGET_ID__", target_id)\
                               .replace("__TARGET_SEASON__", "1")\
                               .replace("__TARGET_EPISODE__", "1")\
                               .replace("__TARGET_LANG__", target_lang)
    return HTMLResponse(content=html)

@app.get("/watch/tv/{tv_id}/{season}/{episode}", response_class=HTMLResponse)
@app.get("/watch/tv/{tv_id}/{season}/{episode}/{lang}", response_class=HTMLResponse)
@app.get("/player/tv/{tv_id}/{season}/{episode}", response_class=HTMLResponse)
@app.get("/player/tv/{tv_id}/{season}/{episode}/{lang}", response_class=HTMLResponse)
async def watch_tv_player(request: Request, tv_id: str, season: int, episode: int, lang: str = None):
    target_lang = lang or request.query_params.get("lang") or ""
    html = PLAYER_HTML_TEMPLATE.replace("__MEDIA_TYPE__", "tv")\
                               .replace("__TARGET_ID__", tv_id)\
                               .replace("__TARGET_SEASON__", str(season))\
                               .replace("__TARGET_EPISODE__", str(episode))                               .replace("__TARGET_LANG__", target_lang)
    return HTMLResponse(content=html)

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    print(f"[SERVER START] Running on http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")
