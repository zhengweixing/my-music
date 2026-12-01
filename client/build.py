#!/usr/bin/env python3
"""把 client/app.py 编译成各平台桌面客户端（PyInstaller）。

    python client/build.py                 # 编译当前平台
    python client/build.py --target mac --arch universal2
    python client/build.py --target win --url http://192.168.5.3:8902
    python client/build.py --target linux --onefile

产物在 client/dist/：macOS 是 .app（可选 .dmg），Windows 是 .exe，Linux 是无后缀可执行文件。
图标由 scripts/gen_icon.py 现场生成，不需要手工准备素材。
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT = os.path.join(ROOT, "client")
ASSETS = os.path.join(CLIENT, "assets")
DIST = os.path.join(CLIENT, "dist")
BUILD = os.path.join(CLIENT, "build")
GEN_ICON = os.path.join(ROOT, "scripts", "gen_icon.py")
ANDROID = os.path.join(CLIENT, "android")
TOOLCHAIN = os.path.expanduser("~/.my-music-android")
MIPMAPS = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
ADAPTIVE_FG = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}
DEFAULT_URL = "http://music.uzyiot.com:10893"
BUNDLE_ID = "com.uzyiot.mymusic"


def log(msg: str) -> None:
    print(f"\033[36m▸\033[0m {msg}", flush=True)


def sh(cmd: list[str], **kw) -> None:
    log(" ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def detect_target() -> str:
    if sys.platform == "darwin":
        return "mac"
    if os.name == "nt":
        return "win"
    return "linux"


def detect_arch() -> str:
    m = platform.machine().lower()
    return {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(m, m)


def version() -> str:
    try:
        out = subprocess.run(["git", "-C", ROOT, "describe", "--tags", "--always", "--dirty"],
                             capture_output=True, text=True, check=True).stdout.strip()
        return out or "0.0.0"
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y.%m.%d")


def ensure_deps() -> None:
    missing = []
    for mod, pkg in (("webview", "pywebview"), ("PyInstaller", "pyinstaller"), ("PIL", "pillow")):
        try:
            __import__(mod)
        except Exception:
            missing.append(pkg)
    if missing:
        print("缺少依赖：" + " ".join(missing))
        print(f"  {sys.executable} -m pip install -r client/requirements.txt")
        sys.exit(2)


def write_buildinfo(url: str, ver: str) -> str:
    """生成 _buildinfo.py：把默认地址与版本号编进客户端。"""
    path = os.path.join(CLIENT, "_buildinfo.py")
    body = (
        '"""构建时自动生成，不要手改，也不要提交。"""\n'
        f'DEFAULT_URL = {url.rstrip("/")!r}\n'
        f'VERSION = {ver!r}\n'
        f'BUILT_AT = {datetime.now(timezone.utc).isoformat(timespec="seconds")!r}\n'
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


# ---------------------------------------------------------------- 图标

def _render_png(size: int, dst: str, bg: str = "gradient") -> None:
    subprocess.run([sys.executable, GEN_ICON, dst, "--size", str(size), "--bg", bg],
                   check=True, capture_output=True)


def _round_corners(src: str, dst: str, radius_ratio: float = 0.225) -> None:
    """macOS 应用图标是圆角方块，这里给方图加圆角（含透明通道）。"""
    from PIL import Image, ImageDraw

    img = Image.open(src).convert("RGBA")
    size = img.size[0]
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * radius_ratio), fill=255)
    img.putalpha(mask)
    img.save(dst)


def make_icon(target: str) -> str | None:
    os.makedirs(ASSETS, exist_ok=True)
    png = os.path.join(ASSETS, "icon.png")
    _render_png(1024, png)

    if target == "mac":
        rounded = os.path.join(ASSETS, "icon-rounded.png")
        _round_corners(png, rounded)
        iconset = os.path.join(ASSETS, "my-music.iconset")
        shutil.rmtree(iconset, ignore_errors=True)
        os.makedirs(iconset)
        for base in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                px = base * scale
                dst = os.path.join(iconset, f"icon_{base}x{base}{suffix}.png")
                subprocess.run(["sips", "-z", str(px), str(px), rounded, "--out", dst],
                               check=True, capture_output=True)
        icns = os.path.join(ASSETS, "icon.icns")
        sh(["iconutil", "-c", "icns", iconset, "-o", icns])
        shutil.rmtree(iconset, ignore_errors=True)
        return icns

    if target == "win":
        from PIL import Image

        ico = os.path.join(ASSETS, "icon.ico")
        Image.open(png).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                         (64, 64), (128, 128), (256, 256)])
        return ico

    return png


# ---------------------------------------------------------------- 编译

def pyinstaller_args(target: str, arch: str, name: str, onefile: bool, icon: str | None) -> list[str]:
    work = os.path.join(BUILD, target)
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", name,
        "--distpath", DIST,
        "--workpath", work,
        "--specpath", work,
        "--paths", CLIENT,
        "--collect-submodules", "webview",
        "--exclude-module", "tkinter",
        "--exclude-module", "unittest",
        "--exclude-module", "pydoc",
    ]
    if onefile:
        args.append("--onefile")
    if icon and os.path.exists(icon):
        args += ["--icon", icon]
    if target == "mac":
        args += ["--osx-bundle-identifier", BUNDLE_ID]
        if arch in ("arm64", "x86_64", "universal2"):
            args += ["--target-arch", arch]
    args.append(os.path.join(CLIENT, "app.py"))
    return args


def zip_dir_or_file(src: str, dst: str, arcname: str | None = None) -> None:
    log(f"打包 {dst}")
    if os.path.isdir(src):
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
            for base, _dirs, files in os.walk(src):
                for f in files:
                    full = os.path.join(base, f)
                    z.write(full, os.path.join(arcname or os.path.basename(src),
                                               os.path.relpath(full, src)))
    else:
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(src, arcname or os.path.basename(src))


def patch_plist(app: str, display_name: str) -> None:
    """把 App 显示名改成中文（菜单栏、访达里看到的名字）。"""
    import plistlib

    path = os.path.join(app, "Contents", "Info.plist")
    with open(path, "rb") as f:
        info = plistlib.load(f)
    info["CFBundleDisplayName"] = display_name
    info["CFBundleName"] = display_name
    with open(path, "wb") as f:
        plistlib.dump(info, f)


def build_mac(args, ver: str) -> list[str]:
    icon = make_icon("mac")
    # PyInstaller 会把相对图标路径按 specpath 解析；这里转绝对路径，避免找不到 icon.icns
    sh(pyinstaller_args("mac", args.arch, args.name, args.onefile, os.path.abspath(icon)))
    app = os.path.join(DIST, f"{args.name}.app")
    if not os.path.isdir(app):
        sys.exit(f"没有生成 {app}")

    patch_plist(app, args.app_name)
    shutil.rmtree(os.path.join(DIST, args.name), ignore_errors=True)   # BUNDLE 已内含，删掉重复目录

    # 本地临时签名，避免“已损坏/无法验证开发者”的提示
    try:
        sh(["codesign", "--force", "--deep", "--sign", "-", app])
    except subprocess.CalledProcessError:
        log("codesign 失败（不影响本机运行）")

    out = [app]
    tag = f"{ver}-{args.arch}"
    if args.dmg:
        dmg = os.path.join(DIST, f"{args.name}-{tag}.dmg")
        if os.path.exists(dmg):
            os.remove(dmg)
        sh(["hdiutil", "create", "-volname", args.app_name, "-srcfolder", app,
            "-ov", "-format", "UDZO", dmg])
        out.append(dmg)
    if args.zip:
        z = os.path.join(DIST, f"{args.name}-{tag}.zip")
        if os.path.exists(z):
            os.remove(z)
        zip_dir_or_file(app, z)
        out.append(z)
    return out


def android_env() -> tuple[str | None, str | None, str | None]:
    """找 JDK / Android SDK / gradle：环境变量优先，其次 ~/.my-music-android 里自带的那套。"""
    java = os.environ.get("JAVA_HOME") or os.path.join(TOOLCHAIN, "jdk", "Contents", "Home")
    if not os.path.isfile(os.path.join(java, "bin", "java")):
        java = None

    sdk = (os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
           or os.path.join(TOOLCHAIN, "sdk"))
    if not os.path.isdir(os.path.join(sdk, "platforms")):
        sdk = None

    gradle = os.environ.get("GRADLE_BIN") or shutil.which("gradle")
    if not gradle:
        for cand in (os.path.join(TOOLCHAIN, "gradle", "gradle-8.9", "bin", "gradle"),
                     os.path.join(ANDROID, "gradlew")):
            if os.path.exists(cand):
                gradle = cand
                break
    return java, sdk, gradle


def make_android_icons() -> None:
    res = os.path.join(ANDROID, "app", "src", "main", "res")
    for density, px in MIPMAPS.items():
        folder = os.path.join(res, f"mipmap-{density}")
        os.makedirs(folder, exist_ok=True)
        # 老系统（API < 26）用整张方图
        _render_png(px, os.path.join(folder, "ic_launcher.png"), "gradient")
        # 自适应图标的前景层：透明底 + 缩到 72% 安全区
        subprocess.run([sys.executable, GEN_ICON,
                        os.path.join(folder, "ic_launcher_foreground.png"),
                        "--size", str(ADAPTIVE_FG[density]),
                        "--scale", "0.58", "--alpha", "--bg", "gradient"],
                       check=True, capture_output=True)


def build_android(args, ver: str) -> list[str]:
    make_android_icons()
    java, sdk, gradle = android_env()
    if not (java and sdk and gradle):
        print("安卓打包需要 JDK 17 + Android SDK + Gradle，当前没找到：")
        print(f"  JAVA_HOME   {'ok' if java else '缺失'}")
        print(f"  ANDROID_HOME{'ok' if sdk else '缺失'}")
        print(f"  gradle      {gradle or '缺失'}")
        print("\n  三个都装好后重跑，或者直接把仓库推上去用 .github/workflows/build-client.yml 出 APK。")
        sys.exit(2)

    env = dict(os.environ, JAVA_HOME=java, ANDROID_HOME=sdk, ANDROID_SDK_ROOT=sdk)
    task = "assembleRelease" if args.android_release else "assembleDebug"
    sh([gradle, task, f"-PmyMusicUrl={args.url}", "--no-daemon"], cwd=ANDROID, env=env)

    kind = "release" if args.android_release else "debug"
    src = os.path.join(ANDROID, "app", "build", "outputs", "apk", kind, f"app-{kind}.apk")
    if not os.path.isfile(src):
        sys.exit(f"没有生成 {src}")

    dst = os.path.join(DIST, f"{args.name}-{ver}-android.apk")
    shutil.copy2(src, dst)
    out = [dst]
    if args.zip:
        z = os.path.join(DIST, f"{args.name}-{ver}-android.zip")
        if os.path.exists(z):
            os.remove(z)
        zip_dir_or_file(dst, z)
        out.append(z)
    return out


def build_win(args, ver: str) -> list[str]:
    icon = make_icon("win")
    sh(pyinstaller_args("win", "x86_64", args.name, args.onefile, icon))
    exe = os.path.join(DIST, f"{args.name}.exe")
    if not os.path.isfile(exe):
        sys.exit(f"没有生成 {exe}")
    out = [exe]
    if args.zip:
        z = os.path.join(DIST, f"{args.name}-{ver}-win-x64.zip")
        if os.path.exists(z):
            os.remove(z)
        zip_dir_or_file(exe, z)
        out.append(z)
    return out


def build_linux(args, ver: str) -> list[str]:
    icon = make_icon("linux")
    sh(pyinstaller_args("linux", detect_arch(), args.name, args.onefile, icon))
    bin_path = os.path.join(DIST, args.name)
    if not os.path.isfile(bin_path):
        sys.exit(f"没有生成 {bin_path}")
    os.chmod(bin_path, 0o755)
    out = [bin_path]
    if args.zip:
        z = os.path.join(DIST, f"{args.name}-{ver}-linux-{detect_arch()}.zip")
        if os.path.exists(z):
            os.remove(z)
        zip_dir_or_file(bin_path, z)
        out.append(z)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="编译 my-music 桌面客户端")
    ap.add_argument("--target", default="auto",
                    choices=["auto", "mac", "win", "linux", "android"])
    ap.add_argument("--arch", default="auto",
                    help="mac 专用：arm64 / x86_64 / universal2，默认当前架构")
    ap.add_argument("--url", default=DEFAULT_URL, help="编进客户端的默认服务端地址")
    ap.add_argument("--name", default="my-music", help="产物名，默认 my-music")
    ap.add_argument("--app-name", default="我的音乐", help="macOS App 显示名")
    ap.add_argument("--onefile", action="store_true", help="单文件（启动慢一点）")
    ap.add_argument("--dmg", dest="dmg", action="store_true", help="生成 dmg（mac，默认开）")
    ap.add_argument("--no-dmg", dest="dmg", action="store_false", help="不生成 dmg（mac）")
    ap.add_argument("--zip", action="store_true", help="额外打一个 zip")
    ap.add_argument("--android-release", action="store_true",
                    help="安卓出 release 包（复用 debug 签名，可直接装）")
    ap.add_argument("--skip-deps-check", action="store_true")
    ap.set_defaults(dmg=True)
    args = ap.parse_args()

    target = detect_target() if args.target == "auto" else args.target
    if args.arch == "auto":
        args.arch = detect_arch()
    if target not in ("mac", "android") and args.arch != detect_arch():
        log(f"PyInstaller 不支持跨平台/跨架构编译，{target} 请在该平台上跑（或用 .github/workflows）")

    if not args.skip_deps_check and target != "android":
        ensure_deps()

    ver = version()
    log(f"目标 {target} / {args.arch} · 版本 {ver} · 默认地址 {args.url}")
    os.makedirs(DIST, exist_ok=True)
    if target != "android":
        write_buildinfo(args.url, ver)

    builder = {"mac": build_mac, "win": build_win, "linux": build_linux,
               "android": build_android}[target]
    artifacts = builder(args, ver)

    print()
    log("完成：")
    for p in artifacts:
        size = os.path.getsize(p) if os.path.isfile(p) else 0
        if os.path.isdir(p):
            size = sum(os.path.getsize(os.path.join(b, f))
                       for b, _d, fs in os.walk(p) for f in fs)
        print(f"    {p}  ({size / 1048576:.1f} MB)")
    print(f"\n    试运行：{artifacts[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
