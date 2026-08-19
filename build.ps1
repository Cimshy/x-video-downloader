$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$assetsDir = Join-Path $projectRoot 'assets'
$ffmpegTarget = Join-Path $assetsDir 'ffmpeg.exe'

if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
    throw '未找到项目虚拟环境，请先创建 .venv 并安装 requirements.txt。'
}

New-Item -ItemType Directory -Force -Path $assetsDir | Out-Null
$ffmpegBinDir = Join-Path $projectRoot '.venv\Lib\site-packages\imageio_ffmpeg\binaries'
$ffmpegSource = Get-ChildItem -LiteralPath $ffmpegBinDir -Filter 'ffmpeg*.exe' -File |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $ffmpegSource -or -not (Test-Path -LiteralPath $ffmpegSource -PathType Leaf)) {
    throw '未找到 FFmpeg 文件。'
}
Copy-Item -LiteralPath $ffmpegSource -Destination $ffmpegTarget -Force

Push-Location $projectRoot
try {
    & $pythonExe -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name 'X视频下载器' `
        --collect-all 'yt_dlp' `
        --collect-all 'curl_cffi' `
        --collect-all 'yt_dlp_ejs' `
        --collect-data 'certifi' `
        --add-binary 'assets\ffmpeg.exe;.' `
        'app.py'
    if ($LASTEXITCODE -ne 0) {
        throw "打包失败，退出代码：$LASTEXITCODE"
    }
}
finally {
    Pop-Location
}

Write-Host "打包完成：$projectRoot\dist\X视频下载器.exe"
