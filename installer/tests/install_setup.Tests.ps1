[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('cuda', 'universal')][string]$Profile,
    [string]$OnlineDirectory,
    [ValidatePattern('^[0-9a-fA-F]{64}$')][string]$RuntimeSHA256,
    [string]$VerificationRoot
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$installer = Join-Path $repoRoot "installer\Output\$Profile\NearMate-$Profile-setup.exe"
if ($OnlineDirectory) {
    $installer = Join-Path $OnlineDirectory "NearMate-$Profile-runtime.exe"
    if (-not $RuntimeSHA256 -or (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ne $RuntimeSHA256) {
        throw '在线组件与构建摘要不符'
    }
}
$work = Join-Path $repoRoot ".artifacts\installation-tests\$Profile-$([guid]::NewGuid())"
# 有些原生库会留下空的缓存目录。每次验收使用短且独立的路径，绝不复用或清理旧目录。
$installDirectory = Join-Path $repoRoot ".artifacts\NearMate $([guid]::NewGuid().ToString('N').Substring(0, 8))"
$uninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8D5D75A7-8E4F-4F7D-9E1D-5A7E1A7E9D01}_is1'

# 实际安装会登记同一应用标识；已有用户安装时停止，不能覆盖它来做测试。
foreach ($hive in @('HKCU:', 'HKLM:')) {
    if (Test-Path -LiteralPath "$hive\$uninstallKey") { throw '本机已有 NearMate 安装，不能执行隔离安装测试' }
}
foreach ($folder in ([Environment]::GetFolderPath('Desktop')), ([Environment]::GetFolderPath('Programs'))) {
    if (Test-Path -LiteralPath (Join-Path $folder 'NearMate.lnk')) { throw '已有 NearMate 快捷方式，不能进入隔离安装测试' }
}
if (Get-Process -Name 'NearMate' -ErrorAction SilentlyContinue) { throw '请先结束已有的 NearMate 实例' }
if (-not (Test-Path -LiteralPath $installer)) { throw "缺少安装程序：$installer" }
# 下载的 EXE 可能需要在桌面确认。非交互测试只跑本机编译产物，不更改来源标记。
if (-not [Environment]::UserInteractive -or [Diagnostics.Process]::GetCurrentProcess().SessionId -eq 0) {
    if (Get-Item -LiteralPath $installer -Stream Zone.Identifier -ErrorAction SilentlyContinue) {
        throw '当前会话无法处理 Windows 下载确认。请在桌面验收下载版，自动化使用本机编译的安装文件。'
    }
}
if (Test-Path -LiteralPath $installDirectory) { throw "测试目录已存在，不覆盖其中内容：$installDirectory" }
if ($VerificationRoot) {
    $suffix = if ($OnlineDirectory) { 'online' } else { 'installer' }
    $report = Join-Path $VerificationRoot "$Profile-$suffix-verification.json"
    if (Test-Path -LiteralPath $report) { throw "已有验收记录，不覆盖：$report" }
    $folder = Split-Path -Parent $installer
    $setupStem = [IO.Path]::GetFileNameWithoutExtension($installer)
    $toCheck = @(Get-ChildItem -LiteralPath $folder -File | Where-Object {
        $_.Name -eq "$setupStem.exe" -or $_.Name -match "^$setupStem-[1-9][0-9]*\.bin$" -or
            ($OnlineDirectory -and $_.Name -match '^model-[0-9a-f]{64}\.bin$')
    } | Sort-Object Name)
    $before = @(foreach ($file in $toCheck) {
        [ordered]@{ name = $file.Name; bytes = $file.Length; sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
    })
}
New-Item -ItemType Directory -Path $work -Force | Out-Null
if ($OnlineDirectory) {
    # 模拟一份可升级的旧安装。直接运行缺件的程序组件，也必须在清理旧文件之前退出。
    $broken = Join-Path $work 'incomplete'
    $previous = Join-Path $work 'previous'
    $marker = Join-Path $previous 'NearMate.exe'
    New-Item -ItemType Directory -Path $broken, (Join-Path $previous 'resources\runtime') -Force | Out-Null
    Copy-Item -LiteralPath $installer -Destination $broken
    Set-Content -LiteralPath $marker -Value 'keep' -Encoding ascii
    Set-Content -LiteralPath (Join-Path $previous 'release-root-files.txt') -Value @('NearMate.exe', 'resources', 'release-root-files.txt') -Encoding ascii
    Copy-Item -LiteralPath (Join-Path $repoRoot 'installer\runtime-manifest.json') -Destination (Join-Path $previous 'resources\runtime')
    $catalog = Get-Content -LiteralPath (Join-Path $repoRoot 'installer\realtime-assets.json') -Raw | ConvertFrom-Json
    $modelName = "model-$($catalog.assets[0].sha256).bin"
    foreach ($condition in 'missing', 'corrupt') {
        if ($condition -eq 'corrupt') { Set-Content -LiteralPath (Join-Path $broken $modelName) -Value 'bad' -Encoding ascii }
        $log = Join-Path $work "$condition.log"
        $params = @('/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', '/CURRENTUSER',
                    "/DIR=`"$previous`"", "/LOG=`"$log`"")
        $process = Start-Process -FilePath (Join-Path $broken (Split-Path -Leaf $installer)) -ArgumentList $params -WindowStyle Hidden -Wait -PassThru
        if ($process.ExitCode -ne 7 -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne 'keep') {
            throw "损坏组件必须在清理前停止：$condition，退出码 $($process.ExitCode)，日志 $log"
        }
        Write-Host "已拦截模型异常并保留旧安装：$condition"
    }
}
$uninstaller = Join-Path $installDirectory 'unins000.exe'
try {
    $arguments = @('/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', '/CURRENTUSER',
        "/DIR=`"$installDirectory`"", "/LOG=`"$(Join-Path $work 'install.log')`"")
    $process = Start-Process -FilePath $installer -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "安装失败：$($process.ExitCode)，日志：$work" }
    $version = (Get-Content -LiteralPath (Join-Path $repoRoot 'package.json') -Raw | ConvertFrom-Json).version
    $installedVersion = (Get-ItemProperty -LiteralPath "HKCU:\$uninstallKey" -Name DisplayVersion).DisplayVersion
    if ($installedVersion -ne $version) { throw "登记版本与仓库版本不一致：$installedVersion" }
    $runtime = Join-Path $installDirectory 'resources\runtime'
    if (-not (Test-Path -LiteralPath (Join-Path $installDirectory 'release-root-files.txt') -PathType Leaf)) {
        throw '安装后的程序缺少根级所有权清单'
    }
    $manifest = Get-Content -LiteralPath (Join-Path $runtime 'runtime-manifest.json') -Raw | ConvertFrom-Json
    if ($manifest.profile -ne $Profile) { throw "安装后的运行配置与所选版本不一致：$Profile" }
    $python = Join-Path $runtime 'python\Scripts\python.exe'
    # 独立运行的 Python 核验器默认检查 CUDA，不能让宿主机环境替安装包选后端。
    $previousProfile = $env:NEARMATE_RUNTIME_PROFILE
    try {
        $env:NEARMATE_RUNTIME_PROFILE = $Profile
        & $python -I -B -X utf8 (Join-Path $repoRoot 'installer\verify_python_runtime.py')
        if ($LASTEXITCODE -ne 0) { throw '安装后的 Python 不独立' }
    }
    finally {
        if ($null -eq $previousProfile) { Remove-Item Env:NEARMATE_RUNTIME_PROFILE -ErrorAction SilentlyContinue }
        else { $env:NEARMATE_RUNTIME_PROFILE = $previousProfile }
    }
    & $python -I -B -X utf8 (Join-Path $repoRoot 'installer\verify_backend_startup.py') $runtime (Join-Path $work 'user-data')
    if ($LASTEXITCODE -ne 0) { throw '安装后的首次启动失败' }
    # 开源安装包保留实际导入的业务源码，避免发行时又回到受保护字节码入口。
    foreach ($relative in @('companion\core\main.py', 'audio_aec_sidecar\main.py', 'audio_aec_poc\main.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $runtime "python\Lib\site-packages\$relative") -PathType Leaf)) {
            throw "安装后的开源业务入口缺失：$relative"
        }
    }
    Write-Host "本机 $Profile 安装、Python 重定位、Backend 和 Console 检查通过；日志：$work"
}
finally {
    if (Test-Path -LiteralPath $uninstaller) {
        $process = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$(Join-Path $work 'uninstall.log')`"") -WindowStyle Hidden -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw "测试安装卸载失败，退出码：$($process.ExitCode)，目录：$installDirectory" }
    }
}
if (Test-Path -LiteralPath (Join-Path $installDirectory 'NearMate.exe')) { throw '测试安装卸载后仍保留主程序' }
foreach ($hive in @('HKCU:', 'HKLM:')) {
    if (Test-Path -LiteralPath "$hive\$uninstallKey") { throw '临时安装卸载后仍有卸载项' }
}
if ($VerificationRoot) {
    $total = 0L
    foreach ($file in $before) {
        if ((Get-FileHash -LiteralPath (Join-Path $folder $file.name) -Algorithm SHA256).Hash -ne $file.sha256) {
            throw "安装验收期间文件发生变化：$($file.name)"
        }
        $total += $file.bytes
    }
    $record = [ordered]@{
        profile = $Profile; version = $version; status = 'passed'; failures = @(); artifacts = $before
        contiguous_bin_count = $(if ($OnlineDirectory) { 0 } else { $before.Count - 1 })
        total_bytes = $total; uninstall_checked = $true; runtime_checked = $true
    }
    New-Item -ItemType Directory -Force -Path $VerificationRoot | Out-Null
    $record | ConvertTo-Json -Depth 5 | Out-File -LiteralPath $report -Encoding utf8 -NoClobber
}
Write-Host "已卸载本次临时安装，测试记录保留在：$work"
