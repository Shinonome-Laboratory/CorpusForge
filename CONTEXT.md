# CONTEXT — 语料生产工作站 `corpus`

本文件为项目领域术语表与架构总览。当 AI 助手需要理解或使用领域概念时，以此文件中的定义为权威来源。

---

## 项目概述

**01-corpus** 是一个全栈语料生产工作站，用于将课堂教学录像（.mp4）自动转写为可编辑的文本语料。核心流程为：视频上传 → FFmpeg 音频提取 → ASR 转写（双引擎）→ LLM 段落聚合（三种模式）→ 人工校验编辑 → 保存导出。

### 技术栈

| 层 | 技术 |
|---|---|
| 后端框架 | FastAPI (Python 3.10+) + Uvicorn |
| 数据库 | SQLite (WAL 模式, FK 约束) |
| 前端 | 单文件 HTML (Vanilla JS + CDN Tailwind CSS)，零构建步骤 |
| ASR 引擎 | WhisperX (默认) 或 Faster-Whisper，双引擎可选 |
| 词对齐 | WhisperX + wav2vec2 强制对齐（可选） |
| LLM 聚合 | Ollama API → Qwen2.5-14B-Instruct (默认, 可替换) |
| Embedding 语义切分 | sentence-transformers: MiniLM / MPNet / BGE-M3 / E5-large 四选一 |
| 音视频处理 | FFmpeg + FFprobe |
| 实时通信 | SSE (Server-Sent Events) |
| 测试 | pytest (19 个测试文件) |
| 国际化 | zh / en / ja 三语 I18N 字典 |

### 目录结构

```
01-corpus/
├── main.py                    # FastAPI 应用主体 — API 路由 + 后台工作线程 + SSE
├── database.py                # SQLite 建表 + 默认配置初始化
├── corpus.html                # 单页前端应用 — 工作台 + 数据库看板 + 设置
├── db-viewer.html             # 独立数据库查看器页面 (sql.js 驱动)
├── setup.py                   # 一键环境检查 + 自动修复
├── start.py                   # 一键启动
├── stop.py                    # 一键终止
├── CONTEXT.md                 # 本文件 — 领域术语表与架构总览
├── 01PRD-corpus.md            # 开发规约 + 实现记录
├── 01-corpus-devnote.md       # 开发经验教训
├── README.md                  # 三语项目说明
├── docs/
│   └── adr/
│       └── 0001-llm-semantic-merge.md   # ADR: LLM 语义段落聚合决策
├── test/                      # 18 个 pytest 测试文件
├── .scratch/corpus/issues/    # 18 个已完成 Issue
├── ../00-data/uploadvideo/    # 上传视频存储目录
└── tmp/                       # 临时 WAV 文件（处理后自动清理）
```

---

## 核心概念

- **教师（Teacher）**：语料的授课者，如「长谷川 教授」。一位教师开设 N 门课程。是三个项目（01/02/03）共同的归属根节点——02 的风格画像、03 的 PK 风格向量最终都要按教师聚合。
- **课程（Course）**：一位教师开设的一门课，如「长谷川的机器学习」。一门课包含 N 个视频。
- **未分类（Unassigned）**：`videos.course_id IS NULL` 的视频。不是一条特殊的 course 行，而是 NULL 本身的语义。存量视频迁移后全部落入此状态，可在教师档案页批量指派。
- **视频（Video）**：用户上传的课堂教学录像（.mp4）。经 ASR 转写和段落合并处理后产出可编辑语料。通过 `course_id` 归属到某门课程，进而归属到某位教师。
- **ASR 句子（ASR Sentence）**：ASR 引擎从音频中识别出的带时间戳的文本片段。可人工修正文本。WhisperX 模式下可经词对齐+标点切分+完整句合并产生更自然的句子。
- **Minimal Idea Unit (MIU)**：最小的完整语义单元——能独立表达一个想法的句子。LLM 合并模式的核心概念：仅把不能独立存在的碎句（如 "So back in the days,"）与后续句子合并，其余保持独立。
- **段落（Paragraph）**：由一组 MIU/ASR 句子组成的语义单元。`text`、`start_time`、`end_time` 均为派生字段。用户可将句子拖拽到相邻段落以调整边界。
- **段落合并（Paragraph Merge）**：将离散的 ASR 句子流按语义关系聚合为段落的过程。支持三种模式：**LLM**（Ollama 调用）、**Embedding**（本地余弦相似度切分）、**Hybrid**（LLM 粗切+Embedding 精修）。
- **4 列工作台**：设置面板 (220px) | 视频列表 (200px) | ASR 句子+视频 | 段落卡片。段落卡内句子可编辑、拖拽，每句后显示相似度标签（绿/黄/红）。
- **控制台（System Console）**：页面底部的实时日志面板，通过 SSE 接收后端推送的处理进度和错误信息。

---

## 实体关系

```
Teacher ──1:N──▶ Course ──1:N──▶ Video ──1:N──▶ ASR Sentence ──N:1──▶ Paragraph
                                   │                    │
                    course_id 可为 NULL          gap_similarity (与下句的余弦
                    （= 未分类）                  相似度，NULL if not computed)
```

**级联规则（视频永不被连带删除）**：
- 删课程 → 其视频 `course_id` 置 NULL（变未分类），视频与语料保留
- 删教师 → 其课程一并删除，这些课程下的视频同样只是变为未分类
- 删视频 → 不影响课程与教师

---

## 数据库表结构

### `teachers`
| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 自增 |
| name | TEXT NOT NULL | 姓名，如「长谷川」 |
| title | TEXT NULL | 职称，如「教授」 |
| affiliation | TEXT NULL | 所属，如「情報学部」 |
| email | TEXT NULL | |
| note | TEXT NULL | 备注 |
| created_at | TEXT | ISO 8601 |

### `courses`
| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 自增 |
| teacher_id | INTEGER FK → teachers | NOT NULL，课程必属于某位教师 |
| name | TEXT NOT NULL | 课程名，如「机器学习」 |
| semester | TEXT NULL | 学期，如「2026春」 |
| note | TEXT NULL | 备注 |
| created_at | TEXT | ISO 8601 |

### `videos`
| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 自增 |
| name | TEXT | 文件名 |
| path | TEXT | 相对路径 |
| duration | REAL | 秒 |
| file_size | INTEGER | 字节 |
| status | TEXT | pending/processing/done/failed |
| error_message | TEXT | 失败详情 |
| uploaded_at | TEXT | ISO 8601 |
| course_id | INTEGER FK → courses NULL | NULL = 未分类 |

### `asr_sentences`
| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 自增 |
| video_id | INTEGER FK → videos | |
| paragraph_id | INTEGER FK → corpus_paragraphs (可为 NULL) | |
| sentence_index | INTEGER | 全局序号 |
| start_time | REAL | 秒 |
| end_time | REAL | 秒 |
| text | TEXT | 识别文本 |
| gap_similarity | REAL NULL | 与下一句的余弦相似度 |

### `corpus_paragraphs`
| 列 | 类型 | 说明 |
|---|---|---|
| id | INTEGER PK | 自增 |
| video_id | INTEGER FK → videos | |
| paragraph_index | INTEGER | 从 1 开始 |
| start_time | REAL | 派生：首句 start |
| end_time | REAL | 派生：末句 end |
| text | TEXT | 派生：全部句子拼接 |

### `config`
| 列 | 类型 | 说明 |
|---|---|---|
| key | TEXT PK | 配置键 |
| value | TEXT | 配置值 |

---

## 状态机

```
pending → processing → done
  ↑          ↓
  │        failed → (重处理/重合并) → pending
  └────────(用户中止)──────────┘
```

---

## 处理管线

```
┌──────────────────────────────────────────────────────────────┐
│ 1. FFmpeg 音频提取              [进度 0 → 20%]               │
│    ffmpeg -i input.mp4 -vn -ac 1 -ar 16000 output.wav       │
├──────────────────────────────────────────────────────────────┤
│ 2. ASR 转录                     [进度 20 → 70%]              │
│    WhisperX: 批处理 + 可选词对齐 + 标点/词间/完整句后处理      │
│    Whisper:  流式生成器, 逐句实时进度                         │
├──────────────────────────────────────────────────────────────┤
│ 3. 释放 Whisper GPU 显存                                     │
├──────────────────────────────────────────────────────────────┤
│ 4. LLM 段落聚合                 [进度 70 → 100%]             │
│    ┌ LLM 模式: Ollama 调用, MIU 逐句判定, 断点输出             │
│    ├ Embedding 模式: 本地模型, 标准差突降/谷底探测, 阈值切分   │
│    └ Hybrid 模式: LLM 粗切 + Embedding 精修                  │
├──────────────────────────────────────────────────────────────┤
│ 5. 释放 Ollama GPU 显存                                      │
└──────────────────────────────────────────────────────────────┘
```

**取消检查点**: FFmpeg 后、ASR 每 10 句、LLM 每 16 token、段落合并前。

---

## 配置系统（19 键）

| 键 | 默认 | 分类 | 说明 |
|----|------|------|------|
| `asr_engine` | `whisperx` | ASR | whisperx / whisper |
| `asr_model_size` | `medium` | ASR | tiny/base/small/medium/large-v3 |
| `asr_device` | `auto` | ASR | auto/cuda/cpu |
| `asr_language` | `auto` | ASR | auto/zh/en/ja |
| `asr_batch_size` | `32` | WhisperX | GPU 批大小 |
| `asr_vad_silence` | `0.5` | WhisperX | 词间停顿阈值（仅词对齐生效） |
| `asr_word_align` | `false` | WhisperX | 词对齐开关 |
| `asr_beam_size` | `5` | Whisper | beam search 宽度 |
| `asr_vad_filter` | `false` | Whisper | 内置 VAD |
| `asr_num_workers` | `1` | Whisper | 数据加载并行数 |
| `llm_endpoint` | `http://localhost:11434` | LLM | |
| `llm_model` | `qwen2.5:14b-instruct` | LLM | |
| `llm_temperature` | `0.0` | LLM | |
| `llm_prompt` | MIU 提示词 | LLM | 用户可编辑 |
| `llm_merge_mode` | `llm` | LLM | llm/embedding/hybrid |
| `llm_embedding_model` | `paraphrase-multilingual-MiniLM-L12-v2` | Embedding | |
| `llm_embedding_threshold` | `30` | Embedding | 敏感度 5-95 |
| `llm_embedding_strategy` | `stddev` | Embedding | stddev/valley |
| `video_storage_path` | `../00-data/uploadvideo/` | 存储 | |

---

## API 端点一览

### 视频 (11)
`videos` | `upload` | `process/{id}` | `stop/{id}` | `delete/{id}` | `remerge/{id}` | `reprocess/{id}` | `detail/{id}` | `video/{id}/file` | `save/{id}` | `videos/assign` (PUT, 批量指派)

### 教师与课程 (8)
`teachers` (GET/POST) | `teachers/{id}` (PUT/DELETE) | `courses` (GET `?teacher_id=` / POST) | `courses/{id}` (PUT/DELETE)

### 配置 (1)
`config` (GET + PUT)

### 实时日志 (1)
`/api/stream/logs/corpus` (SSE)

### 数据库管理 (4)
`db-path` | `db-schema` | `db-tables` | `db-query`

### 工具 (2)
`ollama/models` | `/corpus.db`

---

## 前端架构

### 页面 (5 个 Tab)

工作台 | **教师档案** | 数据库看板 | DB Viewer | 扩展

页面 id 约定为 `page-<data-page>`, 导航从 `.nav-tab` 的 `data-page` 派生, 新增页面无需改 JS。

### 工作台：4 列布局 + 底部控制台

设置面板 (引擎切换, 专属参数物理隔离) | 视频列表 (含归属标签 + 上传归属下拉) | ASR 句子+视频 (40%) | 段落卡片

### 教师档案页：2 列

教师列表 (240px) | 教师详情 (统计 chips + 课程卡 + 未分类桶 + 底部指派条)

课程卡内每个视频行带勾选框; 勾选后底部指派条上滑, 选目标课程后批量写入 `videos.course_id`。

### 关键交互
- 引擎切换时 WhisperX/Whisper 专属参数自动显隐
- 段落卡内句子 contenteditable 编辑, 500ms 防抖自动存草稿 → 静默恢复
- **相似度标签**: Embedding/Hybrid 模式下每句后显示余弦相似度 (绿/黄/红)
- 句子拖拽仅相邻段落间 (|index diff| ≤ 1)
- **🔄 重跑** = 仅重合并段落; **▶ (failed)** = 完整从头重跑
- 进度条引擎感知, 对齐时阶段跳变

### I18N
三语 (zh/en/ja), Lang 按钮循环切换, 持久化到 localStorage。

---

## 避免混淆

- **ASR Sentence vs Paragraph**: 前者是 ASR 直出的碎片句子, 后者是合并后的段落。不可互换。
- **LLM vs Embedding vs Hybrid**: 三种合并模式。LLM 调 Ollama, Embedding 用本地模型, Hybrid 两步叠加。
- **WhisperX vs Whisper (Faster-Whisper)**: 两个不同的 ASR 引擎。WhisperX 有 VAD+词对齐+后处理, 较慢但质量高。Whisper 流式输出, 快但无后处理。
- **rerun vs restart**: rerun (🔄) 仅清段落重合并; restart (▶ on failed) 完全从头开始。
- **配置 vs 会话**: 所有设置持久化在 SQLite `config` 表, 非浏览器 session/cookie。
- **gap_similarity**: 仅在 Embedding 或 Hybrid 模式下写入。LLM-only 模式下为 NULL, 前端不显示。
- **⚠️ `courses` vs 02-outline 的 `course_topics` / `course_ckg`**: 同名不同义, 极易混淆。
  本项目的 **`courses` = 教师开设的一门课**（如「长谷川的机器学习」, 含多个视频）;
  02-outline 的 **`course_topics` = 单个视频内部的话题切分**, `course_ckg` = 单个视频的知识图谱——
  那里的 "course" 指"一节课的内容", 作用域是**一个视频**, 与教师归属无关。
  两者无外键关系, 不要 JOIN 到一起。
- **未分类 vs 空课程**: `course_id IS NULL` 是"未分类"（视频不属于任何课程）;
  一门 `video_count = 0` 的课程是"空课程"（课程存在但还没视频）。两者不是一回事。

---

## 开发工作流

```
python setup.py          # 环境检查
python start.py          # 启动服务
python stop.py           # 停止服务
pytest test/ -v          # 运行测试
```

### Issue 追踪
所有 Issue 为 `.scratch/<feature-slug>/issues/` 下的本地 markdown 文件。corpus 功能组已实现 18 个 Issue（全部 done）。

### 架构决策
参见 [docs/adr/0001-llm-semantic-merge.md](docs/adr/0001-llm-semantic-merge.md) — 选择 LLM 语义聚合而非机械规则切分。
