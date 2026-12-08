#!/usr/bin/env bash
# 在当前源码目录部署叙光。用登录账号执行 bash deploy/deploy.sh。
# Python 3.12+ 和 uv 由服务器预先提供，公网入口另行配置。
set -euo pipefail

if (( EUID == 0 )); then
    printf '请用登录账号执行 bash deploy/deploy.sh，脚本会在注册服务时调用 sudo。\n' >&2
    exit 1
fi

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
APP_USER="$(id -un)"
UV_BIN="$(command -v uv || true)"
UV_BIN="${UV_BIN:-$HOME/.local/bin/uv}"
if [[ ! -x "$UV_BIN" ]]; then
    printf '找不到已安装的 uv，请检查 PATH 或 %s。\n' "$UV_BIN" >&2
    exit 1
fi

cd "$APP_DIR"
printf '检查项目的 Python 依赖\n'
"$UV_BIN" sync --frozen --no-dev --no-python-downloads --python /usr/bin/python3

mkdir -p -m 700 .data
if [[ ! -e .env ]]; then
    install -m 600 .env.example .env
fi
chmod 600 .env
.venv/bin/python - <<'PY'
from secrets import token_urlsafe

from dotenv import dotenv_values, set_key

password = dotenv_values(".env").get("APP_PASSWORD")
if not password or password in {"armin", "change-this-password"}:
    set_key(".env", "APP_PASSWORD", token_urlsafe(24))
    print("已在 .env 中生成叙光登录密码。")
PY
chmod 600 .env

printf '注册并启动 systemd 服务\n'
sudo tee /etc/systemd/system/xuguang.service >/dev/null <<EOF
[Unit]
Description=Xuguang novel writing assistant
After=network-online.target
Wants=network-online.target

[Service]
User=$APP_USER
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart="$APP_DIR/.venv/bin/python" server.py --host 127.0.0.1 --port 8010
Restart=always
RestartSec=3
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
PrivateDevices=true
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths="$APP_DIR"
BindPaths="$APP_DIR/.data"
ReadWritePaths="$APP_DIR/.data"
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable xuguang.service
sudo systemctl restart xuguang.service

printf '检查本机访问 http://127.0.0.1:8010/api/health\n'
if ! curl -fs --retry 20 --retry-delay 1 --retry-connrefused --max-time 2 http://127.0.0.1:8010/api/health; then
    sudo journalctl -u xuguang.service -n 30 --no-pager
    exit 1
fi
printf '\n运行配置在 %s/.env\n' "$APP_DIR"
