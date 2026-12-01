# my-music

基于 yt-dlp 的在线音乐库技能 + Docker 播放服务：skill 负责把歌找出来、下成音频、生成 JSON 歌单，容器负责把歌单渲染成一个能听的网页播放器。

## 组成

```
SKILL.md                 # 技能说明（AI agent 读取的入口）
scripts/ytdl.py          # 下载 / 搜索 / 建库 / 静态服务（只依赖 Python 3 标准库）
scripts/playlist.py      # 在线歌单服务 + 内置播放器（HTTP 服务，内嵌 HTML/JS）
scripts/gen_icon.py      # 生成 iOS 主屏图标
docker/Dockerfile        # 服务镜像：python-slim + ffmpeg + yt-dlp + deno + opencc
docker/docker-compose.yml
references/              # 参数、cookies/代理、音乐库结构说明
```

## 快速开始

```bash
# 1) 起服务（首次会构建镜像）
cd docker && docker compose up -d --build

# 2) 打开
open http://127.0.0.1:8902/
```

服务读取数据目录里的 `modes.json` 和各模式的 `*-playlist.json`。数据目录默认是
`/Users/kenneth/MyProject/Workbuddy AI/Claw/music`，可用环境变量覆盖：

```bash
MUSIC_DATA_DIR=/path/to/music docker compose up -d
```

数据目录挂到容器内 `/data`，并通过 `MUSIC_DIR=/data` 覆盖 JSON 里记录的宿主机绝对路径，
所以歌单 JSON 在宿主机生成、容器里直接生效，改歌单只需 `docker compose restart`。

## 生成歌单

```bash
# 单首/指定歌曲：直接下载
python3 scripts/ytdl.py audio "https://www.youtube.com/watch?v=xxx" --out <数据目录>

# 按歌单文件批量建 playlist.json
python3 scripts/playlist.py build list.txt --out <数据目录>/playlist.json --music-dir <数据目录>
```

歌单只解析元数据、按需懒下载：播放时才拉流，播完自动缓存下一首。

## 接口

| 路径 | 说明 |
|---|---|
| `/` | 播放器页面 |
| `/api/modes` | 模式列表 |
| `/api/playlist?mode=<key>` | 某模式歌单 |
| `/api/lyrics/<i>?mode=<key>` | 歌词（LRCLIB，简体化） |
| `/api/cover/<i>?mode=<key>` | 封面（YouTube 缩略图代理 + 缓存） |
| `/api/download/<i>?mode=<key>` | 下载单曲 |
| `/stream/<i>?mode=<key>` | 在线流（服务端代理，支持 Range） |
| `/music/<文件名>` | 本地已下载音频 |

## 说明

- 音频文件体积大，不进仓库（见 `.gitignore`），只版本化代码与歌单 JSON 结构。
- 容器出网：TUN 模式下直连即可；若走代理，在 `docker-compose.yml` 里配
  `HTTP_PROXY=http://host.docker.internal:<端口>`。
- 详细用法见 `SKILL.md` 与 `references/`。
