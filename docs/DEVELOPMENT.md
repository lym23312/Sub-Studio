# 开发与测试

在 Windows x64 上安装 [uv](https://docs.astral.sh/uv/)，从仓库根目录运行。

```powershell
uv sync --frozen --python 3.13
uv run python server.py
```

打开 [本地编辑器](http://127.0.0.1:18470/)。默认读取 Steam 安装的《潜渊症》。游戏装在其他位置时，把 `BAROTRAUMA_DIR` 设为包含 `Barotrauma.exe` 的目录。

测试时用独立端口和临时项目目录。桌面程序、编辑服务和 `Agent.cmd` 默认连接 18470 端口，用 `SUBSTUDIO_PORT` 可指定其他端口。

```powershell
$env:SUBSTUDIO_PORT = "18471"
uv run python server.py --projects "$env:TEMP\SubStudio-Projects"
```

在第二个终端连接同一服务。

```powershell
$env:SUBSTUDIO_PORT = "18471"
'{"action":"status"}' | .\Agent.cmd call
```

## 测试

```powershell
uv run python -m unittest tests.test_modules -v
uv run python -m unittest discover -s tests -t . -v
```

完整测试需要游戏、PowerShell 7.4 及 Playwright 的 Chromium。首次渲染会自动准备浏览器。也可提前运行 `uv run python -m playwright install --only-shell chromium`。手动验证写入游戏的功能时，把 `--game` 指向临时游戏副本。

## 入口

| 功能 | 文件 |
| --- | --- |
| 打开、保存、导出 | `studio.py`、`blueprint.py` |
| 关联艇拆分与对接口匹配 | `linked_sub.py`、`studio.py` |
| 战役存档 | `save_reader.py`、`campaign_import.py`、`campaign_output.py` |
| 读取原版和 Mod | `catalog.py`、`mod_loader.py` |
| 编辑和撤销 | `edits.py`、`changes.py`、`studio.py` |
| 电路盒与物品组合 | `circuit_box.py`、`modules.py`、`assemblies.py` |
| 接线网格与线端 | `edits.py`、`scene.py`、`web/wire-grid.js` |
| 桌面更新 | `desktop/ReleaseFeed.cs`、`desktop/DesktopUpdates.cs`、`desktop/UpdatePackage.cs` |
| 画布和截图 | `scene.py`、`web/view.js`、`web/art.js`、`renderer.py` |
| 命令行和 MCP | `agent.py`、`Agent.cmd` |
| 选区、历史与审阅 | `collaboration.py`、`changes.py`、`proposals.py`、`web/review.js`、`web/annotations.js` |
| 操作和属性查询 | `operation_help.py`、`property_info.py` |

在独立端口打开蓝图，固定一个选区。可用 `selection(details=true)` 获取编号及版本，`help(query="接线")` 查编辑操作，`properties(id=274, component="Pump", key="MaxFlow")` 查原版儒艮号水泵参数。用 `edit(impact=true)` 预演同一批操作，`propose` 提交审阅。玩家在编辑器处理后调用 `proposal_status(id=...)` 和 `history(details=true)` 核对结果。不要把 `selectionToken` 或提案编号当作授权凭据。

## 打包

安装 .NET 8 SDK 和 PowerShell 7.4 或更高版本。`Publish.ps1` 生成源码目录中的启动程序，`Package.ps1` 生成独立发行包。目标 ZIP 必须是新文件。

```powershell
.\desktop\Publish.ps1
.\desktop\Package.ps1 -Destination .\SubStudio-win-x64.zip
```

新增 Python 运行模块时同步更新 [Package.ps1](../desktop/Package.ps1) 的 `$modules`。新增资源时检查脚本中的 `web` 与 `vendor` 文件清单。解压后用包里的 `SubStudio.exe` 和 `Agent.cmd` 分别验证。

发布时让 `pyproject.toml`、`uv.lock` 和 `desktop/SubStudio.csproj` 使用相同版本。GitHub 正式版标签使用 `v主版本.次版本.修订号`，上传 `SubStudio-win-x64.zip` 后核对附件的 SHA-256。独立版从 GitHub 检查更新，安装前核验压缩包、程序版本和 `app/.package-files`。源码目录只允许另存发行包。
