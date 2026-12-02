#!/usr/bin/env python3
"""Online playlist player: stream now, download the next song when current ends.

Two commands:
  build <listfile> --out playlist.json --music-dir DIR
      Resolve a song list into an online playlist. NO audio is downloaded here,
      only metadata (title / artist / source URL / duration).
  serve <playlist.json> --port 8902 --host 0.0.0.0
      Web player. Current song streams online via /stream/<i> (resolved live);
      when a song ends, the browser calls /api/download/<i+1> to download ONLY
      the next song locally, then plays it from disk. Never bulk-downloads.

Only Python stdlib. Calls yt-dlp + ytdl.py as subprocesses.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, quote, urlencode, parse_qs

YT = shutil.which("yt-dlp") or "yt-dlp"
HERE = os.path.dirname(os.path.abspath(__file__))
YTDL = os.path.join(HERE, "ytdl.py")
PY = sys.executable

# live-stream URL cache: key=source -> (url, fetched_at)
_stream_cache = {}
_cache_lock = threading.Lock()
_download_lock = threading.Lock()
_lyrics_cache = {}
_lyrics_lock = threading.Lock()
_cover_cache = {}
_cover_lock = threading.Lock()
_opencc = None
_opencc_lock = threading.Lock()
STREAM_TTL = 240  # seconds; YouTube URLs expire in hours, 4min is safe


def _run_json(cmd, timeout=90):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[-800:] or "command failed")
    return json.loads(p.stdout)


def _is_url(s):
    return bool(re.match(r"^https?://", s.strip()))


def split_artist_title(query):
    parts = re.split(r"\s+[-–—]\s+", query.strip(), maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "", query.strip()


def resolve_entry(line):
    """Turn one list line into a playlist entry, without downloading audio."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    artist, title = ("", "") if _is_url(line) else split_artist_title(line)
    target = line if _is_url(line) else "ytsearch1:" + line
    data = _run_json([YT, "--dump-single-json", "--skip-download",
                      "--playlist-end", "1", target])
    # ytsearch returns a playlist wrapper; the real entry is in entries[0]
    entries = data.get("entries") or []
    ent = entries[0] if entries else data
    if _is_url(line) and not artist:
        artist = ent.get("channel") or ent.get("uploader") or ""
    found_title = ent.get("title") or data.get("title") or ""
    title = title or found_title
    url = ent.get("webpage_url") or ent.get("url") or data.get("webpage_url") or data.get("url") or (line if _is_url(line) else "")
    dur = ent.get("duration") or data.get("duration")
    # prefer the title parsed from our list line (cleaner than the MV title)
    clean_title = title if not _is_url(line) else found_title
    file_name = f"{artist} - {clean_title}.mp3".strip(" -") if artist else f"{clean_title or 'song'}.mp3"
    return {
        "title": clean_title or line,
        "artist": artist,
        "source": url,
        "duration": dur,
        "file": file_name,
        "local": False,
    }


def cmd_build(args):
    lines = open(args.listfile, encoding="utf-8").read().splitlines()
    songs = []
    for ln in lines:
        try:
            e = resolve_entry(ln)
            if e:
                songs.append(e)
                print(f"OK  {e['artist']} - {e['title']}  ({e['duration']}s)")
        except Exception as ex:
            print(f"SKIP {ln!r}: {ex}", file=sys.stderr)
    for i, e in enumerate(songs):
        e["i"] = i
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    json.dump({"music_dir": os.path.abspath(args.music_dir), "songs": songs},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\n在线歌单已生成: {out}  ({len(songs)} 首，未下载任何音频)")


def _resolve_stream(source):
    """Get a direct audio URL for online playback (cached)."""
    with _cache_lock:
        hit = _stream_cache.get(source)
        if hit and time.time() - hit[1] < STREAM_TTL:
            return hit[0]
    p = subprocess.run([YT, "-g", "-f", "bestaudio[ext=m4a]/bestaudio/best",
                        "--no-playlist", source],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=90)
    url = None
    for ln in p.stdout.splitlines():
        if ln.strip().startswith("http"):
            url = ln.strip()
            break
    if not url:
        raise RuntimeError(p.stderr.strip()[-600:] or "no stream url")
    with _cache_lock:
        _stream_cache[source] = (url, time.time())
    return url


def _download_entry(entry, music_dir):
    """Download exactly one song, then refresh library.json."""
    name = entry.get("file") or "%(title)s.%(ext)s"
    cmd = [PY, YTDL, "audio", entry["source"], "--out", music_dir,
           "--name", name.replace(".mp3", ".%(ext)s") if name.endswith(".mp3") else name,
           "--no-playlist"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=300)
    if p.returncode != 0:
        raise RuntimeError(p.stdout.strip()[-1000:] or "download failed")
    subprocess.run([PY, YTDL, "library", music_dir],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # actual filename may differ (extension / sanitization): find newest match
    stem = name.replace(".mp3", "") if name.endswith(".mp3") else name
    candidates = [f for f in os.listdir(music_dir)
                  if f.startswith(stem[:12]) and f.lower().endswith((".mp3", ".m4a", ".webm"))]
    actual = candidates[0] if candidates else name
    return actual


def _norm_text(s):
    return re.sub(r"[\W_]+", "", (s or "").lower(), flags=re.UNICODE)


def _to_simplified(text):
    """Convert Traditional Chinese lyrics to Simplified (best effort)."""
    global _opencc
    if not text:
        return text
    if _opencc is None:
        with _opencc_lock:
            if _opencc is None:
                try:
                    import opencc
                    _opencc = opencc.OpenCC("tw2s")
                except Exception:
                    _opencc = False
    if not _opencc:
        return text
    with _opencc_lock:
        return _opencc.convert(text).replace("妳", "你")


def lookup_lyrics(entry):
    """Find lyrics from public LRCLIB, preferring time-synced LRC."""
    title = (entry.get("title") or "").strip()
    artist = (entry.get("artist") or "").strip()
    key = (title, artist, entry.get("duration"))
    with _lyrics_lock:
        hit = _lyrics_cache.get(key)
        if hit is not None:
            return hit
    result = {"ok": False, "error": "未找到歌词", "source": "LRCLIB"}
    if not title:
        with _lyrics_lock:
            _lyrics_cache[key] = result
        return result
    params = {"track_name": title}
    if artist:
        params["artist_name"] = artist
    url = "https://lrclib.net/api/search?" + urlencode(params)
    rows = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (MyMusicPlayer)"})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    rows = json.loads(resp.read().decode("utf-8"))
                break
            except Exception:
                if attempt == 2:
                    raise
        if not isinstance(rows, list):
            rows = []

        def score(row):
            s = 0.0
            if _norm_text(row.get("trackName")) == _norm_text(title):
                s += 4
            if artist and _norm_text(row.get("artistName")) == _norm_text(artist):
                s += 4
            if row.get("syncedLyrics"):
                s += 3
            elif row.get("plainLyrics"):
                s += 1
            dur, rd = entry.get("duration"), row.get("duration")
            if dur and rd:
                try:
                    s += max(0.0, 3.0 - abs(float(dur) - float(rd)) / 20.0)
                except (TypeError, ValueError):
                    pass
            return s

        best = max(rows, key=score) if rows else None
        if best and (best.get("syncedLyrics") or best.get("plainLyrics")):
            result = {
                "ok": True, "source": "LRCLIB",
                "track": _to_simplified(best.get("trackName") or title),
                "artist": _to_simplified(best.get("artistName") or artist),
                "synced": _to_simplified(best.get("syncedLyrics") or ""),
                "plain": _to_simplified(best.get("plainLyrics") or ""),
            }
        elif best and best.get("instrumental"):
            result = {"ok": False, "error": "纯音乐，暂无歌词", "source": "LRCLIB"}
    except Exception as ex:
        result = {"ok": False, "error": f"歌词查询失败: {ex}", "source": "LRCLIB"}
    with _lyrics_lock:
        # transient network errors should be retried on the next request
        if result.get("ok") or "查询失败" not in result.get("error", ""):
            _lyrics_cache[key] = result
    return result


PLAYER_HTML = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<title>我的音乐</title>
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="我的音乐">
<meta name="theme-color" content="#0b0b12"><style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--txt:#fff;--sub:rgba(255,255,255,.6);--line:rgba(255,255,255,.09);--brand:#00e0a4;--brand2:#7b6cff}
html,body{margin:0;min-height:100%;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif;color:var(--txt)}
body{background:#0a0a10;overflow-x:hidden}
.bg{position:fixed;inset:-20%;z-index:0;filter:blur(90px);opacity:.5;transition:background .8s ease;pointer-events:none;
 background:radial-gradient(60% 60% at 30% 20%,#123 0%,transparent 60%),radial-gradient(60% 60% at 80% 70%,#213 0%,transparent 60%)}
.app{position:relative;z-index:1;max-width:520px;margin:0 auto;min-height:100vh;padding:calc(60px + env(safe-area-inset-top)) 16px calc(96px + env(safe-area-inset-bottom))}
#topbar{position:fixed;top:0;left:0;right:0;z-index:90;display:flex;align-items:center;justify-content:center;height:calc(60px + env(safe-area-inset-top));padding-top:env(safe-area-inset-top);background:rgba(10,10,16,.97);backdrop-filter:blur(16px);border-bottom:1px solid var(--line)}
#menuToggle{position:absolute;left:14px;top:calc(50% + env(safe-area-inset-top)/2);transform:translateY(-50%);font-size:22px;color:#fff;cursor:pointer;line-height:1;border:0;background:transparent;padding:4px 6px;text-shadow:0 1px 6px rgba(0,0,0,.6)}
#barTitle{font-size:16px;font-weight:700;color:#fff;text-shadow:0 1px 6px rgba(0,0,0,.6)}
#topbar.dw-on,body.ft-open #topbar{display:none}
.lh{display:flex;align-items:center;justify-content:space-between;margin:14px 4px 8px;font-size:13px;font-weight:600}
.tiny{font-size:11px;padding:6px 12px;border:1px solid var(--line);background:rgba(255,255,255,.05);color:var(--sub);border-radius:20px;cursor:pointer}
.tiny:hover{color:#fff;border-color:var(--brand)}
ol{list-style:none;padding:0;margin:0}
li{position:relative;overflow:hidden;border-radius:12px;background:#0d0d15;transition:background .18s}
.song-front{display:flex;align-items:center;gap:12px;padding:10px 8px;position:relative;z-index:1;background:#0d0d15;cursor:pointer;transition:background .18s,transform .22s cubic-bezier(.22,.61,.36,1)}
li:hover .song-front{background:#171722}li.cur .song-front{background:#1b1b28}
.song-del{position:absolute;right:0;top:0;bottom:0;width:82px;border:0;border-radius:0 12px 12px 0;background:linear-gradient(135deg,#ff4d6d,#ff7a59);color:#fff;font-size:13px;font-weight:600;letter-spacing:1px;cursor:pointer;z-index:0;opacity:0;transition:opacity .16s}
li.swiping .song-del,li.swiped .song-del{opacity:1}
.song-del:active{filter:brightness(.9)}
li .idx{width:22px;text-align:center;color:var(--sub);font-size:13px;font-variant-numeric:tabular-nums}
li.cur .idx{color:var(--brand);font-weight:700}
li .cover{position:relative;overflow:hidden;width:42px;height:42px;border-radius:9px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:16px;color:rgba(0,0,0,.5)}
.cvwrap{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;border-radius:inherit;overflow:hidden}
.cvwrap img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;border-radius:inherit;display:block;opacity:0;transition:opacity .3s}
.cvwrap .cvload{display:none;font-size:11px;font-weight:400;color:rgba(0,0,0,.6);white-space:nowrap}
.cvwrap .cvini{display:block;font-weight:800}
.cvwrap.cvwait .cvload{display:block}.cvwrap.cvwait .cvini{display:none}
.cvwrap.loaded img{opacity:1}.cvwrap.loaded .cvload,.cvwrap.loaded .cvini{display:none}
.cvwrap.failed .cvload{display:none}.cvwrap.failed .cvini{display:block}
li .cvwrap .cvload,.mini .cvwrap .cvload{font-size:9px}
.vinyl-label .cvwrap .cvload{font-size:12px}
li .meta{flex:1;min-width:0}.li-name{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
li.cur .li-name{color:var(--brand)}.li-art{font-size:11px;color:var(--sub);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
li .dur{color:var(--sub);font-size:11px;font-variant-numeric:tabular-nums}
li .tag{font-size:10px;padding:2px 7px;border-radius:5px;background:rgba(255,255,255,.07);color:var(--sub);white-space:nowrap}
li .tag.local{background:rgba(0,224,164,.16);color:var(--brand)}
li .tag.dl{background:transparent;border:1px solid rgba(0,224,164,.45);color:var(--brand);cursor:pointer}
.mini{position:fixed;left:0;right:0;bottom:0;z-index:30;max-width:520px;margin:0 auto;
 background:rgba(20,20,30,.82);backdrop-filter:blur(20px);border-top:1px solid var(--line);
 padding:10px 14px calc(10px + env(safe-area-inset-bottom));display:flex;align-items:center;gap:11px;cursor:pointer;
 box-shadow:0 -8px 30px rgba(0,0,0,.4)}
.mini .bar{position:absolute;top:0;left:0;height:2px;background:linear-gradient(90deg,var(--brand),var(--brand2));width:0;transition:width .2s}
.mini .mc{position:relative;overflow:hidden;width:40px;height:40px;border-radius:9px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-weight:800;color:rgba(0,0,0,.5);font-size:16px}
.mini .mi{flex:1;min-width:0}.mini .mn{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.mini .ma{font-size:11px;color:var(--sub)}
.mini .mb{border:0;background:transparent;color:#fff;cursor:pointer;width:34px;height:34px;display:flex;align-items:center;justify-content:center}
.mini .mb svg{width:22px;height:22px;fill:#fff}
/* 播放页：固定一屏，内容压缩进视口，不出现滚动条 */
.ft{position:fixed;inset:0;z-index:50;height:100vh;height:100dvh;background:#0b0b12;transform:translateY(100%);transition:transform .34s cubic-bezier(.22,.61,.36,1);overflow:hidden;display:flex;flex-direction:column;scrollbar-width:none;-ms-overflow-style:none}
.ft::-webkit-scrollbar{display:none;width:0;height:0}
html.ft-lock,html.ft-lock body{overflow:hidden;height:100%}
.ft.open{transform:translateY(0)}
.ftbg{position:absolute;inset:0;z-index:0;transition:background .7s}
.ft .inner{position:relative;z-index:1;max-width:520px;width:100%;margin:0 auto;padding:calc(8px + env(safe-area-inset-top)) 20px calc(12px + env(safe-area-inset-bottom));display:flex;flex-direction:column;height:100%;min-height:0;overflow:hidden}
.ftbody{display:flex;flex-direction:column;flex:1 1 0%;min-height:0;overflow:hidden}
.ftmeta{display:flex;flex-direction:column;flex:1 1 0%;min-height:0;overflow:hidden}
/* 底部控制区：始终贴底，尺寸不随屏幕缩小 */
.ftbottom{position:relative;z-index:20;flex:0 0 auto;padding-top:2px;margin-top:auto}
.fttop{position:relative;z-index:20;display:flex;align-items:center;justify-content:flex-end;min-height:40px;flex:0 0 auto}
.ftmenu{position:absolute;left:0;top:50%;transform:translateY(-50%);font-size:22px;color:#fff;cursor:pointer;line-height:1;border:0;background:transparent;padding:4px 6px;text-shadow:0 1px 6px rgba(0,0,0,.6)}
.fttop .down{display:flex;align-items:center;justify-content:center;width:34px;height:34px;padding:0;border:0;background:transparent;color:#fff;cursor:pointer;line-height:1}
.fttop .down svg{display:block;width:26px;height:26px;fill:currentColor;filter:drop-shadow(0 1px 4px rgba(0,0,0,.55))}
.fttop .ttl{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);font-size:15px;font-weight:700;color:#fff;white-space:nowrap;max-width:60%;overflow:hidden;text-overflow:ellipsis;text-shadow:0 1px 8px rgba(0,0,0,.5);letter-spacing:.5px}
.timerbtn{display:flex;align-items:center;gap:5px;height:28px;padding:0 11px;font-size:12px;color:rgba(255,255,255,.85);border:1px solid var(--line);background:rgba(255,255,255,.05);border-radius:18px;cursor:pointer;z-index:2}
.timerbtn.on{color:var(--brand);border-color:rgba(0,224,164,.45);background:rgba(0,224,164,.12)}
.timerbtn svg{width:15px;height:15px;fill:currentColor}
.timermenu{position:absolute;bottom:calc(100% + 2px);right:6px;z-index:5;min-width:132px;background:rgba(32,32,46,.97);border:1px solid var(--line);border-radius:12px;padding:5px;box-shadow:0 10px 30px rgba(0,0,0,.5);opacity:0;transform:translateY(-6px);pointer-events:none;transition:.18s}
.timermenu.on{opacity:1;transform:translateY(0);pointer-events:auto}
.timermenu div{font-size:13px;color:#fff;padding:9px 12px;border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:space-between}
.timermenu div:hover{background:rgba(255,255,255,.07)}
.timermenu div.sel{color:var(--brand)}
.timermenu div .ck{color:var(--brand)}
.eq{display:flex;align-items:flex-end;justify-content:center;gap:3px;height:24px;margin:0 0 10px}
.eq i{display:block;width:3px;height:2px;border-radius:2px;background:hsl(var(--eh,168) 88% 62%);opacity:.4;transition:height .08s linear,opacity .12s}
.dwmask{position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.55);opacity:0;pointer-events:none;transition:opacity .28s}
.dwmask.on{opacity:1;pointer-events:auto}
.dw{position:fixed;top:0;bottom:0;left:0;z-index:81;width:min(82vw,320px);background:#14141d;transform:translateX(-100%);transition:transform .3s cubic-bezier(.22,.61,.36,1);display:flex;flex-direction:column;padding:calc(20px + env(safe-area-inset-top)) 0 calc(16px + env(safe-area-inset-bottom));box-shadow:8px 0 40px rgba(0,0,0,.5)}
.dw.on{transform:translateX(0)}
.dw .dh{padding:0 22px 18px 48px;display:flex;align-items:center;gap:12px;border-bottom:1px solid var(--line)}
.dw .dlogo{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,var(--brand),var(--brand2));display:flex;align-items:center;justify-content:center;font-size:20px;box-shadow:0 6px 18px rgba(0,224,164,.35)}
.dw .dt h2{margin:0;font-size:16px;font-weight:700}.dw .dt p{margin:3px 0 0;font-size:11px;color:var(--sub)}
.dwlist{padding:12px;overflow-y:auto;flex:1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;align-content:start;-webkit-overflow-scrolling:touch}
.dwitem{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;padding:18px 6px;border-radius:14px;cursor:pointer;min-width:0;background:rgba(255,255,255,.04);transition:background .18s,box-shadow .18s}
.dwitem:hover{background:rgba(255,255,255,.09)}.dwitem.on{background:rgba(0,224,164,.13);box-shadow:inset 0 0 0 1px rgba(0,224,164,.5)}
.dwitem .di{width:48px;height:48px;border-radius:14px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-size:24px;color:rgba(0,0,0,.55);font-weight:800}
.dwitem .dm{width:100%;min-width:0;display:flex;flex-direction:column;gap:2px;text-align:center}.dwitem .dn{display:block;font-size:13px;font-weight:600;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.dwitem.on .dn{color:var(--brand)}
.dwitem .dd{display:block;font-size:10px;color:var(--sub);line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.dwitem .ddt{display:inline-block;white-space:nowrap}.dwitem.on .dd.marquee{text-overflow:clip}.dwitem.on .dd.marquee .ddt{animation:ddmarquee var(--dd-dur,4s) ease-in-out infinite alternate}@keyframes ddmarquee{from{transform:translateX(0)}to{transform:translateX(var(--dd-shift,0px))}}.dwitem .dc{font-size:11px;color:var(--sub)}
.dwfoot{padding:13px 22px 0;font-size:11px;color:var(--sub);text-align:center;border-top:1px solid var(--line)}
.ftcover{position:relative;width:min(62vw,270px);height:min(62vw,270px);border-radius:50%;margin:6px auto 10px;flex:0 0 auto;
 box-shadow:0 22px 55px rgba(0,0,0,.4)}
.vinyl{position:absolute;inset:0;border-radius:50%;overflow:hidden;
 background:repeating-radial-gradient(circle at 50% 50%,#16161c 0px,#16161c 2px,#24242c 3px,#24242c 4px);
 animation:spin 5.5s linear infinite;animation-play-state:paused}
.vinyl.playing{animation-play-state:running}
@keyframes spin{to{transform:rotate(360deg)}}
.vinyl::before{content:"";position:absolute;inset:0;border-radius:50%;pointer-events:none;
 background:conic-gradient(from 210deg,rgba(255,255,255,.10),transparent 22%,rgba(255,255,255,.05) 48%,transparent 70%,rgba(255,255,255,.08))}
.vinyl-label{position:absolute;left:50%;top:50%;width:38%;height:38%;transform:translate(-50%,-50%);border-radius:50%;overflow:hidden;
 display:flex;align-items:center;justify-content:center;font-size:52px;font-weight:800;color:rgba(0,0,0,.55)}
.vinyl-label::after{content:"";position:absolute;left:50%;top:50%;width:9%;height:9%;transform:translate(-50%,-50%);border-radius:50%;background:#0b0b12;box-shadow:inset 0 1px 3px rgba(0,0,0,.9)}
.tonearm{position:absolute;top:4%;right:2%;width:5px;height:40%;border-radius:3px;z-index:3;
 background:linear-gradient(90deg,#e6e6ec,#9a9aa2);box-shadow:0 3px 8px rgba(0,0,0,.55);transform-origin:top center;transform:rotate(30deg);transition:transform .35s}
.tonearm.playing{transform:rotate(19deg)}
.tonearm::after{content:"";position:absolute;bottom:-7px;left:50%;transform:translateX(-50%);width:15px;height:11px;border-radius:2px;background:#c9c9d0}
/* 歌词区：随屏幕剩余高度伸缩，大屏显示多行，小屏显示少行（不出现滚动条） */
.lyrics{text-align:center;margin:0 0 12px;flex:1 1 0%;min-height:0;max-height:none;display:flex;flex-direction:column;justify-content:center;overflow:hidden;gap:2px}
.ly{display:flex;align-items:center;justify-content:center;flex:0 0 auto;font-size:14px;color:rgba(255,255,255,.45);line-height:1.6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:color .25s,font-size .25s,opacity .25s;min-width:0}
.ly.far{opacity:.55}
.ly.cur{font-size:22px;font-weight:700;color:#fff;line-height:1.4;white-space:normal;padding:6px 0;text-shadow:0 2px 14px rgba(0,0,0,.55);flex:0 0 auto;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.singer{display:flex;flex-direction:column;align-items:center;gap:4px;margin:0 0 10px;max-width:100%;flex:0 0 auto}
.ttline{display:flex;align-items:center;justify-content:center;gap:8px;max-width:100%}
.singer .tt{font-size:17px;font-weight:700;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.singer .nm{font-size:12px;color:var(--sub)}
.social{position:relative;z-index:20;display:flex;align-items:center;gap:16px;padding:0 4px 12px;flex:0 0 auto}
.social .s{display:flex;align-items:center;gap:6px;height:34px;padding:0 4px;font-size:12.5px;color:rgba(255,255,255,.92);cursor:pointer;line-height:1}
.social .s svg{width:17px;height:17px;fill:currentColor;display:block;flex:0 0 auto}
.social .s span{display:flex;align-items:center;line-height:1}
.social .sp{flex:1}
/* 在线/本地 按钮：与定时按钮同一套胶囊样式，图标与文字垂直居中 */
.social .s.chip{display:inline-flex;align-items:center;justify-content:center;gap:5px;height:28px;padding:0 11px;font-size:12px;color:rgba(255,255,255,.85);border:1px solid var(--line);background:rgba(255,255,255,.05);border-radius:18px;line-height:1;box-sizing:border-box}
.social .s.chip svg{width:15px;height:15px;margin:0;fill:currentColor;display:block;flex:0 0 auto}
.social .s.chip>span{display:inline-flex;align-items:center;height:15px;line-height:1;font-size:12px}
.social .s.chip.local{color:var(--brand);border-color:rgba(0,224,164,.45);background:rgba(0,224,164,.12)}
.bar2{display:flex;align-items:center;gap:12px;margin:2px 0 12px;flex:0 0 auto}
.tm{font-size:11.5px;color:rgba(255,255,255,.72);width:38px;text-align:center;font-variant-numeric:tabular-nums}
input[type=range]{-webkit-appearance:none;appearance:none;height:5px;border-radius:3px;background:rgba(255,255,255,.28);outline:none;cursor:pointer;flex:1}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:13px;height:13px;border-radius:50%;background:#fff;box-shadow:0 0 0 3px rgba(255,255,255,.2)}
.nav{display:flex;align-items:center;justify-content:space-between;gap:4px;padding:4px 0 6px;flex:0 0 auto}
.nav .ni{flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;min-height:50px;font-size:12px;color:rgba(255,255,255,.64);cursor:pointer}
/* 上一首/下一首：传统播放器图标（双三角+竖线），不显示文字 */
.nav .ni.skip{flex:0 0 auto;width:52px;color:#fff;opacity:.92;transition:opacity .2s,transform .15s}
.nav .ni.skip:active{transform:scale(.9);opacity:.6}
.nav .ni.skip svg{width:26px;height:26px;fill:currentColor;display:block;filter:drop-shadow(0 1px 5px rgba(0,0,0,.45))}
.nav .ni.on{color:#fff;font-weight:600}
#navlist,#navmore{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px}
#navlist .pmi,#navmore .pmi{font-size:18px;line-height:1;color:var(--brand);display:flex;align-items:center;justify-content:center;height:18px}
#navlist .pmi svg,#navmore .pmi svg{width:19px;height:19px;fill:currentColor;display:block}
#navlist .pmn,#navmore .pmn{font-size:11px;line-height:1}
.social .s span,.timerbtn span{line-height:1}
#navmore.on{color:var(--brand);font-weight:600}
.nav .playbig{width:64px;height:64px;border-radius:50%;border:2px solid rgba(255,255,255,.92);display:flex;align-items:center;justify-content:center;cursor:pointer;flex:0 0 auto;margin:0 10px;background:rgba(255,255,255,.05)}
.nav .playbig svg{width:28px;height:28px;fill:#fff}
#toast{position:fixed;left:50%;bottom:calc(100px + env(safe-area-inset-bottom));transform:translateX(-50%) translateY(12px);z-index:60;
 background:rgba(32,32,46,.95);border:1px solid var(--line);color:#fff;font-size:12px;padding:9px 16px;border-radius:20px;opacity:0;pointer-events:none;transition:.28s;box-shadow:0 8px 24px rgba(0,0,0,.4);white-space:nowrap}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
@media(min-width:521px){body{background:#08080d}.app,.mini{border-left:1px solid var(--line);border-right:1px solid var(--line)}.ft .inner{border-left:1px solid var(--line);border-right:1px solid var(--line)}}
@media(max-width:420px){.hd .sub{display:none}.ftcover{margin:4px auto 8px;width:min(58vw,232px);height:min(58vw,232px)}.vinyl-label{font-size:44px}.social{gap:18px}.ly.cur{font-size:20px}}
@media(max-height:740px){.ft .inner{padding-top:calc(6px + env(safe-area-inset-top));padding-bottom:calc(8px + env(safe-area-inset-bottom))}.eq{height:14px;margin:0 0 4px}.ftcover{width:min(46vw,186px);height:min(46vw,186px);margin:2px auto 6px}.vinyl-label{font-size:34px}.lyrics{max-height:64px;margin:0 0 6px}.ly{margin:2px 0;font-size:12px}.ly.cur{font-size:17px;margin:4px 0}.singer{margin-bottom:6px}.singer .tt{font-size:16px}.social{padding-bottom:6px}.nav{padding-top:2px}.nav .playbig{width:50px;height:50px}.nav .playbig svg{width:22px;height:22px}.bar2{margin-bottom:2px}}
/* 横屏/车载：右侧列表独立滚动，不受左侧播放面板的高度限制 */
@media (orientation:landscape){
 .app{height:100vh;height:100dvh;overflow-y:auto;overflow-x:hidden;-webkit-overflow-scrolling:touch;touch-action:pan-y;overscroll-behavior:contain;min-height:0}
 .dwlist{touch-action:pan-y;overscroll-behavior:contain}
}
@media (orientation:landscape) and (min-width:680px){
 :root{--pane:clamp(360px,46vw,620px)}
 body{background:#08080d}
 .ft{inset:0 auto 0 0;width:var(--pane);transform:none!important;border-right:1px solid var(--line);overflow:hidden}
 .ft .inner{max-width:none;padding:calc(env(safe-area-inset-top)) 18px calc(8px + env(safe-area-inset-bottom))}
 .fttop{min-height:46px}
 .ftmenu{font-size:20px}
 .ftcover{width:min(30vh,60%);height:auto;aspect-ratio:1/1;margin:0 auto 8px}
 .fttop .down{display:none}
 .vinyl-label{font-size:32px}
 .singer{margin-bottom:6px}.singer .tt{font-size:15px}
 .lyrics{max-height:20vh;margin-bottom:6px;overflow:hidden}
 .ly{margin:2px 0;font-size:12px}.ly.cur{font-size:16px;margin:4px 0}
 .social{padding-bottom:6px}
 .eq{height:14px;margin-bottom:4px}
 .bar2{margin-bottom:2px}
 .nav{padding-top:2px}
 .nav .playbig{width:52px;height:52px}.nav .playbig svg{width:23px;height:23px}
 .app{margin-left:var(--pane);max-width:none;padding:calc(74px + env(safe-area-inset-top)) 22px calc(20px + env(safe-area-inset-bottom))}
 .app .lh{max-width:760px;margin:0 auto 8px}
 .app ol{max-width:760px;margin:0 auto}
 #topbar{left:var(--pane);height:calc(46px + env(safe-area-inset-top));border-bottom:1px solid var(--line)}
 #menuToggle{left:16px;font-size:20px}
 #barTitle{font-size:15px;letter-spacing:.5px}
 .app{padding-top:calc(46px + env(safe-area-inset-top) + 14px)}
 body.ft-open #topbar{display:flex}
 body.ft-open #topbar.dw-on{display:none}
 .mini{display:none}
 .dw{width:min(44vw,360px)}
 /* 列表收起 = 右侧换成歌词面板（仍是分二屏，左播放 / 右歌词） */
 body.ft-lite .app{display:none}
 body.ft-lite #topbar{display:none}
 body.ft-lite .lyricpanel{display:flex}
 body.ft-lite #navlist .pmi{color:#fff}
}
/* 横屏歌词面板：默认隐藏，仅列表收起时在右半屏显示 */
.lyricpanel{display:none;position:fixed;top:0;right:0;bottom:0;left:var(--pane,46vw);z-index:40;flex-direction:column;padding:calc(env(safe-area-inset-top)) 26px calc(14px + env(safe-area-inset-bottom));background:#08080d;transform:none}
.lyricpanel .lpbody{flex:1 1 0%;min-height:0;display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center;overflow:hidden;
 -webkit-mask-image:linear-gradient(180deg,transparent 0,#000 12%,#000 88%,transparent 100%);
 mask-image:linear-gradient(180deg,transparent 0,#000 12%,#000 88%,transparent 100%)}
.lyricpanel .pl{font-size:18px;line-height:2.1;color:rgba(255,255,255,.34);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;transition:color .25s,font-size .25s}
.lyricpanel .pl.cur{font-size:30px;line-height:1.45;font-weight:800;color:#fff;white-space:normal;padding:8px 0;letter-spacing:.5px;max-width:100%;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical}
.lyricpanel .pl.cur.near{font-size:24px;font-weight:700;color:rgba(255,255,255,.72);padding:4px 0;display:block;white-space:nowrap;text-overflow:ellipsis}
.lyricpanel .pl.far{opacity:.7}
.lyricpanel .lpmt{flex:0 0 auto;display:flex;align-items:center;gap:10px;height:44px;border-top:1px solid rgba(255,255,255,.08);padding-top:10px}
.lyricpanel .lpmt .tt{font-size:13px;font-weight:600;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lyricpanel .lpmt .nm{font-size:11px;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lyricpanel .lpmt .sp{flex:1}
.lyricpanel .lpmt .lpclose{flex:0 0 auto;font-size:12px;color:var(--sub);border:1px solid var(--line);background:rgba(255,255,255,.05);border-radius:16px;padding:0 12px;height:28px;display:flex;align-items:center;gap:4px;cursor:pointer}
@media (orientation:landscape) and (min-width:680px) and (max-height:480px){
 /* 矮屏车载：歌词保留，最小显示一行当前句；封面按剩余空间收紧 */
 .lyrics{min-height:30px;margin:2px 0 6px;padding:0}
 .ly{font-size:12px;line-height:1.4}
 .ly.cur{font-size:15px;line-height:1.35;padding:1px 0;margin:0;display:block;white-space:nowrap;text-overflow:ellipsis}
 .eq{display:none}
 .ftcover{width:min(30vh,44%);height:auto;aspect-ratio:1/1;margin:0 auto 4px}
 .ft .inner{padding:calc(env(safe-area-inset-top)) 18px calc(6px + env(safe-area-inset-bottom))}
}
</style></head><body>
<div class="bg" id="bg"></div>
<div id="topbar"><button id="menuToggle" title="播放模式">☰</button><span id="barTitle">90经典</span></div>
<div class="app">
 <div class="lh"><span>播放列表 · <span id="cnt">0</span> 首</span><button class="tiny" id="dlall">下载全部</button></div>
 <ol id="list"></ol>
</div>
<div class="mini" id="mini"><div class="bar" id="mbar"></div><div class="mc" id="miniC">♪</div><div class="mi"><div class="mn" id="miniN">未播放</div><div class="ma" id="miniA">点列表开始</div></div>
 <button class="mb" id="mprev" title="上一首"><svg viewBox="0 0 24 24"><path d="M6 5h2v14H6zm3 7l9-7v14z"/></svg></button>
 <button class="mb" id="mpp" title="播放/暂停"><svg id="mppi" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></button>
 <button class="mb" id="mnext" title="下一首"><svg viewBox="0 0 24 24"><path d="M16 5h2v14h-2zM6 5l9 7-9 7z"/></svg></button>
</div>
<div class="ft" id="ft"><div class="ftbg" id="ftbg"></div><div class="inner">
 <div class="fttop">
  <button class="ftmenu" id="ftMenuToggle" title="播放模式">☰</button>
  <span class="ttl" id="ftTitle">听歌模式</span>
  <button class="down" id="ftClose" title="收起" aria-label="收起"><svg viewBox="0 0 24 24"><path d="M6.2 9.3a1 1 0 0 1 1.4 0L12 13.7l4.4-4.4a1 1 0 1 1 1.4 1.4l-5.1 5.1a1 1 0 0 1-1.4 0L6.2 10.7a1 1 0 0 1 0-1.4z"/></svg></button>
 </div>
 <div class="ftbody">
 <div class="ftcover" id="ftcover"><div class="vinyl" id="vinyl"><div class="vinyl-label" id="vinylLabel">♪</div></div><div class="tonearm" id="tonearm"></div></div>
 <div class="ftmeta">
 <div class="singer"><span class="ttline"><span class="tt" id="songTitle">未知歌曲</span></span><span class="nm" id="singer">未知歌手</span></div>
 <div class="lyrics" id="lyricsBox"><div class="ly">♪ 正在查找歌词…</div></div>
 </div>
 </div>
 <div class="ftbottom">
 <div class="social">
  <span class="s chip" id="dlsocial"><svg viewBox="0 0 24 24"><path d="M12 3v12l4-4 1.4 1.4L12 18l-5.4-5.6L8 11l4 4V3zm-7 15h14v2H5z"/></svg><span>下载</span></span>
  <span class="sp"></span>
  <button class="timerbtn" id="timerBtn"><svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 100 20 10 10 0 000-20zm0 18a8 8 0 110-16 8 8 0 010 16zm-1-13h2v6l4 2-1 1.7-5-2.7z"/></svg><span id="timerLabel">定时</span></button>
  <div class="timermenu" id="timerMenu">
   <div data-min="0">关闭<span class="ck" data-ck="0"></span></div>
   <div data-min="30">30 分钟<span class="ck" data-ck="30"></span></div>
   <div data-min="60">60 分钟<span class="ck" data-ck="60"></span></div>
   <div data-min="120">2 小时<span class="ck" data-ck="120"></span></div>
  </div>
 </div>
 <div class="eq" id="eq"></div>
 <div class="bar2"><span class="tm" id="cur">0:00</span><input type="range" id="seek" value="0" max="1000"><span class="tm" id="dur">0:00</span></div>
 <div class="nav">
  <span class="ni" id="navlist"><span class="pmi"><svg viewBox="0 0 24 24"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg></span><span class="pmn">列表</span></span>
  <span class="ni skip" id="navprev" title="上一首" aria-label="上一首"><svg viewBox="0 0 24 24"><path d="M6 5h2.2v14H6zm3.1 7 9.4 6.4V5.6z"/></svg></span>
  <span class="playbig" id="playbig"><svg id="pbi" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></span>
  <span class="ni skip" id="navnext" title="下一首" aria-label="下一首"><svg viewBox="0 0 24 24"><path d="M15.8 5H18v14h-2.2zM5.5 5.6v12.8L14.9 12z"/></svg></span>
  <span class="ni" id="navmore"><span class="pmi">⇢</span><span class="pmn">顺序</span></span>
 </div>
 </div>
</div></div>
<div class="lyricpanel" id="lyricPanel">
 <div class="lpbody" id="lpLyrics"><div class="pl">♪ 暂无歌词</div></div>
 <div class="lpmt">
  <div class="tt" id="lpTitle">未知歌曲</div>
  <div class="sp"></div>
  <div class="lpclose" id="lpClose">收起歌词</div>
 </div>
</div>
<div class="dwmask" id="dwmask"></div>
<aside class="dw" id="dw">
 <div class="dh"><div class="dlogo">♪</div><div class="dt"><h2>听歌模式</h2><p>选择播放模式</p></div></div>
 <div class="dwlist" id="dwlist"></div>
 <div class="dwfoot">每个模式都是一个独立歌单 · 持续扩展中</div>
</aside>
<div id="toast"></div>
<script>
const $=s=>document.querySelector(s),audio=document.createElement('audio');audio.preload='metadata';
const ft=$('#ft'),toast=$('#toast');
let vizOn=false,audioPlaying=false;
const EQ_N=28,eqBars=[];
['playing','pause','ended','waiting','seeking'].forEach(ev=>audio.addEventListener(ev,()=>{audioPlaying=ev==='playing'}));
audio.addEventListener('seeked',()=>{if(!audio.paused)audioPlaying=true});
function initViz(){if(vizOn)return;
 const box=$('#eq');for(let i=0;i<EQ_N;i++){const b=document.createElement('i');box.appendChild(b);eqBars.push(b)}
 vizOn=true;requestAnimationFrame(vizFrame)}
function vizFrame(){if(!vizOn)return;requestAnimationFrame(vizFrame);
 const playing=!!(audioPlaying&&!audio.paused&&!audio.ended&&audio.currentTime>0);
 const h=hue(Math.max(cur,0)),eq=$('#eq'),cov=$('#ftcover');
 if(eq)eq.style.setProperty('--eh',h);
 if(!playing){
  if(cov)cov.style.boxShadow='0 22px 55px rgba(0,0,0,.4)';
  for(let i=0;i<eqBars.length;i++){eqBars[i].style.height='3px';eqBars[i].style.opacity='.28'}
  return}
 const t=performance.now()/1000;
 const beat=0.5+0.5*Math.abs(Math.sin(t*3.1));
 const energy=Math.min(1,0.32+0.5*Math.abs(Math.sin(t*2.1))*Math.abs(Math.cos(t*0.85)));
 if(cov)cov.style.boxShadow=`0 22px 55px rgba(0,0,0,.4),0 0 ${(energy*46).toFixed(0)}px hsl(${h} 90% 62% / ${(energy*.72).toFixed(2)})`;
 for(let i=0;i<eqBars.length;i++){
  const wave=0.5+0.5*Math.sin(t*4+i*0.7),jitter=0.5+0.5*Math.sin(t*7.3+i*1.9);
  const v=Math.min(1,(wave*0.6+jitter*0.4)*(0.4+0.6*beat));
  eqBars[i].style.height=(2+v*22).toFixed(1)+'px';
  eqBars[i].style.opacity=(.3+v*.7).toFixed(2)}}
let unlocked=false;
function firstGesture(){if(unlocked)return;unlocked=true;if(cur>=0&&audio.paused)audio.play().then(()=>setPlaying(true)).catch(()=>{})}
['touchstart','pointerdown','click','keydown'].forEach(ev=>document.addEventListener(ev,firstGesture,{passive:true}));
let list=[],cur=-1,downloading=false,toastTimer=null;
let lyricLines=[],lyricIdx=-1,lyricMode='',lyricReq=0;
let modes=[],curMode='list';
// 模式跟着地址栏走：?mode=douyin 可直达，#m=douyin 是运行时换模式（不刷新页面），
// 这样 AI 生成完歌单只要打开 /?mode=<key> 就能直接进到那个歌单
function readModeParam(){const q=new URLSearchParams(location.search),h=new URLSearchParams(location.hash.replace(/^#/,''));
 const k=q.get('mode')||h.get('m')||'';return k}
function syncModeURL(key,keep){const q=new URLSearchParams(location.search);if(key)q.set('mode',key);
 const qs=q.toString();history.replaceState(null,'',location.pathname+(qs?'?'+qs:''))}
const PMODES=[{k:'order',n:'顺序',i:'⇢'},{k:'shuffle',n:'随机',i:'⤨'},{k:'loop',n:'循环',i:'↻'}];
let playMode='order';
function pmeta(){return PMODES.find(p=>p.k===playMode)||PMODES[0]}
function renderPM(){const m=pmeta(),el=$('#navmore');el.innerHTML=`<span class="pmi">${m.i}</span><span class="pmn">${m.n}</span>`;el.classList.toggle('on',playMode!=='order')}
function cyclePM(){const i=PMODES.findIndex(p=>p.k===playMode);playMode=PMODES[(i+1)%PMODES.length].k;renderPM()}
function pickNext(){const n=list.length;if(!n)return -1;
 if(playMode==='shuffle'){if(n===1)return 0;let i;do{i=Math.floor(Math.random()*n)}while(i===cur);return i}
 const nx=cur+1;if(nx<n)return nx;return playMode==='loop'?0:-1}
function pickPrev(){const n=list.length;if(!n)return -1;
 if(playMode==='shuffle'){if(n===1)return 0;let i;do{i=Math.floor(Math.random()*n)}while(i===cur);return i}
 return cur-1>=0?cur-1:(playMode==='loop'?n-1:0)}
function modeQS(){return '?mode='+enc(curMode)}
const enc=s=>encodeURIComponent(s);
const HUES=[168,258,200,320,32,142,285,12,220,95];
function hue(i){const n=list.length||1;return HUES[(i%n+HUES.length)%HUES.length]}
function grad(i){const h=hue(i);return `linear-gradient(135deg,hsl(${h} 85% 60%),hsl(${(h+55)%360} 80% 55%))`}
function glow(i){const h=hue(i);return `radial-gradient(70% 70% at 25% 20%,hsl(${h} 60% 22%) 0%,transparent 60%),radial-gradient(70% 70% at 80% 75%,hsl(${(h+70)%360} 55% 20%) 0%,transparent 60%)`}
function glowBright(i){const h=hue(i);return `linear-gradient(175deg,hsl(${h} 38% 42%) 0%,hsl(${h} 34% 30%) 52%,hsl(${(h+35)%360} 28% 16%) 100%)`}
function fmt(s){if(!isFinite(s)||s<0)return'0:00';s=Math.round(s);return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')}
function tip(t,quiet){if(quiet)return;toast.textContent=t;toast.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>toast.classList.remove('show'),2600)}
function initial(it){return(it&&it.title||'♪').trim().charAt(0).toUpperCase()}
const DEL_W=82;
function removedKey(){return 'music_removed_'+curMode}
function getRemoved(){try{return JSON.parse(localStorage.getItem(removedKey())||'[]')}catch(e){return[]}}
function songKey(it){return it&&(it.source||((it.title||'')+'|'+(it.artist||'')))}
function origIdx(i){const it=list[i];return it&&typeof it._idx==='number'?it._idx:i}
function coverURL(i){return '/api/cover/'+origIdx(i)+modeQS()}
function coverHTML(i,it,showLoad){
 return '<span class="cvwrap'+(showLoad?' cvwait':'')+'"><span class="cvload">加载中…</span><span class="cvini">'+initial(it)+'</span>'+
  '<img src="'+coverURL(i)+'" '+(showLoad?'':'loading="lazy" ')+'alt="" '+
  'onload="this.parentNode.classList.add(\'loaded\')" onerror="this.parentNode.classList.add(\'failed\')"></span>'}
function parseLRC(src){const rows=[];String(src||'').split(/\r?\n/).forEach(line=>{
 const tags=[...line.matchAll(/\[(\d{1,2}):(\d{2}(?:\.\d+)?)\]/g)];if(!tags.length)return;
 const text=line.replace(/\[\d{1,2}:\d{2}(?:\.\d+)?\]/g,'').trim()||'♪';
 tags.forEach(m=>rows.push({t:parseInt(m[1],10)*60+parseFloat(m[2]),text}))});
 return rows.sort((a,b)=>a.t-b.t)}
function showLyricPlaceholder(a,b){const box=$('#lyricsBox');box.innerHTML='';[a,b].forEach((t,k)=>{if(!t)return;const d=document.createElement('div');d.className='ly'+(k===1?' cur':'');d.textContent=t;box.appendChild(d)})}
function lyricSlots(){const box=$('#lyricsBox');if(!box)return 1;
 const h=box.clientHeight||0,cur=box.querySelector('.ly.cur'),curH=cur?cur.offsetHeight:34;
 const fs=parseFloat(getComputedStyle(box).fontSize)||14;
 const row=Math.max(16,Math.round(fs*1.7));
 // 空间只够当前句 → 最小显示 1 行；够多就逐行加，最多 5 行上下文
 if(h<curH+row*2)return 0;
 return Math.max(1,Math.min(5,Math.floor((h-curH)/2/row)))}
function renderLyrics(){const box=$('#lyricsBox');if(!box)return;
 if(!lyricLines.length){const html=['♪ 暂无歌词'];if(list[cur]&&list[cur].title)html.push(list[cur].title);
  showLyricPlaceholder(html[0],html[1]||'');renderLP();return}
 const synced=lyricMode==='synced'&&lyricIdx>=0;
 const n=lyricSlots(),center=synced?lyricIdx:0;
 const start=Math.max(0,center-n),end=Math.min(lyricLines.length,start+n*2+1);
 const out=[];
 for(let k=start;k<end;k++){const d=Math.abs(k-center);
  out.push('<div class="ly'+(k===center?' cur':'')+(d>0?' far':'')+'">'+esc(lyricLines[k].text||'♪')+'</div>')}
 box.innerHTML=out.join('');
 renderLP()}
// 右侧歌词面板（横屏列表收起时显示）：按面板高度算上下各几行
function lpSlots(){const box=$('#lpLyrics');if(!box)return 2;
 const h=box.clientHeight||0;const row=42,curH=48;
 return Math.max(1,Math.min(6,Math.floor((h-curH)/2/row)))}
function renderLP(){const box=$('#lpLyrics');if(!box)return;
 const ttl=$('#lpTitle');if(ttl)ttl.textContent=(list[cur]&&list[cur].title)||'未知歌曲';
 if(!lyricLines.length){box.innerHTML='<div class="pl">♪ 暂无歌词</div>';return}
 const synced=lyricMode==='synced'&&lyricIdx>=0;
 const n=lpSlots(),center=synced?lyricIdx:0;
 const start=Math.max(0,center-n),end=Math.min(lyricLines.length,start+n*2+1);
 const out=[];
 for(let k=start;k<end;k++){const d=k-center,ad=Math.abs(d);
  out.push('<div class="pl'+(d===0?' cur':'')+(ad===1?' near':'')+(ad>1?' far':'')+'">'+esc(lyricLines[k].text||'♪')+'</div>')}
 box.innerHTML=out.join('')}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function loadLyrics(i){const req=++lyricReq;lyricLines=[];lyricIdx=-1;lyricMode='';showLyricPlaceholder('♪ 正在查找歌词…','');
 try{const r=await fetch('/api/lyrics/'+origIdx(i)+modeQS()),d=await r.json();if(req!==lyricReq)return;
  if(!d.ok)throw new Error(d.error||'no lyrics');
  if(d.synced){lyricLines=parseLRC(d.synced);lyricMode='synced'}
  else if(d.plain){lyricLines=d.plain.split(/\n+/).map(t=>({t:-1,text:t.trim()})).filter(x=>x.text);lyricMode='plain'}
  else throw new Error('no lyrics');
  renderLyrics()}
 catch(e){if(req!==lyricReq)return;showLyricPlaceholder('♪ 暂无歌词',(list[i]&&list[i].title)||'我的音乐')}}
function updateLyrics(){if(lyricMode!=='synced'||!lyricLines.length)return;
 const t=audio.currentTime||0;let idx=0;
 for(let j=0;j<lyricLines.length;j++){if(lyricLines[j].t<=t+0.25)idx=j;else break}
 if(idx!==lyricIdx){lyricIdx=idx;renderLyrics()}}
function closeOpenRows(except){document.querySelectorAll('#list li.swiped').forEach(x=>{
 if(x===except)return;x.classList.remove('swiped');const f=x.querySelector('.song-front');if(f)f.style.transform=''})}
let swipeSt=null;
function bindSwipe(li,front){
 li.addEventListener('touchstart',e=>{if(e.touches.length!==1)return;const t=e.touches[0];
  const open=li.classList.contains('swiped'),off=open?-DEL_W:0;
  swipeSt={li,front,x0:t.clientX,y0:t.clientY,startOff:off,off,dx:0,locked:false,active:false}},{passive:true});
 li.addEventListener('touchmove',e=>{const st=swipeSt;if(!st||st.li!==li||e.touches.length!==1)return;
  const t=e.touches[0],dx=t.clientX-st.x0,dy=t.clientY-st.y0;st.dy=dy;
  if(!st.locked){if(Math.abs(dx)<7&&Math.abs(dy)<7)return;
   if(Math.abs(dx)>Math.abs(dy)&&(dx<0||st.startOff<0)){st.locked=true;st.active=true;front.style.transition='none';closeOpenRows(li)}
   else{st.locked=true;st.dir='y';return}}   // 判定为上下滚动：本次手势不再拦截，避免列表滑不动
  if(st.dir==='y'||!st.active)return;
  st.dx=dx;let off=st.startOff+dx;
  if(off<-DEL_W)off=-DEL_W+(off+DEL_W)*0.06;
  if(off>0)off=off*0.06;
  st.off=off;li.classList.add('swiping');front.style.transform='translateX('+off+'px)';
  if(e.cancelable)e.preventDefault()},{passive:false});
 const finish=()=>{const st=swipeSt;if(!st||st.li!==li)return;swipeSt=null;
  if(st.dir==='y')return;   // 上下滚动结束：不动横向位移
  front.style.transition='';
  const open=st.active&&st.off<-DEL_W/2;
  front.style.transform=open?'translateX(-'+DEL_W+'px)':'translateX(0)';
  li.classList.remove('swiping');li.classList.toggle('swiped',open);
  if(open)closeOpenRows(li);
  if(st.active){li._suppressClick=true;setTimeout(()=>{li._suppressClick=false},320)}};
 li.addEventListener('touchend',finish,{passive:true});
 li.addEventListener('touchcancel',finish,{passive:true});
}
function render(){const ol=$('#list');ol.innerHTML='';list.forEach((it,i)=>{
 const li=document.createElement('li');if(i===cur)li.className='cur';
 li.innerHTML=`<div class="song-front"><span class="idx">${i===cur?'♫':i+1}</span>`+
  `<span class="cover" style="background:${grad(i)}">${coverHTML(i,it)}</span>`+
  `<span class="meta"><div class="li-name">${it.title||''}</div><div class="li-art">${it.artist||''}</div></span>`+
  `<span class="dur">${it.duration?fmt(it.duration):''}</span>`+
  `<span class="tag ${it.local?'local':'dl'}">${it.local?'已下载':'下载'}</span></div>`+
  `<button class="song-del" type="button">删除</button>`;
 const front=li.querySelector('.song-front');
 front.onclick=()=>{if(li._suppressClick)return;
  if(li.classList.contains('swiped')){front.style.transform='';li.classList.remove('swiped');return}
  play(i);openFT()};
 li.querySelector('.song-del').onclick=e=>{e.stopPropagation();deleteSong(i)};
 li.querySelector('.tag').onclick=e=>{e.stopPropagation();if(!it.local)downloadOne(i);else tip('已是本地歌曲',1)};
 bindSwipe(li,front);ol.appendChild(li)})}
function deleteSong(i){if(i<0||i>=list.length)return;
 const it=list[i],k=songKey(it);
 if(k){const rem=getRemoved();if(rem.indexOf(k)<0){rem.push(k);try{localStorage.setItem(removedKey(),JSON.stringify(rem))}catch(e){}}}
 list.splice(i,1);
 if(i===cur){audio.pause();setPlaying(false);cur=-1}else if(i<cur){cur--}
 render();$('#cnt').textContent=list.length;
 if(cur>=0)paint(cur);else resetPlayerUI();
 tip('已删除：'+(it.title||''))}
function resetPlayerUI(){document.getElementById('bg').style.background=glow(0);document.getElementById('ftbg').style.background=glowBright(0);
 const mc=document.getElementById('miniC');if(mc){mc.style.background=grad(0);mc.textContent='♪'}
 document.getElementById('miniN').textContent='未播放';document.getElementById('miniA').textContent='点列表开始';
 document.getElementById('songTitle').textContent='未知歌曲';document.getElementById('singer').textContent='未知歌手';
 $('#navlist').classList.remove('on');$('#dlsocial').classList.remove('local');$('#dlsocial span').textContent='在线';lyricLines=[];lyricIdx=-1;lyricMode='';showLyricPlaceholder('♪ 暂无歌词','我的音乐')}
function paint(i){const it=list[i];if(!it)return;document.getElementById('bg').style.background=glow(i);document.getElementById('ftbg').style.background=glowBright(i);
 const g=grad(i);
 const mc=document.getElementById('miniC');if(mc){mc.style.background=g;mc.innerHTML=coverHTML(i,it)}
 const vl=document.getElementById('vinylLabel');if(vl){vl.style.background=g;vl.innerHTML=coverHTML(i,it,true)}
 document.getElementById('miniN').textContent=it.title||'';document.getElementById('miniA').textContent=it.artist||'';
 document.getElementById('songTitle').textContent=it.title||'未知歌曲';
 document.getElementById('singer').textContent=it.artist||'未知歌手';
 $('#navlist').classList.toggle('on',!!it.local&&!document.body.classList.contains('ft-lite'));
 $('#dlsocial').classList.toggle('local',!!it.local);
 $('#dlsocial span').textContent=it.local?'本地':'在线';
 loadLyrics(i)}
function play(i,auto){if(i<0||i>=list.length)return;cur=i;render();paint(i);const it=list[i];
 initViz();
 audio.src=it.local?'/music/'+enc(it.file):'/stream/'+origIdx(i)+modeQS();audio.play().then(()=>setPlaying(true)).catch(e=>{setPlaying(false);tip('播放失败')})}
function setPlaying(on){$('#pbi').innerHTML=on?'<path d="M7 5h4v14H7zm6 0h4v14h-4z"/>':'<path d="M8 5v14l11-7z"/>';
 $('#mppi').innerHTML=on?'<path d="M7 5h4v14H7zm6 0h4v14h-4z"/>':'<path d="M8 5v14l11-7z"/>';
 $('#vinyl').classList.toggle('playing',!!on);$('#tonearm').classList.toggle('playing',!!on)}
function modeName(){const m=modes.find(x=>x.key===curMode);return (m&&m.name)||''}
function setModeTitle(){const n=modeName()||'听歌模式';$('#barTitle').textContent=n;const t=$('#ftTitle');if(t)t.textContent=n}
function openFT(){ft.style.transform='';ft.classList.add('open');document.body.classList.add('ft-open');document.documentElement.classList.add('ft-lock')}
function closeFT(){ft.style.transform='';ft.classList.remove('open');document.body.classList.remove('ft-open');document.body.classList.remove('ft-lite');document.documentElement.classList.remove('ft-lock')}
function openDW(){renderModes();$('#dw').classList.add('on');$('#dwmask').classList.add('on');$('#topbar').classList.add('dw-on')}
function closeDW(){$('#dw').classList.remove('on');$('#dwmask').classList.remove('on');$('#topbar').classList.remove('dw-on')}
function renderModes(){const box=$('#dwlist');box.innerHTML='';
 if(!modes.length){const d=document.createElement('div');d.className='dwitem';d.innerHTML='<span class="dm"><span class="dn">90经典</span></span>';box.appendChild(d);return}
 modes.forEach((m,k)=>{const el=document.createElement('div');el.className='dwitem'+(m.key===curMode?' on':'');
  el.innerHTML=`<span class="dm"><span class="dn">${m.name||m.key}</span><span class="dd"><span class="ddt">${m.desc||''}</span></span></span>`;
  el.onclick=()=>switchMode(m.key);box.appendChild(el)})
 requestAnimationFrame(marqueeDd)}
function marqueeDd(){const el=document.querySelector('#dwlist .dwitem.on .dd');if(!el)return;
 const t=el.querySelector('.ddt');if(!t)return;
 el.classList.remove('marquee');
 const over=t.scrollWidth-el.clientWidth;
 if(over>2){el.style.setProperty('--dd-dur',Math.max(2,over/16).toFixed(1)+'s');
  el.style.setProperty('--dd-shift',(-over)+'px');el.classList.add('marquee')}}
async function switchMode(key){if(key===curMode){closeDW();return}
 const inPlayer=ft.classList.contains('open');curMode=key;syncModeURL(key);closeDW();
 const m=modes.find(x=>x.key===key);setModeTitle();
 audio.pause();setPlaying(false);await loadPlaylist(inPlayer);
 tip('已切换到 '+((m&&m.name)||key),1)}
async function loadPlaylist(autoPlay){try{const r=await fetch('/api/playlist'+modeQS()),d=await r.json();
 const rem=getRemoved();list=(d.songs||[]).map((it,k)=>Object.assign({},it,{_idx:k})).filter(it=>rem.indexOf(songKey(it))<0);
 if(d.version)serverVer=d.version;
 cur=-1;render();$('#cnt').textContent=list.length;
 if(autoPlay&&list.length){ftCenter();play(0,true)}else if(list.length){paint(0)}else{resetPlayerUI()}}catch(e){tip('加载失败：'+e.message)}}
$('#menuToggle').onclick=openDW;$('#ftMenuToggle').onclick=e=>{e.stopPropagation();$('#timerMenu').classList.remove('on');openDW()};$('#dwmask').onclick=closeDW;
$('#ftClose').onclick=e=>{e.stopPropagation();closeFT()};
$('#mini').onclick=e=>{if(e.target.closest('button'))return;openFT()};
$('#playbig').onclick=()=>toggle();$('#mpp').onclick=e=>{e.stopPropagation();toggle()};
function toggle(){if(cur<0){play(0);return}if(audio.paused)audio.play().then(()=>setPlaying(true)).catch(e=>tip(e.message));else{audio.pause();setPlaying(false)}}
$('#navprev').onclick=()=>{const i=pickPrev();if(i>=0)play(i)};$('#navnext').onclick=()=>{const i=pickNext();if(i>=0)play(i)};
$('#mprev').onclick=e=>{e.stopPropagation();const i=pickPrev();if(i>=0)play(i)};$('#mnext').onclick=e=>{e.stopPropagation();const i=pickNext();if(i>=0)play(i)};
function ftCenter(){openFT();document.body.classList.remove('ft-lite')}function toggleList(){const on=document.body.classList.toggle('ft-lite');if(on)setTimeout(renderLP,60)}
$('#dlsocial').onclick=()=>{if(cur<0)return;downloadOne(cur)};$('#navmore').onclick=cyclePM;
$('#navlist').onclick=()=>{const wide=window.matchMedia('(orientation:landscape) and (min-width:680px)').matches;if(wide)toggleList();else closeFT()};
$('#lpClose').onclick=()=>{document.body.classList.remove('ft-lite')};
// 播放页手势：上/下滑=上一首/下一首，右滑=打开听歌模式，左滑=回到播放列表
let gx0=null,gy0=null,gLock=null,gReady=false;
const landMQ=window.matchMedia('(orientation:landscape) and (min-width:680px)');
const SWIPE_MIN=56;
ft.addEventListener('touchstart',e=>{gx0=null;gy0=null;gLock=null;gReady=false;
 if(landMQ.matches)return;if(e.touches.length!==1)return;
 if(ft.scrollTop>2)return;
 const t=e.target;
 if(t.closest('input,button,#timerMenu,#navmore,#navlist,#navprev,#navnext,#playbig,#dlsocial'))return;
 const g=e.touches[0];gx0=g.clientX;gy0=g.clientY;gReady=true},{passive:true});
ft.addEventListener('touchmove',e=>{if(!gReady||gx0===null||e.touches.length!==1)return;
 const g=e.touches[0],dx=g.clientX-gx0,dy=g.clientY-gy0;
 if(!gLock){if(Math.abs(dx)<14&&Math.abs(dy)<14)return;gLock=Math.abs(dx)>Math.abs(dy)?'h':'v'}
 if(e.cancelable)e.preventDefault()},{passive:false});
ft.addEventListener('touchend',e=>{if(!gReady||gx0===null){gx0=null;gy0=null;gLock=null;gReady=false;return}
 const g=e.changedTouches&&e.changedTouches[0];
 if(g&&gLock){
  const dx=g.clientX-gx0,dy=g.clientY-gy0;
  if(gLock==='h'){if(dx<=-SWIPE_MIN)closeFT();else if(dx>=SWIPE_MIN)openDW()}
  else{if(dy<=-SWIPE_MIN){const i=pickNext();if(i>=0)play(i)}else if(dy>=SWIPE_MIN){const i=pickPrev();if(i>=0)play(i)}}
 }
 gx0=null;gy0=null;gLock=null;gReady=false},{passive:true});
ft.addEventListener('touchcancel',()=>{gx0=null;gy0=null;gLock=null;gReady=false},{passive:true});
$('#seek').oninput=e=>{if(audio.duration)audio.currentTime=audio.duration*e.target.value/1000};
audio.ontimeupdate=()=>{const p=audio.duration?audio.currentTime/audio.duration:0;$('#seek').value=Math.round(p*1000);$('#mbar').style.width=(p*100)+'%';$('#cur').textContent=fmt(audio.currentTime);updateLyrics()};
audio.onseeked=updateLyrics;
audio.onloadedmetadata=()=>{$('#dur').textContent=fmt(audio.duration||(list[cur]&&list[cur].duration))};
audio.onended=()=>{const n=pickNext();if(n>=0){setPlaying(false);
  // 先切到下一首并立即开播（本地直接播，在线直接流播），下载只做后台缓存，不阻塞播放
  play(n);if(!(list[n]&&list[n].local))downloadOne(n,true)}
 else{setPlaying(false);tip('歌单播放完毕')}};
audio.onerror=()=>{setPlaying(false);tip('音频加载失败')};
async function downloadOne(i,bg){if(i<0||i>=list.length)return false;if(list[i]&&list[i].local)return true;
 if(!bg&&downloading)return false;
 if(!bg){downloading=true;tip('正在下载：'+(list[i].title||'')+'…')}
 try{const r=await fetch('/api/download/'+origIdx(i)+modeQS()),d=await r.json();if(!d.ok)throw new Error(d.error||'download failed');
  list[i].local=true;list[i].file=d.file;render();if(i===cur)paint(i);return true}
 catch(e){if(!bg)tip('下载失败：'+e.message);return false}finally{if(!bg)downloading=false}}
$('#dlall').onclick=async()=>{for(let i=0;i<list.length;i++){if(!list[i].local)await downloadOne(i)}tip('全部下载完成',1)};
// sleep timer: pick 30/60/120 min, countdown then pause
let timerEnd=0,timerTotal=0,timerInt=null,timerMin=0;
function fmtLeft(s){s=Math.max(0,Math.ceil(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60);return h?h+':'+String(m).padStart(2,'0')+':00':m+':'+String(s%60).padStart(2,'0')}
function renderTimer(){const btn=$('#timerBtn'),lab=$('#timerLabel');
 if(timerEnd){btn.classList.add('on');lab.textContent=fmtLeft((timerEnd-Date.now())/1000)}
 else{btn.classList.remove('on');lab.textContent=timerMin?fmtLeft(timerMin*60):'定时'}}
function stopTimer(silent){timerEnd=0;timerTotal=0;timerMin=0;if(timerInt){clearInterval(timerInt);timerInt=null}renderTimer();
 document.querySelectorAll('#timerMenu [data-ck]').forEach(x=>x.textContent=(+x.dataset.ck===timerMin)?'✓':'');
 }
function startTimer(min){timerMin=min;timerTotal=min*60;timerEnd=Date.now()+timerTotal*1000;
 if(timerInt)clearInterval(timerInt);
 timerInt=setInterval(()=>{const left=(timerEnd-Date.now())/1000;
  if(left<=0){stopTimer(true);audio.pause();setPlaying(false)}
  else renderTimer()},1000);
 renderTimer();document.querySelectorAll('#timerMenu [data-ck]').forEach(x=>x.textContent=(+x.dataset.ck===min)?'✓':'');
 tip('定时 '+fmtLeft(timerTotal)+' 后暂停',1)}
$('#timerBtn').onclick=e=>{e.stopPropagation();$('#timerMenu').classList.toggle('on')};
document.querySelectorAll('#timerMenu [data-min]').forEach(el=>el.onclick=e=>{e.stopPropagation();
 const min=+el.dataset.min;$('#timerMenu').classList.remove('on');if(!min)stopTimer();else startTimer(min)});
document.addEventListener('click',e=>{if(!e.target.closest('#timerBtn,#timerMenu'))$('#timerMenu').classList.remove('on')});
document.addEventListener('keydown',e=>{if(e.code==='Space'&&e.target.tagName!=='INPUT'){e.preventDefault();toggle()}if(e.code==='Escape'){closeFT();closeDW();$('#timerMenu').classList.remove('on')}});
async function init(){const want=readModeParam();
 try{const r=await fetch('/api/modes'),d=await r.json();modes=d.modes||[];
  // 地址里指定了存在的模式就用它，否则回到默认
  curMode=(want&&modes.some(x=>x.key===want))?want:(d.default||'list');
  if(d.version)serverVer=d.version;
 }catch(e){modes=[];curMode='list'}
 if(want&&curMode!==want)tip('没有「'+want+'」这个歌单，已回到默认',1);
 syncModeURL(curMode);
 const m=modes.find(x=>x.key===curMode);setModeTitle();
 renderPM();await loadPlaylist(true);
 startVersionWatch();
 // 带 ?mode= 直达时，直接展开播放页开始播，省一次点击
 if(want&&curMode===want&&list.length&&!ft.classList.contains('open'))openFT()}
// 歌词区尺寸变化（横竖屏、窗口缩放）后按新的可用高度重新分配行数
let _lyTimer=0;
function scheduleLyricReflow(){clearTimeout(_lyTimer);_lyTimer=setTimeout(()=>{if(lyricLines.length)renderLyrics()},120)}
if(window.ResizeObserver){const lb=$('#lyricsBox');if(lb)new ResizeObserver(()=>scheduleLyricReflow()).observe(lb)}
window.addEventListener('orientationchange',()=>setTimeout(scheduleLyricReflow,260));
window.addEventListener('resize',scheduleLyricReflow);
window.addEventListener('hashchange',()=>{const k=readModeParam();if(k&&k!==curMode)switchMode(k)});
// —— 服务端歌单更新监听 ——
// SKILL 重新生成歌曲后服务端会热重载并改变版本号，这里轮询发现变化就刷新歌单，
// 不打断当前播放：按 songKey 找回正在播的那首（还在就保留进度，不在了就顺序接着放）
let serverVer='',verWatch=null,verBusy=false;
async function pollVersion(){if(verBusy||document.hidden)return;verBusy=true;
 try{const r=await fetch('/api/version',{cache:'no-store'}),d=await r.json();
  if(d.version&&serverVer&&d.version!==serverVer)await applyUpdate(d.version);
  else if(d.version)serverVer=d.version
 }catch(e){}finally{verBusy=false}}
async function applyUpdate(ver){serverVer=ver;tip('歌单有更新，正在刷新…',1);
 const wasPlaying=cur>=0&&!audio.paused,pos=audio.currentTime||0,key=cur>=0?songKey(list[cur]):'';
 try{const r=await fetch('/api/modes',{cache:'no-store'}),dm=await r.json();
  if(dm.version)serverVer=dm.version;
  if(dm.modes&&dm.modes.length){modes=dm.modes;if($('#dw').classList.contains('on'))renderModes()}
 }catch(e){}
 let d;try{const r=await fetch('/api/playlist'+modeQS(),{cache:'no-store'});d=await r.json()}catch(e){tip('刷新失败：'+e.message);return}
 if(d.version)serverVer=d.version;
 const rem=getRemoved();
 list=(d.songs||[]).map((it,k)=>Object.assign({},it,{_idx:k})).filter(it=>rem.indexOf(songKey(it))<0);
 render();$('#cnt').textContent=list.length;
 const ni=key?list.findIndex(it=>songKey(it)===key):-1;
 if(ni>=0){cur=ni;paint(ni);
  if(pos>0){try{audio.currentTime=pos}catch(e){}}
  if(wasPlaying)audio.play().then(()=>setPlaying(true)).catch(()=>{})}
 else if(cur>=0){
  // 正在播的那首被删了：原位置接上新歌单里的下一首；没在播就把播放器复位
  if(wasPlaying&&list.length){const n=Math.min(cur,list.length-1);cur=n;play(n)}
  else if(!list.length){cur=-1;resetPlayerUI()}
  else{cur=Math.min(cur,list.length-1);paint(cur)}
 }else if(list.length)paint(0);else resetPlayerUI();
 tip('歌单已更新',1)}
function startVersionWatch(){if(verWatch)clearInterval(verWatch);
 verWatch=setInterval(pollVersion,15000);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollVersion()});
}
init();
</script></body></html>"""


def _video_id(source):
    """Extract a YouTube video id from a source URL."""
    if not source:
        return None
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/vi/)([A-Za-z0-9_-]{11})", source)
    return m.group(1) if m else None


def fetch_cover(entry):
    """Fetch a song's cover image bytes (JPEG), cached. Returns None on failure."""
    vid = _video_id(entry.get("source", ""))
    if not vid:
        return None
    with _cover_lock:
        hit = _cover_cache.get(vid)
        if hit is not None:
            return hit
    data = None
    for kind in ("hqdefault", "mqdefault"):
        url = "https://i.ytimg.com/vi/%s/%s.jpg" % (vid, kind)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as r:
                data = r.read()
            if data and len(data) > 2000:
                break
            data = None
        except Exception:
            data = None
    with _cover_lock:
        _cover_cache[vid] = data
    return data


class PlayHandler(BaseHTTPRequestHandler):
    # 所有运行时状态放共享 store，后台监听到歌单文件变化时原子替换，
    # 实现「SKILL 重新生成 JSON -> 服务端热重载 -> 前端自动刷新」。
    store = {
        "playlist": None,
        "playlists": {},        # mode key -> playlist dict
        "mode_meta": [],        # [{key,name,icon,desc}, ...]
        "default_mode": "list",
        "site_config": {"site_name": "我的音乐", "public_base_url": ""},
        "version": "0",         # 歌单文件指纹，变了说明歌曲有更新
    }

    @property
    def playlists(self):
        return self.store["playlists"]

    @property
    def mode_meta(self):
        return self.store["mode_meta"]

    @property
    def default_mode(self):
        return self.store["default_mode"]

    @property
    def site_config(self):
        return self.store["site_config"]

    def _pl(self, mode):
        """Resolve a playlist for the given mode key (fallback to default/single)."""
        pls = self.store["playlists"]
        if mode and mode in pls:
            return pls[mode]
        if self.store["default_mode"] in pls:
            return pls[self.store["default_mode"]]
        return self.store["playlist"]

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, rel, music_dir):
        path = os.path.abspath(os.path.join(music_dir, rel))
        if not path.startswith(os.path.abspath(music_dir)) or not os.path.isfile(path):
            self.send_error(404)
            return
        ctype = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac",
                 ".wav": "audio/wav", ".ogg": "audio/ogg"}.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
        size = os.path.getsize(path)
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d+)-(\d*)", rng) if rng.startswith("bytes=") else None
        if m:
            start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1); length = max(0, end - start + 1)
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start); self.wfile.write(f.read(length))
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def _relay_stream(self, source):
        """Server-side relay: fetch audio from YouTube with THIS host's egress
        IP (the IP the direct URL is bound to), then stream bytes to the client.
        Clients on any network can play because they never touch YouTube.
        Ranges are passed through so players can seek."""
        rng = self.headers.get("Range", "")
        for attempt in range(2):
            try:
                url = _resolve_stream(source)
                if attempt == 1:
                    with _cache_lock:
                        _stream_cache.pop(source, None)
                    url = _resolve_stream(source)
                headers = {"User-Agent": "Mozilla/5.0"}
                if rng:
                    headers["Range"] = rng
                req = urllib.request.Request(url, headers=headers)
                resp = urllib.request.urlopen(req, timeout=60)
            except urllib.error.HTTPError as ex:
                if ex.code in (403, 410, 404) and attempt == 0:
                    with _cache_lock:
                        _stream_cache.pop(source, None)
                    continue
                self._json({"error": f"upstream {ex.code}"}, 502)
                return
            except Exception as ex:
                self._json({"error": str(ex)}, 502)
                return
            ctype = resp.headers.get("Content-Type", "audio/mp4")
            length = resp.headers.get("Content-Length")
            crange = resp.headers.get("Content-Range")
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            if length:
                self.send_header("Content-Length", length)
            if crange:
                self.send_header("Content-Range", crange)
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            try:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                resp.close()
            return
        self._json({"error": "stream unavailable"}, 502)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        mode = (qs.get("mode") or [None])[0]
        pl = self._pl(mode)
        music_dir = pl["music_dir"]
        if path in ("/", "/index.html"):
            html = PLAYER_HTML
            name = (self.site_config.get("site_name") or "").strip()
            if name and name != "我的音乐":
                html = (html.replace("<title>我的音乐</title>", f"<title>{name}</title>")
                            .replace('content="我的音乐">', f'content="{name}">'))
            data = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        if path in ("/apple-touch-icon.png", "/favicon.ico"):
            icon = os.path.join(self._pl(None)["music_dir"], "apple-touch-icon.png")
            if os.path.isfile(icon):
                data = open(icon, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data); return
            self.send_error(404); return
        if path == "/api/modes":
            modes = []
            for md in self.mode_meta:
                p = self.playlists.get(md["key"])
                modes.append({
                    "key": md["key"], "name": md.get("name", md["key"]),
                    "icon": md.get("icon", "♫"), "desc": md.get("desc", ""),
                    "count": len(p["songs"]) if p else 0,
                })
            self._json({"default": self.default_mode, "modes": modes,
                        "version": self.store.get("version", "0")}); return
        if path == "/api/config":
            self._json({"site_name": self.site_config.get("site_name", "我的音乐"),
                        "public_base_url": self.site_config.get("public_base_url", ""),
                        "version": self.store.get("version", "0")}); return
        if path == "/api/version":
            # 轻量轮询接口：歌单文件变了版本号就变，前端据此刷新
            self._json({"version": self.store.get("version", "0")}); return
        if path == "/api/playlist":
            self._json({"songs": pl["songs"], "mode": mode or self.default_mode,
                        "version": self.store.get("version", "0")}); return
        m = re.fullmatch(r"/api/lyrics/(\d+)", path)
        if m:
            idx = int(m.group(1))
            if idx >= len(pl["songs"]):
                self._json({"ok": False, "error": "bad index"}, 404); return
            self._json(lookup_lyrics(pl["songs"][idx]))
            return
        m = re.fullmatch(r"/api/cover/(\d+)", path)
        if m:
            idx = int(m.group(1))
            if idx >= len(pl["songs"]):
                self.send_error(404); return
            data = fetch_cover(pl["songs"][idx])
            if not data:
                self.send_error(404); return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=604800")
            self.end_headers(); self.wfile.write(data); return
        m = re.fullmatch(r"/stream/(\d+)", path)
        if m:
            idx = int(m.group(1))
            if idx >= len(pl["songs"]):
                self.send_error(404); return
            self._relay_stream(pl["songs"][idx]["source"])
            return
        m = re.fullmatch(r"/api/download/(\d+)", path)
        if m:
            idx = int(m.group(1))
            if idx >= len(pl["songs"]):
                self._json({"ok": False, "error": "bad index"}, 404); return
            with _download_lock:
                try:
                    actual = _download_entry(pl["songs"][idx], music_dir)
                    pl["songs"][idx]["local"] = True
                    pl["songs"][idx]["file"] = actual
                    if pl.get("_path"):
                        json.dump(pl, open(pl["_path"], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    self._json({"ok": True, "file": actual, "mode": mode or self.default_mode})
                except Exception as ex:
                    self._json({"ok": False, "error": str(ex)}, 500)
            return
        if path.startswith("/music/"):
            self._send_file(path[len("/music/"):], music_dir); return
        self.send_error(404)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), file=sys.stderr)


def _load_playlist(path):
    path = os.path.abspath(path)
    pl = json.load(open(path, encoding="utf-8"))
    # 容器内用环境变量统一指定音乐数据目录，覆盖 JSON 里的宿主机绝对路径；
    # 未设置时完全沿用 JSON 原值，保持向后兼容。
    music_dir = os.environ.get("MUSIC_DIR") or pl.get("music_dir")
    pl["music_dir"] = os.path.abspath(music_dir)
    pl["_path"] = path
    os.makedirs(pl["music_dir"], exist_ok=True)
    # mark songs already present locally
    for e in pl["songs"]:
        if e.get("file") and os.path.isfile(os.path.join(pl["music_dir"], e["file"])):
            e["local"] = True
    return pl


# 站点配置：数据目录下的 config.json，可用环境变量覆盖
DEFAULT_SITE = {"site_name": "我的音乐", "public_base_url": ""}


def _load_site_config(*dirs):
    """读 config.json（site_name / public_base_url），PUBLIC_BASE_URL 环境变量优先级最高。"""
    cfg = dict(DEFAULT_SITE)
    for d in dirs:
        if not d:
            continue
        path = os.path.join(os.path.abspath(d), "config.json")
        if not os.path.isfile(path):
            continue
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception as ex:
            print(f"config.json 读取失败：{ex}", file=sys.stderr)
            break
        for k in ("site_name", "public_base_url"):
            if data.get(k):
                cfg[k] = str(data[k]).strip().rstrip("/")
        break
    env = os.environ.get("PUBLIC_BASE_URL")
    if env:
        cfg["public_base_url"] = env.strip().rstrip("/")
    env_name = os.environ.get("SITE_NAME")
    if env_name:
        cfg["site_name"] = env_name.strip()
    return cfg


def _load_all(args):
    """按 --modes 或单个歌单载入全部模式，供 serve / m3u8 复用。"""
    playlists, mode_meta, default_mode = {}, [], "list"
    watch = []
    if getattr(args, "modes", None):
        cfg_path = os.path.abspath(args.modes)
        watch.append(cfg_path)
        cfg = json.load(open(cfg_path, encoding="utf-8"))
        base = os.path.dirname(cfg_path)
        default_mode = cfg.get("default") or "list"
        for md in cfg["modes"]:
            pl_path = os.path.join(base, md["file"])
            watch.append(os.path.abspath(pl_path))
            pl = _load_playlist(pl_path)
            playlists[md["key"]] = pl
            mode_meta.append({k: md.get(k, "") for k in ("key", "name", "icon", "desc")})
        first = playlists.get(default_mode) or next(iter(playlists.values()))
    else:
        first = _load_playlist(args.playlist)
        watch.append(os.path.abspath(args.playlist))
        playlists[default_mode] = first
        mode_meta = [{"key": default_mode, "name": "90经典", "icon": "♫", "desc": ""}]
        base = os.path.dirname(os.path.abspath(args.playlist))
    return {"playlists": playlists, "mode_meta": mode_meta, "default_mode": default_mode,
            "first": first, "base_dir": base, "watch_files": watch}


def _fingerprint(paths):
    """根据歌单文件的 大小+修改时间 + 歌曲条数 算一个版本号，文件变了版本号就变。"""
    import hashlib

    h = hashlib.sha1()
    for p in sorted(paths):
        try:
            st = os.stat(p)
            h.update(f"{p}:{st.st_size}:{int(st.st_mtime)}".encode("utf-8"))
        except OSError:
            h.update(f"{p}:missing".encode("utf-8"))
    return h.hexdigest()[:12]


def _build_store(args):
    """载入全部状态并打包成 PlayHandler.store 需要的字典（含版本号）。"""
    st = _load_all(args)
    site = _load_site_config(st["base_dir"], st["first"]["music_dir"])
    watch = st["watch_files"]
    songs = _song_file_paths(st["first"])
    return {
        "playlist": st["first"],
        "playlists": st["playlists"],
        "mode_meta": st["mode_meta"],
        "default_mode": st["default_mode"],
        "site_config": site,
        # 版本号同时覆盖「模式配置/歌单文件」和「歌曲 JSON」，任何一处变都换版本
        "version": _fingerprint(watch + songs),
        "songs_version": _fingerprint(songs),
        "watch_files": watch,
    }


def _song_file_paths(playlist):
    """歌单里每首歌的 JSON 文件（加歌通常是在这些文件里追加条目）。"""
    paths = []
    for it in (playlist or {}).get("songs", []):
        f = it.get("_file") or it.get("file")
        if f:
            paths.append(f)
    return paths


def _watch_and_reload(args, poll=3.0):
    """后台线程：歌单/歌曲文件一变就重新载入，原子替换 PlayHandler.store。

    SKILL 重新生成/更新歌曲后不用重启服务：这里会热重载，版本号随之改变，
    前端轮询到新版本就刷新歌单，正在播的那首按 key 续上。
    """
    cur = PlayHandler.store
    while True:
        time.sleep(poll)
        try:
            # 模式配置 / 歌单文件 / 歌曲 JSON 的 大小+修改时间
            ver = _fingerprint((cur.get("watch_files") or []) + _song_file_paths(cur.get("playlist")))
            if ver == cur.get("version"):
                continue
            fresh = _build_store(args)          # 可能读到写一半的 JSON，失败就下一轮再试
            PlayHandler.store = fresh           # 引用整体替换，读请求天然看到新旧之一，不会读到半成品
            cur = fresh
            n = sum(len(p["songs"]) for p in fresh["playlists"].values())
            print(f"==> 歌单已更新，热重载 {len(fresh['playlists'])} 个模式 / {n} 首，版本 {fresh['version']}")
        except Exception as ex:
            # 典型是 SKILL 正在写文件、JSON 还没写完；不动旧状态，下一轮再拾取
            print(f"（歌单热重载暂缓：{ex}）", file=sys.stderr)


def cmd_serve(args):
    PlayHandler.store = _build_store(args)
    st = PlayHandler.store
    playlists, mode_meta = st["playlists"], st["mode_meta"]
    default_mode, first = st["default_mode"], st["playlist"]
    site = st["site_config"]
    threading.Thread(target=_watch_and_reload, args=(args,), daemon=True).start()
    handler = PlayHandler
    srv = ThreadingHTTPServer((args.host, args.port), handler)
    shown = args.host if args.host != "0.0.0.0" else "本机IP"
    print(f"在线歌单播放器已启动: http://{shown}:{args.port}/")
    if site.get("public_base_url"):
        print(f"对外地址: {site['public_base_url']}")
    print(f"{len(mode_meta)} 个模式 · 默认「{default_mode}」{len(first['songs'])} 首 · 在线流播放，播完自动下载下一首")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


def cmd_m3u8(args):
    """导出 m3u8：绝对地址优先用 config.json / PUBLIC_BASE_URL 里的域名。"""
    st = _load_all(args)
    site = _load_site_config(st["base_dir"], st["first"]["music_dir"])
    base = (site.get("public_base_url") or f"http://{args.host}:{args.port}").rstrip("/")
    keys = [args.mode] if args.mode else [st["default_mode"]]
    lines = ["#EXTM3U"]
    count = 0
    for key in keys:
        pl = st["playlists"].get(key)
        if not pl:
            print(f"未知模式：{key}", file=sys.stderr)
            continue
        for i, it in enumerate(pl["songs"]):
            if it.get("local") and it.get("file"):
                url = f"{base}/music/{quote(it['file'])}"
            else:
                url = f"{base}/stream/{i}?mode={key}"
            who = f"{it.get('artist')} - " if it.get("artist") else ""
            dur = int(it.get("duration") or -1)
            lines.append(f"#EXTINF:{dur},{who}{it.get('title', '')}")
            lines.append(url)
            count += 1
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"已写出 {count} 首 -> {out}（地址前缀 {base}）")



def build_parser():
    ap = argparse.ArgumentParser(description="online playlist (stream now, lazy download)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build", help="从歌单生成在线歌单 JSON（不下载音频）")
    p.add_argument("listfile", help="每行「歌手 - 歌名」或 URL")
    p.add_argument("--out", default="playlist.json")
    p.add_argument("--music-dir", default="music")
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("serve", help="启动在线播放器")
    p.add_argument("playlist", nargs="?", default=None, help="单个歌单 JSON（或用 --modes 指定多模式）")
    p.add_argument("--modes", default=None, help="模式配置 modes.json")
    p.add_argument("--port", type=int, default=8902)
    p.add_argument("--host", default="0.0.0.0")
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("m3u8", help="导出 m3u8 播放列表（绝对地址用 config.json 里的域名）")
    p.add_argument("playlist", nargs="?", default=None, help="单个歌单 JSON（或用 --modes 指定多模式）")
    p.add_argument("--modes", default=None, help="模式配置 modes.json")
    p.add_argument("--mode", default=None, help="只导出某个模式，默认导出默认模式")
    p.add_argument("--out", default="playlist.m3u8")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8902)
    p.set_defaults(func=cmd_m3u8)
    return ap


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.func(args)
