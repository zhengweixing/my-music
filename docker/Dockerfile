# 音乐播放器服务镜像
# 数据（JSON 歌单 + 已下载音频）通过 volume 挂载到 /data，镜像本身不含歌曲。
# 构建上下文 = 本 skill 根目录（见 docker-compose.yml 的 context: ..）
FROM docker.m.daocloud.io/library/python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MUSIC_DIR=/data

# ffmpeg: yt-dlp 抽音频/合并; ca-certificates: HTTPS; 编译工具兜底 opencc
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg ca-certificates curl unzip build-essential \
    && rm -rf /var/lib/apt/lists/*

# deno: yt-dlp 的 JS runtime，用于 YouTube 的签名/格式提取（否则部分格式缺失）
# 直接下载官方 aarch64 二进制，比 install.sh 在构建阶段更可靠
RUN curl -fsSL -o /tmp/deno.zip \
        https://github.com/denoland/deno/releases/latest/download/deno-aarch64-unknown-linux-gnu.zip \
    && unzip -o /tmp/deno.zip -d /usr/local/bin \
    && chmod +x /usr/local/bin/deno \
    && rm -f /tmp/deno.zip \
    && deno --version

RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
        yt-dlp yt-dlp-ejs opencc-python-reimplemented mutagen

WORKDIR /app
COPY scripts/playlist.py scripts/ytdl.py /app/

EXPOSE 8902

CMD ["python", "playlist.py", "serve", "--modes", "/data/modes.json", \
     "--port", "8902", "--host", "0.0.0.0"]
