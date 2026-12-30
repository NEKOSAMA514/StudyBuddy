# 接口与运行契约

调用生成接口时，先记住三个编号的用途。**资料编号**用来发起生成，**任务编号**用来查询进度和读取对应版本，文档的**来源编号**用来追踪这次提取。文件查重后，来源编号与最终资料编号可能不同。

下表中的路径都以 `/api/v1` 开头。服务启动后，可在本机的 `/docs` 查看参数和响应结构，或读取 `/openapi.json`。

## 接口分组与公开边界

| 路径组 | 用途 | 代码依据 |
|---|---|---|
| `/videos`、`/tasks`、`/analyses`、`/evidence` | 视频文件、分析提交与控制、正文、转录和依据 | [公共路由](../backend/app/routes.py) |
| `/documents`、`/document-tasks`、`/document-analyses` | 文档上传、提取、笔记任务与正文 | [文档路由](../backend/app/documents/api.py) |
| `/settings`、`/health`、`/diagnostics/client-errors` | 设置、能力摘要和前端错误登记 | [设置与诊断路由](../backend/app/routes.py) |
| `/video-downloads`、`/bilibili` | 链接解析、下载和登录 | [下载路由](../backend/app/video_download/api.py)、[登录路由](../backend/app/video_download/bilibili_session.py) |
| `/note-mind-maps` | 按资料类型和笔记任务编号生成、查询和读取导图 | [导图路由](../backend/app/note_mind_maps.py) |
| `/notes/search`、`/note-marks` | 最新笔记搜索与版本重点 | [搜索](../backend/app/note_search.py)、[重点](../backend/app/note_marks.py) |

任务进度响应只包含页面需要的状态和配置摘要，正文由单独的接口提供。模型密钥和 MinerU Token 在设置响应中用是否已配置的标记表示。字段定义见[视频结构](../backend/app/api_schemas.py)、[视频序列化](../backend/app/videos/serialization.py)、[文档结构](../backend/app/documents/schemas.py)和[前端类型](../frontend/src/types.ts)。

## 任务回执、状态与正文

以下操作以已导入的视频或已提取的文档为起点。`id` 表示资料编号，`task_id` 表示生成任务编号。

| 操作 | 视频 | 文档 |
| --- | --- | --- |
| 提交生成 | `POST /videos/{id}/analyses` | `POST /documents/{id}/analyses` |
| 查询进度 | `GET /tasks/{task_id}` | `GET /document-tasks/{task_id}` |
| 控制任务 | `POST /tasks/{task_id}/{action}` | `POST /document-tasks/{task_id}/{action}` |
| 列出版本 | `GET /videos/{id}/analyses` | `GET /documents/{id}/analyses` |
| 读取正文 | `GET /analyses/{task_id}` | `GET /document-analyses/{task_id}` |
| 导出笔记 | `GET /analyses/{task_id}/notes` | `GET /document-analyses/{task_id}/notes` |

控制动作 `action` 可选 `stop`、`resume`、`retry`。导出使用 `?format=md` 或 `?format=txt`，默认返回 TXT。

提交和控制成功后返回 HTTP 202。下面是一份创建回执，`reused` 表示这次是否复用了已有任务。

```json
{"task_id":"example-task","status":"queued","reused":false}
```

收到回执后，用 `task_id` 查询进度。首次查询遇到临时断线时，继续查原编号。提交时连接中断、尚未拿到编号时，先重新读取资料并核对 `latest_task`。

| 任务状态 | 含义与后续动作 |
|---|---|
| `queued` | 已入队，尚未执行。可停止 |
| `running` | 正在执行。停止需经过清理 |
| `stopping` | 已接受停止，等待执行流程退出 |
| `paused` | 已暂停，可继续 |
| `interrupted` | 服务退出或重启造成中断，可继续或重试 |
| `failed` | 执行失败，可在兼容性检查后重试 |
| `succeeded` | 本次执行成功。正文是否仍保留需结合读取状态判断 |

**任务状态和正文状态分开读取。** 一个 `running` 任务可能已经有草稿，一个 `succeeded` 任务的正文也可能随旧版本一起清理。

| 字段 | 如何使用 |
| --- | --- |
| `notes_state` | `none` 表示暂无可读正文，`partial` 表示可读草稿，`ready` 表示完整正文 |
| `notes_revision` | 同一任务内，修订号更新时重新读取正文。文档恢复时复用已有草稿，只有发布更长的草稿才增加修订号 |
| `latest_task` | 资料列表优先显示活动任务，其次按更新时间和编号降序选择。文件排序优先考虑置顶状态 |
| `reused` | 同一资料有相同配置的活动任务时可以复用。改用其他配置前先停止当前任务 |

继续或重试沿用原编号，增加尝试号后重新排到队尾。重新生成创建新任务。每份资料最多保留两份完整成功笔记，版本列表只包含仍可读取的完整版本。[版本保留与草稿](architecture.md#从一章到一个版本)

## 文档提取与来源

网页用 `POST /documents` 上传文件，表单传入 `defer_extraction=true`，先保存一份副本。直接调用接口时该选项默认为 `false`。读取资料时，以 `extracted` 判断是否已有正式材料。

1. 调用 `POST /documents/{id}/extract`，按需指定 `parser` 和 `generate_notes`。
2. 调用 `GET /documents/{source_id}/extraction` 跟踪这次提取。返回的七个字段见下表。
3. 状态为 `done` 时，按 `document_id` 读取正式资料。若这次提取返回了 `task_id`，用它查询生成进度。只提取时 `task_id` 为空，此时可以直接阅读材料。

| 字段 | 含义 |
| --- | --- |
| `source_id` | 本次提取对应的上传记录 |
| `document_id` | 正式资料编号，查重命中时指向已有资料 |
| `task_id` | 关联的笔记任务编号。提取结束前可能是预留编号 |
| `status` | 提取状态为 `queued`、`running`、`done`、`failed` 或 `interrupted` |
| `parser` | `local` 本地提取、`mineru_agent` 轻量解析、`mineru_vlm` 精准解析 |
| `progress`、`error` | 提取进度和错误信息，按当前阶段提供 |

**网页和直接调用的默认值有区别。** [网页](usage.md#处理文档)提交确认框选中的解析方式。直接调用提取接口首次省略 `parser` 时，PDF 根据 MinerU Token 选择精准或轻量解析，其他格式默认本地提取。首次省略 `generate_notes` 时会在提取后生成笔记，传 `false` 可只提取。重试时省略这两个字段会沿用各自原值。

重新打开已提取的资料时，优先读取列表里的最新笔记任务。历史 `done` 回执记录的是当时的交接，用户后来可能又生成了新版本。

### 提取中断或记录损坏

同一次导入按解析方式保留批次进度。MinerU 已返回任务编号时先查原任务。只有云端仍等待文件、尚未确认上传且有可用地址时才上传。无法确认提交结果且没有可用编号时，不重复提交，可整份改用本地提取。切回原解析方式仍沿用原记录，只有明确失败的批次才可手动重新提交。

缺少提取记录或找不到对应资料时，查询返回 `404 document_missing`。记录损坏时，列表与启动恢复跳过该记录，直接查询或重试返回 `409 invalid_document_task_state`，其中 `reason` 为 `corrupt_import_state`。导入根目录无法读取时会报告读取错误。

删除时检查所有关联来源。仍在提取时返回 `409 document_busy`。删除成功后若有其他来源的缓存归属不明，响应可以同时包含 `deleted: true` 和 `warning`，此时资料记录已删除，相关缓存保留。

### 来源与笔记格式

视频依据使用真实时间与稳定来源 ID。文档材料块使用 `D` 编号及页、幻灯片、正文块或行范围，生成切片另保存字符偏移。Word 来源不推算页码。请求中的短别名与内部来源通过映射关联，模型不能自行编造原件位置。

详尽视频笔记的 `format_version` 为 6，每章的 `time_ranges` 按视频时间列出一个或多个回看范围，章节按大纲阅读顺序排列。新详尽视频笔记的 `content_type` 保存全片材料类型名称，`writing_strategy` 保存首段制定的总体写作方向，多段笔记还在各自的 `segment_guides` 条目中保存本段实际采用的策略。已有 v4 和 v5 视频笔记可继续读取和导出。新详尽任务使用独立的生成和检查点版本。简洁视频笔记沿用 v4，文档笔记沿用 v1。

## 配置与执行快照

| 操作 | 使用哪份配置 |
| --- | --- |
| 保存设置 | 写入成功后发布新值，保存失败时继续使用原值 |
| 创建笔记 | 记录本次模型、识别方式、笔记风格和预算 |
| 继续或重试 | 沿用任务快照，按原连接编号和地址读取当前密钥。原地址更新密钥后可继续使用。连接已删除或地址已改变时，先恢复连接或重新生成 |
| 生成或重试导图 | 使用当前选定的连接和最新保存的导图输出上限 |
| 解析视频链接或下载 | 沿用操作开始时的代理设置 |

生成规则版本或材料快照发生不兼容的变化时，需要重新生成。可复用的材料见[存储与恢复](storage.md#缓存检查点与版本)。

## 默认值与限制

运行值以设置和 `/health` 返回为准，下表为代码默认值或固定边界。

| 项目 | 当前规则 | 依据 |
|---|---|---|
| 视频上传与时长 | 默认 5 GiB、18,000 秒（5 小时），可由启动配置设置 | [config.py](../backend/app/config.py) |
| 文档原件 | 不超过 100 MiB，且不超过应用上传限制 | [extraction.py](../backend/app/documents/extraction.py) |
| 提取材料 | 最多 500 万字符、10,000 个来源块。PDF 页数也受限制 | [extraction.py](../backend/app/documents/extraction.py)、[imports.py](../backend/app/documents/imports.py) |
| 文档生成 | 最多 10 万字符，段数按模型输入预算计算 | [material.py](../backend/app/documents/material.py) |
| 文档图片 | 最多 200 张不同图片，单张及相关合成尺寸受 2,000 万像素限制 | [image_text.py](../backend/app/documents/image_text.py)、[extraction.py](../backend/app/documents/extraction.py) |
| MinerU 批次与演示文稿 | 每个 PDF 批次或每份 PPT、PPTX 的上限为轻量 20 页／10 MiB、精准 200 页／200 MiB。PDF 按页数和大小分批，原件仍受文档上传上限约束 | [imports.py](../backend/app/documents/imports.py) |
| 视频画面识别 | 新任务每秒检查文字区域，逐行识别并保留置信度至少 0.90 的结果。历史任务按保存的采样配置恢复 | [recognition/extraction.py](../backend/app/recognition/extraction.py) |
| 详尽视频大纲 | 清洗材料可放入一次请求时规划整个视频。超出容量时按当前可用预算求最少段数，靠近平均负载的切点优先选材料停顿。续段计入实际前段大纲 | [segments.py](../backend/app/videos/segments.py) |
| 详尽视频正文 | 按实际请求容量合批完整章节。全局笔记设置中的 `video_body_input_text_limit` 留空时继承 `input_text_limit`，填写时取两者较小值。正文及其材料提取共用这个上限 | [detailed.py](../backend/app/videos/detailed.py)、[budgets.py](../backend/app/analysis/budgets.py) |
| 模型并发与间隔 | 默认并发 3、发送间隔 3 秒。设置允许 1～4 和 1～60 秒 | [model_settings.py](../backend/app/settings/model_settings.py) |
| 默认输入预算 | 25,000 个 Python 字符。常规阶段统计系统和输入文字，排除材料 JSON 包装和部分定位元数据 | [budgets.py](../backend/app/analysis/budgets.py) |

**简洁视频的全局整理**按每条消息的完整 `content` 计量，包括小节编号、JSON 包装和追加的修正消息。规划和发送使用[同一计量方法](../backend/app/videos/model.py)。[整理流程](../backend/app/videos/concise.py)先试每小节最多 480 字符的预览，超限时改用 180 字符。两版都放不下时，按视频顺序保留现有正文和来源。

输入预算与输出上限通过 `/settings/note-style` 保存，所有 API 配置共用。输出按 Token 计算。规划、提取、章节、引文修正和导图默认各 32,768，概览 16,384，连接测试 1,024。简洁正文使用章节上限。

### 哪些情况会再次请求模型

| 情况 | 处理方式 |
| --- | --- |
| 生成请求遇到临时限流、服务暂不可用或读取超时 | 按[错误分类](../backend/app/error_codes.py)决定是否重试。可重试的单次请求包含首次发送在内最多尝试三次，共用发送间隔 |
| 凭据错误、额度不足或证书校验失败 | 结束当前请求，保留原因。普通限流和余额不足都可能返回 HTTP 429 |
| 章节缺失、结构或来源有误 | 允许一次内容修正。先确认有效章节保存成功，再请求缺少的部分。丢弃多余章节本身不产生新请求 |
| 章节在本机保存失败 | 报告保存错误。手动重试时先读取已保存的有效章节 |
| 用量统计异常、正文有效 | 继续处理正文，统计可用的用量数据 |

`request_count` 统计实际发送次数，包含重试和修正。遇到 `model_incomplete` 时看 `reason`。`model_files_incomplete` 对应本地模型文件，`generation_incomplete` 对应上游回答未完成，后者参与模型请求重试。

## 前端读取与错误策略

详情页和资料库共用 [readVideoTask 与 readDocumentTask](../frontend/src/api.ts)，分别管理查询时机。

- **详情页**收到回执后立即按编号读取。正常读取后等待两秒，临时失败后等待五秒。明确返回 404 时停止自动读取，保留手动入口。
- **资料库**接手离页后的任务。列表尚未反映回执时，按任务编号查询。置顶、改名等操作触发新一轮刷新时，过期的查询结果会作废，未确认的回执留给下一轮读取。
- **阅读器**独立管理版本、正文和来源。刷新同一版时保留已读内容，收到有效版本列表后再判断旧版是否已淘汰。[前端状态设计](architecture.md#前端如何避免状态倒退)

资料操作成功后，页面先采用回执里的新状态。如果随后的列表刷新失败，用户只需重新读取。

| 请求错误策略 | 自动上报 | 自动通知 |
|---|---|---|
| `automatic` | 按需补报 | 是 |
| `caller` | 按需补报 | 由调用方决定 |
| `silent` | 否 | 否 |

后端已登记的错误不重复上报，主动取消静默处理。通知内容和相关链接由发起操作的页面提供。

## 错误与诊断

失败响应使用 `error` 对象。调用方根据 HTTP 状态、`code` 和 `reason` 决定后续操作，向用户展示 `message`。下面以提取期间删除文档为例。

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

笔记生成、导图和模型目录共用[服务商错误提取](../backend/app/errors.py)。例如上游返回 HTTP 429 和 `insufficient balance`，且无更具体的业务标识时，按余额不足处理，页面显示 **HTTP 429 · insufficient balance**。模型目录只查询一次。

同一 `error_id` 的日志、任务、动态和界面复用同一份脱敏摘要。错误引用还可包含 `stage`、`reason`、`upstream_status`（上游 HTTP 状态）和 `provider_code`（平台业务码）。两种数字均与应用 HTTP 状态分开。日志路径以响应为准。`log_saved=false` 时仍保留编号，不显示已保存或旧路径。旧记录缺少新字段时仍展示已有摘要与编号。带编号的 502、503、504 不再登记为客户端错误。

HTTP 响应带请求编号。请求字段类型等校验失败返回通用 422，不回显原始输入。模型配置不存在、删除生效配置、达到配置上限、标记目标不存在等业务错误则保留相应的处理建议。文档读取权限、磁盘空间和文件缺失不按格式损坏处理。

视频、文档的生成版本预检失败也写入任务动态。字幕未能读取时按原流程尝试语音识别。有其他可用证据的识别失败作为警告保留。B 站的扫码申请、轮询或登录状态查询可返回 `failure`，其中只有公开原因及可选的 HTTP 状态、业务码，不包含凭证和上游原文。

任务动态是有容量限制的运行记录，不进入模型输入或生成身份。历史最多保留最近 100 条，当前请求和最终错误单独提供。轮询本身不写任务更新时间，断线时页面显示最后已知进度。

Markdown 正文、来源链接和下载由各领域的读取逻辑处理。视频时间入口定位播放器。文档来源入口定位材料起点。代码区域不参与时间或来源链接替换。重点标记使用明确的目标状态写入，不通过重复请求反转状态。
