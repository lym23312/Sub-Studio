# Sub Studio

不用等待私募甲鱼超燃卡加载了！通过Substudio直接就能改潜艇、穿梭艇和站点。直接打开 `.sub`，也可以从单人或联机存档里提取蓝图。部件库会读取本机已启用的 Mod。

[**下载 Windows x64 版**](https://github.com/lym23312/Sub-Studio/releases/latest/download/SubStudio-win-x64.zip) · [开发与测试](docs/DEVELOPMENT.md)

<p><img src="docs/qq.svg" width="22" height="22" align="middle" alt=""> QQ 群 <strong>1131992894</strong>　欢迎进群交流<img src="docs/chat.gif" width="20" height="16" align="middle" alt=""></p>

电脑上需要装好《潜渊症》。完整解压后，双击 `SubStudio.exe`。

![生成舱室和路径点，反查供电线路，试装炮塔看射界](docs/blueprint.webp)

## 接入 MCP

把解压后的 `SubStudio` 文件夹拖给 AI，再把这段话发给它。

```text
帮我在当前客户端的用户级 MCP 配置里接入 SubStudio。
找到这个文件夹里的 Agent.cmd，用它的绝对路径替换下面的占位符。
已有同名服务就更新，保留其他配置。

服务名 substudio，传输方式 stdio
command = "cmd.exe"
args = ["/d", "/c", "<Agent.cmd 的绝对路径>", "mcp"]

接好后列出工具，调用 overview(section="status") 验证连接，告诉我结果。
```

AI 和你改的是同一张蓝图，按 `Ctrl+Z` 就能撤销。想先看方案，可以选中设备，右键点「固定给 AI」，再把下面这句话发给它。

> 帮我看看这几台水泵为什么没电。把断线的地方标出来，用 propose 把改法发给我审阅。

![用同色船壳在艇底拼出 Hello](docs/mcp.webp)
