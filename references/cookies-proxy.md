# Cookies 与代理

下载需要登录的内容（YouTube 人机校验、私有/会员视频、部分音乐平台）时，cookie 是决定成败的关键。

## 三种给 cookie 的方式

1. **从浏览器直接读（最省事）**
   ```
   yt-dlp --cookies-from-browser chrome URL
   ```
   支持 `chrome` / `safari` / `edge` / `firefox` / `brave`。Mac 上 Chrome 可能弹出钥匙串授权，允许即可。
   在封装脚本里：`--cookies-from-browser chrome`。

2. **Netscape 格式 cookies.txt**
   ```
   yt-dlp --cookies /path/to/cookies.txt URL
   ```
   用浏览器插件「Get cookies.txt LOCALLY」导出，注意只导目标站点。文件含登录态，别外传。
   每次会话 cookie 会过期，报 403 时重新导出。

3. **不用 cookie**：公开视频、B站大部分内容不需要，先不加，失败再补。

## 代理

场景：网络出口受限、源站在境外、或需要指定出口 IP。

```
yt-dlp --proxy http://127.0.0.1:7890 URL
# 带认证
yt-dlp --proxy http://user:pass@host:port URL
# socks5
yt-dlp --proxy socks5://127.0.0.1:1080 URL
```

- 代理只影响 yt-dlp 取元数据和媒体流；音箱/浏览器侧拉取本地库是局域网直连，不受这个代理影响。
- 若走代理仍 403，多半是 cookie 问题而非网络问题。

## 判错顺序

下载失败时按这个顺序排查，别一上来就换源：

1. `yt-dlp --version` —— 旧版本对改版站点最常见失败，先升级。
2. `yt-dlp --dump-single-json --skip-download URL` —— 能不能解析出格式？能解析说明 extractor 没问题，是下载/鉴权问题。
3. 报 403 / bot 校验 —— 补 cookie（方式 1 或 2）。
4. 连接超时 / 读不到 —— 检查代理和网络出口。
5. 解析出的格式全是视频无音频，或要合并 —— 装 ffmpeg。
6. 仍失败 —— 看完整报错里的 extractor 名字，去 yt-dlp GitHub issues 搜该站点的已知问题。
