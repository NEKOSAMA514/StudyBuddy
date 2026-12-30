# Windows x64 CPU 便携包

日常使用请看[安装与启动](usage.md#安装并启动)。本页面向准备 Windows 10/11 x64 便携包的维护者。

| 目标 | 做法 |
| --- | --- |
| 在分支上验证打包 | [手动运行 GitHub Actions](#在-github-actions-中打包)，保留 `create_draft=false` |
| 准备未公开的发布草稿 | 在同一工作流中启用 `create_draft`，核对[附件和试用结果](#核对发布草稿) |
| 自己构建或排查构建问题 | [本机构建](#构建) → [验证与记录](#验证与记录) |
| 核对随包组件、版本和许可 | [对应源码与第三方组件来源](SOURCE.md) |

## 使用与升级

完整解压到固定、可写的目录后双击 `启动.cmd`。启动器首次运行时准备独立 Python 环境，检查完成后写入 `.runtime-ready.json`。包内附带 CPU 版 Paraformer、RapidOCR、FFmpeg、FFprobe、Deno 和 yt-dlp-ejs。Whisper 可在设置中按需下载。

[启动器](../scripts/portable/launcher.py)只监听本机，使用 18000 到 18019 中的空闲端口。重复启动同一目录时，会打开已就绪的页面。准备中或正在退出时，等原窗口完成操作。服务就绪等待上限为 120 秒，浏览器打开失败时可复制控制台地址。

退出时在控制台按一次 Ctrl+C，等待任务和下载收尾。若 Windows 随后询问是否结束批处理，输入 Y。升级或移动目录时请使用新解压的运行环境，按[备份与迁移步骤](storage.md#备份与迁移项目目录)恢复旧资料。

## 在 GitHub Actions 中打包

1. 打开仓库的 **Actions → CD / Windows portable → Run workflow**。[工作流](../.github/workflows/cd.yml)由手动操作启动。
2. 选择分支，填写不带 `v` 的版本号，例如 `1.0.1-beta.1`。只想验证时保持 `create_draft=false`。准备草稿时，选择计划发布的分支并勾选 `create_draft`。
3. 点击 **Run workflow**。本次检查、构建、验收和草稿都使用启动时选定的提交。相同版本的构建依次运行。
4. 在运行详情的 **Artifacts** 下载 `portable-release-<运行编号>-<尝试号>`。启用草稿时，运行摘要还会提供草稿链接。

流程先执行 [CI](../.github/workflows/ci.yml) 的文档检查、便携工具测试、后端测试和前端构建，再准备精简 FFmpeg、构建 ZIP，并用独立解压副本运行 `--smoke-only`。FFmpeg 按配方与工具链版本缓存，缓存命中后仍要校验。只有草稿任务通过仓库自带的 `GITHUB_TOKEN` 申请写入权限。

### 核对发布草稿

[发布脚本](../scripts/portable/release.py)以 `v<版本>` 为标签，创建预发布草稿。草稿保持未公开状态，最终由维护者在页面上发布。

| 默认附件 | 核对内容 |
| --- | --- |
| `StudyBuddy-v<版本>-windows-x64.zip` | 完整便携包，运行环境留待用户首次启动时初始化 |
| 同名 `.zip.sha256` | 与下载文件的 `Get-FileHash -Algorithm SHA256` 结果比对 |
| `acceptance.json` | 核对版本、源码提交、验收模式和实际执行的检查 |

草稿发布前，先核对版本和附件，再在独立目录试用。自动启动检查的范围见[验证与记录](#验证与记录)。要验证语音、OCR 和文档处理，可接着运行本机完整模式。实际模型效果、导图和目标 Windows 环境的试用结果单独记录。

### 构建失败时

- 在运行详情打开失败步骤。构建任务限时 120 分钟，已有日志与报告放在 `portable-logs-<运行编号>-<尝试号>`，日志和发布产物均保留 30 天。
- FFmpeg 校验发现缓存损坏时，删除对应的 `ffmpeg-windows-x64-…` 缓存再重跑。打包后核对校验值、验收结果和附件大小，每份附件须小于 2 GiB。
- 只有上传或创建草稿失败时，可用 **Re-run failed jobs** 复用原构建产物。同版本、同提交的草稿会补齐或替换三份默认附件，保留已编辑的说明和额外附件。
- 版本已经公开，或同名标签、草稿指向另一提交时，换用新的版本号。仅验证模式可重复使用测试版本号。

## 构建

需要 Windows x64、64 位 PowerShell、Conda、Node/npm、Git、网络和已验证的[自建 FFmpeg 构建目录](ffmpeg-build.md)。以下命令在仓库根目录执行，示例版本号和构建编号按实际情况替换。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass `
  -File scripts/build-portable.ps1 -Version 1.0.0 `
  -FFmpegBuild 'dist/ffmpeg-minimal/<构建编号>'
```

如果 Conda 位于 PATH 之外，可用 `-CondaExe <完整路径>` 指定。Python 固定 3.12.15，构建工具使用独立 venv 中的 `conda-pack==0.9.2`（[版本来源](https://pypi.org/project/conda-pack/)）。基础运行库从 conda-forge 安装，确切版本、构建、来源记录在 `licenses/conda-explicit.txt` 和清单中。后端与前端按仓库锁文件安装，Conda 管理的 `packaging` 也从后端锁文件取版本。

后续可传 `-CondaExplicit <此前的 conda-explicit.txt>` 重用基础运行库的精确版本。如果清单里的 `packaging` 与后端锁文件冲突，请使用版本匹配的清单，或重新求解 Conda 环境。

构建缓存、临时环境和日志都保存在本次的 `dist/.build/<编号>/` 目录中，方便排查失败。同名 ZIP 或校验文件已经存在时，脚本会停止，请先核对版本和输出目录。

[打包脚本](../scripts/portable/build.py)通过 Git 选取后端 `backend/app/**/*.py`、前端构建配置、`src/` 和 `public/`，在独立目录安装依赖并构建网页。新增源码需要先纳入 Git 跟踪。发布清单记录源码提交、工作区状态和构建输入摘要。

打包脚本核对指定 FFmpeg 构建的源码提交、补丁和归档 SHA-256，将 FFmpeg、FFprobe、配套 DLL 和三项组件的许可证收进便携包。对应的 `ffmpeg-sources.zip` 保存在自建构建目录，归档哈希见 `release-manifest.json`。Paraformer 收集目录定义的两个文件并沿用现有模型和 tokens 校验。默认 OCR 直接读取 RapidOCR wheel 内的权重。

```text
StudyBuddy-Windows-x64/
  启动.cmd、launcher.py、使用说明.txt
  LICENSE、THIRD_PARTY_NOTICES.txt、release-manifest.json
  runtime/、backend/app/、web/、tools/、models/、licenses/
  docs/SOURCE.md
```

ZIP 排除 `.env`、用户 `data/`、`log/`、项目测试、报告、实验、档案、编辑器设置、Git 目录、下载缓存和 `.pdb` 调试符号。运行库自身的测试模块和库内资源可能随第三方依赖保留。

运行环境通过 conda-pack 打包后只解压入暂存目录，不执行路径修复。所有验证在原始 ZIP 的独立副本中进行。清单记录包内文件 SHA-256、尺寸、依赖、模型、工具与来源。清单不递归包含自身摘要，ZIP 外部 SHA-256 覆盖整个包。以版本 1.0.0 为例，输出如下。

```text
dist/StudyBuddy-v1.0.0-windows-x64.zip
dist/StudyBuddy-v1.0.0-windows-x64.zip.sha256
```

第三方说明位于包内 `THIRD_PARTY_NOTICES.txt`，原始许可证、版权和模型声明位于 `licenses/`。依赖版本、来源和文件信息见 `release-manifest.json`。对应源码获取方式见随包的[源码说明](SOURCE.md)。[GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases) 要求每个附件小于 2 GiB。

## 验证与记录

在仓库根目录执行以下命令，检查启动器、构建和发布工具。

```powershell
python -I -B -X utf8 -m unittest discover -s scripts/portable -p 'test_*.py' -v
```

运行本机验收前，先核对 ZIP 的 SHA-256，再完整解压到独立的可写目录。使用未经初始化的副本，在仓库根目录执行以下命令。[验收工具](../scripts/portable/validate.py)

```powershell
& '<独立解压目录>/runtime/python.exe' -I -B -X utf8 scripts/portable/validate.py `
  --package '<独立解压目录>' --output '<包外报告目录>' --repo . --speech '<中文语音.wav>'
```

语音样本需含“学习”“三角”或“数学”之一，图片测试使用 Windows 微软雅黑。工具核对清单，检查首次准备失败与重试、重复启动、端口回退、Ctrl+C、设置恢复及本地处理。素材和 `acceptance.json` 写入 `--output` 指定的目录，验收范围为本机运行与本地处理。

仅做启动验收时，用 `--smoke-only` 替代 `--speech`。该模式仍检查清单、初始化、重复启动、端口回退、设置恢复及 Ctrl+C 退出，但跳过语音、OCR、媒体与文档处理，并在报告记录未执行项目。自动打包使用这个模式，下载的 ZIP 保持首次启动前的状态。
