param(
    [int]$Port = 8010,
    [switch]$Reload
)

# 叙光 · 手机访问启动脚本
# 用法：右键用 PowerShell 运行，或执行
#   powershell -ExecutionPolicy Bypass -File .\start_lan.ps1

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}

# 默认路由所在网卡的 IPv4，就是手机应访问的局域网地址
$route = Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
    Sort-Object RouteMetric | Select-Object -First 1
$lanIp = $null
if ($route) {
    $lanIp = (Get-NetIPAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "169.254.*" -and $_.IPAddress -ne "127.0.0.1" } |
        Select-Object -First 1).IPAddress
}

Write-Host ""
Write-Host "  叙光 · 小说创作助手" -ForegroundColor Yellow
Write-Host "  ----------------------------------------"
Write-Host ("  本机访问   http://127.0.0.1:{0}" -f $Port)

if ($lanIp) {
    Write-Host ("  局域网访问 http://{0}:{1}" -f $lanIp, $Port) -ForegroundColor Green
    Write-Host "  手机与电脑需连接同一个 Wi-Fi"
} else {
    Write-Host "  未找到局域网地址，请检查网络连接" -ForegroundColor Yellow
}

if (Get-Command tailscale -ErrorAction SilentlyContinue) {
    try {
        $status = tailscale status --json 2>$null | ConvertFrom-Json
        $dns = $status.Self.DNSName
        if ($dns) {
            Write-Host ("  Tailscale  https://{0}" -f $dns.TrimEnd(".")) -ForegroundColor Green
        }
    } catch {
        Write-Host "  Tailscale 已安装但未登录，执行 tailscale up 完成登录" -ForegroundColor Yellow
    }
}

$rule = Get-NetFirewallRule -DisplayName "叙光 8010" -ErrorAction SilentlyContinue
if (-not $rule) {
    Write-Host ""
    Write-Host "  如果手机打不开，请用「管理员 PowerShell」执行一次：" -ForegroundColor Yellow
    Write-Host ("  New-NetFirewallRule -DisplayName `"叙光 {0}`" -Direction Inbound -Protocol TCP -LocalPort {0} -Action Allow" -f $Port)
}

$existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host ""
    Write-Host ("  端口 {0} 已被占用，叙光可能已经在运行。" -f $Port) -ForegroundColor Yellow
    Write-Host "  如需重启，请先关闭占用该端口的进程（Ctrl+C 或任务管理器）。"
    exit 1
}

Write-Host ""
Write-Host "  正在启动，按 Ctrl+C 停止服务..." -ForegroundColor DarkGray
Write-Host ""

$serverArgs = @("server.py", "--host", "0.0.0.0", "--port", "$Port")
if ($Reload) {
    $serverArgs += "--reload"
}
& $python @serverArgs
