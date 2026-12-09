# 在 Windows 上运行：从 Debian 拉取最新提交，再推送到 GitHub
# 用法：powershell -ExecutionPolicy Bypass -File .\deploy\sync-to-github.ps1
# 前提：本机仓库已克隆，remote "debian" 指向 Debian，"origin" 指向 GitHub
param(
    [string]$Repo = "$env:USERPROFILE\Documents\serverManager"
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path (Join-Path $Repo '.git'))) { throw "不是 git 仓库: $Repo" }
Push-Location $Repo
try {
    Write-Host "[1/3] 从 Debian 拉取..."
    git fetch debian
    if ($LASTEXITCODE -ne 0) { throw "fetch debian 失败" }

    Write-Host "[2/3] 快进合并 debian/main ..."
    git merge --ff-only debian/main
    if ($LASTEXITCODE -ne 0) { throw "无法快进（本地有未推送提交或冲突），请手动处理" }

    Write-Host "[3/3] 推送到 GitHub ..."
    git push origin main
    if ($LASTEXITCODE -ne 0) { throw "push 失败（检查 GitHub 凭据）" }

    Write-Host "`n完成。最近提交："
    git log --oneline -3
}
finally {
    Pop-Location
}
