#!/bin/bash
# 清影 · 双击启动（或重启）：解析服务(8051) + H5 页面(8070)
cd "$(dirname "$0")"
DIR="$(pwd)"
PY="$DIR/.venv/bin/python"
export API_ONLY=true

# 0) 先停掉旧进程，保证 .env 改动生效
lsof -ti:8051 2>/dev/null | xargs kill 2>/dev/null
lsof -ti:8070 2>/dev/null | xargs kill 2>/dev/null
sleep 1

# 1) 解析服务
(cd "$DIR/vendor-media-parser" && API_ONLY=true WEB_PORT=8051 nohup "$PY" app.py > "$DIR/parser.log" 2>&1 &)
for i in $(seq 1 30); do
  sleep 0.5
  curl -s --max-time 2 http://127.0.0.1:8051/api/health >/dev/null 2>&1 && break
done

# 2) H5 外壳
nohup "$PY" "$DIR/qingying_web.py" > "$DIR/web.log" 2>&1 &
for i in $(seq 1 20); do
  sleep 0.5
  curl -s --max-time 2 http://127.0.0.1:8070/api/ping >/dev/null 2>&1 && break
done

open "http://127.0.0.1:8070"
