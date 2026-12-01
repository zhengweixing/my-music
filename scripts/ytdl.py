#!/usr/bin/env python3
"""yt-dlp toolkit: download audio/video, search, metadata, local music library, HTTP serve.

All commands shell out to the `yt-dlp` binary so behaviour always matches the
installed version. `check` reports the environment. `serve` exposes a folder as
http://HOST:PORT/music/<url-encoded-name> so a Xiaomi speaker (xiaomusic style)
or a browser can pull the files directly.

Only Python stdlib is required here. yt-dlp and ffmpeg are external binaries.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import unquote, quote

SEARCH_PREFIX = {
    "yt": "ytsearch",
    "youtube": "ytsearch",
    "ytmusic": "ytmsearch",
    "bili": "ytsearch",   # B站按关键词搜索无等价前缀，请用完整 URL
    "bilibili": "ytsearch",
}


def run(cmd, capture=False, check=True):
    """Run a command list; print it first so the operator sees the exact call."""
    print("+ " + " ".join(_q(c) for c in cmd), file=sys.stderr)
    if capture:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if check and p.returncode != 0:
            print(p.stderr, file=sys.stderr)
            sys.exit(p.returncode)
        return p
    return subprocess.run(cmd, check=check)


def _q(s):
    return s if re.fullmatch(r"[A-Za-z0-9_./:=@-]+", s) else "'" + str(s).replace("'", "'\\''") + "'"


def ytdlp_bin():
    return shutil.which("yt-dlp") or "yt-dlp"


def find_ffmpeg():
    """Locate ffmpeg without relying on PATH: PATH -> imageio-ffmpeg -> known symlink."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    # pip 安装的 imageio-ffmpeg 自带静态二进制，brew 在受限环境常被沙箱拦
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    # 工作区里做过的软链
    candidates = [
        os.path.expanduser("~/MyProject/Workbuddy AI/Claw/.bin/ffmpeg"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def ffmpeg_flags():
    """yt-dlp needs --ffmpeg-location to know where ffmpeg lives for -x / merging."""
    ff = find_ffmpeg()
    return ["--ffmpeg-location", ff] if ff else []


def add_common(p):
    p.add_argument("--cookies", help="Netscape cookies.txt 文件；登录才能看的内容需要它")
    p.add_argument("--cookies-from-browser", help="直接从浏览器读 cookie，如 chrome / safari / edge")
    p.add_argument("--proxy", help="代理，如 http://127.0.0.1:7890")
    p.add_argument("--no-playlist", action="store_true", help="只取单个视频，不拉整个列表")
    p.add_argument("--extra", default="", help="额外原样透传的 yt-dlp 参数（字符串）")


def common_flags(args):
    flags = []
    if getattr(args, "cookies", None):
        flags += ["--cookies", args.cookies]
    if getattr(args, "cookies_from_browser", None):
        flags += ["--cookies-from-browser", args.cookies_from_browser]
    if getattr(args, "proxy", None):
        flags += ["--proxy", args.proxy]
    if getattr(args, "no_playlist", False):
        flags.append("--no-playlist")
    extra = getattr(args, "extra", "")
    if extra:
        flags += extra.split()
    return flags


def resolve_target(target, search_source):
    """If --search is given, turn a keyword into a yt-dlp search URL."""
    if not search_source:
        return target
    # yt-dlp only offers keyword-search prefixes for YouTube / YouTube Music.
    # B站没有等价的 ytsearch 前缀，贴关键词时退回 ytsearch，B站请用完整 URL。
    prefix = SEARCH_PREFIX.get(search_source.lower(), "ytsearch")
    if not prefix.endswith("search"):
        prefix = "ytsearch"
    return prefix + "1:" + target


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_check(args):
    print("== 环境检查 ==")
    ytdlp = shutil.which("yt-dlp")
    ffmpeg = find_ffmpeg()
    print(f"yt-dlp : {ytdlp or '未安装'}")
    print(f"ffmpeg : {ffmpeg or '未安装'}")
    print(f"python : {sys.version.split()[0]}")
    if ytdlp:
        p = run([ytdlp, "--version"], capture=True, check=False)
        print(f"yt-dlp 版本: {p.stdout.strip() or p.stderr.strip()}")
    missing = [n for n, v in (("yt-dlp", ytdlp), ("ffmpeg", ffmpeg)) if not v]
    if missing:
        print("\n缺少: " + ", ".join(missing))
        print("安装方法见 references/options.md 的「安装」一节。")
        sys.exit(1)
    print("\n全部就绪。")


def cmd_search(args):
    prefix = SEARCH_PREFIX.get(args.source.lower(), "ytsearch")
    query = prefix + str(args.limit) + ":" + args.query
    cmd = [ytdlp_bin(), "--flat-playlist", "--skip-download", "--dump-single-json"]
    cmd += common_flags(args)
    cmd += ["--playlist-end", str(args.limit), query]
    p = run(cmd, capture=True)
    try:
        data = json.loads(p.stdout)
    except Exception:
        print("解析失败，原始输出:\n" + p.stdout[:2000], file=sys.stderr)
        sys.exit(1)
    entries = data.get("entries") or []
    rows = []
    for e in entries[: args.limit]:
        rows.append({
            "id": e.get("id"),
            "title": e.get("title"),
            "channel": e.get("channel") or e.get("uploader"),
            "duration": e.get("duration"),
            "url": e.get("url") or e.get("webpage_url"),
        })
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for i, r in enumerate(rows, 1):
            dur = f"{r['duration']}s" if r.get("duration") else "-"
            print(f"{i}. {r['title']}  [{r.get('channel') or '-'}]  {dur}")
            print(f"   {r['url']}")


def cmd_audio(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    target = resolve_target(args.target, args.search)
    tmpl = args.name or "%(title)s.%(ext)s"
    cmd = [
        ytdlp_bin(), "-x", "--audio-format", args.format,
        "--audio-quality", str(args.quality),
        "-o", os.path.join(out, tmpl),
    ]
    cmd += ffmpeg_flags()
    cmd += common_flags(args)
    if args.archive:
        cmd += ["--download-archive", os.path.join(out, ".downloaded.txt")]
    if args.embed_thumb:
        cmd.append("--embed-thumbnail")
    cmd.append(target)
    run(cmd)


def cmd_video(args):
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    target = resolve_target(args.target, args.search)
    fmt = args.format or "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    cmd = [ytdlp_bin(), "-f", fmt, "--merge-output-format", "mp4",
           "-o", os.path.join(out, args.name or "%(title)s.%(ext)s")]
    cmd += ffmpeg_flags()
    cmd += common_flags(args)
    if args.subs:
        cmd += ["--write-subs", "--sub-langs", args.subs]
    cmd.append(target)
    run(cmd)


def cmd_info(args):
    cmd = [ytdlp_bin(), "--dump-single-json", "--skip-download"]
    cmd += common_flags(args)
    cmd.append(args.url)
    p = run(cmd, capture=True)
    try:
        data = json.loads(p.stdout)
    except Exception:
        print(p.stdout[:2000], file=sys.stderr)
        sys.exit(1)
    keep = {k: data.get(k) for k in (
        "id", "title", "channel", "uploader", "duration", "webpage_url",
        "thumbnail", "description", "release_date", "categories")}
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(keep, ensure_ascii=False, indent=2))
        fmts = data.get("formats") or []
        audios = [f for f in fmts if f.get("vcodec") == "none"]
        if audios:
            print("\n可用纯音频格式（format_id / ext / abr）:")
            for f in audios[-8:]:
                print(f"  {f.get('format_id'):>6}  {f.get('ext'):<5}  {f.get('abr')}")


def _read_tags(path):
    """Return (title, artist) using mutagen -> ffprobe -> filename fallback."""
    title = artist = None
    try:
        from mutagen import File as MFile
        mf = MFile(path)
        if mf and mf.tags:
            title = (mf.tags.get("title") or [None])[0]
            artist = (mf.tags.get("artist") or [None])[0]
    except Exception:
        pass
    if not title and shutil.which("ffprobe"):
        try:
            p = subprocess.run(
                ["ffprobe", "-v", "quiet", "-show_entries",
                 "format_tags=title,artist", "-of", "json", path],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            tags = json.loads(p.stdout).get("format", {}).get("tags", {})
            title = title or tags.get("title")
            artist = artist or tags.get("artist")
        except Exception:
            pass
    if not title:
        base = os.path.splitext(os.path.basename(path))[0]
        parts = re.split(r"\s+-\s+", base, maxsplit=1)
        if len(parts) == 2:
            artist, title = parts[0], parts[1]
        else:
            title = base
    return title or os.path.basename(path), artist or ""


def cmd_library(args):
    exts = tuple(e.strip().lower() for e in args.ext.split(","))
    root = os.path.abspath(args.dir)
    items = []
    for dirpath, _, files in os.walk(root):
        for fn in files:
            if fn.lower().endswith(exts):
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root)
                title, artist = _read_tags(full)
                items.append({
                    "title": title,
                    "artist": artist,
                    "file": rel.replace(os.sep, "/"),
                    "url": "/music/" + quote(rel.replace(os.sep, "/")),
                    "size": os.path.getsize(full),
                })
    items.sort(key=lambda x: (x.get("artist", ""), x.get("title", "")))
    out = args.out or os.path.join(root, "library.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"count": len(items), "items": items}, f, ensure_ascii=False, indent=2)
    print(f"已索引 {len(items)} 首 -> {out}")
    if args.print:
        for it in items:
            who = f" - {it['artist']}" if it["artist"] else ""
            print(f"  {it['title']}{who}  -> {it['url']}")


class MusicHandler(SimpleHTTPRequestHandler):
    root = "."
    with_listing = True

    def _send_file(self, rel):
        path = os.path.abspath(os.path.join(self.root, rel))
        if not path.startswith(os.path.abspath(self.root)):
            self.send_error(403)
            return
        if not os.path.isfile(path):
            self.send_error(404)
            return
        ctype = {
            ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac",
            ".wav": "audio/wav", ".ogg": "audio/ogg", ".jpg": "image/jpeg",
            ".png": "image/png", ".json": "application/json",
        }.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
        size = os.path.getsize(path)
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d+)-(\d*)", rng) if rng.startswith("bytes=") else None
        if m:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1)
            length = max(0, end - start + 1)
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                self.wfile.write(f.read(length))
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def do_GET(self):
        path = unquote(self.path.split("?", 1)[0])
        if path == "/" or path == "/index.html":
            self._send_index()
            return
        if path.startswith("/music/"):
            self._send_file(path[len("/music/"):])
            return
        self._send_file(path.lstrip("/"))

    def _send_index(self):
        lib = os.path.join(self.root, "library.json")
        rows = ""
        if os.path.isfile(lib):
            try:
                data = json.load(open(lib, encoding="utf-8"))
                for it in data.get("items", []):
                    who = f" — {it['artist']}" if it.get("artist") else ""
                    rows += (f'<li><a href="{it["url"]}">{it["title"]}{who}</a></li>')
            except Exception:
                pass
        body = f"""<!doctype html><meta charset="utf-8"><title>Music Library</title>
<style>body{{font-family:-apple-system;max-width:760px;margin:40px auto;padding:0 20px}}
li{{margin:6px 0}}a{{color:#0034c6;text-decoration:none}}audio{{width:100%}}</style>
<h1>本地音乐库</h1><audio controls></audio><ul>{rows or '<li>库中暂无歌曲，先运行 library 命令建立索引</li>'}</ul>
<script>document.querySelectorAll('a').forEach(a=>a.onclick=e=>{{e.preventDefault();
document.querySelector('audio').src=a.href;document.querySelector('audio').play()}})</script>"""
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), file=sys.stderr)


def cmd_serve(args):
    root = os.path.abspath(args.dir)
    handler = type("BoundMusicHandler", (MusicHandler,), {"root": root})
    srv = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host if args.host != '0.0.0.0' else '本机IP'}:{args.port}/"
    print(f"音乐库已启动: {url}")
    print(f"歌曲 URL 形如: {url}music/<文件名（URL 编码）>")
    print("小爱音箱场景：把hostname填成音箱能访问到的本机局域网地址，不要用localhost。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


def build_parser():
    ap = argparse.ArgumentParser(description="yt-dlp toolkit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="检查 yt-dlp / ffmpeg 环境").set_defaults(func=cmd_check)

    p = sub.add_parser("search", help="只搜索不下载，列出结果")
    p.add_argument("query")
    p.add_argument("--source", default="yt", help="yt / ytmusic / bili")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--json", action="store_true")
    add_common(p)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("audio", help="下载并提取音频为 mp3（本地音乐库主力命令）")
    p.add_argument("target", help="视频 URL，或配合 --search 的关键词")
    p.add_argument("--search", help="把 target 当关键词搜索取第一条，值如 yt / ytmusic / bili")
    p.add_argument("--out", default="music")
    p.add_argument("--format", default="mp3", help="输出音频格式 mp3/m4a/flac/wav")
    p.add_argument("--quality", default="0", help="0 最佳，9 最差；或写比特率如 192K")
    p.add_argument("--name", help="输出模板，默认 %%(title)s.%%(ext)s")
    p.add_argument("--archive", action="store_true", help="记住已下载项，重复运行不重下")
    p.add_argument("--embed-thumb", action="store_true", help="把封面写进音频文件")
    add_common(p)
    p.set_defaults(func=cmd_audio)

    p = sub.add_parser("video", help="下载视频并合并为 mp4")
    p.add_argument("target")
    p.add_argument("--search")
    p.add_argument("--out", default="video")
    p.add_argument("--format", help="yt-dlp -f 格式表达式")
    p.add_argument("--name")
    p.add_argument("--subs", help="下载字幕并指定语言，如 zh-Hans")
    add_common(p)
    p.set_defaults(func=cmd_video)

    p = sub.add_parser("info", help="读取元数据与可用音频格式，不下载")
    p.add_argument("url")
    p.add_argument("--json", action="store_true", help="输出完整 JSON")
    add_common(p)
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("library", help="扫描音频目录建立 library.json 索引")
    p.add_argument("dir")
    p.add_argument("--out", help="索引输出路径，默认 <dir>/library.json")
    p.add_argument("--ext", default="mp3,m4a,flac,wav,ogg")
    p.add_argument("--print", action="store_true")
    p.set_defaults(func=cmd_library)

    p = sub.add_parser("serve", help="把音乐目录作为 HTTP 服务暴露，供音箱/浏览器拉取")
    p.add_argument("dir")
    p.add_argument("--port", type=int, default=8901)
    p.add_argument("--host", default="0.0.0.0")
    p.set_defaults(func=cmd_serve)

    return ap


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.func(args)
