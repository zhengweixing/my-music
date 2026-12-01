#!/usr/bin/env python3
"""my-music 桌面客户端（pywebview）。

服务端跑在 Docker 里，客户端只是一个原生窗口，把网页播放器装进来：
不用开浏览器、没有地址栏，双击就是 App。

用法：
    my-music                                # 连内置默认地址
    my-music --url http://192.168.5.3:8902  # 连局域网 / 其它服务器
    my-music --check                        # 只探测服务，不开窗口
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

APP_NAME = "my-music"
APP_TITLE = "我的音乐"
FALLBACK_URL = "http://music.uzyiot.com:10893"
PROBE_TIMEOUT = 5.0


# ---------------------------------------------------------------- 默认地址

def baked_default_url() -> str:
    """构建时写入的默认地址（build.py 生成 _buildinfo.py），否则用内置值。"""
    try:
        from _buildinfo import DEFAULT_URL  # type: ignore

        if DEFAULT_URL:
            return DEFAULT_URL.rstrip("/")
    except Exception:
        pass
    return FALLBACK_URL.rstrip("/")


# ---------------------------------------------------------------- 配置读写

def config_dir() -> str:
    if sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_NAME)


def portable_config_path() -> str:
    """可执行文件旁边的 client.json —— 存在就以它为准（便携模式）。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        if sys.platform == "darwin" and base.endswith("MacOS"):
            base = os.path.dirname(os.path.dirname(base))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "client.json")


def user_config_path() -> str:
    return os.path.join(config_dir(), "client.json")


def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_config() -> dict:
    cfg = {}
    for path in (user_config_path(), portable_config_path()):
        cfg.update(_read_json(path))
    return cfg


def save_config(patch: dict) -> None:
    # 便携模式（exe 旁边有 client.json）就写回那里，否则写用户配置目录
    path = portable_config_path() if os.path.isfile(portable_config_path()) else user_config_path()
    cfg = _read_json(path)
    cfg.update(patch)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")


# ---------------------------------------------------------------- 地址处理

def normalize_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    return url.rstrip("/")


def resolve_url(cli_url: str | None) -> str:
    if cli_url:
        return normalize_url(cli_url)
    env = os.environ.get("MUSIC_URL")
    if env:
        return normalize_url(env)
    cfg = load_config()
    if cfg.get("url"):
        return normalize_url(str(cfg["url"]))
    return baked_default_url()


def probe(url: str, timeout: float = PROBE_TIMEOUT) -> tuple[bool, dict | str]:
    """探一下服务端 /api/config，用来决定是进播放器还是进错误页。"""
    try:
        req = urllib.request.Request(url + "/api/config", headers={"User-Agent": "my-music-client"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(65536)
            try:
                info = json.loads(raw.decode("utf-8"))
            except Exception:
                info = {}
            return True, info if isinstance(info, dict) else {}
    except urllib.error.HTTPError as e:
        return False, f"服务端返回 HTTP {e.code}（地址通了，但 /api/config 不可用）"
    except urllib.error.URLError as e:
        return False, f"连不上服务端：{e.reason}"
    except Exception as e:  # 超时、DNS、TLS……
        return False, f"连不上服务端：{e}"


# ---------------------------------------------------------------- 页面

THEME = """
:root{--bg:#08080a;--fg:#f2f3f5;--dim:#8b8f98;--line:#23252b;
--mint:#00e0a4;--violet:#7b6cff}
*{box-sizing:border-box}
html,body{margin:0;height:100%}
body{background:radial-gradient(120% 80% at 50% 0%,#141420 0%,var(--bg) 60%);
color:var(--fg);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",
"Microsoft YaHei",system-ui,sans-serif;display:flex;align-items:center;
justify-content:center;padding:28px;-webkit-user-select:none;user-select:none}
.card{width:100%;max-width:360px;text-align:center}
.disc{width:74px;height:74px;margin:0 auto 20px;border-radius:50%;
background:radial-gradient(circle at 50% 50%,#7b6cff 0 18%,#0b0b10 19% 100%);
box-shadow:0 0 0 1px #23252b,0 14px 40px rgba(0,0,0,.6);
position:relative;animation:spin 6s linear infinite}
.disc:after{content:"";position:absolute;inset:0;border-radius:50%;
background:repeating-radial-gradient(circle at 50% 50%,rgba(255,255,255,.05) 0 1px,transparent 1px 4px)}
@keyframes spin{to{transform:rotate(360deg)}}
h1{font-size:17px;margin:0 0 6px;font-weight:600}
p{margin:0 0 6px;color:var(--dim);font-size:13px;word-break:break-all}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;
color:#c9ccd4;background:#15161b;border:1px solid var(--line);border-radius:6px;
padding:1px 6px;display:inline-block;margin-top:2px}
.err{color:#ff8f8f;font-size:12px;margin:14px 0 20px}
.row{display:flex;gap:8px;margin-top:18px}
button{flex:1;height:40px;border-radius:10px;border:1px solid var(--line);
background:#15161b;color:var(--fg);font-size:14px;font-family:inherit;cursor:pointer;
transition:transform .12s,border-color .2s}
button:hover{border-color:#3a3d47}
button:active{transform:scale(.97)}
button.primary{background:linear-gradient(135deg,var(--mint),var(--violet));
border:0;color:#08080a;font-weight:600}
input{width:100%;height:42px;margin-top:16px;padding:0 12px;border-radius:10px;
border:1px solid var(--line);background:#0f1014;color:var(--fg);font-size:14px;
font-family:inherit;outline:none;-webkit-user-select:text;user-select:text}
input:focus{border-color:var(--violet)}
.hint{font-size:12px;color:var(--dim);margin-top:10px;text-align:left}
.ok{color:var(--mint);font-size:12px;margin-top:10px;min-height:18px}
"""

ERROR_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{title}</title><style>{theme}</style></head><body><div class="card">
<div class="disc"></div>
<h1>连不上音乐服务</h1>
<p>当前地址</p><code>{url}</code>
<div class="err">{reason}</div>
<p class="hint">服务端在 Docker 里跑着吗？局域网内换 <code>http://&lt;本机IP&gt;:8902</code> 试试。</p>
<div class="row"><button class="primary" onclick="retry()">重试</button>
<button onclick="pywebview.api.settings()">改地址</button></div>
</div><script>
function retry(){{pywebview.api.retry()}}
</script></body></html>"""

SETTINGS_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>服务器地址</title><style>{theme}</style></head><body><div class="card">
<h1>服务器地址</h1>
<p class="hint">填服务端地址，例如 http://192.168.5.3:8902</p>
<input id="u" value="{url}" placeholder="http://music.uzyiot.com:10893" spellcheck="false">
<div class="ok" id="msg"></div>
<div class="row"><button class="primary" onclick="save()">保存并连接</button>
<button onclick="pywebview.api.close()">取消</button></div>
</div><script>
var busy=false;
function save(){{
  if(busy)return; busy=true;
  var m=document.getElementById('msg'); m.textContent='连接中…'; m.className='ok';
  pywebview.api.save(document.getElementById('u').value).then(function(r){{
    busy=false;
    if(r.ok){{m.textContent='已连接，正在打开…';}}
    else{{m.className='err'; m.textContent=r.error;}}
  }});
}}
document.getElementById('u').addEventListener('keydown',function(e){{if(e.key==='Enter')save()}});
window.addEventListener('pywebviewready',function(){{document.getElementById('u').focus()}});
</script></body></html>"""


class Client:
    def __init__(self, url: str, debug: bool = False):
        self.url = url
        self.debug = debug
        self.window = None
        self.settings_window = None
        self.title = APP_TITLE

    # ---- 窗口

    def build(self):
        import webview

        ok, info = probe(self.url)
        if ok and isinstance(info, dict):
            self.title = info.get("site_name") or info.get("name") or APP_TITLE
            self.url = normalize_url(info.get("public_base_url") or self.url)

        if ok:
            self.window = webview.create_window(
                self.title, self.url, width=440, height=900,
                min_size=(380, 620), background_color="#08080a",
                text_select=False, confirm_close=False,
            )
        else:
            self.window = webview.create_window(
                APP_TITLE, html=ERROR_HTML.format(title=APP_TITLE, theme=THEME,
                                                 url=self.url, reason=info),
                width=440, height=560, min_size=(380, 460),
                background_color="#08080a", text_select=True,
                js_api=ErrorApi(self),
            )

    def reload(self):
        if not self.window:
            return
        ok, info = probe(self.url)
        if ok:
            if isinstance(info, dict):
                self.title = info.get("site_name") or info.get("name") or APP_TITLE
            self.window.load_url(self.url)
            try:
                self.window.title = self.title
            except Exception:
                pass
        else:
            self.window.load_html(ERROR_HTML.format(
                title=APP_TITLE, theme=THEME, url=self.url, reason=info))

    def open_settings(self):
        import webview

        if self.settings_window is not None:
            try:
                self.settings_window.show()
                return
            except Exception:
                self.settings_window = None
        self.settings_window = webview.create_window(
            "服务器地址",
            html=SETTINGS_HTML.format(theme=THEME, url=self.url),
            width=420, height=300, resizable=False, on_top=True,
            background_color="#08080a", text_select=True,
            js_api=SettingsApi(self),
        )

    def apply_url(self, url: str):
        self.url = url
        save_config({"url": url})
        if self.settings_window is not None:
            try:
                self.settings_window.destroy()
            except Exception:
                pass
            self.settings_window = None
        self.reload()

    def open_in_browser(self):
        import webbrowser

        webbrowser.open(self.url)

    def _on_closed(self):
        self.closed_by_user = True

    def start(self):
        import webview

        menu = []
        if sys.platform == "darwin":
            try:
                from webview.menu import Menu, MenuAction, MenuSeparator

                menu = [Menu("视图", [
                    MenuAction("重新加载", self.reload),
                    MenuSeparator(),
                    MenuAction("服务器地址…", self.open_settings),
                    MenuAction("在浏览器中打开", self.open_in_browser),
                ])]
            except Exception:
                menu = []

        try:
            self.window.events.closed += self._on_closed
        except Exception:
            pass

        webview.start(
            private_mode=False,                      # 保留 localStorage（左滑删除记录）
            storage_path=os.path.join(config_dir(), "webview"),
            debug=self.debug,
            menu=menu,
        )


class ErrorApi:
    def __init__(self, client: Client):
        self.client = client

    def retry(self):
        # 延后一点再刷新，让这次调用的返回值先回到页面，避免控制台报错
        threading.Timer(0.2, self.client.reload).start()
        return True

    def settings(self):
        threading.Timer(0.1, self.client.open_settings).start()
        return True


class SettingsApi:
    def __init__(self, client: Client):
        self.client = client

    def save(self, url: str) -> dict:
        target = normalize_url(url)
        if not target:
            return {"ok": False, "error": "地址不能为空"}
        ok, info = probe(target)
        if not ok:
            return {"ok": False, "error": str(info)}
        self.client.apply_url(target)
        return {"ok": True, "url": target}

    def close(self):
        win = self.client.settings_window
        self.client.settings_window = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        return True


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=APP_NAME, description="my-music 桌面客户端")
    ap.add_argument("--url", default=None, help="服务端地址，默认用配置里的地址")
    ap.add_argument("--check", action="store_true", help="只探测服务是否可用，不打开窗口")
    ap.add_argument("--debug", action="store_true", help="打开开发者工具 / 调试日志")
    ap.add_argument("--version", action="store_true", help="显示版本")
    return ap


def _crash_log(text: str) -> None:
    """把异常写一份到配置目录，方便排查双击无反应的问题。"""
    try:
        os.makedirs(config_dir(), exist_ok=True)
        with open(os.path.join(config_dir(), "crash.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}]\n{text}\n")
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.version:
        print(f"{APP_NAME} {client_version()}")
        return 0

    url = resolve_url(args.url)

    if args.check:
        ok, info = probe(url)
        if ok:
            name = info.get("site_name") if isinstance(info, dict) else ""
            print(f"OK  {url}" + (f"  ({name})" if name else ""))
            return 0
        print(f"FAIL  {url}\n      {info}")
        return 1

    try:
        client = Client(url, debug=args.debug)
        client.build()
        client.start()
        # 走到这里说明窗口已经关闭：是用户关的，还是自己退了？记一笔
        if not getattr(client, "closed_by_user", False):
            _crash_log("webview.start() 自行返回（窗口非用户关闭），可能是渲染进程崩溃或事件循环异常。")
    except Exception:
        import traceback
        _crash_log(traceback.format_exc())
        raise
    return 0


def client_version() -> str:
    try:
        from _buildinfo import VERSION  # type: ignore

        return str(VERSION)
    except Exception:
        return "dev"


if __name__ == "__main__":
    sys.exit(main())
