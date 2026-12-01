---
name: yt-dlp
version: "1.2.0"
display_name: "yt-dlp 音视频下载与本地音乐库"
display_name_en: "yt-dlp Downloader & Local Music Library"
description_zh: >-
  用 yt-dlp 从 YouTube、B站、抖音等上千站点下载视频或提取音频转 MP3，支持关键词搜索、读取元数据、cookies 与代理。
  同时把下载的音频建成索引并通过 HTTP 服务暴露成 URL，供 Web 播放器或小爱音箱（xiaomusic 方案）拉取播放。
  当用户要下载网络音视频、提取背景音乐、批量抓歌、搭建本地/在线音乐库，或遇到 yt-dlp 下载报错时使用。
description_en: >-
  Download video or extract audio to MP3 from YouTube, Bilibili, Douyin and 1000+ sites via yt-dlp,
  with keyword search, metadata, cookies and proxy support. Also indexes downloaded audio and serves it
  over HTTP as URLs for web players or Xiaomi speakers (xiaomusic style). Use for media downloading,
  audio extraction, batch music grabbing, building a local/online music library, or yt-dlp errors.
description: "Download videos or extract audio to MP3 from 1000+ sites with yt-dlp, plus build a local music library served over HTTP for web players or Xiaomi speakers. Use for media downloads, audio extraction, batch music downloads, local/online music libraries, and troubleshooting yt-dlp errors."
agent_created: true
argument-hint: "<check|search|audio|video|info|library|serve> [参数]"
---

# yt-dlp 音视频下载与本地音乐库

yt-dlp 是开源音视频下载器（youtube-dl 的活跃分支）：给它一个网址或关键词，它解析出真实媒体流并下载，配合 ffmpeg 转成需要的格式。本技能把它封装成一条命令完成下载、搜索、建库、Serving，用于搭「本地在线音乐库」——yt-dlp 负责把歌准备好并变成可拉取的 URL。

脚本：`scripts/ytdl.py`（下载/建库/静态服务）和 `scripts/playlist.py`（在线歌单播放器）。两者都只依赖 Python 3 标准库，实际下载调用系统里的 `yt-dlp` 和 `ffmpeg`。

**安装**：`git clone git@github.com:zhengweixing/my-music.git <技能目录>/my-music`，再软链成技能名（如 `ln -s <技能目录>/my-music <技能目录>/yt-dlp`）；服务用 `docker/run.sh` 一键起（纯 docker，不需要 compose），详见下方「Docker 部署」。

## 需求分流（每次接到音乐请求先做这一步）

先判断用户是「指定了具体歌曲」还是「让推荐」，两者的处理顺序完全不同——**判断错了会要么多做一轮确认、要么下一堆用户不想要的歌**。

| 类型 | 判定信号 | 处理方式 |
|---|---|---|
| **A. 指定曲目** | 给出具体歌名/歌手（「下载刘德华的练习」「来首晴天」「周杰伦的稻香」），或贴了 URL | **直接下载 → 建索引 → 播放**，中间不要反问确认 |
| **B. 让推荐** | 只给范围/风格/年代/情绪/歌手名，没有具体歌名（「90年代经典歌曲」「推荐周杰伦的歌曲」「来点好听的」） | **先搜候选 → 列歌单 → 等确认 → 生成在线歌单边听边下**，绝不先下载 |

**A 类流程（指定曲目，一路做到底）**：`check` → 若歌名需搜索则 `search` 核对第一条是不是目标版本（避开翻唱/Live/剪辑版，不对就换结果）→ `audio` 下载 → `library` 重建索引 → 确认 `serve` 在跑（没跑就起）→ 发 mp3 并打开播放器。用户已经点名了，不要再问「确定要这首吗」。

**B 类流程（推荐，先列歌单 → 在线播放 → 边听边下）**：
1. 按范围用 `search` 批量检索候选，每条 `--limit 3` 看标题/频道/时长，挑官方 MV 或原唱版本，剔除 Live、短视频剪辑、明显跑题的。
2. 整理成歌单发给用户：序号、歌手 - 歌名、版本/来源、时长，并说明「确认后生成在线歌单，边听边下，不会一次全下」。
3. **停下来等用户确认**，这一步不要下载任何文件。
4. 用户确认或调整（增删/换版本）后，把最终清单写成「每行 `歌手 - 歌名`（或 URL）」的文本文件，走下面的在线歌单流程——**不要批量 `audio` 全下**。

**在线歌单（B 类确认后的标准做法，边听边下）**：
```bash
S=scripts; MUSIC=<音乐目录>
# 1. 生成在线歌单：只解析元数据，不下载任何音频
python3 $S/playlist.py build list.txt --out "$MUSIC/playlist.json" --music-dir "$MUSIC"
# 2. 启动播放器（在线流播放，播完自动下载下一首）
python3 $S/playlist.py serve "$MUSIC/playlist.json" --port 8902 --host 0.0.0.0
```
播放器机制：当前这首走在线流（`/stream/<i>`，**服务端代理**：用本机出口 IP 从 YouTube 取流再把字节转发给客户端，不落本地、不给 302）；这一首播放结束时，前端调 `/api/download/<i+1>` **只下载下一首**到音乐目录，然后播下一首的本地文件。用户点「下载全部」才全下。直链有时效且绑出口 IP，所以服务端实时解析、不能写死——但因为取流由服务端完成，**客户端在任何网络、用浏览器/IINA/VLC 都能播**；音箱仍播已下载的本地文件。

**边界**：只给了歌手名没给歌名（「下点周杰伦的歌」「推荐周杰伦的歌曲」）算 B 类；给了歌手+具体歌名算 A 类。「随便来几首」「来点经典的」一律 B 类。拿不准时按 B 类先问，宁可多确认一轮也别批量下错。

## 用户怎么提需求（速查）

| 用户说法 | 类型 | 怎么跑 |
|---|---|---|
| 「把这首歌/这个视频下载下来」 | A | `ytdl.py audio <URL> --out ~/music` 或 `ytdl.py video <URL>`，直接做完 |
| 「搜一下周杰伦的晴天，下成 mp3」 | A | `ytdl.py audio "周杰伦 晴天" --search yt --out ~/music --archive`，直接做完 |
| 「这个链接里有什么格式/多长」 | — | `ytdl.py info <URL>` |
| 「B站这个视频转成 mp3」 | A | `ytdl.py audio <bilibili链接> --out ~/music` |
| 「90年代经典歌曲」「推荐周杰伦的歌曲」「推荐几首情歌」 | B | 先 `search` 核对 → 列歌单 → 等确认 → 生成在线歌单边听边下 |
| 「批量下载这个清单」 | A | 清单每行一条，循环调用 `audio`（见 `references/music-library.md`） |
| 「搭个本地音乐库 / 让小爱播本地歌」 | — | 下载 → `library` 建索引 → `serve` 起服务（完整流程见 `references/music-library.md`） |
| 「yt-dlp 报 403 / 下载失败」 | — | 先 `check`，再按 `references/cookies-proxy.md` 的判错顺序排查 |
| 「yt-dlp 是什么 / 怎么用」 | — | 用本文件 Overview + `references/options.md` 回答，不必查外网 |

A 类里用户没指定目录时默认下到 `~/music`（本机实际用工作区 `music/`）；要给特定目录就用用户给的目录。

## 环境

任何下载前先跑 `python3 scripts/ytdl.py check` 确认依赖，脚本会列出 yt-dlp 与 ffmpeg 的实际路径。不要在没确认依赖的情况下反复重试下载。

- yt-dlp 负责解析/下载，ffmpeg 负责转码与合并：`-x` 提音频、格式转换、音视频合并都需要 ffmpeg。
- 脚本能**自动发现 ffmpeg**：先查 PATH，再查 pip 包 `imageio-ffmpeg` 自带的二进制，最后查工作区软链；找到后自动给 yt-dlp 注入 `--ffmpeg-location`，不依赖手动加 PATH。所以 `check` 通过即可直接用 `audio`/`video`。
- 站点改版后下载失败，先升级 yt-dlp（`brew upgrade yt-dlp` 或 `pip install -U yt-dlp`）。

本机实测：yt-dlp 用 pip 装（`pip install -U yt-dlp`）；ffmpeg 因 Homebrew 在受限/沙箱环境里 extract 被拦（`sandbox-exec: Operation not permitted`），改用 `pip install -U imageio-ffmpeg`，脚本会自动找到它的二进制。这是 `brew install ffmpeg` 失败时的可靠兜底。

## 工作流程

所有命令在技能目录下执行：`python3 scripts/ytdl.py <子命令> [参数]`。

**下载音频（最常用）**
```bash
python3 scripts/ytdl.py audio "<URL或关键词>" --out ~/music --archive
# 关键词搜索取第一条：加 --search yt（或 ytmusic / bili）
# 需要登录的站点：加 --cookies cookies.txt 或 --cookies-from-browser chrome
# 指定音质：--quality 0（最佳）/ 192K；命名：--name "%(uploader)s - %(title)s.%(ext)s"
```

**下载视频**
```bash
python3 scripts/ytdl.py video "<URL>" --out ~/video        # 默认合并成 mp4
```

**搜索 / 看元数据（都不下载）**
```bash
python3 scripts/ytdl.py search "关键词" --source yt --limit 5
python3 scripts/ytdl.py info "<URL>"
```

**建本地音乐库并 Serving（本地在线音乐库完整链路）**
```bash
python3 scripts/ytdl.py library ~/music --print          # 生成 library.json（歌名/歌手/URL）
python3 scripts/ytdl.py serve ~/music --port 8901 --host 0.0.0.0
# 浏览器打开 http://<本机局域网IP>:8901/ 试听；library.json 里的 url 直接给音箱下发
```
详细设计与小爱音箱下发要点见 `references/music-library.md`。

**在线歌单（推荐确认后用，边听边下）**
```bash
python3 scripts/playlist.py build list.txt --out music/playlist.json --music-dir music
python3 scripts/playlist.py serve music/playlist.json --port 8902 --host 0.0.0.0
# 打开 http://localhost:8902/ ：当前首在线播，播完自动下载下一首
```
`list.txt` 每行一个「歌手 - 歌名」或 URL；`build` 只解析元数据（标题/时长/源 URL），不下载音频。播放页带歌词：服务端 `/api/lyrics/<i>` 用公开源 LRCLIB 按标题/歌手查同步歌词，返回前用 OpenCC 统一转成简体，前端按时间轴高亮当前行；没有同步歌词时显示文本歌词，查不到则显示“暂无歌词”。歌词查询走服务端代理，浏览器不直连第三方。打开页面直接进入全屏播放页并尝试播放第一首；浏览器拦截自动播放时点播放键即可。两个命令的详细机制见 `references/music-library.md`。竖屏下播放页整页可滑：上/下滑切下一首/上一首，右滑开听歌模式抽屉，左滑回播放列表；手指落在按钮、进度条、定时菜单上时不触发（横屏两栏布局下禁用，面板本来就常开）。

**多模式歌单（每个模式=一个独立歌单，播放页左上角 ☰ 切换）**
```bash
# 1) 每个模式先各自 build 出 playlist.json
# 2) 写 modes.json（放在 music 目录）：
# {"default":"list","modes":[
#   {"key":"list","name":"列表模式","icon":"♫","desc":"90年代经典100首","file":"hot90s-playlist.json"},
#   {"key":"sleep","name":"助眠模式","icon":"☾","desc":"舒缓轻音乐","file":"sleep-playlist.json"},
#   {"key":"drive","name":"驾车模式","icon":"➤","desc":"路上好音乐","file":"drive-playlist.json"},
#   {"key":"dj","name":"DJ模式","icon":"♬","desc":"动感舞曲","file":"dj-playlist.json"}]}
python3 scripts/playlist.py serve --modes music/modes.json --port 8902 --host 0.0.0.0
# 导出 m3u8（地址前缀取自 config.json 的 public_base_url）
python3 scripts/playlist.py m3u8 --modes music/modes.json --out music/播放列表.m3u8
```
新增 `/api/modes` 返回模式列表与各自歌曲数；所有取流/歌词/下载接口都带 `?mode=<key>` 按模式隔离，下载后写回各自歌单文件。顶部 header 固定常驻、滚动列表不遮挡；抽屉从 header 下方展开，也不盖住 header。列表页和播放页左上角都有 ☰ 打开抽屉选模式：在**列表视图**下切换只更新歌曲列表（不跳播放页、不自动播放），在**播放页**下切换则更新列表并从头播放。要加新模式：build 一个新歌单 + 在 modes.json 里加一项即可，无需改代码。

**Docker 部署（推荐，服务与数据解耦）**：服务跑在容器里，镜像只含脚本+依赖，不含歌曲；skill 只负责生成/更新 JSON 歌单和下载音频到数据目录，容器挂同一目录即可看到变化。
```bash
cd "$S/../docker"          # docker/Dockerfile + docker/run.sh
./run.sh                   # = docker build + docker run（不用 compose）
# 子命令：build / restart / stop / logs / status
# 数据目录默认 /Users/kenneth/MyProject/Workbuddy AI/Claw/music，挂载到容器 /data
# 换目录：MUSIC_DATA_DIR=/path/to/music ./run.sh
# 容器内 MUSIC_DIR=/data 覆盖 JSON 里的绝对路径； restart=unless-stopped
```
改歌单：只需在 music 目录 build 出新 JSON（或改 modes.json），服务会自动热重载，不用重启、不用重建镜像。基础镜像走 `docker.m.daocloud.io` 加速器（Docker Hub 直连超时）。容器需外网拉流时，启动带上 `PROXY_URL=http://host.docker.internal:<端口> ./run.sh`（Mac 上的宿主机代理）；TUN 模式下直连即可，不用设。

**加了新歌要通知客户端（重要）**：服务端每 3 秒扫一次歌单/歌曲 JSON 的大小+修改时间，变了就热重载并更新版本号（`/api/version`），网页/桌面/安卓客户端每 15 秒轮询一次，发现版本变了自动刷新歌单，正在播的那首按 IP/标题对上后继续放。所以 SKILL 生成完歌曲后**不用手工通知**，但必须做完这两步，否则客户端看不到变化：
1. 把新歌写进**服务端实际读取的那份 JSON**（数据目录下的 `playlist.json` 或 `modes.json` 指向的文件），只下载 mp3 不更新 JSON 等于没加；
2. 打印一行给用户的回执，形如：`歌单已更新：新增《xxx》，客户端会自动刷新（约 15 秒内）`。若用户想立刻看到，让他下拉/切一次模式，或 `curl -s <地址>/api/version` 自查版本号是否已变。

**对外域名（启动时注入）**：域名不写在代码里，`docker/run.sh` 顶部有默认值，启动时以环境变量传给容器，改域名不用动代码：
```bash
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://music.uzyiot.com:10893}"   # 对外地址
SITE_NAME="${SITE_NAME:-我的音乐}"                                     # 站点名（页面标题）
# 临时换：PUBLIC_BASE_URL=https://music.example.com ./run.sh restart
```
服务启动会打印「对外地址」，`/api/config` 可查；数据目录放 `config.json` 可作兜底，但环境变量优先级更高。
`public_base_url` 是拼对外链接的唯一来源——生成 m3u8/分享链接时不要手写域名，直接让脚本拼：
```bash
python3 scripts/playlist.py m3u8 --modes <数据目录>/modes.json --out <数据目录>/播放列表.m3u8
# 单模式：--mode sleep；地址前缀来自 PUBLIC_BASE_URL，未配则用 http://<host>:<port>
```
当前对外地址是 `http://music.uzyiot.com:10893`（走 frp 隧道：域名:10893 → 云端 frps tcp 代理 → 本机 8902 容器；不依赖路由器端口映射，也不经 nginx）。`/stream/<i>` 是服务端代理（返回 200 音频流、支持 Range 拖动，不再 302），取流用本机出口 IP，客户端跨网也能播；`/music/` 本地文件则任何网络都可直取。

> 注意：外部访问统一用域名 `http://music.uzyiot.com:10893`。不要在设备上加 `192.168.5.3 music.uzyiot.com` 这类 host——域名一旦被指到内网 IP，隧道端口连不上，反而打不开；内网要直连就走 `http://192.168.5.3:8902`。

**客户端（可选，Mac / Windows / Linux / Android）**：服务端仍是上面那个容器，客户端只是一层壳，把网页播放器装成独立 App（无地址栏、支持全屏、保留左滑删除记录）。桌面端用 pywebview，安卓端是全屏 WebView 壳。要出安装包时：
```bash
pip install -r client/requirements.txt        # pywebview + pyinstaller + pillow（安卓不需要）
python3 client/build.py                       # 编译当前平台；--url 换编进去的默认地址
python3 client/build.py --target mac --arch universal2 --dmg   # 通用 mac 包
python3 client/build.py --target android      # 出 APK（需 JDK17 + Android SDK + Gradle，缺了会提示）
# 产物 client/dist/：mac .app/.dmg、Windows .exe、Linux 可执行文件、Android .apk
```
默认地址编在客户端里，运行时也能改：连不上会出错误页，点「改地址」探通即进播放器；桌面端配置在 `~/Library/Application Support/my-music/client.json`（Win `%APPDATA%`、Linux `~/.config`），把 `client.json` 放到可执行文件旁边即变绿色便携版；安卓端存在 App 私有配置，长按桌面图标有「服务器地址」快捷方式。桌面端 `my-music --check` 只探服务不开窗，`--url` 临时指定地址。PyInstaller 不能交叉编译，四平台出包用 `.github/workflows/build-client.yml`（手动触发或推 `v*` tag）。
页面本身支持横屏：宽度 ≥680px 且横屏时自动两栏（左播放页、右歌单），车机和手机横放都能直接用，不用改配置。

## 通用参数（audio / video / search / info 都支持）

- `--cookies <file>`：Netscape cookies.txt，登录内容必备
- `--cookies-from-browser chrome`：直接从浏览器读 cookie（chrome/safari/edge/firefox）
- `--proxy <url>`：`http://127.0.0.1:7890` 或 `socks5://...`
- `--no-playlist`：只要单个视频，不拉整个列表
- `--extra "..."`：把任意原始 yt-dlp 参数原样透传，用于本脚本没封装的高级选项

## 参考

- `references/options.md`：安装、常用参数、音质档位、输出模板、站点坑
- `references/cookies-proxy.md`：三种 cookie 给法、代理、下载失败的判错顺序
- `references/music-library.md`：本地在线音乐库四层结构、端到端流程、在线歌单边听边下机制、小爱音箱下发要点
