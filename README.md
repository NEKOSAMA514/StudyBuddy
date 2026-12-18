<h1 align="center">StudyBuddy</h1>

<p align="center"><strong>把视频、课件和文档整理成笔记，点一下时间就能回看原片。</strong></p>

<p align="center">
  <a href="https://github.com/NEKOSAMA514/StudyBuddy/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/NEKOSAMA514/StudyBuddy/ci.yml?branch=main&amp;style=flat-square&amp;label=CI" alt="CI 状态"></a>
  <a href="https://github.com/NEKOSAMA514/StudyBuddy/releases/latest"><img src="https://img.shields.io/badge/Windows-x64-0078D4?style=flat-square" alt="Windows x64 便携版"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPLv3-22c55e?style=flat-square" alt="GPLv3"></a>
  <img src="https://img.shields.io/badge/frontend-React%20%2B%20TypeScript-61DAFB?style=flat-square&amp;logo=react" alt="前端 React 与 TypeScript">
  <img src="https://img.shields.io/badge/backend-FastAPI-009688?style=flat-square&amp;logo=fastapi&amp;logoColor=white" alt="后端 FastAPI">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.12">
</p>

<p align="center">
  <a href="https://github.com/NEKOSAMA514/StudyBuddy/releases/latest"><strong>⬇️ 下载 Windows 便携版</strong></a>
</p>

<p align="center">
  <a href="#使用方式">使用方式</a> · <a href="#最近更新">最近更新</a> · <a href="#功能特性">功能特性</a> · <a href="#开发与构建">开发与构建</a> · <a href="#使用文档">使用文档</a>
</p>

一节两小时的网课，复习时只想再看老师推导公式的那几分钟？在 StudyBuddy 里搜到这条笔记，点一下章节旁的时间，就能从对应片段开始看。

你可以粘贴视频链接，也可以拖入本地视频、PDF 或课件。想先看看讲了什么，选**简洁**；想保留推导、例题和操作步骤，选**详尽**。读到值得再看的地方，点亮星标，以后在「我的重点」里就能找到。

StudyBuddy 在 Windows 本机运行。**生成笔记和思维导图需要自行配置模型 API**，使用云端模型时，相关内容会发送给你选择的服务商。[了解数据如何处理](#本地处理与数据说明)

## 使用方式

1. **解压启动。** 在 [最新发布页](https://github.com/NEKOSAMA514/StudyBuddy/releases/latest) 下载文件名以 `windows-x64.zip` 结尾的便携包，完整解压到固定、可写的目录，双击 `启动.cmd`。
2. **配置模型。** 打开「设置 → API设置」，填入服务地址、模型名称和密钥。只想先查看提取出的资料，可以跳过这一步。
3. **添加资料。** 在工作台选择「上传文件」，或在「下载视频」里粘贴链接，点击「解析链接」后选择分集和画质。
4. **生成笔记。** 选择笔记风格并开始生成。已完成的章节可以先读，之后从工作台的最近笔记或资料库继续阅读。

**从旧版升级**时，先退出程序并备份 `data` 和 `log`。将新版解压到新目录，再复制旧版的数据和日志，保留新版自带的运行环境。[升级与恢复说明](docs/storage.md)

## 最近更新

### v1.3.0

- **重新设计了工作台和资料库。** 可以按视频、文档或任务状态筛选资料。生成后优先显示笔记标题，悬停可查看原文件名。
- **详尽视频笔记会根据内容调整写法。** 课程保留关键推导，教程写清操作步骤，趣味演示保留原来的铺垫和笑点。分散在视频不同位置的同一话题可以合并到一章，保留多个回看片段。
- **边看边读。** 通过章节和小节目录跳转，按习惯调整字号、行距和行宽。支持画中画的浏览器还可以把原视频浮在笔记旁。
- **思维导图可以交互了。** 拖动、缩放，逐层展开感兴趣的分支。导出 PNG 时可以选择完整导图，或只保存当前展开的内容。
- **重新生成更方便。** 在阅读器里就能重新生成、查看进度和切换版本。侧栏收起时，笔记完成后会弹出简短提示。

<details>
<summary>历史更新</summary>

### v1.2.1

- **逐行跟踪视频画面文字**，改进公式、数值和符号变化的保留，减少连续刷新画面、密集画面和逐字字幕的重复识别。
- **详尽视频笔记的分段目标从 20 分钟延长至 30 分钟**，同时受模型输入预算约束。存疑部分现在显示对应的视频时间范围。
- **视频任务失败后可重新生成笔记**，也可按页面提示重试。
- 修复 **Windows 便携包构建**的 Conda 依赖版本冲突。手动 CD 支持在功能分支仅打包和验收。[手动构建说明](docs/cd.md)

### v1.2.0

- 改善 **界面易读性与一致性**，涵盖资料管理、笔记搜索和设置。
- 修复视频和文档笔记中的 **中文加粗**，带全角括号的词组紧接正文时也能正确加粗。

### v1.1.1

- **新增 PNG 思维导图**：以已生成的视频或文档笔记为基础，选择大模型 API 配置生成导图，支持缩略图、全屏查看、右键保存和重新生成。每个笔记版本单独保存导图，刷新后仍可查看。
- **修复波浪号误触发删除线**：单个 `~` 按原文显示，标准的 `~~删除线~~` 写法仍然有效。已有笔记更新后即可正常显示，无需重新生成。

</details>

## 功能特性

| 功能 | 说明 |
|---|---|
| 🎬 视频笔记 | 支持上传本地视频、通过链接下载导入，结合字幕或本地语音转写与画面文字生成笔记 |
| 📄 文档笔记 | 支持 PDF、Word、PowerPoint、Excel、CSV、TXT 和 Markdown |
| 🔎 来源核对 | 视频笔记可跳转到对应时间；文档内容保留页码、幻灯片、正文块或行范围等来源信息 |
| 📝 两种风格 | 选择简洁或详尽笔记，补充要求可在设置中保存 |
| ⏯️ 停止与继续 | 支持停止、继续和重试；生成中可以先阅读已保存的章节 |
| 📚 阅读与复习 | 搜索文件名、笔记和章节，在「我的重点」集中回看标记过的章节和段落 |
| 🌿 思维导图 | 从已完成的视频或文档笔记生成多层导图，支持缩放、折叠和 PNG 导出 |
| 🕘 版本与导出 | 可切换最近两份完整成功笔记，导出 Markdown 或 TXT |
| ⚙️ 自选模型 | 支持多组兼容 Chat Completions 的 API 配置，分别保存模型与生成参数 |

### 视频处理

- 支持本地视频，以及下载器能够解析的视频链接。
- B 站支持 BV 号、普通链接、短链接和分享文案；多 P 视频每次选择一 P。
- 已在设置中扫码登录 B 站时，默认使用登录会话解析。也可以选择「匿名解析」。
- B 站字幕可用时优先采用，否则按任务配置进行本地语音识别。
- 按时间跟踪并识别画面文字，补充讲解之外的信息。
- 阅读笔记时，可通过时间入口回看视频，通过依据入口核对识别材料。

其他站点的可用性取决于下载器支持情况、访问权限和平台限制。

### 文档处理

| 格式 | 支持内容 |
|---|---|
| PDF | 本地文本与图片提取，或选择 MinerU 解析 |
| DOCX | 正文、表格和内嵌图片 |
| PPT | 本地按页提取 PowerPoint 97–2003 的文字和讲者备注，也可选择 MinerU 解析 |
| PPTX | 本地提取幻灯片文字、备注、基本表格、图片和支持的分类图表，也可选择 MinerU 解析 |
| XLSX | 工作表内容、行号和公式原文 |
| CSV | 按逻辑记录提取内容 |
| TXT / Markdown | 按原行号组织材料 |

提取完成后即可查看材料。生成失败或预检未通过时，已保存的提取内容仍可阅读。

复杂排版、公式、扫描页及特殊图表可能无法完整还原，请结合来源核对。

## 本地处理与数据说明

原文件、提取材料、笔记和设置保存在本机：

- 视频语音转写和画面 OCR 使用本地识别组件。
- 生成笔记时，会把材料文字和标题等信息发送给你配置的模型 API。生成思维导图时，会发送对应的笔记内容。
- 选用 MinerU 解析时，应用会把 PDF 分批上传到该服务，PPT 和 PPTX 则按原格式整份上传。
- 搜索笔记、查看重点和阅读已保存的笔记不会调用模型 API。
- API 密钥、MinerU Token 和 B 站凭据使用 Windows 当前账户 DPAPI 加密保存；更换电脑或 Windows 账户后通常需要重新填写。

备份、升级和凭据恢复见 [存储与恢复](docs/storage.md)。

## 常见问题

### 需要独立显卡吗？

默认便携包使用 CPU，无需独立显卡或 CUDA。处理速度取决于电脑性能、资料长度和所用模型。

### 可以完全离线使用吗？

本地识别不依赖云端识别服务。使用云端模型生成笔记、使用 MinerU 解析，以及下载网络视频时需要联网。

### 生成中断后要重新开始吗？

任务支持停止、继续和重试，恢复时可复用符合当前规则的缓存和已保存章节。修改模型连接地址、生成规则或材料后，可能需要重新生成，页面会给出提示。

### 支持 macOS、Linux 或多人访问吗？

当前完整使用流程主要面向 Windows 单用户本机使用，尚未提供 macOS、Linux 发行包，也没有多用户权限系统。仓库保留容器配置作为开发材料，当前使用和验证主路径为 Windows。

## 开发与构建

**从源码运行。** 创建 Conda 环境，安装 Python 3.12、Node.js/npm 和包含 FFmpeg 9.0.2 的 pip 依赖。[安装说明](docs/usage.md#安装并启动) · [环境清单](environment.yml) · [Python 依赖](backend/requirements.txt)

主要技术栈：

| 部分 | 技术 |
|---|---|
| 前端 | React、TypeScript、Vite |
| 后端 | FastAPI、SQLAlchemy、SQLite |
| 语音识别 | Paraformer、faster-whisper |
| 画面文字识别 | RapidOCR |
| 媒体处理 | FFmpeg、FFprobe |
| 本地 PDF 处理 | pypdfium2、pypdf |

<details>
<summary>自行构建 Windows 便携包</summary>

构建 Windows 便携包，需要 Windows x64、64 位 PowerShell、Conda、Node.js/npm、Git 和网络。

准备一份已通过验证的[自建 FFmpeg](docs/ffmpeg-build.md)，在 Git 仓库根目录执行。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
  -File scripts/build-portable.ps1 `
  -Version 1.0.0 `
  -FFmpegBuild 'dist/ffmpeg-minimal/<构建编号>'
```

脚本会创建独立运行环境、构建前端、收集工具和默认模型，并在 `dist` 下生成 ZIP 与 SHA-256 校验文件。

新增源码应先纳入 Git 跟踪；依赖变化时同步更新锁文件。构建成功后，仍需验证解压后的程序。

</details>

详细开发、测试及收录规则见 [开发与测试](docs/development.md)。

<a name="使用文档"></a>

<details>
<summary>使用文档</summary>

| 文档 | 内容 |
|---|---|
| [安装与使用](docs/usage.md) | 安装、首次设置、资料处理、阅读和导出 |
| [Windows 便携包](docs/portable.md) | 便携包使用、构建和升级 |
| [自动打包与发布草稿](docs/cd.md) | 手动启动 CD、查看日志、试用和发布 |
| [架构与处理流程](docs/architecture.md) | 模块职责、数据流和关键设计 |
| [开发与测试](docs/development.md) | 开发环境、测试入口和 Git 收录范围 |
| [接口与运行契约](docs/contracts.md) | 任务状态、来源、配置快照和处理限制 |
| [存储与恢复](docs/storage.md) | 数据目录、缓存、凭据、备份和恢复 |

</details>

<details>
<summary>问题反馈与贡献</summary>

欢迎反馈使用问题、提出功能建议或提交改进。

报告问题时，请说明系统版本、程序版本、操作步骤、预期结果和实际表现。附上错误提示或经过检查的日志，有助于复现问题。

提交代码前，请运行与修改范围相关的测试。不要提交真实密钥、私人资料、模型权重、运行日志或构建产物。

</details>

<details>
<summary>License</summary>

项目自有源码采用 [GNU General Public License v3.0](LICENSE)（`GPL-3.0-only`），Copyright (c) 2026 NEKOSAMA。

第三方库、工具和模型分别遵循各自许可。便携包附带相应声明与许可材料。

本项目及第三方组件的对应源码获取方式见 [源码说明](docs/SOURCE.md)。

</details>
