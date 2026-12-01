# my-music

基于 yt-dlp 的在线音乐库技能 + Docker 播放服务：skill 负责把歌找出来、下成音频、生成 JSON 歌单，容器负责把歌单渲染成一个能听的网页播放器。

## 截图

| 歌曲列表 | 播放页（黑胶封面 + 滚动歌词） | 听歌模式 |
|:---:|:---:|:---:|
| <img src="docs/screenshots/01-list.png" width="230"> | <img src="docs/screenshots/02-player.png" width="230"> | <img src="docs/screenshots/03-modes.png" width="230"> |
| 封面、歌手、时长、下载状态；顶栏显示当前模式 | 封面随播放旋转，歌词自动高亮滚动，底部是下载标识/定时/进度/切歌 | 抽屉式模式切换，每个模式是一张独立歌单 |

| 左滑删除 | 桌面宽屏（1280×720） |
|:---:|:---:|
| <img src="docs/screenshots/05-swipe-delete.png" width="230"> | <img src="docs/screenshots/04-desktop.png" width="470"> |
| 按住歌曲向左滑露出删除按钮，删除只从列表移除、不动音频文件 | 宽屏自动两栏：左边播放、右边整张歌单，不留大片空白 |

| 车机横屏（1024×600） |
|:---:|
| <img src="docs/screenshots/06-landscape.png" width="640"> |
| 横屏把播放页和歌单并排放，左边封面/歌词/进度/切歌，右边列表直接点；矮屏自动收起歌词和频谱 |

## 组成

```
SKILL.md                 # 技能说明（AI agent 读取的入口）
scripts/ytdl.py          # 下载 / 搜索 / 建库 / 静态服务（只依赖 Python 3 标准库）
scripts/playlist.py      # 在线歌单服务 + 内置播放器（HTTP 服务，内嵌 HTML/JS）
scripts/gen_icon.py      # 生成 iOS 主屏图标
client/app.py            # 桌面客户端（pywebview 原生窗口，连 Docker 服务端）
client/build.py          # 多平台打包脚本（PyInstaller，自动生成各平台图标）
client/requirements.txt  # 客户端构建依赖
.github/workflows/build-client.yml  # Mac / Windows / Linux 自动出包
docker/Dockerfile        # 服务镜像：python-slim + ffmpeg + yt-dlp + deno + opencc
docker/run.sh            # 启动脚本（纯 docker build + docker run，不用 compose）
references/              # 参数、cookies/代理、音乐库结构说明
docs/screenshots/        # 界面截图（README 用）
```

## 安装为技能

```bash
git clone git@github.com:zhengweixing/my-music.git ~/MyProject/skills/my-music
ln -s ~/MyProject/skills/my-music ~/MyProject/skills/yt-dlp   # 技能名沿用 yt-dlp
```

放哪都行，只要 Agent 的技能目录能读到 `SKILL.md` 就会自动识别。

## 给 Agent 的提示词

把下面这段直接发给 Agent（路径、端口按自己环境改）：

> 这是一个音乐技能仓库 `git@github.com:zhengweixing/my-music.git`。请克隆到我的技能目录并软链成 `yt-dlp` 技能，读 `SKILL.md` 后严格按里面的规则工作：我给具体歌名或歌手，就直接下载、建索引、加入歌单，不要反问确认；我只给风格、年代或情绪，就先搜候选、列歌单等我确认，再生成在线歌单边听边下。服务用 `docker/run.sh` 启动（纯 docker build + docker run，不要用 compose），数据目录用 `MUSIC_DATA_DIR` 指定，起好后把 `http://127.0.0.1:8902/` 发给我。

## 快速开始

```bash
# 1) 起服务（构建镜像 + 启动容器）
cd docker && ./run.sh

# 2) 打开
open http://127.0.0.1:8902/
```

`run.sh` 的子命令：`up`（默认，构建并启动）、`build`、`restart`、`stop`、`logs`、`status`。
它本质就是一条 `docker build` + 一条 `docker run`，没有 compose 依赖：

```bash
docker build -t my-music:latest -f docker/Dockerfile .
docker run -d --name my-music --restart unless-stopped -p 8902:8902 \
  -e MUSIC_DIR=/data -v "<数据目录>:/data" my-music:latest
```

服务读取数据目录里的 `modes.json` 和各模式的 `*-playlist.json`。数据目录默认是
`/Users/kenneth/MyProject/Workbuddy AI/Claw/music`，可用环境变量覆盖：

```bash
MUSIC_DATA_DIR=/path/to/music ./run.sh
```

数据目录挂到容器内 `/data`，并通过 `MUSIC_DIR=/data` 覆盖 JSON 里记录的宿主机绝对路径，
所以歌单 JSON 在宿主机生成、容器里直接生效，改歌单只需 `./run.sh restart`。

## 用 Safari 加到桌面（像 App 一样用）

页面已经内置了主屏图标和全屏 meta，Safari 里点一下「添加到主屏幕」就是一个独立图标，打开无地址栏。

**iPhone / iPad**

1. 用 Safari（不是微信、Chrome）打开 `http://music.uzyiot.com:10893`（走 frp 隧道，4G 也能开）；
2. 点底部「分享」按钮（方框带向上箭头）；
3. 往下找到「添加到主屏幕」，图标名默认「我的音乐」，可以改；
4. 点右上角「添加」，桌面就多一个黑胶唱片图标，点开即全屏播放器。

**Mac（Safari 17 及以上）**

菜单栏「文件」→「添加到程序坞」，之后从程序坞直接打开，同样是独立窗口。

图标来自数据目录的 `apple-touch-icon.png`（180×180 黑胶唱片）。想换图标：

```bash
python3 scripts/gen_icon.py "<数据目录>/apple-touch-icon.png"   # 参数是输出路径，默认 ./apple-touch-icon.png
```

换完在 Safari 里删掉旧图标重新添加一次即可（Safari 会缓存旧图标）。

## 客户端（Mac / Windows / Linux / Android）

服务端还是那个 Docker 容器，客户端只是一层壳，把播放器装进去：独立图标、没有地址栏、支持全屏，
点开就是 App，播放和左滑删除的行为跟网页版一致。桌面端用 pywebview（系统自带 WebView），
安卓端是一个全屏 WebView 壳（Kotlin 都不需要，纯 Java + 原生 API）。

**编译**

```bash
python3 -m venv .venv-client && source .venv-client/bin/activate
pip install -r client/requirements.txt

python client/build.py                                  # 编译当前平台
python client/build.py --url http://music.uzyiot.com:10893    # 换编进客户端的默认地址
python client/build.py --target mac --arch universal2 --dmg   # Intel + Apple 芯片通用包
python client/build.py --target android                 # 出 APK
```

产物在 `client/dist/`：

| 平台 | 产物 | 说明 |
|:---|:---|:---|
| macOS | `my-music.app` / `my-music-<ver>-<arch>.dmg` | 已做 ad-hoc 签名，本机双击即可 |
| Windows | `my-music.exe` | 依赖系统 WebView2（Win11 自带） |
| Linux | `my-music` | 需要 `libwebkit2gtk-4.1` / `gir1.2-webkit2-4.1` |
| Android | `my-music-<ver>-android.apk` | 支持 Android 6+（API 23），直装即可 |

常用参数：`--target auto|mac|win|linux|android`、`--arch`、`--url`、`--onefile`（单文件，启动慢一点）、
`--no-dmg`、`--zip`、`--name`、`--android-release`。图标由 `scripts/gen_icon.py` 现场生成：
mac 转 `.icns`、Windows 转 `.ico`、安卓按 5 个密度出 mipmap，不用准备素材。

安卓打包需要 JDK 17 + Android SDK + Gradle 8.9，脚本会依次找环境变量、`~/.my-music-android/`、
`PATH` 里的 `gradle`；缺任何一个会直接告诉你缺哪个，或者干脆走下面的 Actions 出包。

**首次打开**

连得上就直接进播放器；连不上会显示一张错误页，点「改地址」填服务端地址（默认 `http://music.uzyiot.com:10893`，局域网也可填 `http://192.168.5.3:8902`），
探通后自动进播放器。地址保存在 `~/Library/Application Support/my-music/client.json`
（Windows 是 `%APPDATA%\my-music`，Linux 是 `~/.config/my-music`）；想做绿色便携版，把 `client.json`
放在可执行文件旁边，配置就写在它旁边。mac 菜单栏「视图」里有重新加载 / 服务器地址 / 在浏览器中打开。

安卓端首次打开同样有错误页和「改地址」；地址存在 App 私有配置里。另外长按桌面图标会有
「服务器地址」快捷方式，随时能改（`res/xml/shortcuts.xml`）。

**四个平台一起出包**

PyInstaller 不能交叉编译，Windows / Linux 的包得在对应系统上编。仓库带了 GitHub Actions：
`.github/workflows/build-client.yml`，手动触发（可填默认地址）或推 `v*` tag 时，mac / win / linux / android
各出一份产物，到 Actions 页面下载 artifact 即可。

## 横屏 / 车机

宽度 ≥ 680px 且横屏时，页面自动从「单列 + 底部迷你条」切成两栏：

- 左边是播放页：黑胶封面、歌名歌手、滚动歌词、下载/定时、进度条、上一首/播放/下一首/顺序；
- 右边是整张歌单，顶栏（当前模式 + ☰）固定在右栏上方，列表可以一直往下滚；
- 两边都能直接点：点右边的歌自动在左边播放，左边的控制条照常工作；
- 屏幕矮（高度 < 480px，比如手机横放）会收起歌词和频谱，把高度让给封面和控制条；
- 横屏下播放页手势会关掉——面板本来就该一直开着，不用再滑。

不用改任何配置：手机横放、车机浏览器、安卓客户端旋转屏幕都是这套布局，竖屏还是原来的单列。

## 播放页手势（竖屏）

播放页里除了按钮，整页都能滑：

- 上滑 / 下滑：下一首 / 上一首
- 右滑：打开听歌模式抽屉（跟点 ☰ 一样）
- 左滑：回到播放列表（跟点列表按钮一样）

手指按在按钮、进度条、定时菜单上时不触发手势，只会正常点按。

## 域名配置

域名在**容器启动时**注入，不用额外维护配置文件。`docker/run.sh` 顶部有默认值：

```bash
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://music.uzyiot.com:10893}"
SITE_NAME="${SITE_NAME:-我的音乐}"
```

换域名两种方式，都不用改代码：

```bash
# 一次性覆盖
PUBLIC_BASE_URL=https://music.example.com SITE_NAME=我的音乐 ./run.sh restart

# 长期改：直接编辑 run.sh 顶部那两行默认值
```

启动时会打印 `==> 对外域名 ... 站点名「...」`，容器日志里也能看到；`/api/config` 可查当前值，页面标题也用 `SITE_NAME`。

- `public_base_url`：导出 m3u8、拼分享链接时的地址前缀；不配则退回 `http://<host>:<port>`。
- 也支持数据目录里放 `config.json`（见 `config.example.json`）作为兜底，环境变量优先级更高。

导出 m3u8（VLC / IINA 直接打开）：

```bash
python3 scripts/playlist.py m3u8 --modes <数据目录>/modes.json --out <数据目录>/播放列表.m3u8
python3 scripts/playlist.py m3u8 --modes <数据目录>/modes.json --mode sleep --out sleep.m3u8
```

已下载的歌用 `/music/<文件名>` 直取，未下载的用 `/stream/<i>?mode=<key>` 边听边下。

## 生成歌单

```bash
# 单首/指定歌曲：直接下载
python3 scripts/ytdl.py audio "https://www.youtube.com/watch?v=xxx" --out <数据目录>

# 按歌单文件批量建 playlist.json
python3 scripts/playlist.py build list.txt --out <数据目录>/playlist.json --music-dir <数据目录>
```

歌单只解析元数据、按需懒下载：播放时才拉流，播完自动缓存下一首。

**加歌不用重启**：服务端每 3 秒比对歌单/歌曲 JSON 的大小+修改时间，变了就热重载并换版本号；网页、桌面、安卓客户端每 15 秒查一次 `/api/version`，发现变化自动刷新歌单，正在播的那首按「来源链接 / 标题+歌手」对上后继续放（进度保留），对不上就顺序接下一首。所以 Agent 只要把新歌写进 JSON，十几秒内所有客户端就都看到了。

## 接口

| 路径 | 说明 |
|---|---|
| `/` | 播放器页面 |
| `/api/modes` | 模式列表 |
| `/api/config` | 站点配置（`site_name` / `public_base_url`） |
| `/api/version` | 歌单版本号（文件指纹，变说明有新歌，客户端据此刷新） |
| `/api/playlist?mode=<key>` | 某模式歌单 |
| `/api/lyrics/<i>?mode=<key>` | 歌词（LRCLIB，简体化） |
| `/api/cover/<i>?mode=<key>` | 封面（YouTube 缩略图代理 + 缓存） |
| `/api/download/<i>?mode=<key>` | 下载单曲 |
| `/stream/<i>?mode=<key>` | 在线流（服务端代理，支持 Range） |
| `/music/<文件名>` | 本地已下载音频 |

## 说明

- 音频文件体积大，不进仓库（见 `.gitignore`），只版本化代码与歌单 JSON 结构。
- 容器出网：TUN 模式下直连即可；若走代理，启动时带上
  `PROXY_URL=http://host.docker.internal:<端口> ./run.sh`。
- 详细用法见 `SKILL.md` 与 `references/`。
