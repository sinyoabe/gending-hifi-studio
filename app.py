from gending_auth import router as gending_auth_router
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, Response, JSONResponse
import yt_dlp
import urllib.request
import urllib.parse
import json
import re
import time
import os
import glob
import shutil
import subprocess
from datetime import datetime
import uvicorn

app = FastAPI(title="Gending Music")
app.include_router(gending_auth_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")

STREAM_CACHE = {}
RESOLVE_CACHE = {}

KARAOKE_CACHE_DIR = os.path.expanduser("~/gending/karaoke_cache")
KARAOKE_WORK_DIR = os.path.expanduser("~/gending/karaoke_work")
KARAOKE_META_FILE = os.path.join(KARAOKE_CACHE_DIR, "index.json")
DEMUCS_BIN = os.path.expanduser("~/youtube-vocal-remover/env/bin/demucs")
os.makedirs(KARAOKE_CACHE_DIR, exist_ok=True)
os.makedirs(KARAOKE_WORK_DIR, exist_ok=True)

def load_karaoke_meta():
    if os.path.exists(KARAOKE_META_FILE):
        try:
            with open(KARAOKE_META_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_karaoke_meta(meta: dict):
    with open(KARAOKE_META_FILE, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

@app.get("/icon.svg")
def pwa_icon():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
      <rect width="512" height="512" rx="110" fill="#09090b"/>
      <circle cx="256" cy="256" r="180" fill="#18181b" stroke="#f59e0b" stroke-width="18"/>
      <path d="M290 150v155a45 45 0 1 1-24-40V185l90-22v35l-66 16z" fill="#f59e0b"/>
    </svg>'''
    return Response(content=svg, media_type="image/svg+xml")

@app.get("/manifest.json")
def pwa_manifest():
    return JSONResponse({
        "name": "Gending Hi-Fi & AI Karaoke",
        "short_name": "Gending",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#09090b",
        "theme_color": "#09090b",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "512x512",
                "type": "image/svg+xml",
                "purpose": "any"
            }
        ]
    })

@app.get("/sw.js")
def pwa_sw():
    js_content = '''
    self.addEventListener('install', (e) => { self.skipWaiting(); });
    self.addEventListener('activate', (e) => { e.waitUntil(clients.claim()); });
    self.addEventListener('fetch', (e) => {});
    '''
    return Response(content=js_content, media_type="application/javascript")

@app.get("/")
def read_index():
    return FileResponse("static/index.html")

def fetch_artist_albums(query: str):
    clean_q = re.sub(r'(?i)\b(album|albums|full|lagu|terbaik|hits|song|songs|music|audio|lirik|lyrics)\b', '', query).strip()
    if len(clean_q) < 2:
        clean_q = query.strip()
    try:
        url = f"https://itunes.apple.com/search?term={urllib.parse.quote(clean_q)}&entity=album&limit=10"
        req = urllib.request.Request(url, headers={'User-Agent': 'GendingPlayer/1.0'})
        with urllib.request.urlopen(req, timeout=5) as res:
            data = json.loads(res.read().decode('utf-8'))
            albums = []
            seen = set()
            for item in data.get("results", []):
                col_id = item.get("collectionId")
                col_name = item.get("collectionName", "")
                art_name = item.get("artistName", "")
                if not col_id or col_name.lower() in seen:
                    continue
                seen.add(col_name.lower())
                artwork = (item.get("artworkUrl100") or "").replace("100x100bb", "300x300bb")
                year = (item.get("releaseDate") or "")[:4]
                albums.append({
                    "id": col_id,
                    "title": col_name,
                    "artist": art_name,
                    "year": year,
                    "track_count": item.get("trackCount") or 0,
                    "cover": artwork
                })
            return albums[:8]
    except Exception:
        return []

FAVORITES_FILE = os.path.expanduser("~/gending/favorites.json")

def load_favorites_db():
    if os.path.exists(FAVORITES_FILE):
        try:
            with open(FAVORITES_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []

def save_favorites_db(items: list):
    with open(FAVORITES_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

@app.get("/api/favorites")
def get_favorites():
    return {"items": load_favorites_db()}

@app.post("/api/favorites/toggle")
async def toggle_favorite(request: Request):
    track = await request.json()
    key = track.get("id") or track.get("yt_query") or f"{track.get('channel')}_{track.get('title')}"
    items = load_favorites_db()
    existing_idx = next((i for i, x in enumerate(items) if (x.get("id") or x.get("yt_query") or f"{x.get('channel')}_{x.get('title')}") == key), -1)
    if existing_idx >= 0:
        items.pop(existing_idx)
        liked = False
    else:
        items.insert(0, track)
        liked = True
    save_favorites_db(items)
    return {"liked": liked, "items": items}

@app.get("/api/search")
def search_music(q: str):
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': True,
        'skip_download': True,
    }
    try:
        albums = fetch_artist_albums(q)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch12:{q}", download=False)
            results = []
            for entry in info.get('entries', []):
                if entry:
                    results.append({
                        "id": entry.get("id"),
                        "title": entry.get("title"),
                        "channel": entry.get("uploader") or entry.get("channel") or "Unknown Artist",
                        "duration": entry.get("duration_string") or "--:--",
                        "duration_sec": entry.get("duration") or 0,
                        "thumbnail": f"https://i.ytimg.com/vi/{entry.get('id')}/mqdefault.jpg"
                    })
            return {"results": results, "albums": albums}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/album_tracks")
def get_album_tracks(album_id: int, artist: str = "", album: str = ""):
    try:
        url = f"https://itunes.apple.com/lookup?id={album_id}&entity=song"
        req = urllib.request.Request(url, headers={'User-Agent': 'GendingPlayer/1.0'})
        with urllib.request.urlopen(req, timeout=6) as res:
            data = json.loads(res.read().decode('utf-8'))
            tracks = []
            for item in data.get("results", []):
                if item.get("wrapperType") == "track":
                    t_name = item.get("trackName", "")
                    a_name = item.get("artistName") or artist
                    dur_ms = item.get("trackTimeMillis") or 0
                    mins = int((dur_ms // 1000) // 60)
                    secs = int((dur_ms // 1000) % 60)
                    cover = (item.get("artworkUrl100") or "").replace("100x100bb", "400x400bb")
                    tracks.append({
                        "yt_query": f"{a_name} - {t_name} official audio",
                        "title": t_name,
                        "channel": a_name,
                        "album": album,
                        "duration": f"{mins:02d}:{secs:02d}" if dur_ms else "--:--",
                        "duration_sec": round(dur_ms / 1000),
                        "thumbnail": cover
                    })
            return {"tracks": tracks}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/resolve_track")
def resolve_track(q: str):
    if q in RESOLVE_CACHE:
        return RESOLVE_CACHE[q]
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': True,
        'skip_download': True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch1:{q}", download=False)
            entries = info.get('entries') or []
            if not entries:
                raise HTTPException(status_code=404, detail="Track tidak ditemukan")
            first = entries[0]
            res_obj = {
                "id": first.get("id"),
                "duration_sec": first.get("duration") or 0
            }
            RESOLVE_CACHE[q] = res_obj
            return res_obj
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def extract_audio_direct(video_id: str):
    now = time.time()
    cached = STREAM_CACHE.get(video_id)
    if cached and (now - cached["ts"] < 1800):
        return cached["url"], cached["mime"], cached.get("title", ""), cached.get("channel", "")

    ydl_opts = {
        'format': "bestaudio/best",
        'quiet': True,
        'no_warnings': True,
        'extractor_args': {
            'youtube': {
                'player_client': ['android', 'ios', 'tv_embedded']
            }
        }
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        audio_url = info['url']
        mime = "audio/webm" if info.get("ext") == "webm" else "audio/mp4"
        title = info.get("title") or f"Track {video_id}"
        channel = info.get("uploader") or info.get("channel") or "Gending AI Studio"
        STREAM_CACHE[video_id] = {
            "url": audio_url,
            "mime": mime,
            "title": title,
            "channel": channel,
            "ts": now
        }
        return audio_url, mime, title, channel

@app.get("/api/stream/{video_id}")
async def stream_audio(video_id: str, request: Request):
    import os, glob, asyncio
    from fastapi.responses import FileResponse, JSONResponse

    cache_dir = "/tmp/gending_audio_cache"
    os.makedirs(cache_dir, exist_ok=True)

    # 1. Cek apakah audio sudah ada di cache lokal
    existing = glob.glob(os.path.join(cache_dir, f"{video_id}.*"))
    existing = [p for p in existing if not p.endswith(".part") and os.path.getsize(p) > 10000]

    if not existing:
        out_tpl = os.path.join(cache_dir, f"{video_id}.%(ext)s")
        url = f"https://www.youtube.com/watch?v={video_id}"
        cmd = [
            "yt-dlp",
            "--no-playlist",
            "--no-warnings",
            "-f", "bestaudio[ext=m4a]/bestaudio/best",
            "-o", out_tpl,
            url
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await proc.communicate()
        existing = glob.glob(os.path.join(cache_dir, f"{video_id}.*"))
        existing = [p for p in existing if not p.endswith(".part") and os.path.getsize(p) > 10000]
        if not existing:
            err_msg = stderr.decode(errors="ignore").strip().splitlines()[-1:] or ["Gagal mengunduh stream"]
            print(f"[STREAM ERROR] {video_id}: {err_msg[0]}")
            return JSONResponse(status_code=500, content={"error": err_msg[0]})

    file_path = existing[0]
    ext = os.path.splitext(file_path)[1].lower()
    media_map = {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".webm": "audio/webm",
        ".opus": "audio/ogg",
        ".ogg": "audio/ogg",
        ".mp3": "audio/mpeg",
    }
    media_type = media_map.get(ext, "audio/mpeg")
    return FileResponse(file_path, media_type=media_type)

@app.get("/api/karaoke/{video_id}")
def get_karaoke_instrumental(video_id: str, title: str = "", channel: str = ""):
    cached_wav = os.path.join(KARAOKE_CACHE_DIR, f"{video_id}.wav")
    meta = load_karaoke_meta()

    if os.path.exists(cached_wav) and os.path.getsize(cached_wav) > 10000:
        if video_id not in meta:
            meta[video_id] = {
                "id": video_id,
                "title": title or f"Instrumental ({video_id})",
                "channel": channel or "Gending AI Studio",
                "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "size_mb": round(os.path.getsize(cached_wav) / (1024 * 1024), 1),
                "created_at": datetime.now().strftime("%d %b %Y, %H:%M")
            }
            save_karaoke_meta(meta)
        return FileResponse(cached_wav, media_type="audio/wav")

    if not os.path.exists(DEMUCS_BIN):
        raise HTTPException(status_code=500, detail="Binary Demucs AI tidak ditemukan")

    raw_input = os.path.join(KARAOKE_WORK_DIR, f"{video_id}_raw.m4a")
    wav_input = os.path.join(KARAOKE_WORK_DIR, f"{video_id}.wav")
    sep_out_dir = os.path.join(KARAOKE_WORK_DIR, f"sep_{video_id}")

    try:
        audio_url, _, yt_title, yt_channel = extract_audio_direct(video_id)
        final_title = title.strip() or yt_title or f"Instrumental ({video_id})"
        final_channel = channel.strip() or yt_channel or "Gending AI Studio"

        req = urllib.request.Request(
            audio_url,
            headers={'User-Agent': 'com.google.android.youtube/19.09.37 (Linux; U; Android 14) gzip'}
        )
        with urllib.request.urlopen(req, timeout=30) as resp, open(raw_input, "wb") as out_f:
            shutil.copyfileobj(resp, out_f)

        subprocess.run(
            ["ffmpeg", "-y", "-i", raw_input, "-ar", "44100", "-ac", "2", wav_input],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

        subprocess.run(
            [DEMUCS_BIN, "--two-stems=vocals", "-n", "htdemucs", "--shifts", "1", "-j", "4", "-o", sep_out_dir, wav_input],
            check=True
        )

        matches = glob.glob(os.path.join(sep_out_dir, "htdemucs", "**", "no_vocals.wav"), recursive=True)
        if not matches:
            raise HTTPException(status_code=500, detail="Hasil no_vocals.wav tidak ditemukan")

        shutil.move(matches[0], cached_wav)

        meta[video_id] = {
            "id": video_id,
            "title": final_title,
            "channel": final_channel,
            "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "size_mb": round(os.path.getsize(cached_wav) / (1024 * 1024), 1),
            "created_at": datetime.now().strftime("%d %b %Y, %H:%M")
        }
        save_karaoke_meta(meta)

        return FileResponse(cached_wav, media_type="audio/wav")

    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"Gagal memproses Demucs AI: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        for p in [raw_input, wav_input]:
            if os.path.exists(p):
                os.remove(p)
        if os.path.exists(sep_out_dir):
            shutil.rmtree(sep_out_dir, ignore_errors=True)

@app.get("/api/karaoke_list")
def list_karaoke_vault():
    meta = load_karaoke_meta()
    updated = False
    items = []

    # Pindai semua file .wav di karaoke_cache (termasuk yang diproses sebelum fitur ini dibuat)
    for wav_path in sorted(glob.glob(os.path.join(KARAOKE_CACHE_DIR, "*.wav")), key=os.path.getmtime, reverse=True):
        vid_id = os.path.splitext(os.path.basename(wav_path))[0]
        if os.path.getsize(wav_path) < 10000:
            continue
        if vid_id not in meta:
            title_guess = f"Lagu Karaoke ({vid_id})"
            channel_guess = "Demucs AI Studio"
            try:
                oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid_id}&format=json"
                req = urllib.request.Request(oembed_url, headers={'User-Agent': 'GendingPlayer/1.0'})
                with urllib.request.urlopen(req, timeout=4) as r:
                    odata = json.loads(r.read().decode('utf-8'))
                    title_guess = odata.get("title") or title_guess
                    channel_guess = odata.get("author_name") or channel_guess
            except Exception:
                pass
            mtime_str = datetime.fromtimestamp(os.path.getmtime(wav_path)).strftime("%d %b %Y, %H:%M")
            meta[vid_id] = {
                "id": vid_id,
                "title": title_guess,
                "channel": channel_guess,
                "thumbnail": f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
                "size_mb": round(os.path.getsize(wav_path) / (1024 * 1024), 1),
                "created_at": mtime_str
            }
            updated = True
        items.append(meta[vid_id])

    if updated:
        save_karaoke_meta(meta)

    return {"items": items}

@app.get("/api/karaoke_download/{video_id}")
def download_karaoke_wav(video_id: str):
    cached_wav = os.path.join(KARAOKE_CACHE_DIR, f"{video_id}.wav")
    if not os.path.exists(cached_wav):
        raise HTTPException(status_code=404, detail="File instrumen tidak ditemukan")
    meta = load_karaoke_meta().get(video_id, {})
    safe_name = re.sub(r'[\\/*?:"<>|]', '', meta.get("title", video_id)).strip() or video_id
    return FileResponse(cached_wav, media_type="audio/wav", filename=f"{safe_name} (Karaoke Instrumental).wav")

@app.delete("/api/karaoke/{video_id}")
def delete_karaoke_item(video_id: str):
    cached_wav = os.path.join(KARAOKE_CACHE_DIR, f"{video_id}.wav")
    if os.path.exists(cached_wav):
        os.remove(cached_wav)
    meta = load_karaoke_meta()
    if video_id in meta:
        del meta[video_id]
        save_karaoke_meta(meta)
    return {"status": "deleted"}

def query_lrclib(q_str: str, target_dur: float = 0):
    if not q_str or len(q_str) < 2:
        return None
    try:
        url = f"https://lrclib.net/api/search?q={urllib.parse.quote(q_str)}"
        req = urllib.request.Request(url, headers={'User-Agent': 'GendingPlayer/1.0'})
        with urllib.request.urlopen(req, timeout=6) as res:
            data = json.loads(res.read().decode('utf-8'))
            if not data:
                return None
            synced_items = [item for item in data if item.get("syncedLyrics")]
            if synced_items:
                if target_dur > 0:
                    synced_items.sort(key=lambda x: abs((x.get("duration") or 0) - target_dur))
                return synced_items[0]
            return data[0]
    except Exception:
        pass
    return None

@app.get("/api/lyrics")
def get_lyrics(title: str, artist: str = "", video_id: str = "", duration: float = 0):
    base = re.sub(r'[\(\[].*?[\)\]]', '', title)
    base = re.split(r'\||//|ft\.|feat\.', base, flags=re.IGNORECASE)[0]
    base = re.sub(r'(?i)\b(official|music|video|audio|lyrics|lirik|mv|hd|4k|live|cover|koplo|remix|santri|indonesia)\b', '', base)
    base = re.sub(r'\s+', ' ', base).strip()

    parts = [p.strip() for p in base.split('-') if p.strip()]
    queries = [base]
    if len(parts) >= 2:
        queries.append(parts[-1])
        queries.append(f"{parts[0]} {parts[-1]}")
        queries.append(parts[0])

    best_lrc_hit = None
    for q in queries:
        hit = query_lrclib(q, duration)
        if hit and hit.get("syncedLyrics"):
            best_lrc_hit = hit
            break

    if best_lrc_hit:
        lrc_dur = best_lrc_hit.get("duration") or 0
        dur_diff = (duration - lrc_dur) if (duration > 0 and lrc_dur > 0) else 0
        # Kompensasi otomatis intro panjang pada video live/panggung (hingga 90 detik)
        suggested_offset = round(-dur_diff, 1) if (1.5 <= abs(dur_diff) <= 90.0) else 0.0
        return {
            "source": "LRCLIB",
            "synced": best_lrc_hit.get("syncedLyrics"),
            "plain": best_lrc_hit.get("plainLyrics"),
            "auto_offset": suggested_offset
        }

    for q in queries:
        hit = query_lrclib(q, duration)
        if hit and hit.get("plainLyrics"):
            return {
                "source": "LRCLIB Plain",
                "synced": None,
                "plain": hit.get("plainLyrics"),
                "auto_offset": 0.0
            }

    return {"source": None, "synced": None, "plain": None, "auto_offset": 0.0}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8811)

