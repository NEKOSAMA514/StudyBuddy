# 接口与运行契约

本页记录跨模块必须一致的语义、默认值和限制。完整 HTTP 参数以路由与模型类型为准；服务运行时提供 `/docs` 和 `/openapi.json`。本页不复制整份自动 API 文档。

## 接口分组与公开边界

所有业务接口位于 `/api/v1` 下。

| 路径组 | 用途 | 代码依据 |
|---|---|---|
| `/videos`、`/tasks`、`/analyses`、`/evidence` | 视频文件、分析提交与控制、正文、转录和依据 | [公共路由](../backend/app/routes.py) |
| `/documents`、`/document-tasks`、`/document-analyses` | 文档上传、提取、笔记任务与正文 | [文档路由](../backend/app/documents/api.py) |
| `/settings`、`/health`、`/diagnostics/client-errors` | 设置、能力摘要和前端错误登记 | [设置与诊断路由](../backend/app/routes.py) |
| `/video-downloads`、`/bilibili` | 链接解析、下载和登录 | [下载路由](../backend/app/video_download/api.py)、[登录路由](../backend/app/video_download/bilibili_session.py) |
| `/notes/search`、`/note-marks` | 最新笔记搜索与版本重点 | [搜索](../backend/app/note_search.py)、[重点](../backend/app/note_marks.py) |

数据库对象不直接作为公开任务响应。视频公开结构见 [api_schemas.py](../backend/app/api_schemas.py)，序列化白名单见 [serialization.py](../backend/app/videos/serialization.py)；文档结构见 [schemas.py](../backend/app/documents/schemas.py)，前端对应 [types.ts](../frontend/src/types.ts)。

任务轮询不返回正文 `result`，也不暴露原件指纹或密钥。公开 `config` 是筛选后的摘要，不是内部完整执行配置。模型和 MinerU 设置只返回密钥是否存在等公开信息。

## 任务回执、状态与正文

创建、停止、继续和重试成功后返回回执，可能带 `reused`：

```json
{"task_id":"example-task","status":"queued","reused":false}
```

回执表示操作已被接受，不是完整任务，也不保证下一次 GET 立即成功。前端随后读取任务；同步期间保留可读笔记并阻止重复任务写操作，不拼造任务对象或用旧终态冒充新状态。

| 任务状态 | 含义与后续动作 |
|---|---|
| `queued` | 已入队，尚未执行；可停止 |
| `running` | 正在执行；停止需经过清理 |
| `stopping` | 已接受停止，等待执行流程退出 |
| `paused` | 已暂停，可继续 |
| `interrupted` | 服务退出或重启造成中断，可继续或重试 |
| `failed` | 执行失败，可在兼容性检查后重试 |
| `succeeded` | 本次执行成功；正文是否仍保留需结合读取状态判断 |

`notes_state` 独立表示正文为 `none`、`partial` 或 `ready`，`notes_revision` 用于同一任务追加后的刷新。只有成功保留的完整版本参与版本列表；草稿和被淘汰正文不能仅凭任务状态当作可读完整结果。

视频和文档共用串行笔记队列。同一资料不能同时运行多个活动任务；相同配置可复用现有活动任务，不同配置需先停止。继续或重试使用原任务编号，递增尝试号后排到队尾；重新生成创建新任务，成功完整笔记最多保留两份。回读已保存的文档分段时，不用较短或等长的草稿覆盖已有正文，也不增加正文修订号。

列表中的 `latest_task` 优先选择活动任务，再按更新时间和编号降序选择。文件置顶优先，其他排序依据最近任务更新时间等字段；只读查询和检查点补清不用于刷新业务完成时间。

## 文档提取与来源

网页上传文档传入 `defer_extraction=true`，先保存原件；直接 API 上传默认不是延后模式。`extracted` 明确表示是否已有正式材料，不能从字符数推断提取状态。

后台提取入口为 `POST /documents/{id}/extract`，状态读取为 `GET /documents/{id}/extraction`。状态包含 `source_id`、`document_id`、`task_id`，以及 `status`、`parser`、`progress`、`error`；提取状态使用 `queued/running/done/failed/interrupted`，不与笔记状态混用。

网页提交确认框中选定的解析方式。直接调用 API 首次省略 `parser` 时，PDF 按 MinerU Token 设置选择解析方式。已配置 Token 使用精准解析，未配置使用轻量解析。其他格式使用本地提取。重试时省略 `parser` 沿用原解析方式。[网页导入步骤](usage.md#处理文档)

传入 `generate_notes=false` 可只提取材料，完成后 `task_id` 为 `null`。首次请求省略该字段时会在提取后生成笔记，重试省略时保留原请求的选择。

材料先保存，笔记任务后提交。`done` 中的任务编号用于接管读取，不要求列表 `latest_task` 已同步。相同提取记录只交接一次。首次进入历史已完成材料时优先采用列表的最新任务，历史提取不能覆盖后来的手动任务。

同一次导入按解析方式保留批次进度。MinerU 已返回任务编号时先查原任务；只有云端仍等待文件、尚未确认上传且有可用地址时才上传。无法确认提交结果且没有可用编号时，不重复提交，可整份改用本地提取。切回原解析方式仍沿用原记录，只有明确失败的批次才可手动重新提交。

视频依据使用真实时间与稳定来源 ID；文档材料块使用 `D` 编号及页、幻灯片、正文块或行范围，生成切片另保存字符偏移。Word 来源不推算页码。请求中的短别名与内部来源通过映射关联，模型不能自行编造原件位置。

详尽视频笔记的 `format_version` 为 6，每章的 `time_ranges` 按视频时间列出一个或多个回看范围，章节按大纲阅读顺序排列。新详尽视频笔记的 `content_type` 保存全片材料类型名称，`writing_strategy` 保存首段制定的总体写作方向，多段笔记还在各自的 `segment_guides` 条目中保存本段实际采用的策略。已有 v4 和 v5 视频笔记可继续读取和导出。新详尽任务使用独立的生成和检查点版本。简洁视频笔记沿用 v4，文档笔记沿用 v1。

## 配置与执行快照

设置保存成功后才发布新快照，失败保留原运行值。新操作在开始时读取当前设置；任务继续和重试还原已保存的模型、识别、风格及预算选择，不采用后来修改的默认值。

任务快照不保存密钥。恢复时按原连接编号和地址找回当前密钥；同地址密钥更新可用于恢复，连接删除或地址改变时明确要求恢复连接或重新生成，不把另一组密钥发往旧地址。

视频解析和下载固定启动时的代理。请求上游失败不会自动切换模型服务；生成版本变化或材料快照不匹配时拒绝不兼容恢复。缓存的不同作用范围见 [存储与恢复](storage.md#缓存检查点与版本)。

## 默认值与限制

运行值以设置和 `/health` 返回为准，下表为代码默认值或固定边界。

| 项目 | 当前规则 | 依据 |
|---|---|---|
| 视频上传与时长 | 默认 5 GiB、18,000 秒（5 小时），可由启动配置设置 | [config.py](../backend/app/config.py) |
| 文档原件 | 不超过 100 MiB，且不超过应用上传限制 | [extraction.py](../backend/app/documents/extraction.py) |
| 提取材料 | 最多 500 万字符、10,000 个来源块；PDF 页数也受限制 | [extraction.py](../backend/app/documents/extraction.py)、[imports.py](../backend/app/documents/imports.py) |
| 文档生成 | 最多 10 万字符，段数按模型输入预算计算 | [material.py](../backend/app/documents/material.py) |
| 文档图片 | 最多 200 张不同图片，单张及相关合成尺寸受 2,000 万像素限制 | [image_text.py](../backend/app/documents/image_text.py)、[extraction.py](../backend/app/documents/extraction.py) |
| MinerU 批次与演示文稿 | 每个 PDF 批次或每份 PPT、PPTX 的上限为轻量 20 页／10 MiB、精准 200 页／200 MiB。PDF 按页数和大小分批，原件仍受文档上传上限约束 | [imports.py](../backend/app/documents/imports.py) |
| 视频画面识别 | 新任务每秒检查文字区域，逐行识别并保留置信度至少 0.90 的结果；历史任务按保存的采样配置恢复 | [recognition/extraction.py](../backend/app/recognition/extraction.py) |
| 详尽视频大纲 | 清洗材料可放入一次请求时规划整个视频。超出容量时按当前可用预算求最少段数，靠近平均负载的切点优先选材料停顿。续段计入实际前段大纲 | [segments.py](../backend/app/videos/segments.py) |
| 详尽视频正文 | 按实际请求容量合批完整章节。全局笔记设置中的 `video_body_input_text_limit` 留空时继承 `input_text_limit`，填写时取两者较小值。正文及其材料提取共用这个上限 | [detailed.py](../backend/app/videos/detailed.py)、[budgets.py](../backend/app/analysis/budgets.py) |
| 模型并发与间隔 | 默认并发 3、发送间隔 3 秒；设置允许 1～4 和 1～60 秒 | [model_settings.py](../backend/app/settings/model_settings.py) |
| 默认输入预算 | 25,000 个 Python 字符，不是 Token；实际计量包含系统及发送文字，排除材料 JSON 包装和部分定位元数据 | [budgets.py](../backend/app/analysis/budgets.py) |

两项输入预算和各阶段输出 Token 上限通过 `/settings/note-style` 与笔记风格一起读取和保存，由所有 API 共用。规划、提取、章节和引文修正默认各 32,768 Token，概览默认 16,384，连接测试默认 1,024。简洁阶段使用章节输出预算。配置值还需符合所用模型接口能力。

输入过大时按流程拆分或压缩发送材料；不能用截掉未覆盖原文来伪造完整结果。文档预检不通过仍可查看已提取材料，提取上限与生成上限不是同一个概念。

单个模型请求遇到明确可重试的上游错误时，最多尝试三次，共用发送间隔。普通 408、409、429、503、代理异常和读取超时沿用该上限；凭据或额度不足、未识别的 HTTP 4xx、证书校验失败不自动重发。保留 `model_incomplete`：`model_files_incomplete` 表示本地模型文件缺失，按下载镜像规则处理；`generation_incomplete` 表示云端回答未完成，才参与模型请求重试。

结构或来源校验另有一次修正。章节只修正未完成部分，先等待成功章节保存。仅丢弃多余章节（`discard_extra`）不代表发起了修正请求（`repair_once`）。视频和文档都累计实际请求次数，包含重试和修正。

## 前端读取与错误策略

任务回执接管后立即读取。正常任务读取结束后等待两秒，暂时失败后等待五秒再读；明确 404 停止自动重试并提供手动入口。新操作、任务切换和卸载使旧结果失效。

文件列表只有一个串行读取队列。普通轮询排队不使当前有效响应失效；写操作后的显式刷新使旧读取失效，并可等待本次读取结束。首次失败结束加载并显示重读入口，后续失败保留最后成功数据。

正文、版本和依据读取各自可重试；同一资料刷新保留旧结果，版本淘汰只能依据本轮成功确认。具体共享机制见 [前端状态设计](architecture.md#前端如何避免状态倒退)。

| 请求错误策略 | 自动上报 | 自动通知 |
|---|---|---|
| `automatic` | 按需补报 | 是 |
| `caller` | 按需补报 | 由调用方决定 |
| `silent` | 否 | 否 |

后端已登记的错误不重复上报，主动取消静默处理。通知订阅只展示，业务链接随通知传入；普通信息通知不固定附带 MinerU 链接。

## 错误与诊断

失败响应采用 `error` 包装，字段按实际情况提供：

```json
{
  "error": {
    "code": "document_busy",
    "message": "此文档正在后台提取，请等待完成后删除。",
    "error_id": "example-error",
    "log_file": "log/example-error.log",
    "log_saved": true
  }
}
```

同一 `error_id` 的日志、任务、动态和界面复用同一份脱敏摘要。错误引用还可包含 `stage`、`reason`、`upstream_status`（上游 HTTP 状态）和 `provider_code`（平台业务码）；两种数字均与应用 HTTP 状态分开。日志路径以响应为准。`log_saved=false` 时仍保留编号，不显示已保存或旧路径；旧记录缺少新字段时仍展示已有摘要与编号。带编号的 502、503、504 不再登记为客户端错误。

HTTP 响应带请求编号。请求字段类型等校验失败返回通用 422，不回显原始输入。模型配置不存在、删除生效配置、达到配置上限、标记目标不存在等业务错误则保留相应的处理建议。文档读取权限、磁盘空间和文件缺失不按格式损坏处理。

视频、文档的生成版本预检失败也写入任务动态。字幕未能读取时按原流程尝试语音识别；有其他可用证据的识别失败作为警告保留。B 站的扫码申请、轮询或登录状态查询可返回 `failure`，其中只有公开原因及可选的 HTTP 状态、业务码，不包含凭证和上游原文。

任务动态是有容量限制的运行记录，不进入模型输入或生成身份；历史最多保留最近 100 条，当前请求和最终错误单独提供。轮询本身不写任务更新时间，断线时页面显示最后已知进度。

Markdown 正文、来源链接和下载由各领域的读取逻辑处理。视频时间入口定位播放器；文档来源入口定位材料起点；代码区域不参与时间或来源链接替换。重点标记使用明确的目标状态写入，不通过重复请求反转状态。
