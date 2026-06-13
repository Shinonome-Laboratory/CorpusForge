# 功能 A 独立子 PRD：语料生产工作站 `corpus`

> **文档用途**：本文件为系统"功能 A"的独立开发规约 + 实现记录。AI 助手在构建此模块时，**禁止**引入与其他未开发模块（B–G）的硬编码业务逻辑耦合，严格遵循读写指定数据库表和全局调试器的原则。
>
> **实现状态**：✅ 已完成（18/18 Issue，全部 done）。实现与规约的偏差见各节 `🔧 实现记录` 标注。
>
> **关联文档**：[CONTEXT.md](CONTEXT.md)（领域术语表与架构总览） · [ADR-0001](docs/adr/0001-llm-semantic-merge.md)（LLM 语义聚合决策） · [Issue Tracker](.scratch/corpus/issues/)（18 个 Issue）

---

## 1. 模块目标与流向

### 1.1 核心任务

本模块负责处理用户上传的课堂教学视频，通过语音识别（ASR）引擎提取带时间戳的文本，并通过 LLM 段落合并算法 + Embedding 语义精修将离散的句子合并为适合教学法分析的"语义段落"，最终实现人工校验与微观校对。

### 1.2 数据流向

```
[用户上传视频 (.mp4)] 
       │
       ▼ (后端本地保存 + INSERT 到 videos 表，status='pending')
[`videos` 行: status='pending'] 
       │
       ▼ (用户手动点击 ▶ 触发，推入 queue.Queue)
[排队等待后台 worker 消费] 
       │
       ▼ (FFmpeg 提取音频: mono 16kHz WAV)
[.wav 临时音频文件] 
       │
       ▼ (Faster-Whisper 引擎推理，逐句 INSERT)
[原始 ASR 语句流 (带 start/end 时间戳)] → `asr_sentences` 行 (paragraph_id=NULL)
       │
       ▼ (LLM 语义段落聚合: Ollama → Qwen2.5)
[段落分组 → 设置 asr_sentences.paragraph_id] 
       │
       ▼ (Embedding 语义精修: 段落内部断点检测与二次拆分)
[精修后的段落分组]
       │
       ▼ (事务落盘: videos.status → 'done' + INSERT corpus_paragraphs)
[`corpus_paragraphs` 行] (text/start_time/end_time 由句子派生，物理存储)
       │
       ▼ (前端 UI)
[双栏工作台：段落卡片内句子条目可拖拽，文本可编辑，全量替换保存]
```

> 🔧 **实现记录**：相比原始规约，新增了 Embedding 语义精修步骤（步骤 4）。LLM 完成粗分组后，使用 sentence-transformers 检测每个段落内部的自然断点（余弦相似度 60% + 时间间隔 40% 综合评分），高于 `mean + 0.5σ` 的断点触发二次拆分。无 Embedding 模型时降级为纯时间间隔（>3s）切分。

---

## 2. 依赖数据表定义

本模块直接操作以下四张表。实现文件：[database.py](database.py)。

### 表名：`videos`

| 字段名 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | 自增主键 |
| `name` | TEXT | NOT NULL | 视频原始文件名（例：`20260613_高一数学_集合.mp4`） |
| `path` | TEXT | NOT NULL | 相对于项目根目录的存储路径 |
| `duration` | REAL | | 视频时长（秒），上传时通过 ffprobe 提取，提取失败时为 NULL |
| `file_size` | INTEGER | | 文件大小（字节） |
| `status` | TEXT | NOT NULL DEFAULT 'pending' | 处理状态：`pending` / `processing` / `done` / `failed` |
| `error_message` | TEXT | | 失败原因（status='failed' 时写入），截断至 1000 字符 |
| `uploaded_at` | TEXT | NOT NULL | 上传时间（ISO 8601） |

> 🔧 **实现记录**：`duration` 和 `file_size` 允许 NULL（ffprobe 可能失败）。

### 表名：`config`

| 字段名 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `key` | TEXT | PRIMARY KEY | 配置键名 |
| `value` | TEXT | NOT NULL | 配置值 |

预置配置项（8 项，通过 `INSERT OR IGNORE` 初始化）：

| `key` | 默认值 | 说明 |
| --- | --- | --- |
| `asr_model_size` | `medium` | Whisper 模型等级：`tiny` / `base` / `small` / `medium` / `large-v3` |
| `asr_device` | `auto` | 硬件路由：`auto` / `cuda` / `cpu` |
| `asr_language` | `auto` | Whisper 语言：`auto` / `zh` / `en` / `ja` |
| `llm_endpoint` | `http://localhost:11434` | Ollama API 地址 |
| `llm_model` | `qwen2.5:14b-instruct` | LLM 模型名（支持任意 Ollama 可用模型） |
| `llm_temperature` | `0.0` | LLM 温度参数，范围 0.0–2.0 |
| `llm_prompt` | （见 §4.2.1） | LLM 段落聚合提示词，支持用户自定义 |
| `video_storage_path` | `./videos/` | 上传视频的本地存储目录 |

> 🔧 **实现记录**：比原始规约增加 `llm_model` 配置键（前端 UI 含模型名输入框 + Ollama 模型列表下拉刷新）。

### 表名：`asr_sentences`

| 字段名 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | 自增主键 |
| `video_id` | INTEGER | NOT NULL REFERENCES `videos(id)` | 所属视频的外键 |
| `paragraph_id` | INTEGER | REFERENCES `corpus_paragraphs(id)` | 所属段落的外键（Whisper 阶段为 NULL，LLM 段落后回填） |
| `sentence_index` | INTEGER | NOT NULL | 句子序号（从 1 开始递增） |
| `start_time` | REAL | NOT NULL | 该句起始秒数（保留 2 位小数） |
| `end_time` | REAL | NOT NULL | 该句结束秒数（保留 2 位小数） |
| `text` | TEXT | NOT NULL | Whisper 原始转写文本，支持人工修正 |

### 表名：`corpus_paragraphs`

| 字段名 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | 自增主键 |
| `video_id` | INTEGER | NOT NULL REFERENCES `videos(id)` | 所属视频的外键 |
| `paragraph_index` | INTEGER | NOT NULL | 合并段落序号（从 1 开始递增） |
| `start_time` | REAL | NOT NULL | 该段落所含句子中最早的 `start_time`（派生字段，物理存储以便查询） |
| `end_time` | REAL | NOT NULL | 该段落所含句子中最晚的 `end_time`（派生字段，物理存储以便查询） |
| `text` | TEXT | NOT NULL | 该段落所含全部句子的 `text` 按 `sentence_index` 升序拼接（派生字段，物理存储以便查询） |

> **设计说明**：`text`、`start_time`、`end_time` 均由 `asr_sentences` 中的句子数据派生而来。保存时前端全量提交，后端在事务内先删除旧段落及关联句子，再重新写入，同时刷新上述派生字段。

---

## 3. 后端核心接口设计 (FastAPI)

FastAPI 服务运行于 `http://localhost:8000`，实现文件：[main.py](main.py)（~1600 行）。本模块交付以下 15 个核心 API + 3 个辅助路由：

### 3.1 视频相关

#### ① 视频上传 `POST /api/corpus/upload`

- **格式**：`multipart/form-data`
- **业务逻辑**：
  1. 校验文件扩展名为 `.mp4`
  2. 保存至本地存储目录（路径从 `config` 表 `video_storage_path` 读取），同名文件自动追加时间戳前缀
  3. 调用 ffprobe 提取 duration（失败时留 NULL）
  4. 向 `videos` 表插入一行（`status='pending'`）
  5. **不自动推入队列**
- **返回**：`202 Accepted` + `{video_id}`

#### ② 手动触发处理 `POST /api/corpus/process/{video_id}`

- **业务逻辑**：校验 `videos.status` 为 `pending` 或 `failed` → 推入 `queue.Queue` → 返回 `202 Accepted`
- **错误**：404（视频不存在）/ 400（状态不允许）

#### ③ 中止处理 `POST /api/corpus/stop/{video_id}`

- **业务逻辑**：将 video_id 加入 `_cancel_set` → 清空该视频的 `asr_sentences` 和 `corpus_paragraphs` → 重置 `status='pending'`
- **取消检查点**：FFmpeg 完成后 / 每 10 句 ASR / 每 16 个 LLM token

#### ④ 删除视频 `DELETE /api/corpus/video/{video_id}`

- **业务逻辑**：若 `processing` 则先中止 → 级联删除 DB 行（asr_sentences → corpus_paragraphs → videos）→ 删除磁盘 `.mp4` 文件

#### ⑤ 重置失败视频 `POST /api/corpus/reprocess/{video_id}`

- **业务逻辑**：清空 `asr_sentences` 和 `corpus_paragraphs` → 重置 `status='pending'` → **不自动推入队列**
- **返回**：`202 Accepted`

#### ⑥ 视频列表 `GET /api/corpus/videos`

- **返回**：
```json
[
  {
    "id": 1,
    "name": "ccna-network lesson.mp4",
    "path": "videos/ccna-network lesson.mp4",
    "duration": 2735.0,
    "file_size": 74322778,
    "status": "done",
    "error_message": null,
    "uploaded_at": "2026-06-13T14:30:00",
    "para_count": 47,
    "asr_count": 237
  }
]
```

> 🔧 **实现记录**：返回字段比规约多 `file_size`、`path`、`para_count`、`asr_count`，无 `queue_position`（队列为内存结构，不对外暴露位置）。

#### ⑦ 视频详情 `GET /api/corpus/detail/{video_id}`

- **返回格式**：段落内嵌套句子条目。**无段落数据时**，回退为合成预览（所有 ASR 句子合并为一个 `paragraph_index=0` 的占位段落），确保处理过程中的实时预览。
- **数据结构**：
```json
{
  "video_id": 1,
  "video_name": "ccna-network lesson.mp4",
  "status": "done",
  "paragraphs": [
    {
      "id": 101,
      "paragraph_index": 1,
      "start_time": 0.00,
      "end_time": 25.40,
      "text": "同学们好，今天我们开始讲集合的概念...",
      "sentences": [
        { "id": 1, "sentence_index": 1, "start_time": 0.00, "end_time": 1.20, "text": "同学们好" }
      ]
    }
  ]
}
```

#### ⑧ 视频文件流 `GET /api/corpus/video/{video_id}/file`

- **返回格式**：`video/mp4`（`StreamingResponse`，64KB 分块）
- **HTTP Range**：支持 `206 Partial Content`（供 `<video>` 标签 seek）

#### ⑨ 全量保存 `PUT /api/corpus/save/{video_id}`

- **请求体**：前端提交完整段落结构（含每个句子的 id / sentence_index / start_time / end_time / text）
```json
[
  {
    "paragraph_index": 1,
    "sentences": [
      { "id": 1, "sentence_index": 1, "start_time": 0.00, "end_time": 1.20, "text": "同学们好" }
    ]
  }
]
```
- **业务逻辑**：事务内 DELETE 旧数据 → INSERT 新段落（重新计算 text/start_time/end_time）→ INSERT 新句子 → 跳过空段落
- **返回**：`200` + `{paragraphs: [{id, paragraph_index, sentences: [{id, sentence_index}]}]}`（含新分配的 ID 映射）

> 🔧 **实现记录**：请求体中每个句子需提交完整字段（含 `sentence_index`、`start_time`、`end_time`），而非规约中的仅 `id` + `text`。返回体含新 ID 映射。

### 3.2 配置

#### ⑩ 配置读写

- `GET /api/corpus/config` — 返回 `{key: value}` 对象
- `PUT /api/corpus/config` — 批量 UPSERT，白名单校验（`VALID_CONFIG_KEYS`），非法 key 返回 400

### 3.3 实时日志

#### ⑪ SSE 事件流 `GET /api/stream/logs/corpus`

- **实现**：发布-订阅模式。`push_sselog()` 线程安全地向所有订阅者 `asyncio.Queue` 广播
- **事件类型**：`info` / `asr` / `success` / `error` / `progress` / `done` / `llm`
- **心跳**：30 秒超时发送 `: heartbeat` 注释行防代理断开
- **启动恢复**：服务器启动时自动将 `status='pending'` 的视频重新入队，并推送 `[INFO]` 日志

### 3.4 工具与扩展

> 🔧 **实现记录**：以下 4 个端点为实现过程中新增，超出原始 11 个 API 规约。

#### ⑫ Ollama 模型列表 `GET /api/corpus/ollama/models`

代理 Ollama `/api/tags`，返回 `{models: ["qwen2.5:14b-instruct", ...]}`。超时 5s，不可用时返回空列表。

#### ⑬ 数据库 Schema `GET /api/corpus/db-schema`

返回所有用户表的列信息 + 外键关系，供 db-viewer 使用。

#### ⑭ 数据库表数据 `GET /api/corpus/db-table/{table_name}`

分页读取指定表（白名单：videos / asr_sentences / corpus_paragraphs / config），支持 `?limit=&offset=`。

#### ⑮ 任意 SQL `POST /api/corpus/db-table/_sql`

SELECT → 返回 `{type:"select", columns, rows, total}`；INSERT/UPDATE/DELETE → 提交并返回 `{type:"write", affected}`。

### 3.5 静态页面路由

| 路径 | 文件 | 说明 |
| --- | --- | --- |
| `GET /` | [corpus.html](corpus.html) | 主 SPA 应用 |
| `GET /db-viewer.html` | [db-viewer.html](db-viewer.html) | 独立数据库查看器（sql.js 驱动） |
| `GET /corpus.db` | corpus.db | SQLite 文件直接下载 |

### 3.6 后台处理管线详细规格

实现文件：[main.py](main.py) `_process_video_task()` + `_worker_loop()`。

- **工作线程模型**：单一 daemon 线程从 `queue.Queue` 阻塞获取，串行处理。`_ensure_worker()` 确保全局唯一。
- **Whisper 模型缓存**：全局单例，仅在 config 变更时重新加载。
- **Embedding 模型缓存**：全局单例，首次使用时加载 `paraphrase-multilingual-MiniLM-L12-v2`。
- **LLM 调用**：httpx 流式 POST → Ollama `/api/chat`。自动分块（单块 ≤30K 字符），每块最多重试 3 次，temperature 逐次 +0.1。
- **LLM 响应校验**：`_validate_llm_response()` 校验结构 + 去重 + 去越界 + 自动补回遗漏句子。
- **进度权重**：FFmpeg 0–20% / Whisper 25–69% / LLM 70–85% / 落盘 85–100%。前端视频列表进度条据此渲染。
- **临时文件**：成功 → 删除 `.wav`；失败/中止 → 保留以便排查。

---

## 4. 前端设计 (`corpus.html`)

前端为单页应用（SPA），实现文件：[corpus.html](corpus.html)（~2700 行，~120KB），通过 CDN 引入 **Tailwind CSS**。设计系统使用 indigo（`accent`）+ slate（`surface`）色板，字体栈 `Inter` / `Noto Sans SC` / `Noto Sans JP` / `JetBrains Mono`。

### 4.1 全局导航

> 🔧 **实现记录**：实际为 4 个 Tab（比规约多 DB Viewer 和扩展页），顶部导航栏右侧含语言切换下拉。

| 元素 | 说明 |
| --- | --- |
| 品牌名 | 左上角 `● 转写段落处理` |
| 页面切换 Tab | `工作台` \| `数据库看板` \| `DB Viewer` \| `扩展`，切换时显示/隐藏对应 div，不刷新页面 |
| 语言切换 | 右上角下拉 `zh` / `en` / `ja`，通过 JavaScript 字典 `I18N`（~330 行，覆盖 ~90 个 key）遍历 DOM 替换 textContent 和 placeholder，**不刷新页面**。语言选择持久化至 `localStorage.ui_lang` |

### 4.2 页面一：工作台

整体布局为三栏 + 底部控制台：

```
┌──────────┬──────────────────────┬───────────────────────┐
│ 左侧栏    │ 中部：ASR 句子 + 视频  │ 右侧：段落卡片           │
│ 260px    │ (可拖拽调比例)        │                       │
│          │                      │ ┌───────────────────┐ │
│ 模型设置  │ ▸ 原始 ASR 句子       │ │ [+] 插入新段落     │ │
│ (可折叠)  │   (可滚动，点击跳视频)  │ │ 段落 #1           │ │
│          │ ─── 拖拽条 ───       │ │ ┌ ─ ─ ─ ─ ─ ┐    │ │
│ 视频列表  │ 📹 视频预览           │ │ │⠿ 句子 1  ✎ │ ←可拖│ │
│ + 操作按钮│   (HTML5 <video>)    │ │ │⠿ 句子 2  ✎ │    │ │
│          │                      │ │ └ ─ ─ ─ ─ ─ ┘    │ │
│          │                      │ │ [+] 插入新段落     │ │
│          │                      │ │ 段落 #2  [×]      │ │
│          │                      │ │ ┌ ─ ─ ─ ─ ─ ┐    │ │
│          │                      │ │ │⠿ 句子 3  ✎ │    │ │
│          │                      │ │ └ ─ ─ ─ ─ ─ ┘    │ │
│          │                      │ │ [+] 插入新段落     │ │
│          │                      │ └───────────────────┘ │
└──────────┴──────────────────────┴───────────────────────┘
│                      控制台 (250px, SSE 实时日志)          │
└──────────────────────────────────────────────────────────┘
```

> 🔧 **实现记录**：布局与规约的 ASCII 图基本一致。段落间隙的 `[+]` 插入按钮和段落卡片的 `[×]` 删除按钮为后期通过 [patch_paragraphs.py](patch_paragraphs.py) 补丁添加。

#### 4.2.1 左侧栏

**模型设置（可折叠）**

点击标题栏 `模型设置 ▲/▼` 折叠/展开。包含两张配置卡：

| 卡 | 参数 | 控件 | 对应 config key |
| --- | --- | --- | --- |
| Whisper | 模型等级 | `<select>` tiny / base / small / medium / large-v3 | `asr_model_size` |
| | 推理设备 | `<select>` auto / cuda / cpu | `asr_device` |
| | 语言 | `<select>` auto / zh / en / ja | `asr_language` |
| LLM | 模型名 | `<input>` + `[刷新模型列表]` 按钮（调 `/api/corpus/ollama/models`） | `llm_model` |
| | Ollama 端点 | `<input type="text">` | `llm_endpoint` |
| | Temperature | `<input type="range">` 0.0–2.0，联动显示当前值 | `llm_temperature` |
| | 段落聚合提示词 | 文本预览（3 行截断） + `[编辑]` 按钮 → 弹出模态框 | `llm_prompt` |

> 🔧 **实现记录**：比规约多 `llm_model` 配置项和 Ollama 模型列表刷新功能。

> **配置持久化**：页面加载时调 `GET /api/corpus/config` 恢复所有设置；修改时实时调 `PUT /api/corpus/config` 写入后端 SQLite。修改 LLM 模型名时先刷新模型列表校验。

LLM 默认提示词（英文，模态框中可编辑）：

```
Group the ASR sentences below into paragraphs by topic coherence.
Consecutive sentences on the same topic -> merge.
Topic shift -> split.

Output ONLY a JSON array. No other text.
Format: [{"paragraph_index":1,"sentence_indices":[1,2]},...]

ASR sentences:
```

> 🔧 **实现记录**：默认提示词比规约简化——规约中详细的 role-play 提示词移至 `llm_prompt` 配置项，用户可按需自定义。后端构建 payload 时使用 `prompt_template + "\n\n" + payload_json` 拼接。

**视频列表**

| 功能 | 说明 |
| --- | --- |
| 数据来源 | 页面加载时调用 `GET /api/corpus/videos`，按上传时间倒序 |
| 状态展示 | 4 种状态的彩色圆点：`done`（绿+光晕）/ `processing`（橙+脉冲动画）/ `pending`（灰）/ `failed`（红+光晕） |
| 处理中进度 | shimmer 动画进度条 + 百分比数字（来自 SSE `[PROGRESS]` 事件） |
| 视频切换 | 点击视频项 → 保存当前草稿 → 切换选中态 → 加载 ASR 句子 + 段落卡片 + 视频源 |

**视频列表操作按钮**

| 状态 | 按钮 |
| --- | --- |
| `pending` | `▶` 开始转录 + `🗑` 删除 |
| `processing` | `⏹` 停止任务 |
| `done` | `🔄` 重跑 + `🗑` 删除 |
| `failed` | `▶` 重新开始 + `🗑` 删除 |

**上传按钮**：底部 `+ 上传视频` 虚线按钮，触发隐藏的 `<input type="file" accept=".mp4">`

#### 4.2.2 中部工作区

**可拖拽分隔条**：使用 `setPointerCapture` API 实现两个分隔条：

| 分隔条 | 方向 | 范围 |
| --- | --- | --- |
| 垂直分隔条（中部 ←→ 段落） | 水平拖拽 | 15%–80% |
| 水平分隔条（ASR ↕ 视频） | 垂直拖拽 | 最小 60px |

**ASR 句子栏**

| 功能 | 说明 |
| --- | --- |
| 数据来源 | `GET /api/corpus/detail/{video_id}` → 展开全部 `paragraphs[].sentences[]`，按 `sentence_index` 全局排序 |
| 显示格式 | 时间码（`mm:ss` 等宽字体）+ 文本（单行截断） |
| 交互 | 点击句子 → 高亮（蓝色左边框+淡蓝底色）+ 视频 seek + 右栏对应段落卡片 `flash` 动画 + `scrollIntoView` |

**段落卡片栏**

| 功能 | 说明 |
| --- | --- |
| 数据来源 | `GET /api/corpus/detail/{video_id}` → `paragraphs[]` |
| 卡片结构 | 段落编号 chip（`段落 #N`）+ 时间范围 + 句数统计 + `[×]` 删除按钮 + 句子条目列表 |
| 句子条目 | 拖拽手柄（`⠿`）+ `contenteditable` 文本，每个句子携带 `data-sid` / `data-sentence-index` / `data-start-time` / `data-end-time` |
| 拖拽移动 | HTML Drag and Drop API。`dragstart` 序列化句子数据到 `dataTransfer`，`dragover` 高亮目标卡片并显示插入位置指示，`drop` 将句子从源段落移除并追加到目标段落末尾。**不限制相邻**——可拖到任意段落 |
| 空段处理 | 段落内所有句子被拖走后，卡片显示"空段落 — 拖入相邻段落的句子"虚线占位。保存时自动跳过空段 |
| 段落插入 | 段落间隙显示 `+` 按钮（hover 可见，拖拽时全部显示），点击插入空段落并 `flash` 动画滚动到新卡片 |
| 段落删除 | 卡片右上角 `×` 按钮（hover 可见），删除段落并将其句子合并到相邻段落（优先上邻）。至少保留一个段落 |
| 编辑态 | 聚焦句子条目时蓝色内发光（`box-shadow: inset`），失焦后 500ms 防抖自动保存草稿至 localStorage |
| 联动 | 收到左栏句子点击 → 对应卡片 `flash` 动画（紫边框 pulse）+ `scrollIntoView` |

> 🔧 **实现记录**：段落插入/删除功能通过 [patch_paragraphs.py](patch_paragraphs.py) 以二进制补丁方式注入 `corpus.html`，新增 ~350 行 JS + ~60 行 CSS。句子拖拽允许跨任意段落（非仅相邻），拖拽时所有插入按钮临时显示。

#### 4.2.3 视频预览

| 功能 | 说明 |
| --- | --- |
| 播放器 | `<video>` 标签，视频源 `GET /api/corpus/video/{video_id}/file`（支持 HTTP Range） |
| 播放控制 | 原生控件 |
| 跳转联动 | 点击 ASR 句子 / 段落卡片 → `video.currentTime = startTime` |

#### 4.2.4 保存与草稿

| 功能 | 说明 |
| --- | --- |
| 一键保存 FAB | 右下悬浮 indigo 按钮 `保存同步`。点击 → `gatherParagraphs()` 收集 DOM → `PUT /api/corpus/save/{video_id}` |
| localStorage 草稿 | `input` 事件 debounce 500ms → `saveDraft(videoId)` → `localStorage` 键 `draft_video_{id}` |
| 草稿恢复 | 切换视频 / 页面加载时，弹 `confirm()` 询问恢复。确认 → 按 `data-sid` 匹配回填文本；取消 → 删除草稿 |
| 草稿清除 | 保存成功后 `clearDraft(videoId)` |
| 切换视频 | 自动保存当前视频草稿后再切换 |

#### 4.2.5 控制台

| 功能 | 说明 |
| --- | --- |
| 位置与高度 | 页面底部 250px 固定高度，暗色终端风格（`#0b1120` + indigo 光晕背景） |
| SSE 数据源 | `EventSource('/api/stream/logs/corpus')`，支持断线重连 + 页面可见性变化时自动重连 |
| 日志格式 | `[HH:MM:SS] [级别] 消息` |
| 日志着色 | INFO 蓝色 / ASR 紫色 / DONE/SUCCESS 绿色 / ERROR 红色粗体 / LLM 青色 / 时间戳灰色 |
| 闪烁光标 | 底部绿色竖线 `blink` 动画 |
| 进度阶段标签 | 控制台顶部显示当前阶段名（FFmpeg 提取音频 / Whisper 加载模型 / Whisper 语音识别 / LLM 准备调用 / LLM 段落语义聚合 / 处理完成） |

### 4.3 页面二：数据库看板

> 🔧 **实现记录**：实际实现为单栏布局（非规约的两栏），视频选择器纵向排列，内容区为可编辑 JSON。

顶部状态栏显示统计摘要（视频数 / ASR 句子数 / 段落数）。

**布局**：
- 左列：视频列表（含句数/段数统计），点击选中高亮
- 右列上下两栏：选中视频的 ASR 句子和段落 JSON（`contenteditable` 直接编辑），数据来源为 API 而非文件
- 底部操作栏：`[保存修改]` 按钮 + `[导出 ▾]` 下拉（JSON / CSV / Excel × 句子 / 段落）

### 4.4 页面三：DB Viewer

独立页面 [db-viewer.html](db-viewer.html)，使用 sql.js 直接读取 `/corpus.db` 文件。提供：
- 表列表（videos / asr_sentences / corpus_paragraphs / config）
- 完整表数据浏览（分页）
- Schema 查看
- 自定义 SQL 查询输入框

### 4.5 页面四：扩展

空白占位页，供用户自行添加自定义功能。

### 4.6 全局交互

| 功能 | 实现 |
| --- | --- |
| Toast 提示 | 右下角弹出毛玻璃暗底提示（`backdrop-filter: blur(20px)`），绿色勾 + 文字，动画入场 0.35s + 1.65s 后淡出 |
| 滚动条 | 全局 5px 细滚动条，灰色 thumb |
| 分隔条拖拽 | `setPointerCapture` + `onpointermove`/`onpointerup`，禁止选中文字 |
| 按钮防传播 | 操作按钮 `event.stopPropagation()` 防止触发父级列表点击事件 |
| 句子拖拽 | HTML Drag and Drop API，`draggable="true"`，`dataTransfer` 传递 JSON 序列化的句子数据 |

---

## 5. 辅助工具链

> 🔧 **实现记录**：以下工具为实际开发中新增，原始规约未覆盖。

### 5.1 [setup.py](setup.py) — 环境检查与修复

一键检查 10 类环境依赖：Python ≥3.10 / pip / FastAPI + Uvicorn + httpx / faster-whisper + sentence-transformers / FFmpeg + FFprobe / database 模块 / corpus.html 文件 / 数据目录 / 端口 8000 占用 / Ollama 服务。

三种模式：
- `python setup.py` — 交互模式，逐一询问修复
- `python setup.py --fix` — 自动修复（pip install / mkdir / port kill / winget install）
- `python setup.py --check-only` — 仅报告，不修复

### 5.2 [start.py](start.py) — 一键启动

流程：环境检查（可选 `--no-check` 跳过，`--fix` 自动修复）→ 三重终止旧进程（PID 文件 → tasklist+wmic → netstat 端口）→ `subprocess.Popen` 启动 uvicorn → 捕获 "Uvicorn running" 后自动打开浏览器。

### 5.3 [stop.py](stop.py) — 一键终止

三重查找终止：PID 文件 → tasklist+wmic（命令行含 uvicorn/main:app）→ netstat（端口 8000 LISTENING）。

### 5.4 [patch_paragraphs.py](patch_paragraphs.py) — HTML 补丁工具

对 `corpus.html` 进行二进制级精确替换，注入段落插入/删除功能（~350 行 JS + ~60 行 CSS）。6 个替换步骤：CSS 新增 / 删除按钮 / 空段落占位 / refreshParagraphCards 重写 / 新函数（renumberParagraphs / createInsertBetween / insertParagraphAfter / deleteParagraph）/ 事件委托。

### 5.5 [corpus-api.js](corpus-api.js) — 独立 API 客户端

零依赖的 JavaScript 类 `CorpusAPI`，封装全部 15 个 API 端点。支持浏览器（`<script>` 标签）/ Deno / Node 18+。提供统一的错误处理回调 `onError`。用法：
```js
const api = new CorpusAPI('http://127.0.0.1:8000');
const videos = await api.listVideos();
const detail = await api.getDetail(1);
await api.updateConfig({ llm_temperature: '0.3' });
```

### 5.6 [db-viewer.html](db-viewer.html) — 独立数据库查看器

使用 sql.js（CDN）直接读取 `/corpus.db` 的独立 HTML 页面，支持表浏览、Schema 查看、自定义 SQL 查询。

---

## 6. 测试套件

> 🔧 **实现记录**：原始规约未覆盖。实际实现 18 个 pytest 测试文件，与 18 个 Issue 一一对应。

| 测试文件 | 对应 Issue | 覆盖范围 |
| --- | --- | --- |
| [test_01_scaffold.py](test/test_01_scaffold.py) | 01-db-schema-fastapi-scaffold | 数据库建表 + FastAPI 启动 + 静态页面服务 |
| [test_02_video_upload.py](test/test_02_video_upload.py) | 02-video-upload-api | 上传 .mp4 + 202 返回 + 文件落盘 |
| [test_03_video_list.py](test/test_03_video_list.py) | 03-frontend-video-list-upload | 视频列表 API + 前端渲染 + 状态圆点 |
| [test_04_config_crud.py](test/test_04_config_crud.py) | 04-config-crud-api | 配置读写 API + 白名单校验 |
| [test_05_settings_panel.py](test/test_05_settings_panel.py) | 05-frontend-settings-panel | 设置面板 UI + 折叠/展开 + 表单绑定 |
| [test_06_worker_ffmpeg.py](test/test_06_worker_ffmpeg.py) | 06-worker-ffmpeg | FFmpeg 音频提取 + 进度推送 + 错误处理 |
| [test_07_whisper_asr.py](test/test_07_whisper_asr.py) | 07-whisper-asr | Whisper 转写 + 句子入库 + 进度推送 |
| [test_08_llm_merge.py](test/test_08_llm_merge.py) | 08-llm-paragraph-merge | LLM 段落聚合 + 响应校验 + 自动修复 + 分块 |
| [test_09_sse_console.py](test/test_09_sse_console.py) | 09-sse-console | SSE 连接 + 事件类型 + 前端控制台渲染 |
| [test_10_stop_recovery.py](test/test_10_stop_recovery.py) | 10-stop-and-recovery | 中止处理 + 状态重置 + 启动恢复 |
| [test_11_detail_api.py](test/test_11_detail_api.py) | 11-detail-and-video-stream-api | 详情 API + 无段落回退 + 视频流 + Range |
| [test_12_sentence_list.py](test/test_12_sentence_list.py) | 12-frontend-sentence-list-video | ASR 句子列表 + 点击跳转视频 |
| [test_13_paragraph_cards.py](test/test_13_paragraph_cards.py) | 13-frontend-paragraph-cards | 段落卡片渲染 + 句子条目 + 联动 |
| [test_14_text_edit.py](test/test_14_text_edit.py) | 14-text-edit-and-draft | 文本编辑 + contenteditable + 草稿保存/恢复 |
| [test_15_sentence_drag.py](test/test_15_sentence_drag.py) | 15-sentence-drag | 句子拖拽 + 段落边界更新 + 跨段落移动 |
| [test_16_save_api.py](test/test_16_save_api.py) | 16-save-api-and-fab | 全量保存 + FAB 按钮 + 事务替换 |
| [test_17_delete_reprocess.py](test/test_17_delete_reprocess.py) | 17-delete-reprocess | 删除视频 + 级联清理 + 重处理重置 |
| [test_18_dashboard.py](test/test_18_dashboard.py) | 18-database-dashboard | 数据库看板 + 导出功能 |

运行：`pytest test/ -v`

---

## 7. 模块验收标准 (Definition of Done)

AI 编程助手完成开发后，必须通过以下链路测试方可提交：

1. **本地上传测试**：上传一个短视频，确认系统返回 `202` 且视频状态为 `pending`，而非自动开始处理。
2. **手动触发测试**：点击 ▶ → 确认状态变为 `processing` → 等待完成 → 确认状态变为 `done`。
3. **物理落盘校验**：确认 `corpus_paragraphs` 表中生成了段落，`text`/`start_time`/`end_time` 与 `asr_sentences` 中的句子数据一致，`paragraph_id` FK 正确关联。
4. **拖拽移动验证**：将某句话拖到其他段落卡片，点击"保存同步"，刷新页面后确认句子归属已变更，旧卡片若为空已被自动跳过。
5. **全量保存验证**：修改多句话的文本，拖拽移动句子归属，一次保存。确认所有修改（文本+结构）全部落盘，无数据丢失。
6. **删除验证**：删除一个 `done` 视频，确认数据库记录和本地 `.mp4` 文件均已清除。
7. **中止验证**：处理中点击 ⏹，确认 `asr_sentences` 和 `corpus_paragraphs` 已清空，状态回退为 `pending`。
8. **控制台联动验证**：人为断开 Ollama 或制造错误，底部控制台以红字打印 Python Traceback 堆栈，无静默死锁。
9. **启动恢复验证**：服务器重启后，自动扫描并重新入队所有 `status='pending'` 的视频。
10. **Embedding 精修验证**：处理完成后，检查是否存在因语义断点而被 LLM 粗分组基础上二次拆分的段落（日志含 `语义精修：找到 N 个自然断点`）。
11. **LLM 自动修复验证**：人为构造遗漏句子的 LLM 响应，确认日志输出 `自动修复：LLM 遗漏 N 句 → 已补为独立段落`。
12. **三语 I18N 验证**：切换 zh/en/ja，确认导航、按钮、Toast 等全部 UI 文本正确切换，不刷新页面。

---

## 8. 实现偏差汇总

以下为实际实现与原始规约的主要差异：

| # | 项目 | 原始规约 | 实际实现 | 原因 |
| --- | --- | --- | --- | --- |
| 1 | LLM 段落聚合 | 单一 LLM 调用 | LLM 粗分组 + Embedding 语义精修二次拆分 | 提高段落边界精度 |
| 2 | LLM 模型 | 硬编码 Qwen2.5-14B | 可配置（`llm_model` key + UI 模型列表刷新） | 灵活切换模型 |
| 3 | config 表 | 7 个 key | 8 个 key（增加 `llm_model`） | 支持模型可配置 |
| 4 | API 数量 | 11 个核心 API | 15 个核心 API + 3 个静态路由 | 增加 DB 管理、Ollama 模型列表等功能 |
| 5 | 前端 Tab | 2 个（工作台/数据库看板） | 4 个（+ DB Viewer / 扩展） | 增加独立 DB 浏览和扩展占位 |
| 6 | 句子拖拽范围 | 仅相邻段落 | 任意段落 | 更灵活的编辑体验 |
| 7 | 段落插入/删除 | 无 | 段落间隙 `+` 插入 + 卡片 `×` 删除 | 后期迭代（patch_paragraphs.py） |
| 8 | 视频列表 API | 含 `queue_position` | 不含（含 `para_count`、`asr_count`、`file_size`） | 队列为内存结构；统计信息更有用 |
| 9 | 保存 API 请求体 | 句子仅 `id` + `text` | 句子含完整字段（id / sentence_index / start_time / end_time / text） | 后端需完整数据重算派生字段 |
| 10 | 保存 API 返回体 | `{status, paragraphs_saved}` | `{paragraphs: [{id, paragraph_index, sentences}]}` | 前端需要新 ID 映射 |
| 11 | 详情 API 无段落时 | 未定义 | 合成占位段落（paragraph_index=0） | 处理中实时预览 |
| 12 | 辅助工具 | 无 | setup.py / start.py / stop.py / patch_paragraphs.py / corpus-api.js | 完善开发体验 |
| 13 | 数据库查看器 | 内嵌在数据库看板 | 双通道：看板内 JSON 编辑 + 独立 db-viewer.html（sql.js） | 满足不同使用场景 |
| 14 | 测试 | 无 | 18 个 pytest 文件 | 确保质量 |
| 15 | I18N | 未提及 | zh/en/ja 三语（~90 key, ~330 行字典） | 目标用户为东亚地区 |
