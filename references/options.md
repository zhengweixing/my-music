# yt-dlp 安装与参数速查

## 安装

本机当前 **yt-dlp 与 ffmpeg 均未安装**。按下面顺序装：

```bash
# 常规（Homebrew，ffmpeg 一起装）
brew install yt-dlp ffmpeg

# 或 pip 方案
python3 -m pip install -U yt-dlp
python3 -m pip install -U imageio-ffmpeg   # 自带 ffmpeg 静态二进制，免 brew

# 验证
python3 scripts/ytdl.py check
```

**沙箱/受限环境的坑**：`brew install ffmpeg` 可能在 extract 阶段报 `sandbox-exec: Operation not permitted`，`HOMEBREW_NO_SANDBOX=1` 也救不了。此时直接用 `pip install imageio-ffmpeg`，它把静态 ffmpeg 装到 site-packages。`ytdl.py` 会自动发现它并通过 `--ffmpeg-location` 传给 yt-dlp，无需加 PATH 或做软链。这是本机实测可用的方案。

升级：`brew upgrade yt-dlp` 或 `python3 -m pip install -U yt-dlp`。站点改版后下载失败，第一反应是升级。

关键点：**yt-dlp 负责解析/下载，ffmpeg 负责转码与合并**。只下 mp4 原流可以没有 ffmpeg，但凡涉及 `-x` 提音频、格式转换、音视频合并，都必须有 ffmpeg。

## 最常用命令

```bash
# 只下音频转 mp3，最高音质，按标题命名（本地库主力）
yt-dlp -x --audio-format mp3 --audio-quality 0 -o "~/music/%(title)s.%(ext)s" URL

# 关键词搜索，只列不下载
yt-dlp --flat-playlist --skip-download --dump-single-json "ytsearch5:周杰伦 晴天"

# 下视频合并成 mp4
yt-dlp -f "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best" --merge-output-format mp4 URL

# 看元数据与可用格式
yt-dlp --dump-single-json --skip-download URL

# 断点续传 / 避免重复下载
yt-dlp --download-archive .downloaded.txt -c -o ... URL
```

封装脚本对应写法见 `SKILL.md` 的流程表，不必每次手写这些长命令。

## 音频质量参数

| `--audio-quality` | 含义 |
|---|---|
| `0` | 最佳（默认推荐） |
| `5` | 中等，约相当于 VBR |
| `9` | 最差、体积最小 |
| `192K` / `320K` | 指定固定比特率 |

## 输出模板 `-o` 常用变量

- `%(title)s` 标题、`%(uploader)s` 上传者、`%(channel)s` 频道
- `%(id)s` 视频 ID、`%(ext)s` 扩展名、`%(duration)s` 时长秒
- `%(playlist)s/%(playlist_index)s - %(title)s.%(ext)s` 按播放列表分文件夹
- 想按「歌手 - 歌名」命名给本地库用：`%(uploader)s - %(title)s.%(ext)s`

## 站点兼容与坑

- YouTube 常要求 cookies，否则报 403 / "Sign in to confirm you're not a bot"；见 `cookies-proxy.md`。
- B站：`yt-dlp` 内置 BiliBili extractor，贴 bilibili.com 链接即可；分 P 用 `--playlist-end N` 控制。
- 各大音乐平台：多数有 DRM 或需要登录，能下与否取决于账号 cookies；失败时先看 `--dump-single-json` 能否拿到格式。
- 播放列表默认会全下，只要单个视频加 `--no-playlist`。
- URL 里 `&` 等字符在 shell 里要加引号，否则被当成后台符。
- 被限速：加 `--concurrent-fragments 4`、`--throttled-rate 100K`；或换代理。
