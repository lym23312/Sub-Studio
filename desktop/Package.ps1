#requires -Version 7.4
param([Parameter(Mandatory)][string]$Destination)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$zip = [IO.Path]::GetFullPath($Destination, $PWD.Path)
if ([IO.Path]::GetExtension($zip) -ne '.zip' -or (Test-Path -LiteralPath $zip)) {
    throw '请指定新的 .zip 文件路径。'
}

function Copy-RuntimeTree([string]$Source, [string]$Target, [string[]]$Skip) {
    robocopy $Source $Target /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /XF *.pyc *.pyo *.log *.pdb *.ps1 .lock /XD __pycache__ @Skip | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "复制运行环境失败，错误码 $LASTEXITCODE" }
}

$temp = [IO.Directory]::CreateTempSubdirectory('SubStudio-Portable-').FullName
try {
    $release = Join-Path $temp 'SubStudio'
    $app = Join-Path $release 'app'
    $runtime = Join-Path $app 'runtime'
    $licenses = Join-Path $app 'licenses'
    $null = New-Item -ItemType Directory -Path "$app\web\vendor", $licenses
    dotnet publish "$PSScriptRoot\SubStudio.csproj" -c Release -r win-x64 --self-contained true `
        -p:EnableCompressionInSingleFile=true --artifacts-path "$temp\build" -o $release
    if ($LASTEXITCODE) { throw 'SubStudio 桌面版编译失败。' }

    Copy-Item -LiteralPath "$root\Agent.cmd" -Destination $release
    Copy-Item -LiteralPath "$root\Lucide-LICENSE.txt", "$root\PerlinNoise-NOTICE.txt" -Destination $licenses
    $modules = 'agent', 'installation', 'blueprint', 'campaign_import', 'campaign_output', 'catalog', 'changes',
        'device_ranges', 'edits', 'mod_loader', 'prefab_names', 'renderer', 'scene', 'selection_transform',
        'server', 'skinpack', 'studio', 'survey', 'textures', 'crew_paths', 'hull_checks', 'blueprint_checks',
        'fabrication', 'game_ui', 'auto_layout', 'auto_hulls', 'auto_waypoints', 'arrangement', 'circuit_layout', 'preferences',
        'harbor', 'ship_settings', 'circuit_box', 'modules', 'assemblies', 'save_reader', 'linked_sub',
        'collaboration', 'operation_help', 'property_info', 'proposals'
    foreach ($module in $modules) { Copy-Item -LiteralPath "$root\$module.py" -Destination $app }
    Get-ChildItem -LiteralPath "$root\web" -File | Where-Object Extension -In '.html','.css','.js','.svg','.webp' |
        Copy-Item -Destination "$app\web"
    foreach ($file in 'three.module.min.js','three.core.min.js','merge-geometries.js','Three-LICENSE.txt') {
        Copy-Item -LiteralPath "$root\web\vendor\$file" -Destination "$app\web\vendor"
    }

    $assets = Get-Content "$temp\build\obj\SubStudio\project.assets.json" -Raw | ConvertFrom-Json -AsHashtable
    $packages = @($assets.libraries.Values.path)
    foreach ($entry in $assets.project.frameworks.Values.downloadDependencies) {
        if ($entry.name -match '^Microsoft\.(NETCore|WindowsDesktop)\.App\.Runtime\.win-x64$') {
            $packages += $entry.name + '/' + $entry.version.Split(',')[0].TrimStart('[')
        }
    }
    foreach ($package in $packages) {
        $folder = $assets.packageFolders.Keys | ForEach-Object { Join-Path $_ $package } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        $dest = New-Item -ItemType Directory -Path (Join-Path $licenses ($package.Replace('/','-')))
        Get-ChildItem -LiteralPath $folder -File | Where-Object Name -Match '^(LICENSE|NOTICE|THIRD-PARTY-NOTICES)(\.txt)?$' |
            Copy-Item -Destination $dest.FullName
    }

    $version = '3.13.14'
    uv python install $version --no-bin --no-registry --install-dir "$temp\python"
    if ($LASTEXITCODE) { throw '无法取得独立 Python 运行环境。' }
    $python = "$temp\python\cpython-$version-windows-x86_64-none"
    Copy-RuntimeTree $python $runtime @("$python\Scripts", "$python\include", "$python\libs", "$python\Lib\site-packages", "$python\Lib\ensurepip", "$python\Lib\idlelib", "$python\Lib\turtledemo", "demos")
    uv export --project $root --frozen --no-dev --no-emit-project --format requirements-txt -o "$temp\deps.txt" --quiet
    if ($LASTEXITCODE) { throw '导出 Python 依赖失败。' }
    uv pip install --target "$temp\packages" --python "$runtime\python.exe" --require-hashes `
        -r "$temp\deps.txt" --only-binary=:all: --link-mode copy --quiet
    if ($LASTEXITCODE) { throw '安装 Python 依赖失败。' }
    Copy-RuntimeTree "$temp\packages" "$runtime\Lib\site-packages" @(
        "$temp\packages\bin", "test", "tests", "demos", "examples", "$temp\packages\playwright\driver\package\lib\tools\skills"
    )

    $pythonExe = "$runtime\python.exe"
    $plan = & $pythonExe -E -s -B -X utf8 -m playwright install --dry-run --only-shell chromium
    $shell = $plan | Select-String 'Install location:\s+(.+[\\/]chromium_headless_shell-\d+)\s*$'
    if ($LASTEXITCODE -or @($shell).Count -ne 1) { throw '无法确定 Chromium 版本和缓存位置。' }
    $cache = $shell.Matches[0].Groups[1].Value
    if (!(Test-Path -LiteralPath "$cache\INSTALLATION_COMPLETE")) {
        & $pythonExe -E -s -B -X utf8 -m playwright install --only-shell --no-remove chromium
        if ($LASTEXITCODE) { throw '安装 Chromium 失败。' }
    }
    Copy-RuntimeTree $cache (Join-Path "$runtime\browsers" (Split-Path $cache -Leaf)) @()

    Push-Location -LiteralPath $app
    try {
        & "$runtime\python.exe" -E -s -B -X utf8 -c 'import server, agent, mcp, playwright, win32api, pywintypes, installation; assert installation.PORTABLE'
        if ($LASTEXITCODE) { throw '内置环境无法加载编辑服务。' }
        @"
from renderer import browser_session
with browser_session() as browser:
    page = browser.new_page()
    assert page.evaluate("!!document.createElement('canvas').getContext('webgl2')")
    assert page.screenshot().startswith(b"\x89PNG")
"@ | & $pythonExe -E -s -B -X utf8 -
        if ($LASTEXITCODE) { throw '内置 Chromium 渲染检查失败。' }
    } finally { Pop-Location }
    Get-ChildItem -LiteralPath "$runtime\browsers" -Filter '*.log' -Recurse -File | Remove-Item
    $files = Get-ChildItem -LiteralPath $app -File -Recurse | ForEach-Object {
        [IO.Path]::GetRelativePath($app, $_.FullName).Replace('\', '/')
    }
    [IO.File]::WriteAllLines("$app\.package-files", [string[]]$files, [Text.UTF8Encoding]::new($false))
    [IO.Compression.ZipFile]::CreateFromDirectory($release, "$temp\out.zip", 'Optimal', $true, [Text.Encoding]::UTF8)
    [IO.File]::Copy("$temp\out.zip", $zip, $false)
    Get-Item -LiteralPath $zip
} finally {
    $resolved = (Resolve-Path -LiteralPath $temp).Path
    if ($resolved -eq $temp -and [IO.Path]::GetDirectoryName($resolved) -eq [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetTempPath()) -and
        [IO.Path]::GetFileName($resolved).StartsWith('SubStudio-Portable-')) {
        Remove-Item -LiteralPath $resolved -Recurse
    }
}
