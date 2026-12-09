# 在 Windows 上运行：从 Debian 拉取最新提交，再推送到 GitHub
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\deploy\sync-to-github.ps1
#   powershell ... -File ...\sync-to-github.ps1 -AllowPushFailure   # 计划任务用（push 失败不报错）
param(
    [string]$Repo = "$env:USERPROFILE\Documents\serverManager",
    [switch]$AllowPushFailure,
    [string]$LogFile = "$env:USERPROFILE\Documents\serverManager\sync.log"
)

$ErrorActionPreference = 'Stop'

function Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Write-Host $line
    try { Add-Content -Path $LogFile -Value $line -Encoding UTF8 } catch { }
}

function Run-Git([string]$arguments) {
    # 用 cmd 包裹，避免 Windows PowerShell 把 git 的 stderr 当成 ErrorRecord
    $out = & cmd /c "git $arguments 2>&1"
    $code = $LASTEXITCODE
    foreach ($line in @($out)) {
        if ($line -and $line.Trim()) { Log ("  " + $line) }
    }
    return $code
}

if (-not (Test-Path (Join-Path $Repo '.git'))) { throw "不是 git 仓库: $Repo" }
Push-Location $Repo
try {
    Log "[1/3] 从 Debian 拉取..."
    if ((Run-Git "fetch debian") -ne 0) { throw "fetch debian 失败" }

    Log "[2/3] 快进合并 debian/main ..."
    if ((Run-Git "merge --ff-only debian/main") -ne 0) { throw "无法快进（本地有未推送提交或冲突），请手动处理" }

    Log "[3/3] 推送到 GitHub ..."
    $pushCode = Run-Git "push origin main"
    if ($pushCode -ne 0) {
        if ($AllowPushFailure) {
            Log "警告：push 失败（网络或 GitHub 凭据），本地已同步，稍后自动重试"
        }
        else {
            throw "push 失败（检查 GitHub 凭据）"
        }
    }

    Log "完成。最近提交："
    Run-Git "log --oneline -3" | Out-Null
}
finally {
    Pop-Location
}
