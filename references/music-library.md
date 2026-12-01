# 用 yt-dlp 搭一个本地在线音乐库

这个技能不只是下载器，目标是配合小爱音箱（xiaomusic / songloft 那套思路）搭一个「本地在线音乐库」：
歌曲 yt-dlp 下到本地 → 建索引 → HTTP 服务暴露成 URL → 音箱按 URL 自取播放。

## 四层结构

| 层 | 做什么 | 本技能里的对应 |
|---|---|---|
| 文件层 | 一个目录存 mp3，歌名映射到路径 | `audio` 命令下载到 `music/`，文件名按 `-o` 模板 |
| 元数据层 | 歌名/歌手/时长建索引，供搜索展示 | `library` 命令生成 `library.json`（读 tag，tag 无则从文件名「歌手 - 歌名」解析） |
| 服务层 | HTTP 暴露文件，支持 Range（拖动进度条） | `serve` 命令，`/music/<URL编码文件名>`，带 Range / CORS |
| 播放层 | Web 播放器 / 音箱下发 URL | serve 自带一个简易播放器首页；音箱侧下发见下 |

## 接到请求先分流（A 直接做 / B 在线歌单边听边下）

下载前先判断请求类型，这是本技能的固定约定：

- **A · 指定曲目**：用户点了具体歌名/歌手或贴了 URL → 直接下载 → 建索引 → 播放，全程不问。下载时若需搜索，用 `search` 核对第一条是不是原唱/官方版，是翻唱或 Live 就换结果再下。
- **B · 让推荐**：用户只给范围（年代/风格/情绪/歌手名）没给歌名 → 先 `search` 批量取候选（每条 `--limit 3` 看标题频道），挑官方 MV/原唱、剔除 Live 和剪辑版，整理成「序号 · 歌手 - 歌名 · 版本/来源 · 时长」的歌单发给用户，**停下来等确认**，确认后**不要批量下载**，改走下面的在线歌单流程。

判断边界：给了歌手+具体歌名 = A；只给歌手名（「推荐周杰伦的歌曲」）或「来点经典的」= B；拿不准按 B 先问一轮。

## 在线歌单：边听边下（`scripts/playlist.py`）

B 类确认后的标准做法。核心：**不在开始时下载全部，而是当前首在线流播放，播完才下载下一首**，边听边把歌攒到本地库。

```bash
S=scripts; M=<音乐目录>
# list.txt 每行「歌手 - 歌名」或 URL
python3 $S/playlist.py build list.txt --out "$M/playlist.json" --music-dir "$M"
python3 $S/playlist.py serve "$M/playlist.json" --port 8902 --host 0.0.0.0
# 打开 http://localhost:8902/
```

工作机制：

| 环节 | 实现 |
|---|---|
| build | 逐行 `ytsearch1:` 或 URL 解析元数据（标题/歌手/时长/源 URL），写 `playlist.json`；**不下载任何音频**。`ytsearch` 结果在 `entries[0]`，不在顶层 |
| 在线播放 | 浏览器 `<audio>` 指向 `/stream/<i>`；服务端用 `yt-dlp -g` 取直链（缓存 4 分钟），**服务端代理转发**字节给客户端（返回 200，透传 Range 支持拖动），不做 302。直链绑本机出口 IP，必须服务端实时解析、不能写死；这样客户端不碰 YouTube，跨网也能播 |
| 播完下载下一首 | `audio.onended` → `fetch('/api/download/<i+1>')` → 服务端只下这一首、刷新 `library.json`、把该首标 `local=true` → 切播本地文件 |
| 本地优先 | 已下载的首直接走 `/music/<file>`（支持 Range），不再走在线流 |
| 下载全部 | 播放器有「下载全部」按钮，用户主动点才全下 |
| 歌词 | 服务端 `/api/lyrics/<i>` 查公开 LRCLIB，优先 `syncedLyrics`（LRC），`plainLyrics` 作无时间轴兜底；返回前用 OpenCC `tw2s` 转简体，并把「妳」统一成「你」；前端按 `<audio>` 当前时间滚动高亮；结果进程内缓存，浏览器不直连第三方 |
| 多模式 | 每个模式就是一个独立歌单。写 `modes.json`：`{"default":"list","modes":[{"key":"list","name":"列表模式","icon":"♫","desc":"…","file":"hot90s-playlist.json"},…]}`；`serve --modes music/modes.json` 加载全部。列表页与播放页左上角 ☰ 打开左侧抽屉选模式：列表视图下切换只更新歌曲列表，播放页下切换则更新并从头播放。取流/歌词/下载都带 `?mode=<key>` 隔离，下载写回各自歌单文件。加模式 = build 新歌单 + modes.json 加一项，不改代码 |
| 顶部 header | `.hd` 用 `position:sticky;top:0` 常驻顶部，滚动歌曲列表不被盖住；抽屉 `.dw` 与遮罩 `top:var(--hdh)`（`56px + safe-area`）从 header 下方展开，不遮挡 header |

- 在线流走**服务端代理**：服务端用本机出口 IP 取 YouTube 流再转发给客户端，客户端跨网/换网络都能播（浏览器、IINA/VLC 打开 m3u8均可）。但小爱音箱等嵌入式播放器对 Range/长连接支持弱，仍建议播已下载的本地文件。
- 抽屉模式选择器同时适配手机：侧栏宽 `min(82vw,320px)`，顶部/底部用 `env(safe-area-inset-*)` 避开刘海与 Home 条。
- YouTube 在线流是 m4a；浏览器 `<audio>` 可直接播。若某首 403，通常是该源限制，可在 `playlist.json` 里换 `source` 为另一个可用 URL。
- 服务启动时按 `file` 字段扫描音乐目录，已存在的标 `local=true`；下载或改动后重启服务以刷新内存状态。

## 端到端流程

```bash
S=scripts

# 0. 环境与依赖
python3 $S/ytdl.py check

# 1. 下载：关键词搜第一条，或贴 URL；--archive 防重复
python3 $S/ytdl.py audio "周杰伦 晴天" --search yt --out ~/music --archive
python3 $S/ytdl.py audio "https://www.bilibili.com/video/BVxxxx" --out ~/music --archive

# 2. 批量：把 URL 或关键词一行一条写进 list.txt，循环下载
while IFS= read -r line; do
  python3 $S/ytdl.py audio "$line" --search yt --out ~/music --archive
done < list.txt

# 3. 建索引（歌名/歌手来自音频 tag，没有则从 "歌手 - 歌名" 的文件名拆）
python3 $S/ytdl.py library ~/music --print

# 4. 起服务（音箱能访问到的地址，端口别和平台占用冲突）
python3 $S/ytdl.py serve ~/music --port 8901 --host 0.0.0.0
# 浏览器打开 http://<本机局域网IP>:8901/ 试听
```

## 让小爱音箱播放

`serve` 给出的歌曲 URL 形如：

```
http://192.168.1.10:8901/music/%E5%91%A8%E6%9D%B0%E4%BC%A6%20-%20%E6%99%B4%E5%A4%A9.mp3
```

要点：

- **hostname 必须是音箱能访问到的地址**（本机局域网 IP，或公网域名 + 端口映射），不能写 `localhost`/`127.0.0.1`——那样音箱会去连它自己。
- 文件名含中文/空格，务必 URL 编码；`library.json` 里的 `url` 字段已经编好码，直接用。
- 需要外网访问时，把 8901 端口做映射（参见端口转发/frp），或反代到域名。
- 音箱侧如何把 URL 推给它，属于 xiaomusic 的 MiNA 云下发逻辑，不在本技能范围；本技能只负责**把音频准备好并变成可拉取的 URL**。

## 下载派 vs 代理派

- **下载派（本技能）**：yt-dlp 先落地成 mp3 再播。稳定、可离线、不依赖源站；代价是首次下载耗时、占硬盘。适合常听曲目。
- **代理派**：实时把在线流代理出去，即点即播不落盘；依赖源站和代理稳定性。适合长尾试听。

实际做法通常是混合：常听的 `audio` 下载到本地，冷门的走代理。本技能覆盖下载派的全部链路。

## 注意

- 下载内容仅供个人学习使用，注意版权与平台条款。
- `library.json` 是索引快照，增删歌曲后重新跑一次 `library`。
- 音频 tag 里歌手为空时，最省事的做法是下载时用 `%(uploader)s - %(title)s.%(ext)s` 命名，`library` 会自动从文件名拆出歌手。
