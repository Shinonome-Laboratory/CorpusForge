
<h1 align="center">📝 CorpusForge <code>corpus</code></h1>
<p align="center">
  <strong>Full-stack automated corpus production</strong> — transcribe classroom lectures into structured, editable text corpora
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue" alt="Python">
  <img src="https://img.shields.io/badge/framework-FastAPI-teal" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-Vanilla_JS-yellow" alt="Vanilla JS">
  <img src="https://img.shields.io/badge/ASR-WhisperX_|_Whisper-green" alt="WhisperX/Faster-Whisper">
  <img src="https://img.shields.io/badge/LLM-Ollama-orange" alt="Ollama">
  <img src="https://img.shields.io/badge/test-19_pytest-f472b6" alt="19 tests">
</p>

<details>
<summary>🇨🇳 中文</summary>

<h1 align="center">📝 语料生产工作站 <code>corpus</code></h1>
<p align="center">
  <strong>全栈语料自动化生产工具</strong> — 将课堂教学录像自动转写为可编辑、可校验的结构化文本语料
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue" alt="Python">
  <img src="https://img.shields.io/badge/framework-FastAPI-teal" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-Vanilla_JS-yellow" alt="Vanilla JS">
  <img src="https://img.shields.io/badge/ASR-WhisperX_|_Whisper-green" alt="WhisperX/Faster-Whisper">
  <img src="https://img.shields.io/badge/LLM-Ollama-orange" alt="Ollama">
  <img src="https://img.shields.io/badge/test-19_pytest-f472b6" alt="19 tests">
</p>

<p align="center"><em>🤖 这份 README 也是 LLM 生成的——代码是 Vibe Coding，文档当然也不例外。</em></p>

---

## ✨ 核心功能

- **🎙️ 双引擎语音转写**：WhisperX（默认，VAD + 可选词对齐 + 后处理切句）或 Faster-Whisper（流式输出，更快），支持 CUDA/CPU、tiny～large-v3 多级模型
- **🧠 LLM 段落聚合（三种模式）**：① LLM 模式：Ollama → MIU 逐句判定合并；② Embedding 模式：本地 4 种模型（MiniLM/MPNet/BGE-M3/E5）标准差突降/谷底探测切分；③ Hybrid 模式：LLM 粗切 + Embedding 精修
- **🔬 相似度可视化**：每句后显示与下句的余弦相似度标签（绿/黄/红），直观判断切分质量
- **✏️ 双栏可视化编辑**：左栏 ASR 句子（点击跳视频）+ 右栏段落卡片（内联编辑、句子拖拽、段落插入/删除）
- **💾 智能草稿保存**：编辑自动防抖写入 localStorage，一键全量保存至 SQLite 数据库
- **📊 实时控制台**：SSE 推送处理管线进度（FFmpeg → Whisper → LLM → 精修 → 落盘），断线自动重连
- **👥 教师档案管理**：教师 → 课程 → 视频三层归属；档案页统一管理（课程卡、统计、CRUD 弹窗），视频批量指派（整行点选 + Shift 区间多选 + 三态全选）；工作台视频列表按 教师·课程 分组折叠
- **🌐 三语国际化**：zh / en / ja 三语界面秒切，零页面刷新
- **⚙️ 配置持久化**：所有设定（模型尺寸、推理设备、LLM 端点、提示词等）存储在 SQLite `config` 表中

---

## 💭 开发哲学：Vibe Coding 全栈

这个项目没有一行代码是手工逐字敲出来的——它是 **100% Vibe Coding** 的产物。基于 [mattpocock/skills](https://github.com/mattpocock/skills) 的思路，使用 **VSCode + Claude Code + DeepSeek v4 Pro** 组合拳，全程用自然语言描述需求，让 AI 生成、测试、修复、迭代。

### 开发背景

市面上不缺 ASR 转写工具，但我一直找不到一个能**把转写文本按语义自动划分成自然段落，还能自由增删改查**的东西。现有的要么机械地按停顿切分，要么黑盒输出不给编辑，段落质量直接影响后续的教学话语分析研究。没好用的就自己造一个。

### 为什么只有这么几个文件？

故意的。文件越少，LLM 要读的上下文就越短，注意力就越集中——这对 Vibe Coding 至关重要。所以你能看到：

- 整个后端塞进了 [`main.py`](main.py)（~2400 行），一个文件搞定 API + 后台线程 + SSE
- 整个前端塞进了 [`corpus.html`](corpus.html)（~3700 行），一个文件搞定工作台 + 教师档案 + 看板 + 设置
- 测试直接照 Issue 一对一编号，干净利落

### 如果你想加新功能……

说实话，你让我逐行读这代码，我也得看到**老眼昏花**。别折磨自己——直接 Vibe Coding 就完事了。把 [CONTEXT.md](CONTEXT.md) 和 [01PRD-corpus.md](01PRD-corpus.md) 喂给 AI，它比你更懂这项目。大部分问题文档里都有答案。

### 调试小贴士

两个 HTML 文件（[`corpus.html`](corpus.html) 和 [`db-viewer.html`](db-viewer.html)）可以直接在 **VSCode 集成浏览器**中打开调试，不用起后端。页面底部的**SSE 实时控制台**是开发排错利器——FFmpeg 进度、Whisper 状态、LLM 调用详情、Python Traceback 堆栈全都在里面实时滚动，比翻终端日志直观得多。下游应用直接用 `sqlite3` 读共享库或 `fetch` 调 REST API 即可（参见 [HANDOFF.md](HANDOFF.md) 的 SQL 与调用示例）。

### ⚠️ Ollama 模型选型避坑

在 Ollama 中选择模型时，**尽量不要选思考模型**（如 `deepseek-r1`、`qwq` 等带思维链的模型）。它们会在输出 JSON 之前插入大段 `<｜end▁of▁thinking｜>...` 思维链文本，把段落划分结果污染得一塌糊涂。老老实实用基础 Instruct 模型——默认的 `qwen2.5:14b-instruct` 就很稳。

---

## 🏗️ 架构总览

### 处理管线

```
[上传 .mp4] → [FFmpeg 音频提取] → [ASR 双引擎转录] → [LLM/Embedding/Hybrid 段落聚合] → [持久化落盘]
   pending     0% ────── 20%         20% ────── 70%          70% ──────────── 100%          done
```

### 实体关系

```
Teacher ──1:N──▶ Course ──1:N──▶ Video ──1:N──▶ ASR Sentence ──N:1──▶ Paragraph
                          (course_id nullable → "unassigned")
```

### 视频状态机

```
pending ──▶ processing ──▶ done
  ▲            │              ▲
  │            ▼              │
  └──(中止)── failed ──(重处理)──┘
```

---

## 🚀 快速开始

### 环境要求

| 依赖 | 用途 |
|---|---|
| Python 3.10+ | 后端运行时 |
| FFmpeg + FFprobe | 音视频处理 |
| Ollama | LLM 推理服务 |
| pip 包 | FastAPI, Uvicorn, httpx, whisperx, faster-whisper, sentence-transformers |

### 一键启动

```bash
# 1. 环境检查 + 自动修复
python setup.py --fix

# 2. 启动服务（自动打开浏览器）
python start.py

# 3. 停止服务
python stop.py
```

启动后访问 `http://localhost:8000` 进入工作台。

### 典型工作流

1. 点击 **上传视频** 选择 `.mp4` 课堂录像
2. 在左侧视频列表点击 **▶ 开始转录**
3. 底部控制台实时显示处理进度（FFmpeg → Whisper → LLM → 完成）
4. 处理完成后进入双栏工作台，编辑文本、拖拽调整句子归属
5. 点击右下角 **保存同步** 按钮全量落盘

---

## 🛠️ 技术栈

| 层 | 技术 |
|---|---|
| 后端框架 | FastAPI + Uvicorn |
| 数据库 | SQLite（WAL 模式，外键约束） |
| 前端 | 单文件 HTML + Vanilla JS + CDN Tailwind CSS，零构建步骤 |
| ASR 引擎 | WhisperX + Faster-Whisper 双引擎（CUDA / CPU） |
| LLM 聚合 | Ollama API → Qwen2.5-14B-Instruct（默认，可替换） |
| Embedding | sentence-transformers（MiniLM / MPNet / BGE-M3 / E5 四选一） |
| 实时通信 | SSE（Server-Sent Events） |
| 测试 | pytest（19 个测试文件，260+ 用例） |
| 国际化 | zh / en / ja 三语 I18N 字典（~180 key） |

---

## 📡 API 端点（28 核心 + 3 静态页）

### 视频
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/videos` | 视频列表（含 para_count / asr_count / 归属四字段） |
| GET | `/api/corpus/detail/{id}` | 视频详情（段落→句子嵌套） |
| POST | `/api/corpus/upload` | 上传 .mp4 → 202 |
| POST | `/api/corpus/process/{id}` | 推入处理队列 → 202 |
| POST | `/api/corpus/stop/{id}` | 中止处理 + 重置为 pending |
| POST | `/api/corpus/reprocess/{id}` | 清空数据重置 |
| POST | `/api/corpus/remerge/{id}` | 仅清段落保留 ASR（自动开始重合并） |
| DELETE | `/api/corpus/video/{id}` | 级联删除（DB + 磁盘） |
| GET | `/api/corpus/video/{id}/file` | 视频流（HTTP Range / 206） |
| PUT | `/api/corpus/save/{id}` | 全量保存段落编辑 |
| PUT | `/api/corpus/videos/assign` | 批量指派视频到课程（`course_id: null` = 移回未分类） |

### 教师与课程
| 方法 | 路径 | 说明 |
|---|---|---|
| GET / POST | `/api/corpus/teachers` | 教师列表（含课程/视频/段落/时长统计）/ 新建 |
| PUT / DELETE | `/api/corpus/teachers/{id}` | 编辑 / 删除（课程一并删，视频只变未分类） |
| GET / POST | `/api/corpus/courses` | 课程列表（`?teacher_id=` 过滤）/ 新建 |
| PUT / DELETE | `/api/corpus/courses/{id}` | 编辑（可换教师）/ 删除（视频只变未分类） |

### 配置 & 实时日志
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/config` | 读取所有配置 |
| PUT | `/api/corpus/config` | 批量更新配置（白名单校验） |
| GET | `/api/corpus/config-defaults` | 配置默认值（db-viewer 的单一真相源） |
| GET | `/api/stream/logs/corpus` | SSE 事件流（事件携带 `video_id`，进度按视频隔离） |

### 数据库管理 & 工具
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/db-schema` | 表结构信息 |
| GET | `/api/corpus/db-table/{name}` | 分页读取表数据 |
| POST | `/api/corpus/db-table/_sql` | 执行任意 SQL |
| GET | `/api/corpus/ollama/models` | Ollama 可用模型列表 |

---

## 📁 项目结构

```
01-corpus/
├── main.py                  # FastAPI 应用主体 — API 路由 + 后台工作线程 + SSE
├── database.py              # SQLite 建表 + 默认配置初始化
├── corpus.html              # 单页前端应用（工作台 + 看板 + 设置）
├── db-viewer.html           # 独立数据库查看器（sql.js 驱动）
├── setup.py                 # 一键环境检查 + 自动修复
├── start.py                 # 一键启动
├── stop.py                  # 一键终止
├── CONTEXT.md               # 领域术语表 + 架构总览
├── 01PRD-corpus.md          # 开发规约 + 实现记录
├── 01-corpus-devnote.md     # 开发经验教训
├── docs/
│   └── adr/
│       └── 0001-llm-semantic-merge.md   # LLM 语义聚合决策
├── .scratch/corpus/issues/              # 18 个已完成 Issue
├── test/                                # 19 个 pytest 测试文件
├── ../00-data/uploadvideo/              # 上传视频存储
└── tmp/                                 # 临时 WAV 文件
```

---

## ⚙️ 配置项

| 配置键 | 默认值 | 说明 |
|---|---|---|
| `asr_engine` | whisperx | ASR 引擎：whisperx / whisper |
| `asr_model_size` | medium | Whisper 模型尺寸 |
| `asr_device` | auto | 推理设备 |
| `asr_language` | auto | 转写语言 |
| `asr_batch_size` | 32 | WhisperX GPU 批大小 |
| `asr_word_align` | false | 词对齐开关（WhisperX 专属） |
| `asr_vad_silence` | 0.5 | 词间停顿阈值 |
| `asr_beam_size` | 5 | beam search 宽度（Whisper 专属） |
| `asr_vad_filter` | false | 内置 VAD（Whisper 专属） |
| `asr_num_workers` | 1 | 数据加载并行数（Whisper 专属） |
| `llm_endpoint` | http://localhost:11434 | Ollama API 地址 |
| `llm_model` | qwen2.5:14b-instruct | LLM 模型名 |
| `llm_temperature` | 0.0 | LLM 温度 |
| `llm_prompt` | MIU 提示词 | 用户可编辑 |
| `llm_merge_mode` | llm | llm / embedding / hybrid |
| `llm_embedding_model` | MiniLM | MiniLM / MPNet / BGE-M3 / E5 |
| `llm_embedding_threshold` | 30 | 敏感度 5-95 |
| `llm_embedding_strategy` | stddev | stddev / valley |
| `video_storage_path` | ../00-data/uploadvideo/ | 视频存储目录 |

所有配置通过前端设置面板或 API 实时修改，持久化至 SQLite。

---

## 🧪 测试

```bash
pytest test/ -v      # 运行全部 19 个测试文件（260+ 用例）
```

| # | Issue | 覆盖内容 |
|---|---|---|
| 01 | DB Schema + Scaffold | 数据库建表 + FastAPI 启动 |
| 02 | Video Upload | 视频上传 + 202 响应 |
| 03 | Frontend Video List | 视频列表渲染 + 状态指示 |
| 04 | Config CRUD | 配置读写 + 白名单 |
| 05 | Settings Panel | 前端设置面板 UI |
| 06 | Worker FFmpeg | 音频提取 + 进度推送 |
| 07 | Whisper ASR | 语音转写 + 句子入库 |
| 08 | LLM Merge | 段落聚合 + 校验修复 |
| 09 | SSE Console | 实时日志推送 + 前端控制台 |
| 10 | Stop & Recovery | 中止处理 + 重启恢复 |
| 11 | Detail API | 详情接口 + 视频流 |
| 12 | Sentence List | ASR 句子列表 + 视频联动 |
| 13 | Paragraph Cards | 段落卡片 + 句子条目 |
| 14 | Text Edit | 文本编辑 + 草稿 |
| 15 | Sentence Drag | 句子拖拽 + 段落边界 |
| 16 | Save API | 全量保存 + FAB 按钮 |
| 17 | Delete & Reprocess | 删除 + 重处理 |
| 18 | Dashboard | 数据库看板 + 导出 |
| 19 | Teacher & Course | 教师/课程 CRUD + 批量指派 + 级联规则 + 旧库升级回归 |

---

## 📚 关联文档

- [CONTEXT.md](CONTEXT.md) — 领域术语表与架构总览
- [01PRD-corpus.md](01PRD-corpus.md) — 功能 A 独立 PRD + 实现记录
- [docs/adr/0001-llm-semantic-merge.md](docs/adr/0001-llm-semantic-merge.md) — LLM 语义聚合架构决策
- [.scratch/corpus/issues/](.scratch/corpus/issues/) — 18 个 Issue 详细记录

---

## 🙏 致谢

- **[Matt Pocock](https://github.com/mattpocock/skills)** — 感谢你的 Skills 仓库和开发方法论，是它的思路让 Vibe Coding 从一个模糊的概念变成了可落地的工程实践。强烈建议你去读他的仓库和视频，用他的方式驾驭 Vibe Coding。
- **Claude Code + DeepSeek v4 Pro** — 这个项目是 AI 辅助开发的真实案例，18 个 Issue 全部由 AI 完成，没有一行代码是手写的。
- **你** — 祝你有个开心的一天～ ☀️

</details>

<details open><summary>🇬🇧 English</summary>

<h1 align="center">📝 Corpus Production Workstation <code>corpus</code></h1>
<p align="center">
  <strong>Full-stack automated corpus production</strong> — transcribe classroom lecture videos into structured, editable text corpora
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue" alt="Python">
  <img src="https://img.shields.io/badge/framework-FastAPI-teal" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-Vanilla_JS-yellow" alt="Vanilla JS">
  <img src="https://img.shields.io/badge/ASR-WhisperX_|_Whisper-green" alt="WhisperX/Faster-Whisper">
  <img src="https://img.shields.io/badge/LLM-Ollama-orange" alt="Ollama">
  <img src="https://img.shields.io/badge/test-19_pytest-f472b6" alt="19 tests">
</p>

<p align="center"><em>🤖 This README was also generated by an LLM — code is Vibe Coding, docs are no exception.</em></p>

---

## ✨ Features

- **🎙️ Dual-Engine ASR**: WhisperX (default: VAD + optional word alignment + post-processing) or Faster-Whisper (streaming, faster), CUDA/CPU, tiny~large-v3
- **🧠 LLM Merge (3 modes)**: ① LLM: Ollama MIU merging; ② Embedding: 4 local models (MiniLM/MPNet/BGE-M3/E5) with std-dev drop or valley detection; ③ Hybrid: LLM coarse + Embedding refinement
- **🔬 Similarity Visualization**: Per-sentence cosine similarity badges (green/yellow/red) for segmentation quality assessment
- **✏️ Dual-Pane Visual Editor**: Left pane — ASR sentences (click to seek video) · Right pane — paragraph cards (inline editing, sentence drag-and-drop, paragraph insert/delete)
- **💾 Smart Drafts**: Auto-save edits to localStorage with 500ms debounce; one-click full-save to SQLite
- **📊 Live Console**: SSE-powered real-time pipeline progress (FFmpeg → Whisper → LLM → Refinement → Commit), auto-reconnect on disconnect
- **👥 Teacher Profiles**: teacher → course → video attribution; a management page with course cards, stats, and CRUD dialogs; batch video assignment (row-click + Shift-range + tri-state select-all); workbench video list grouped by teacher · course with collapsible sections
- **🌐 Trilingual I18N**: zh / en / ja UI switching with zero page refresh (~180 translation keys)
- **⚙️ Persistent Config**: All settings (model size, device, LLM endpoint, prompts, etc.) stored in SQLite `config` table

---

## 💭 Development Philosophy: Vibe Coding, Full-Stack

Not a single line of this project was typed by hand — it's **100% Vibe Coding**. Following the [mattpocock/skills](https://github.com/mattpocock/skills) approach, we used **VSCode + Claude Code + DeepSeek v4 Pro** to describe requirements in natural language and let the AI generate, test, fix, and iterate. All 18 issues, from database schema to drag-and-drop sentence editing, were completed this way.

### Background

The market has no shortage of ASR transcription tools, but I couldn't find one that **automatically segments transcripts into natural paragraphs by semantic coherence, with full CRUD control over the result**. Existing tools either split mechanically by pause duration, or spit out a black-box output you can't edit. Paragraph quality directly impacts downstream pedagogical discourse analysis — if the segmentation is bad, the research can't proceed. So I built my own.

### Why so few files?

On purpose. Fewer files = shorter context windows for the LLM = better attention span. That's critical for Vibe Coding. You'll notice:

- The entire backend lives in [`main.py`](main.py) (~2400 lines) — one file for API routes + worker thread + SSE
- The entire frontend lives in [`corpus.html`](corpus.html) (~3700 lines) — one file for the workbench + teacher profiles + dashboard + settings
- Tests map 1:1 to Issues by number — clean and simple

### Want to add a new feature?

Honestly, if someone asked me to read this code line by line, my eyes would **bleed**. Don't do that to yourself — just Vibe Code it. Feed [CONTEXT.md](CONTEXT.md) and [01PRD-corpus.md](01PRD-corpus.md) to the AI; it understands this project better than any human possibly could. The docs cover most of what you'll need.

### Debugging tips

Both HTML files ([`corpus.html`](corpus.html) and [`db-viewer.html`](db-viewer.html)) can be opened directly in **VSCode's integrated browser** for debugging — no backend needed. The bottom-panel **SSE live console** is your best friend for development troubleshooting — FFmpeg progress, Whisper status, LLM call details, and Python tracebacks all stream there in real time, way more intuitive than digging through terminal logs. Downstream apps read the shared SQLite DB directly (`sqlite3`) or call the REST API with plain `fetch` — see [HANDOFF.md](HANDOFF.md) for SQL and API examples.

### ⚠️ Ollama model selection: avoid thinking models

When picking a model in Ollama, **stay away from "thinking" / reasoning models** (e.g. `deepseek-r1`, `qwq`, or anything with chain-of-thought). They'll dump a wall of ` response...` reasoning text before the actual JSON output, polluting the paragraph segmentation results. Stick with a plain Instruct model — the default `qwen2.5:14b-instruct` works reliably.

---

## 🏗️ Architecture

### Processing Pipeline

```
[Upload .mp4] → [FFmpeg Audio Extract] → [Dual-Engine ASR] → [LLM/Embedding/Hybrid Merge] → [Commit]
    pending       0% ────── 20%             20% ────── 70%           70% ──────────── 100%       done
```

### Entity Relationship

```
Teacher ──1:N──▶ Course ──1:N──▶ Video ──1:N──▶ ASR Sentence ──N:1──▶ Paragraph
                          (course_id nullable → "unassigned")
```

### Video State Machine

```
pending ──▶ processing ──▶ done
  ▲            │              ▲
  │            ▼              │
  └──(stop)── failed ──(retry)──┘
```

---

## 🚀 Quick Start

### Prerequisites

| Dependency | Purpose |
|---|---|
| Python 3.10+ | Runtime |
| FFmpeg + FFprobe | Audio/video processing |
| Ollama | LLM inference service |
| pip packages | FastAPI, Uvicorn, httpx, faster-whisper, sentence-transformers |

### One-Command Launch

```bash
# 1. Environment check + auto-fix
python setup.py --fix

# 2. Start server (auto-opens browser)
python start.py

# 3. Stop server
python stop.py
```

Open `http://localhost:8000` after startup.

### Typical Workflow

1. Click **Upload Video** and select a `.mp4` lecture recording
2. Click **▶ Start** on the video in the left sidebar
3. Watch real-time progress in the bottom console (FFmpeg → Whisper → LLM → Done)
4. Once complete, edit text and drag sentences between paragraph cards
5. Click the FAB **Save Sync** button to persist all changes

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Backend | FastAPI + Uvicorn (Python 3.10+) |
| Database | SQLite (WAL mode, FK constraints) |
| Frontend | Single-file HTML + Vanilla JS + CDN Tailwind CSS, zero build step |
| ASR Engine | WhisperX + Faster-Whisper dual-engine (CUDA/CPU) |
| LLM Merge | Ollama API → Qwen2.5-14B-Instruct (default, swappable) |
| Embedding | sentence-transformers (MiniLM / MPNet / BGE-M3 / E5, 4 choices) |
| Real-time | SSE (Server-Sent Events) |
| Testing | pytest (19 test files, 260+ cases) |
| I18N | zh / en / ja I18N dictionary (~180 keys) |

---

## 📡 API Endpoints (28 core + 3 static pages)

### Videos
| Method | Path | Description |
|---|---|---|
| GET | `/api/corpus/videos` | List videos (with para_count / asr_count / attribution fields) |
| GET | `/api/corpus/detail/{id}` | Video detail (paragraphs → sentences nested) |
| POST | `/api/corpus/upload` | Upload .mp4 → 202 |
| POST | `/api/corpus/process/{id}` | Push to processing queue → 202 |
| POST | `/api/corpus/stop/{id}` | Abort processing + reset to pending |
| POST | `/api/corpus/reprocess/{id}` | Clear all data + reset |
| POST | `/api/corpus/remerge/{id}` | Clear paragraphs only, keep ASR (auto-starts merge) |
| DELETE | `/api/corpus/video/{id}` | Cascade delete (DB rows + disk file) |
| GET | `/api/corpus/video/{id}/file` | Video stream (HTTP Range / 206) |
| PUT | `/api/corpus/save/{id}` | Full-save paragraph edit structure |
| PUT | `/api/corpus/videos/assign` | Batch-assign videos to a course (`course_id: null` = unassign) |

### Teachers & Courses
| Method | Path | Description |
|---|---|---|
| GET / POST | `/api/corpus/teachers` | List teachers (with course/video/paragraph/duration stats) / create |
| PUT / DELETE | `/api/corpus/teachers/{id}` | Update / delete (courses cascade, videos only become unassigned) |
| GET / POST | `/api/corpus/courses` | List courses (`?teacher_id=` filter) / create |
| PUT / DELETE | `/api/corpus/courses/{id}` | Update (re-parent allowed) / delete (videos only become unassigned) |

### Config & Live Logs
| Method | Path | Description |
|---|---|---|
| GET | `/api/corpus/config` | Read all config |
| PUT | `/api/corpus/config` | Batch UPSERT config (allowlist validation) |
| GET | `/api/corpus/config-defaults` | Config defaults (single source of truth for db-viewer) |
| GET | `/api/stream/logs/corpus` | SSE event stream (events carry `video_id`; per-video progress) |

### Database & Tools
| Method | Path | Description |
|---|---|---|
| GET | `/api/corpus/db-schema` | Table schema info |
| GET | `/api/corpus/db-table/{name}` | Paginated table read |
| POST | `/api/corpus/db-table/_sql` | Execute arbitrary SQL |
| GET | `/api/corpus/ollama/models` | List available Ollama models |

---

## 📁 Project Structure

```
01-corpus/
├── main.py                  # FastAPI app — routes + worker thread + SSE
├── database.py              # SQLite schema + default config init
├── corpus.html              # Single-page frontend (workbench + dashboard + settings)
├── db-viewer.html           # Standalone DB viewer (sql.js-powered)
├── setup.py                 # One-click env check + auto-fix
├── start.py                 # One-click launcher
├── stop.py                  # One-click stopper
├── CONTEXT.md               # Domain glossary + architecture
├── 01PRD-corpus.md          # PRD + implementation log
├── 01-corpus-devnote.md     # Development lessons learned
├── docs/
│   └── adr/
│       └── 0001-llm-semantic-merge.md   # ADR: LLM semantic merge
├── .scratch/corpus/issues/              # 18 completed issues
├── test/                                # 19 pytest test files
├── ../00-data/uploadvideo/              # Uploaded video storage
└── tmp/                                 # Temporary WAV files (auto-cleaned)
```

---

## ⚙️ Configuration

| Key | Default | Description |
|---|---|---|
| `asr_engine` | whisperx | ASR engine: whisperx / whisper |
| `asr_model_size` | medium | Whisper model size |
| `asr_device` | auto | Inference device |
| `asr_language` | auto | Transcription language |
| `asr_batch_size` | 32 | WhisperX GPU batch size |
| `asr_word_align` | false | Word alignment toggle |
| `asr_vad_silence` | 0.5 | Word-gap threshold |
| `asr_beam_size` | 5 | Beam width (Whisper-only) |
| `asr_vad_filter` | false | Built-in VAD (Whisper-only) |
| `asr_num_workers` | 1 | Data loading workers (Whisper-only) |
| `llm_endpoint` | http://localhost:11434 | Ollama API URL |
| `llm_model` | qwen2.5:14b-instruct | LLM model name |
| `llm_temperature` | 0.0 | LLM temperature |
| `llm_prompt` | MIU prompt | User-editable |
| `llm_merge_mode` | llm | llm / embedding / hybrid |
| `llm_embedding_model` | MiniLM | MiniLM / MPNet / BGE-M3 / E5 |
| `llm_embedding_threshold` | 30 | Sensitivity 5-95 |
| `llm_embedding_strategy` | stddev | stddev / valley |
| `video_storage_path` | ../00-data/uploadvideo/ | Video storage |

All config editable via settings panel or API; persisted to SQLite.

---

## 🧪 Testing

```bash
pytest test/ -v      # Run all 19 test files (260+ cases)
```

| # | Issue | Coverage |
|---|---|---|
| 01 | DB Schema + Scaffold | Table creation + FastAPI bootstrap |
| 02 | Video Upload | Upload .mp4 + 202 response |
| 03 | Frontend Video List | Video list UI + status indicator |
| 04 | Config CRUD | Config read/write + allowlist |
| 05 | Settings Panel | Frontend settings UI |
| 06 | Worker FFmpeg | Audio extraction + progress push |
| 07 | Whisper ASR | Speech recognition + sentence insert |
| 08 | LLM Merge | Paragraph merge + validation + repair |
| 09 | SSE Console | Live log push + frontend console |
| 10 | Stop & Recovery | Abort handling + restart recovery |
| 11 | Detail API | Detail endpoint + video streaming |
| 12 | Sentence List | ASR sentence list + video sync |
| 13 | Paragraph Cards | Paragraph card rendering |
| 14 | Text Edit | Inline editing + draft save/restore |
| 15 | Sentence Drag | Drag-and-drop + boundary update |
| 16 | Save API | Full save + FAB button |
| 17 | Delete & Reprocess | Cascade delete + reset |
| 18 | Dashboard | Database dashboard + export |
| 19 | Teacher & Course | Attribution CRUD + batch assign + cascade rules + legacy-DB upgrade regression |

---

## 📚 Related Docs

- [CONTEXT.md](CONTEXT.md) — Domain glossary & architecture overview
- [01PRD-corpus.md](01PRD-corpus.md) — Feature A standalone PRD + implementation log
- [docs/adr/0001-llm-semantic-merge.md](docs/adr/0001-llm-semantic-merge.md) — ADR: LLM semantic merge
- [.scratch/corpus/issues/](.scratch/corpus/issues/) — 18 issue logs

---

## 🙏 Acknowledgments

- **[Matt Pocock](https://github.com/mattpocock/skills)** — Thanks for the Skills repo and the development methodology that turned Vibe Coding from a fuzzy idea into real engineering practice. I highly recommend reading his repo and watching his videos — they'll teach you how to wield Vibe Coding properly.
- **Claude Code + DeepSeek v4 Pro** — This project is a real-world case study in AI-assisted development. All 18 issues were completed by AI — not a single line was hand-typed.
- **You** — Have a wonderful day! ☀️

</details>

<details><summary>🇯🇵 日本語</summary>

<h1 align="center">📝 コーパス生産ワークステーション <code>corpus</code></h1>
<p align="center">
  <strong>フルスタック自動コーパス生産</strong> — 授業録画映像を構造化された編集可能なテキストコーパスに自動文字起こし
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue" alt="Python">
  <img src="https://img.shields.io/badge/framework-FastAPI-teal" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-Vanilla_JS-yellow" alt="Vanilla JS">
  <img src="https://img.shields.io/badge/ASR-WhisperX_|_Whisper-green" alt="WhisperX/Faster-Whisper">
  <img src="https://img.shields.io/badge/LLM-Ollama-orange" alt="Ollama">
  <img src="https://img.shields.io/badge/test-19_pytest-f472b6" alt="19 tests">
</p>

<p align="center"><em>🤖 この README も LLM が生成しました——コードが Vibe Coding なら、ドキュメントも例外ではありません。</em></p>

---

## ✨ 主な機能

- **🎙️ デュアルエンジン ASR**：WhisperX（デフォルト：VAD + オプション単語アラインメント + 後処理）または Faster-Whisper（ストリーミング、高速）、CUDA/CPU、tiny～large-v3
- **🧠 LLM 段落統合（3 モード）**：① LLM：Ollama MIU 判定；② Embedding：4 種類ローカルモデル（MiniLM/MPNet/BGE-M3/E5）標準偏差ドロップ / 谷底検出；③ Hybrid：LLM 粗切り + Embedding 精緻化
- **🔬 類似度可視化**：文ごとに次の文とのコサイン類似度バッジ（緑/黄/赤）で分割品質を直感的に判断
- **✏️ 分割ペイン編集**：左ペイン — ASR 文（クリックで動画シーク）· 右ペイン — 段落カード（インライン編集、文ドラッグ＆ドロップ、段落の挿入/削除）
- **💾 スマート下書き**：500ms デバウンスで localStorage に自動保存、ワンクリックで SQLite に全保存
- **📊 ライブコンソール**：SSE によるリアルタイムパイプライン進捗表示（FFmpeg → Whisper → LLM → 精緻化 → 保存）、切断時自動再接続
- **👥 教員プロファイル管理**：教員 → 科目 → 動画の三層帰属。プロファイルページで一元管理（科目カード・統計・CRUD ダイアログ）、動画の一括割り当て（行クリック選択 + Shift 範囲選択 + 三状態全選択）、ワークベンチ動画リストは 教員·科目 でグループ折りたたみ表示
- **🌐 三言語 i18n**：zh / en / ja インターフェース瞬間切替、ページリフレッシュ不要
- **⚙️ 永続設定**：全設定（モデルサイズ、推論デバイス、LLM エンドポイント、プロンプト等）を SQLite `config` テーブルに保存

---

## 💭 開発哲学：Vibe Coding フルスタック

このプロジェクトには、手作業でタイプされたコードは一行もありません——**100% Vibe Coding** の産物です。[mattpocock/skills](https://github.com/mattpocock/skills) のアプローチに基づき、**VSCode + Claude Code + DeepSeek v4 Pro** の組み合わせで、自然言語で要件を記述し、AI に生成・テスト・修正・反復させました。データベーススキーマからドラッグ＆ドロップ編集まで、全 18 イシューがこのプロセスで完了しています。

### 開発背景

ASR 文字起こしツールは世の中に数多くありますが、**書き起こしテキストを意味的に自然な段落へ自動分割し、結果を自由に編集・追加・削除できる** ものは見つかりませんでした。既存ツールは機械的にポーズ時間で切るだけか、ブラックボックス出力で編集不可のどちらかです。段落の品質は後続の教育談話分析研究に直結するため——分割が悪ければ研究が進みません。ならば自分で作ろう、と。

### なぜファイル数がこんなに少ないのか？

意図的です。ファイルが少なければ、LLM が読むべきコンテキストが短くなり、注意力が高まります——これは Vibe Coding にとって非常に重要です。そのため：

- バックエンド全体を [`main.py`](main.py)（約 2400 行）に集約——API ルート + ワーカースレッド + SSE を 1 ファイルで実現
- フロントエンド全体を [`corpus.html`](corpus.html)（約 3700 行）に集約——ワークベンチ + 教員プロファイル + ダッシュボード + 設定を 1 ファイルで実現
- テストは Issue と 1:1 で番号対応——シンプルで明快

### 新機能を追加したい？

正直なところ、このコードを一行ずつ読めと言われたら、**目が潰れる**自信があります。自分を苦しめないで——Vibe Coding でいきましょう。[CONTEXT.md](CONTEXT.md) と [01PRD-corpus.md](01PRD-corpus.md) を AI に渡せば、あなたよりこのプロジェクトを理解してくれます。ほとんどの疑問はドキュメントに答えがあります。

### デバッグのヒント

2 つの HTML ファイル（[`corpus.html`](corpus.html) と [`db-viewer.html`](db-viewer.html)）は **VSCode 統合ブラウザ** で直接開いてデバッグできます。バックエンド不要です。画面下部の **SSE ライブコンソール** は開発時のトラブルシューティングに最適——FFmpeg の進捗、Whisper の状態、LLM 呼び出しの詳細、Python のトレースバックがリアルタイムで流れ、ターミナルログを漁るよりはるかに直感的です。下流アプリは共有 SQLite DB を `sqlite3` で直接読むか、素の `fetch` で REST API を呼べば十分です（SQL と API の例は [HANDOFF.md](HANDOFF.md) を参照）。

### ⚠️ Ollama モデル選択の注意：思考モデルは避けて

Ollama でモデルを選ぶ際は、**思考モデル（`deepseek-r1`、`qwq` などのチェーン・オブ・ソート付きモデル）を絶対に使わないでください**。JSON 出力の前に `<｜end▁of▁thinking｜>...` のような推論テキストが大量に挿入され、段落分割の結果が台無しになります。素直な Instruct モデルを使いましょう——デフォルトの `qwen2.5:14b-instruct` が安定しています。

---

## 🏗️ アーキテクチャ

### 処理パイプライン

```
[.mp4 アップロード] → [FFmpeg 音声抽出] → [デュアルエンジン ASR] → [LLM/Embedding/Hybrid 段落統合] → [保存]
     pending           0% ──── 20%           20% ──── 70%             70% ──────────── 100%         done
```

### エンティティ関係

```
Teacher ──1:N──▶ Course ──1:N──▶ Video ──1:N──▶ ASR Sentence ──N:1──▶ Paragraph
                          (course_id nullable → "unassigned")
```

### 動画ステートマシン

```
pending ──▶ processing ──▶ done
  ▲            │              ▲
  │            ▼              │
  └──(中止)── failed ──(再処理)──┘
```

---

## 🚀 クイックスタート

### 前提条件

| 依存 | 用途 |
|---|---|
| Python 3.10+ | ランタイム |
| FFmpeg + FFprobe | 音声/動画処理 |
| Ollama | LLM 推論サービス |
| pip パッケージ | FastAPI, Uvicorn, httpx, faster-whisper, sentence-transformers |

### ワンコマンド起動

```bash
# 1. 環境チェック + 自動修復
python setup.py --fix

# 2. サーバー起動（ブラウザ自動起動）
python start.py

# 3. サーバー停止
python stop.py
```

起動後 `http://localhost:8000` にアクセス。

### 一般的なワークフロー

1. **動画アップロード** ボタンで `.mp4` 授業録画を選択
2. 左サイドバーで動画の **▶ 開始** をクリック
3. 下部コンソールでリアルタイム進捗を確認（FFmpeg → Whisper → LLM → 完了）
4. 完了後、テキスト編集や段落カード間の文ドラッグを実施
5. 右下の **保存同期** FAB ボタンで全変更を保存

---

## 🛠️ 技術スタック

| 層 | 技術 |
|---|---|
| バックエンド | FastAPI + Uvicorn（Python 3.10+） |
| データベース | SQLite（WAL モード、FK 制約） |
| フロントエンド | 単一ファイル HTML + Vanilla JS + CDN Tailwind CSS、ビルドステップなし |
| ASR エンジン | WhisperX + Faster-Whisper デュアルエンジン（CUDA / CPU、tiny～large-v3） |
| LLM 統合 | Ollama API → Qwen2.5-14B-Instruct（デフォルト、変更可） |
| Embedding | sentence-transformers（MiniLM / MPNet / BGE-M3 / E5 の 4 択） |
| リアルタイム通信 | SSE（Server-Sent Events） |
| テスト | pytest（19 テストファイル、260+ ケース） |
| 国際化 | zh / en / ja 三言語 I18N 辞書（約 180 キー） |

---

## 📡 API エンドポイント（28 コア + 3 静的ページ）

### 動画
| メソッド | パス | 説明 |
|---|---|---|
| GET | `/api/corpus/videos` | 動画一覧（para_count / asr_count / 帰属 4 フィールド付き） |
| GET | `/api/corpus/detail/{id}` | 動画詳細（段落→文のネスト構造） |
| POST | `/api/corpus/upload` | .mp4 アップロード → 202 |
| POST | `/api/corpus/process/{id}` | 処理キューに追加 → 202 |
| POST | `/api/corpus/stop/{id}` | 処理中止 + pending にリセット |
| POST | `/api/corpus/reprocess/{id}` | データクリア + リセット（自動入隊なし） |
| POST | `/api/corpus/remerge/{id}` | 段落のみクリア、ASR 保持（再統合を自動開始） |
| DELETE | `/api/corpus/video/{id}` | カスケード削除（DB 行 + ディスクファイル） |
| GET | `/api/corpus/video/{id}/file` | 動画ストリーム（HTTP Range / 206） |
| PUT | `/api/corpus/save/{id}` | 段落編集を全保存 |
| PUT | `/api/corpus/videos/assign` | 動画を科目へ一括割り当て（`course_id: null` = 未分類へ） |

### 教員と科目
| メソッド | パス | 説明 |
|---|---|---|
| GET / POST | `/api/corpus/teachers` | 教員一覧（科目/動画/段落/時間の統計付き）/ 新規作成 |
| PUT / DELETE | `/api/corpus/teachers/{id}` | 編集 / 削除（科目は連鎖削除、動画は未分類になるだけ） |
| GET / POST | `/api/corpus/courses` | 科目一覧（`?teacher_id=` フィルタ）/ 新規作成 |
| PUT / DELETE | `/api/corpus/courses/{id}` | 編集（教員変更可）/ 削除（動画は未分類になるだけ） |

### 設定 & ライブログ
| メソッド | パス | 説明 |
|---|---|---|
| GET | `/api/corpus/config` | 全設定読み取り |
| PUT | `/api/corpus/config` | 設定一括更新（許可リスト検証） |
| GET | `/api/corpus/config-defaults` | 設定デフォルト値（db-viewer の単一情報源） |
| GET | `/api/stream/logs/corpus` | SSE イベントストリーム（イベントは `video_id` 付き、進捗は動画単位） |

### データベース管理 & ツール
| メソッド | パス | 説明 |
|---|---|---|
| GET | `/api/corpus/db-schema` | テーブルスキーマ情報 |
| GET | `/api/corpus/db-table/{name}` | テーブルデータページネーション |
| POST | `/api/corpus/db-table/_sql` | 任意 SQL 実行 |
| GET | `/api/corpus/ollama/models` | 利用可能な Ollama モデル一覧 |

---

## 📁 プロジェクト構造

```
01-corpus/
├── main.py                  # FastAPI アプリ本体 — ルート + ワーカースレッド + SSE
├── database.py              # SQLite スキーマ + デフォルト設定初期化
├── corpus.html              # 単一ページフロントエンド（ワークベンチ + ダッシュボード + 設定）
├── db-viewer.html           # スタンドアロン DB ビューア（sql.js 駆動）
├── setup.py                 # ワンクリック環境チェック + 自動修復
├── start.py                 # ワンクリック起動
├── stop.py                  # ワンクリック停止
├── CONTEXT.md               # ドメイン用語集 + アーキテクチャ
├── 01PRD-corpus.md          # 開発規約 + 実装記録
├── 01-corpus-devnote.md     # 開発経験教訓
├── docs/
│   └── adr/
│       └── 0001-llm-semantic-merge.md   # ADR：LLM 意味統合
├── .scratch/corpus/issues/              # 18 完了イシュー
├── test/                                # 19 pytest テストファイル
├── ../00-data/uploadvideo/              # アップロード動画ストレージ
└── tmp/                                 # 一時 WAV ファイル（自動クリーンアップ）
```

---

## ⚙️ 設定項目

| キー | デフォルト値 | 説明 |
|---|---|---|
| `asr_engine` | whisperx | ASRエンジン：whisperx / whisper |
| `asr_model_size` | medium | Whisper モデルサイズ |
| `asr_device` | auto | 推論デバイス |
| `asr_language` | auto | 文字起こし言語 |
| `asr_batch_size` | 32 | WhisperX GPU バッチサイズ |
| `asr_word_align` | false | 単語アラインメント |
| `asr_vad_silence` | 0.5 | 単語間ポーズ閾値 |
| `asr_beam_size` | 5 | ビーム幅（Whisper専用） |
| `asr_vad_filter` | false | 内蔵VAD（Whisper専用） |
| `asr_num_workers` | 1 | データローダー並列数（Whisper専用） |
| `llm_endpoint` | http://localhost:11434 | Ollama API URL |
| `llm_model` | qwen2.5:14b-instruct | LLM モデル名 |
| `llm_temperature` | 0.0 | LLM 温度 |
| `llm_prompt` | MIUプロンプト | ユーザー編集可 |
| `llm_merge_mode` | llm | llm / embedding / hybrid |
| `llm_embedding_model` | MiniLM | MiniLM / MPNet / BGE-M3 / E5 |
| `llm_embedding_threshold` | 30 | 感度 5-95 |
| `llm_embedding_strategy` | stddev | stddev / valley |
| `video_storage_path` | ../00-data/uploadvideo/ | 動画ファイル保存 |

全設定はフロントエンド設定パネルまたは API からリアルタイム編集可能、SQLite に永続化。

---

## 🧪 テスト

```bash
pytest test/ -v      # 全 19 テストファイルを実行（260+ ケース）
```

| # | イシュー | カバレッジ |
|---|---|---|
| 01 | DB Schema + Scaffold | テーブル作成 + FastAPI 起動 |
| 02 | Video Upload | .mp4 アップロード + 202 応答 |
| 03 | Frontend Video List | 動画一覧 UI + ステータス表示 |
| 04 | Config CRUD | 設定読み書き + 許可リスト |
| 05 | Settings Panel | フロントエンド設定パネル UI |
| 06 | Worker FFmpeg | 音声抽出 + 進捗プッシュ |
| 07 | Whisper ASR | 音声認識 + 文の挿入 |
| 08 | LLM Merge | 段落統合 + 検証 + 修復 |
| 09 | SSE Console | ライブログプッシュ + フロントエンドコンソール |
| 10 | Stop & Recovery | 中止処理 + 再起動リカバリ |
| 11 | Detail API | 詳細エンドポイント + 動画ストリーム |
| 12 | Sentence List | ASR 文リスト + 動画同期 |
| 13 | Paragraph Cards | 段落カードレンダリング |
| 14 | Text Edit | インライン編集 + 下書き保存/復元 |
| 15 | Sentence Drag | ドラッグ＆ドロップ + 境界更新 |
| 16 | Save API | 全保存 + FAB ボタン |
| 17 | Delete & Reprocess | カスケード削除 + リセット |
| 18 | Dashboard | データベースダッシュボード + エクスポート |
| 19 | Teacher & Course | 帰属 CRUD + 一括割り当て + 連鎖規則 + 旧 DB 移行回帰 |

---

## 📚 関連ドキュメント

- [CONTEXT.md](CONTEXT.md) — ドメイン用語集とアーキテクチャ概要
- [01PRD-corpus.md](01PRD-corpus.md) — 機能 A 独立 PRD + 実装記録
- [docs/adr/0001-llm-semantic-merge.md](docs/adr/0001-llm-semantic-merge.md) — ADR：LLM 意味段落統合
- [.scratch/corpus/issues/](.scratch/corpus/issues/) — 18 イシュー記録

---

## 🙏 謝辞

- **[Matt Pocock](https://github.com/mattpocock/skills)** — Skills リポジトリと開発方法論に感謝します。これが Vibe Coding を漠然とした概念から実際のエンジニアリングプラクティスへと昇華させました。彼のリポジトリと動画をぜひご覧ください——Vibe Coding を使いこなす方法が学べます。
- **Claude Code + DeepSeek v4 Pro** — このプロジェクトは AI 支援開発の実例です。18 のイシューすべてが AI によって完了され、一行たりとも手書きされていません。
- **あなたへ** — 素敵な一日を！☀️

</details>
