<#
.SYNOPSIS
    打包期末作业交付压缩包（issue #12）。

.DESCRIPTION
    按任务书命名收集源码 / README / 小论文 / requirements / 截图，排除 .venv、.git、.tool、__pycache__ 等本机产物；
    打包后校验压缩包内容并列出缺失的交付项。小论文与截图未就绪时可先加 -SkipMissing 出草稿包。

.PARAMETER OutputDir
    产物目录（相对仓库根，默认 dist）。

.PARAMETER SkipMissing
    缺失交付项时只告警、不返回失败。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/package.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/package.ps1 -SkipMissing
#>
param(
    [string]$OutputDir = "dist",
    [switch]$SkipMissing
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$zipName = "新闻4要素__2024级软件工程3班__罗铭熙+丁铭+刘雨杰+谢诗祺_.zip"
$outDir = Join-Path $root $OutputDir
$zipPath = Join-Path $outDir $zipName
$staging = Join-Path ([IO.Path]::GetTempPath()) ("pkg-" + [guid]::NewGuid().ToString("N"))

# 需要整体收进包的目录 / 文件（相对仓库根）
$items = @(
    "src", "tests", "data", "docs", "scripts",
    "pyproject.toml", "poetry.lock", "requirements.txt", "requirements-dev.txt", "README.md"
)

# 小论文与截图是任务书要求的交付项，未就绪时在校验阶段列为缺失
$paper = Get-ChildItem -Path $root -Filter "小论文*.md" -File -Recurse -ErrorAction SilentlyContinue |
    Select-Object -First 1
$shotsDir = Join-Path $root "screenshots"

New-Item -ItemType Directory -Path $staging -Force | Out-Null
try {
    foreach ($item in $items) {
        $source = Join-Path $root $item
        if (Test-Path $source) {
            Copy-Item -Path $source -Destination $staging -Recurse -Force
        }
    }
    if ($paper -and $paper.DirectoryName -eq $root) {
        Copy-Item -Path $paper.FullName -Destination $staging -Force
    }
    if (Test-Path $shotsDir) {
        Copy-Item -Path $shotsDir -Destination $staging -Recurse -Force
    }

    # 清掉本机产物，避免 __pycache__ 混进包里
    Get-ChildItem -Path $staging -Recurse -Directory -Force |
        Where-Object { $_.Name -in @("__pycache__", ".pytest_cache") } |
        Remove-Item -Recurse -Force

    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    if (Test-Path $zipPath) {
        Remove-Item $zipPath -Force
    }
    Compress-Archive -Path (Join-Path $staging "*") -DestinationPath $zipPath -Force
}
finally {
    Remove-Item $staging -Recurse -Force -ErrorAction SilentlyContinue
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($zipPath)
try {
    # Compress-Archive 在 Windows 上写出反斜杠分隔的条目，这里统一成 / 便于校验
    $entries = @($archive.Entries | ForEach-Object { $_.FullName -replace "\\", "/" })
}
finally {
    $archive.Dispose()
}

$missing = @()
if (-not ($entries | Where-Object { $_ -like "src/*" })) { $missing += "src/ 源码" }
if (-not ($entries -contains "README.md")) { $missing += "README.md" }
if (-not ($entries -contains "requirements.txt")) { $missing += "requirements.txt" }
if (-not ($entries | Where-Object { $_ -like "*/小论文*.md" -or $_ -like "小论文*.md" })) {
    $missing += "小论文（docs/小论文*.md）"
}
if (-not ($entries | Where-Object { $_ -like "screenshots/*.png" })) {
    $missing += "截图（screenshots/*.png）"
}

$forbidden = @($entries | Where-Object {
    $_ -match "(^|/)(\.venv|\.git|\.tool|__pycache__|\.pytest_cache)(/|$)"
})

Write-Host "已生成：$zipPath"
Write-Host ("条目数：{0}" -f $entries.Count)
if ($forbidden.Count -gt 0) {
    Write-Host "包含禁止项：" -ForegroundColor Red
    $forbidden | ForEach-Object { Write-Host "  $_" }
    exit 1
}
if ($missing.Count -gt 0) {
    Write-Host "缺少交付项：" -ForegroundColor Yellow
    $missing | ForEach-Object { Write-Host "  $_" }
    if (-not $SkipMissing) {
        exit 1
    }
    Write-Host "（-SkipMissing：已输出草稿包，交付前需补齐上述内容）" -ForegroundColor Yellow
}
Write-Host "校验通过" -ForegroundColor Green
exit 0
