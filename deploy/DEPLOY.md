# 叙光 · 部署与运维手册

当前部署方式是 **登录账号 + systemd + Tailscale Funnel**：

- 不再使用 Caddy / Nginx
- 不再创建独立的 `xuguang` 系统账号
- 服务只监听 `127.0.0.1:8010`，公网 HTTPS 由 Tailscale 终止

## 0. 架构

```text
手机 / 桌面浏览器
        │  HTTPS（Tailscale 自动证书）
        ▼
Tailscale Funnel
  vm-0-11-ubuntu.tailb7a68c.ts.net
        │  http://127.0.0.1:8010
        ▼
uvicorn（systemd: xuguang.service）
        │
        └── .data/  SQLite checkpoint + sessions JSON
```

当前实例：

| 项 | 值 |
|---|---|
| 公网地址 | <https://vm-0-11-ubuntu.tailb7a68c.ts.net/> |
| 安装目录 | 仓库所在目录（脚本自动识别，下文以 `~/ds-novel` 为例） |
| 运行账号 | 执行部署脚本的登录账号（`ubuntu`） |
| 服务名 | `xuguang.service` |
| 本机监听 | `127.0.0.1:8010` |
| 公网入口 | Tailscale Funnel |

---

## 1. 前置条件

服务器需要：

| 依赖 | 检查命令 | 说明 |
|---|---|---|
| Ubuntu 24.04 | `lsb_release -ds` | 脚本假定 `/usr/bin/python3` 为 3.12+ |
| Python 3.12+ | `/usr/bin/python3 --version` | 低于 3.12 时 `uv sync` 会失败 |
| uv | `uv --version` | 找不到时通常在 `~/.local/bin/uv` |
| sudo | `sudo -v` | 脚本内部写 systemd 服务时需要 |
| Tailscale | `tailscale status` | 已登录，且已启用 Funnel |
| curl | `curl --version` | 部署后的健康检查使用 |

---

## 2. 上传代码

本机 PowerShell：

```powershell
cd D:\my_git_project

tar -czf ds-novel-src.tgz `
  --exclude=ds-novel/.venv `
  --exclude=ds-novel/.data `
  --exclude=ds-novel/.git `
  --exclude=ds-novel/.access `
  --exclude=ds-novel/__pycache__ `
  --exclude=ds-novel/.pytest_cache `
  --exclude=ds-novel/.ruff_cache `
  ds-novel

scp -i C:\Users\19402\.ssh\tencent_cloud ds-novel-src.tgz ubuntu@139.199.61.247:/tmp/
```

服务器上解包到安装目录：

```bash
mkdir -p ~/ds-novel
tar -xzf /tmp/ds-novel-src.tgz -C ~/ds-novel --strip-components=1
```

上传包不包含 `.env` 和 `.data`，所以重复上传不会覆盖线上密钥和历史记录。

---

## 3. 执行部署

```bash
cd ~/ds-novel
bash deploy/deploy.sh
```

脚本会用当前登录账号执行，内部按需调用 `sudo`。它依次完成：

1. `uv sync --frozen --no-dev --no-python-downloads --python /usr/bin/python3` 安装依赖
2. 创建 `.data/`（权限 700）和 `.env`（权限 600）
3. 如果 `APP_PASSWORD` 为空、仍是 `armin` 或 `change-this-password`，自动生成随机密码
4. 写入 `/etc/systemd/system/xuguang.service`
5. `daemon-reload`、`enable`、`restart`
6. 轮询 `http://127.0.0.1:8010/api/health`，失败时打印最近 30 行日志

脚本是幂等的，更新代码后重复执行即可。

> 脚本假定服务器已经装好 `uv` 和 Python 3.12+，不会自动安装系统包。这是当前方案与旧版部署脚本最大的区别。

---

## 4. 登录信息与模型密钥

查看自动生成的登录信息：

```bash
grep '^APP_USERNAME=' .env
grep '^APP_PASSWORD=' .env
```

`APP_USERNAME` 默认是 `admin`。第一次登录后建议改成自己的强密码：

```bash
nano .env

# 修改后必须重启
sudo systemctl restart xuguang
```

模型密钥同样在 `.env`：

```dotenv
OPENAI_API_KEY=sk-...
```

模型名称、接口地址和输出上限在 `config/llm.json`，修改后也需要重启服务。

---

## 5. 公网入口（Tailscale）

当前实例使用 Funnel，公网地址：

```text
https://vm-0-11-ubuntu.tailb7a68c.ts.net/
```

检查状态：

```bash
tailscale serve status
tailscale funnel status
```

重新建立入口：

```bash
# 公网可访问（当前使用的方式）
sudo tailscale funnel --bg 8010

# 或者：仅 tailnet 内设备可访问
sudo tailscale serve --bg 8010
```

关闭入口：

```bash
sudo tailscale funnel reset
sudo tailscale serve reset
```

注意事项：

- Funnel 只支持 `443`、`8443`、`10000`，`--bg 8010` 表示用 443 转发到本机 8010。
- 第一次启用 Funnel 时，CLI 会提示到 Tailscale 管理台开启，按提示操作即可。
- 公网 URL 由**机器名 + tailnet 名**组成，修改主机名或更换 tailnet 会导致地址变化，已安装的 PWA/APK 会失效。
- Funnel 面向整个互联网，应用登录是唯一的访问控制，`APP_PASSWORD` 必须是强密码。

---

## 6. 验证

本机：

```bash
curl -fsS http://127.0.0.1:8010/api/health
```

公网：

```bash
curl -fsS https://vm-0-11-ubuntu.tailb7a68c.ts.net/api/health
```

预期：

```json
{"status":"ok","model":"...","configured":true,"persistence":"sqlite-checkpoint + json-sessions"}
```

`configured` 为 `false` 说明 `.env` 里没有 `OPENAI_API_KEY`。

页面验证：

1. 浏览器打开公网地址，用 `admin` + `.env` 里的密码登录
2. 发一条长回复，文字应逐段出现
3. Android Chrome 菜单 → 安装应用；iOS Safari 分享 → 添加到主屏幕
4. 桌面 Chrome 地址栏右侧出现安装图标

---

## 7. 日常运维

### 日志

```bash
journalctl -u xuguang -f
journalctl -u xuguang -n 100 --no-pager
```

### 更新

重新上传代码后：

```bash
cd ~/ds-novel
bash deploy/deploy.sh
```

`.env`、`.data` 会保留，服务自动重启。

### 重启 / 停止

```bash
sudo systemctl restart xuguang
sudo systemctl stop xuguang
```

### 查看实际生效的 unit

```bash
systemctl cat xuguang
```

### 备份

```bash
mkdir -p ~/backups/xuguang
tar -czf ~/backups/xuguang/data-$(date +%F-%H%M).tgz -C ~/ds-novel .data
```

`.data/` 里包含 `auth_secret`，恢复它可以让现有登录态继续有效。

### 恢复

```bash
sudo systemctl stop xuguang
tar -xzf ~/backups/xuguang/data-YYYY-MM-DD-HHMM.tgz -C ~/ds-novel
sudo systemctl start xuguang
```

---

## 8. 排错

| 现象 | 排查 |
|---|---|
| `找不到已安装的 uv` | 把 `~/.local/bin` 加进 PATH，或直接执行 `~/.local/bin/uv --version` |
| `uv sync` 报 Python 版本不满足 | `/usr/bin/python3 --version` 必须 ≥ 3.12；22.04 默认 3.10，需要换 24.04 或调整脚本 |
| 服务启动失败，`status=226/NAMESPACE` | 检查 `APP_DIR` 是否存在；`systemctl cat xuguang` 看 `BindReadOnlyPaths` |
| 本机 health 正常，公网 502/404 | `tailscale funnel status` 看目标端口；重新执行 `sudo tailscale funnel --bg 8010` |
| 登录提示用户名或密码错误 | `grep APP_PASSWORD .env`；用户名默认 `admin`；连续失败 8 次会限流 5 分钟 |
| 登录后一直转圈 | `curl -i https://域名/api/auth/me` 看是否 401；确认浏览器没有禁用 Cookie |
| 回复一次性出现 | 当前链路是 Funnel 直连 uvicorn，没有额外反向代理；如果以后加 Caddy/Nginx，必须 `flush_interval -1` / `proxy_buffering off` |
| `configured: false` | `.env` 没有 `OPENAI_API_KEY`，修改后 `sudo systemctl restart xuguang` |
| 修改 `.env` 不生效 | 环境变量只在进程启动时读取，必须重启服务 |
| 手机装不上 PWA | 必须是 HTTPS；检查 `/manifest.webmanifest`、`/sw.js` 是否 200 |

---

## 9. 安全清单

- [ ] `APP_PASSWORD` 已改成长随机密码，不是 `armin` / `change-this-password`
- [ ] `.env` 权限是 `600`，只存在于服务器
- [ ] `.data/` 定期备份
- [ ] `8010` 没有对公网开放，只监听 `127.0.0.1`
- [ ] 只用 Funnel 暴露 443；不需要公网时改用 `tailscale serve`
- [ ] Tailscale 管理台启用了设备审批 / ACL
- [ ] 服务器 SSH 只允许密钥登录，安全组 22 只对自己的 IP 开放
- [ ] `.access/`、`.env`、`.data/` 不在 Git 中

---

## 10. 以后换成自有域名

Tailscale Funnel 的地址跟 tailnet 绑定，适合自用，不适合作为长期分发入口。如果要给 APK 固定地址或上架，建议换成自己的域名 + Caddy/Nginx：

```caddy
novel.example.com {
    reverse_proxy 127.0.0.1:8010 {
        flush_interval -1
    }
}
```

流式输出仍然是关键：Caddy 用 `flush_interval -1`，Nginx 用 `proxy_buffering off` 并放宽 `proxy_read_timeout`。
