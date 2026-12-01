#!/usr/bin/env bash
# 音乐播放器：纯 docker 命令启动（不依赖 docker compose）
#
#   ./run.sh            构建镜像并启动容器（默认动作）
#   ./run.sh build      只构建镜像
#   ./run.sh restart    重启容器（改完代码/歌单后）
#   ./run.sh stop       停止并删除容器
#   ./run.sh logs       跟踪日志
#   ./run.sh status     查看状态
#
# 可用环境变量：
#   MUSIC_DATA_DIR  数据目录（JSON 歌单 + 音频），默认下面 DATA_DIR
#   PORT            对外端口，默认 8902
#   PUBLIC_BASE_URL 对外域名（写 m3u8/分享链接用），默认下面 PUBLIC_BASE_URL
#   SITE_NAME       站点名，默认「我的音乐」
#   PROXY_URL       需要走代理时填 http://host.docker.internal:<端口>（TUN 模式下不用设）
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$DIR/.." && pwd)"

IMAGE="${IMAGE:-my-music:latest}"
NAME="${NAME:-my-music}"
PORT="${PORT:-8902}"
DATA_DIR="${MUSIC_DATA_DIR:-/Users/kenneth/MyProject/Workbuddy AI/Claw/music}"

# 对外域名：直接在这里改，或者启动时用环境变量覆盖
#   PUBLIC_BASE_URL=https://music.example.com ./run.sh
PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://music.uzyiot.com:10893}"
SITE_NAME="${SITE_NAME:-我的音乐}"

build() {
  echo "==> 构建镜像 ${IMAGE}（上下文 ${ROOT}）"
  docker build -t "$IMAGE" -f "$DIR/Dockerfile" "$ROOT"
}

run() {
  local args=(
    run -d --name "$NAME"
    --restart unless-stopped
    -p "$PORT:8902"
    --add-host host.docker.internal:host-gateway
    -e MUSIC_DIR=/data
    -e "PUBLIC_BASE_URL=$PUBLIC_BASE_URL"
    -e "SITE_NAME=$SITE_NAME"
    -e NO_PROXY=localhost,127.0.0.1,192.168.0.0/16,10.0.0.0/8
  )
  if [ -n "${PROXY_URL:-}" ]; then
    args+=(-e "HTTP_PROXY=$PROXY_URL" -e "HTTPS_PROXY=$PROXY_URL")
    echo "==> 使用代理 $PROXY_URL"
  fi
  args+=(-v "$DATA_DIR:/data" "$IMAGE")

  echo "==> 数据目录 $DATA_DIR -> /data"
  echo "==> 对外域名 ${PUBLIC_BASE_URL} 站点名「${SITE_NAME}」"
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker "${args[@]}" >/dev/null
  echo "==> 已启动：http://127.0.0.1:$PORT/"
}

case "${1:-up}" in
  build)   build ;;
  up)      build && run ;;
  restart) run ;;
  stop)    docker rm -f "$NAME" >/dev/null 2>&1 && echo "已停止 $NAME" || echo "$NAME 未在运行" ;;
  logs)    docker logs -f "$NAME" ;;
  status)  docker ps --filter "name=$NAME" --format "{{.Status}} | {{.Ports}}" ;;
  *)       echo "用法: $0 [up|build|restart|stop|logs|status]"; exit 1 ;;
esac
