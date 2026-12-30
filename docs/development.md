# 开发与测试

想从源码启动 StudyBuddy，先准备环境并构建一次前端。已有开发环境时，可以直接[定位代码](#从哪一段代码开始)或[选择验证方式](#按改动范围选择验证)。制作发行包见 [Windows 便携包](portable.md)。

## 准备开发环境

Windows x64 上安装 Miniconda，在 Miniconda Prompt 中进入仓库根目录，依次执行以下命令。

```bat
conda env create -f environment.yml
conda activate studybuddy
cd frontend
npm ci
npm run build
cd ..
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local.ps1
```

打开 [本机工作台](http://localhost:18000)。以后启动只需在仓库根目录激活环境，运行最后一行。按 Ctrl+C 退出，等后台工作收尾。

[环境定义](../environment.yml)提供 Python 3.12 和 Node.js 24。[后端依赖](../backend/requirements.txt)包含开发用的 `portable-ffmpeg-full`，启动和媒体测试脚本会解包 FFmpeg 与 FFprobe。前端依赖由 [npm 锁文件](../frontend/package-lock.json)固定。已有环境用 `conda env update -n studybuddy -f environment.yml` 同步，环境名按本机实际情况替换。前端依赖变化后，在 `frontend` 中重新运行 `npm ci`。

### 边改边看

在两个终端中激活环境，从仓库根目录分别运行以下命令。

| 终端 | 命令 | 在哪里看结果 |
| --- | --- | --- |
| 后端 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start-local.ps1 -Reload` | `http://localhost:18000` 提供 API 和上次构建的网页 |
| 前端 | 进入 `frontend` 后运行 `npm run dev` | 打开 Vite 输出的地址，通常为 `http://localhost:5173` |

[开发服务器](../frontend/vite.config.ts)把 API 请求转给本机后端。要在 18000 端口看到新的前端内容，请在 `frontend` 运行 `npm run build` 并刷新页面。

**[日常启动脚本](../scripts/start-local.ps1)会使用仓库下的 `data/`。** 验证删除、恢复或配置迁移时，使用下方的隔离测试入口。

## 从哪一段代码开始

先在[开发者代码地图](architecture.md#开发者代码地图)找到负责这项行为的模块。沿着一次实际操作查下去，通常只需看几个入口。

| 现象 | 建议的阅读顺序 |
| --- | --- |
| 服务启动或退出异常 | [应用装配](../backend/app/main.py) → [工作线程](../backend/app/analysis/worker.py) → 具体任务的停止与恢复 |
| 视频上传成功，生成进度没有更新 | [视频任务服务](../backend/app/videos/analysis_service.py) → [视频流程](../backend/app/videos/pipeline.py) → [页面跟踪](../frontend/src/shared/useTaskTracking.ts) |
| 文档已提取，找不到对应笔记 | [导入回执](../backend/app/documents/imports.py) → [文档任务](../backend/app/documents/tasks.py) → [页面交接](../frontend/src/documents/useDocumentImport.ts) |
| 调整设置后任务仍使用旧值 | [设置保存](../backend/app/settings/settings_service.py) → [连接快照](../backend/app/settings/model_profiles.py) → [继续与重试的规则](contracts.md#配置与执行快照) |
| 阅读器正文或样式异常 | [版本选择](../frontend/src/notes/useNoteVersions.ts) → [Markdown 渲染](../frontend/src/notes/NoteMarkdown.tsx) → [样式入口](../frontend/src/style.css)和[分区样式](../frontend/src/styles) |

## 按改动范围选择验证

先写下用户应该看到什么，再选择能直接观察这个结果的方法。比如修改错误处理时，余额不足应显示服务商给出的原因，模型端只收到一次请求。改写普通提示文案时，检查错误类型和用户接下来能做什么即可。

| 改动 | 先看什么 | 什么时候扩大检查 |
| --- | --- | --- |
| 文档、示例、导航 | 打开目标页面，检查步骤、链接与图表 | 移动文件或改标题时，检查指向它的链接 |
| 模型请求、提示词 | 确认材料、来源、请求次数和预算。写作效果用同一份样本对照阅读 | 视频和文档共用的逻辑发生变化时，覆盖两个入口 |
| 页面交互 | 实际操作受影响的页面，例如提交后离页再回来 | 布局或共享组件变动时，补看其他尺寸和调用页面 |
| 保存、恢复、删除 | 在临时资料库中读回结果，检查失败后能否恢复 | 公共存储、共享测试环境或依赖变化时，扩大到相关套件 |

优先复用已有场景。新增断言应能指出一种具体的行为回归。例如检查重复拖入时是否出现**新的**提醒，检查保存失败后原配置是否仍然生效。普通措辞、组件层级和间距可以随设计调整。

### 运行本机检查

在已激活环境的 PowerShell 中，从仓库根目录执行。首次运行浏览器测试前，先在 `frontend` 目录运行 `npx --no-install playwright install chromium`。

```powershell
$tests = '.\scripts\run-tests-local.ps1'
powershell -NoProfile -ExecutionPolicy Bypass -File $tests -Suite Docs
```

按需将最后一行的 `-Suite Docs` 换成下表参数。

| 要检查的范围 | 参数 |
| --- | --- |
| 单个后端文件 | `-Suite Backend -BackendTests tests/test_mineru.py` |
| 完整后端 | `-Suite Backend` |
| 类型和前端构建 | `-Suite Frontend` |
| 构建后的设置页面 | `-Suite Browser -BrowserTests settings-lifecycle.spec.ts` |
| Vite 源码模式下的错误展示 | `-Suite BrowserSource -BrowserTests error-reporting.spec.ts` |
| 全部构建模式浏览器测试和默认源码场景 | `-Suite Browser` |
| 后端、前端、文档和浏览器 | `-Suite All` |

文件名可以用逗号分隔。指定 `-BrowserTests` 时，`Browser` 只运行指定的构建模式场景。源码专用场景请选 `BrowserSource`。各视口和项目定义见 [Playwright 配置](../frontend/playwright.config.ts)。

[CI](../.github/workflows/ci.yml)检查文档、便携包工具、后端和前端构建。提交到 `main` 或目标为 `main` 的 PR 仅改根目录 README 和 `docs/` 下的 Markdown 时，自动 CI 会跳过，文档检查可在本地运行。浏览器回归由本机脚本单独提供。

## 测试数据与结果边界

[测试脚本](../scripts/run-tests-local.ps1)为每次运行创建 `test-results/local-<时间>-<编号>/`，把数据、模型、日志和网页构建指向其中的独立目录。浏览器套件在临时数据目录写入 `.e2e-isolated` 标记，测试服务据此核对环境。另有 `-Suite Smoke` 用于只读检查已运行的服务。

| 想确认什么 | 打开哪个文件 |
| --- | --- |
| 运行了哪些套件、执行结果如何 | `summary.json` |
| 哪个后端场景失败 | `backend.xml`、`backend.log` |
| 文档链接与示例是否通过检查 | `docs.json`、`docs.log` |
| 浏览器在哪一步出现问题 | `browser/results.json` 或 `browser-source/results.json`，以及可用的截图和 trace |

模型替身适合核对发出的请求、保存内容和失败处理。评价识别准确性或笔记质量时，还要把实际样本与原文、回看位置和导出内容放在一起核对。涉及 Windows 账户加密的测试使用当前账户可解密的临时凭据。

## Git 收录范围

仓库收录源码、正式测试与样本、开发和构建脚本、依赖清单与锁文件、公开文档和许可证。私人配置、日常资料、下载的模型、日志、报告和构建产物留在本机。提交前可用 `git status` 和 `git diff --cached --name-only` 核对文件。[忽略规则](../.gitignore)

## 维护这套文档

[README](../README.md#使用文档)提供导航。操作步骤写在[使用指南](usage.md)，模块关系写在[架构](architecture.md)，字段和限制写在[接口契约](contracts.md)，数据迁移写在[存储与恢复](storage.md)。[便携包说明](portable.md)覆盖本机构建和发布流程。

运行 `-Suite Docs` 可检查本地 Markdown 文件链接、代码围栏、JSON 示例和编码。改动目录、标题或 HTML 导航后，再打开相关页面核对跳转。[检查脚本](../scripts/check_docs.py)
