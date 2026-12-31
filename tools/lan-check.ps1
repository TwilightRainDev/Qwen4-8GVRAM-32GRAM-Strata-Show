#Requires -Version 7.0
<#
  从客户端这一侧验一遍：这个 API 到底能不能用。算是个独立的体检工具，跟启动菜单无关。

  用法（用 launcher/hidden-lan.bat 启动对外层后，key 由启动它的环境提供）：
    pwsh -File .\lan-check.ps1 -BaseUrl http://<本机内网IP>:18211 -ApiKey "抄来的那把"
    pwsh -File .\lan-check.ps1                                   # 验本机那一层，18210
    pwsh -File .\lan-check.ps1 -BaseUrl http://<本机内网IP>:18211 -ApiKeyFile <存放key的文本文件>
    pwsh -File .\lan-check.ps1 -Thinking                         # 连思考过程一起打出来
    pwsh -File .\lan-check.ps1 -NoCleanup                        # 不清理上一轮的残留进程

  密钥来源，按序取第一个非空的：
    1) -ApiKey（命令行直接给，只在这一次进程里）
    2) -ApiKeyFile 指定的文件（整份内容去掉首尾空白）
    3) 环境变量 ANTHROPIC_API_KEY
    4) 环境变量 STRATA_API_KEY
  脚本不写盘、不回显密钥本体，只打前缀和长度，方便确认用的是哪把。

  做四件事：清理上一轮残留、/health、/v1/models、POST /v1/messages，最后打一段可直接
  抄进客户端的配置。
#>
param(
  [string]$BaseUrl    = "http://127.0.0.1:18210",
  [string]$Model      = "",
  [string]$Prompt     = "用一句话说明你是谁。",
  [int]   $MaxTokens  = 512,
  [string]$ApiKeyFile = "",
  [string]$ApiKey     = "",
  [switch]$Thinking,
  [switch]$NoCleanup
)

$ErrorActionPreference = "Stop"
$BaseUrl = $BaseUrl.TrimEnd("/")

# 控制台与管道统一走 UTF-8：Windows 默认 cp936，中文重定向到文件或经管道就成了乱码
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$OutputEncoding = [Text.Encoding]::UTF8

# ---------------------------------------------------------------- 清理上一轮
# 双击一次就多一个窗口，上一轮如果还挂在 pause 上就一直是两个进程（cmd + pwsh）。
# 只动 cmd/pwsh，不碰记事本之类的编辑器；跳过自己和自己的爹；刚起来不到 2 秒的兄弟不动。
function Clear-Stale {
  $self   = $PID
  $parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$self").ParentProcessId
  $young  = (Get-Date).AddSeconds(-2)
  $hit    = @()
  foreach ($p in Get-CimInstance Win32_Process) {
    if ($p.ProcessId -eq $self -or $p.ProcessId -eq $parent) { continue }
    if ("cmd.exe","pwsh.exe","powershell.exe" -notcontains $p.Name) { continue }
    if (-not $p.CommandLine) { continue }
    if ($p.CommandLine -notmatch 'anthropic-api-check') { continue }
    if ($p.CreationDate -and $p.CreationDate -gt $young) { continue }
    try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; $hit += $p.ProcessId } catch {}
  }
  $hit
}

if (-not $NoCleanup) {
  try {
    $gone = @(Clear-Stale)
    if ($gone.Count) {
      Write-Host ("[cleanup] 清掉上一轮残留 " + $gone.Count + " 个进程：pid " + ($gone -join ", ")) -ForegroundColor DarkYellow
    }
  } catch {
    Write-Host "[cleanup] 跳过（$($_.Exception.Message)）" -ForegroundColor DarkYellow
  }
}

# ---------------------------------------------------------------- 密钥与请求
function Get-Key {
  if ($ApiKey) { return $ApiKey.Trim() }
  if ($ApiKeyFile) {
    if (-not (Test-Path $ApiKeyFile)) { throw "密钥文件不存在：$ApiKeyFile" }
    return (Get-Content -Raw -Path $ApiKeyFile).Trim()
  }
  if ($env:ANTHROPIC_API_KEY) { return $env:ANTHROPIC_API_KEY.Trim() }
  if ($env:STRATA_API_KEY)    { return $env:STRATA_API_KEY.Trim() }
  return ""
}

function Invoke-Api {
  param([string]$Method, [string]$Path, [string]$Json)
  $p = @{ Uri = "$BaseUrl$Path"; Method = $Method; Headers = $script:headers
          SkipHttpErrorCheck = $true; TimeoutSec = 600 }
  if ($Json) {
    $p.Body        = [Text.Encoding]::UTF8.GetBytes($Json)
    $p.ContentType = "application/json; charset=utf-8"
  }
  $r = Invoke-WebRequest @p
  $obj = $null
  try { $obj = $r.Content | ConvertFrom-Json } catch { }
  [pscustomobject]@{ Status = [int]$r.StatusCode; Body = $obj; Raw = $r.Content }
}

$script:headers = @{ "anthropic-version" = "2023-06-01" }
$key = Get-Key
if ($key) {
  $script:headers["x-api-key"]     = $key
  $script:headers["Authorization"] = "Bearer $key"
  Write-Host ("key      : {0}…  ({1} chars)" -f $key.Substring(0, [Math]::Min(6, $key.Length)), $key.Length) -ForegroundColor DarkGray
} else {
  Write-Host "key      : 无（按匿名请求发）" -ForegroundColor DarkGray
}
Write-Host "base url : $BaseUrl" -ForegroundColor Cyan

# ---------------------------------------------------------------- 1. 健康检查
$health = $null
try {
  $h = Invoke-Api GET "/health" $null
  if ($h.Status -eq 200 -and $h.Body) {
    $health = $h.Body
    $desc = ($h.Body.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join " "
    Write-Host "[health] ok  $desc" -ForegroundColor Green
  } else {
    Write-Host "[health] HTTP $($h.Status)（跳过，标准 Anthropic 端点没这个接口）" -ForegroundColor DarkYellow
  }
} catch {
  Write-Host "[health] 跳过（$($_.Exception.Message)）" -ForegroundColor DarkYellow
}

# ---------------------------------------------------------------- 2. 模型清单
try {
  $m = Invoke-Api GET "/v1/models" $null
  if ($m.Status -eq 200 -and $m.Body.data) {
    $ids = @($m.Body.data | ForEach-Object { $_.id })
    Write-Host ("[models] ok  " + ($ids -join ", ")) -ForegroundColor Green
    if (-not $Model) { $Model = $ids[0] }
  } else {
    Write-Host "[models] HTTP $($m.Status)（跳过）" -ForegroundColor DarkYellow
  }
} catch {
  Write-Host "[models] 跳过（$($_.Exception.Message)）" -ForegroundColor DarkYellow
}
if (-not $Model) { $Model = if ($health -and $health.model) { $health.model } else { "claude-3-5-sonnet-20241022" } }
Write-Host "model    : $Model" -ForegroundColor Cyan

# ---------------------------------------------------------------- 3. 一次真对话
$json = @{ model = $Model; max_tokens = $MaxTokens
           messages = @(@{ role = "user"; content = $Prompt }) } | ConvertTo-Json -Depth 8

Write-Host ""
Write-Host "POST /v1/messages  max_tokens=$MaxTokens" -ForegroundColor Cyan
$sw = [Diagnostics.Stopwatch]::StartNew()
try {
  $r = Invoke-Api POST "/v1/messages" $json
} catch {
  $sw.Stop()
  $msg = $_.Exception.Message
  Write-Host "[messages] 连接失败：$msg" -ForegroundColor Red
  if     ($msg -match "resolve|No such host|名称")      { Write-Host "           -> 名字解析不到：核对 -BaseUrl（别写成 https;//）" -ForegroundColor Yellow }
  elseif ($msg -match "refused|积极拒绝|timed out|超时") { Write-Host "           -> 端口不通：服务在跑吗、host 是否只听 127.0.0.1、防火墙放了吗" -ForegroundColor Yellow }
  exit 1
}
$sw.Stop()

if ($r.Status -ne 200) {
  Write-Host "[messages] HTTP $($r.Status)" -ForegroundColor Red
  Write-Host $r.Raw -ForegroundColor Red
  if ($r.Status -in 401, 403) { Write-Host "           -> 端点要密钥：核对 -ApiKeyFile / 环境变量里的那把" -ForegroundColor Yellow }
  exit 1
}

$o     = $r.Body
$secs  = $sw.Elapsed.TotalSeconds
$think = @($o.content | Where-Object { $_.type -eq "thinking" } | ForEach-Object { $_.thinking })
$text  = (@($o.content | Where-Object { $_.type -eq "text" } | ForEach-Object { $_.text }) -join "").Trim()
$in    = if ($o.usage) { $o.usage.input_tokens }  else { "?" }
$out   = if ($o.usage) { $o.usage.output_tokens } else { "?" }

Write-Host "[messages] ok" -ForegroundColor Green
Write-Host "  stop_reason : $($o.stop_reason)"
Write-Host "  usage       : in=$in out=$out"
Write-Host ("  耗时        : {0:N2} s" -f $secs)
if ($out -ne "?" -and [double]$out -gt 0 -and $secs -gt 0) {
  Write-Host ("  速度        : {0:N1} tok/s（含预填充，短提示词下不代表解码速度）" -f ($out / $secs))
}
Write-Host ""
if ($text) { Write-Host $text } else { Write-Host "(没有 text 块：max_tokens 太小，额度全被 thinking 吃了，调大 -MaxTokens 再看)" -ForegroundColor Yellow }
if ($Thinking -and $think.Count) {
  Write-Host ""
  Write-Host "--- thinking ---" -ForegroundColor DarkGray
  Write-Host ($think -join "`n") -ForegroundColor DarkGray
}

# ---------------------------------------------------------------- 4. 可抄的配置
# 只描述"这台机器上的服务"。BaseUrl 指向本机时，顺便探一下内网地址通不通。
$uri     = [Uri]$BaseUrl
$isLocal = $uri.Host -in "127.0.0.1", "localhost", "::1", "0.0.0.0"
$port    = if ($uri.IsDefaultPort) { if ($uri.Scheme -eq "https") { 443 } else { 80 } } else { $uri.Port }

$lan = @()
if ($isLocal) {
  try {
    $lan = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
             Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
             Select-Object -ExpandProperty IPAddress -Unique)
  } catch { }
}

function Test-Port([string]$HostName, [int]$Port, [int]$Ms = 700) {
  $c = [Net.Sockets.TcpClient]::new()
  try   { return $c.ConnectAsync($HostName, $Port).Wait($Ms) -and $c.Connected }
  catch { return $false }
  finally { $c.Dispose() }
}

$loopOk = Test-Port "127.0.0.1" $port
$reach  = @()
if ($isLocal) {
  foreach ($ip in $lan) { $reach += [pscustomobject]@{ Url = "http://{0}:{1}" -f $ip, $port; Ok = (Test-Port $ip $port) } }
}

$live  = @($reach | Where-Object Ok)
$base  = if ($live.Count) { $live[0].Url } elseif ($isLocal) { "$($uri.Scheme)://127.0.0.1:$port" } else { $BaseUrl }
$ctx   = if ($health -and $health.max_context) { $health.max_context } else { "?" }
$img   = if ($health) { if ($health.images) { "支持" } else { "不支持" } } else { "?" }
$need  = if ($health) { if ($health.api_key) { "必须（端点启用了 api_key）" } else { "不校验（api_key=false），随便填或留空" } } else { "未知" }
$memo  = if ($key) { "<用你填的那把>" } else { "<留空即可>" }

Write-Host ""
Write-Host "======================== 复制这段去配客户端 ========================" -ForegroundColor Cyan
Write-Host "协议      Anthropic Messages（/v1/messages、/v1/models）"
Write-Host "Base URL  $base"
Write-Host "模型名    $Model"
Write-Host "API Key   $need"
Write-Host "上下文    $ctx tokens"
Write-Host "图片      $img"
if ($isLocal) {
  Write-Host ""
  Write-Host "这台机器上的地址：" -ForegroundColor DarkGray
  if ($loopOk) { Write-Host "  http://127.0.0.1:$port   已通（本机自己用）" -ForegroundColor Green }
  else         { Write-Host "  http://127.0.0.1:$port   不通：服务没在跑" -ForegroundColor Red }
  foreach ($x in $reach) {
    if ($x.Ok) { Write-Host ("  {0}   已通（另一台设备用这个）" -f $x.Url) -ForegroundColor Green }
    else       { Write-Host ("  {0}   这个地址不通（这一层只听本机，或这张网卡不在同一网段）" -f $x.Url) -ForegroundColor DarkYellow }
  }
  if ($loopOk -and -not $live.Count) {
    Write-Host "  内网地址都不通：本机这一层只听 127.0.0.1。要让别的设备能用，去启动菜单选 3 并回答 y，它会在 18211 起一个要 key 的对外层" -ForegroundColor DarkYellow
  }
}
Write-Host ""
Write-Host "环境变量形式：" -ForegroundColor DarkGray
Write-Host "ANTHROPIC_BASE_URL=$base"
Write-Host "ANTHROPIC_API_KEY=$memo"
Write-Host "ANTHROPIC_MODEL=$Model"
Write-Host "==================================================================" -ForegroundColor Cyan
