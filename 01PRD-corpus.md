# 功能 A 独立子 PRD：语料生产工作站 `corpus`

> **文档用途**：本文件为系统"功能 A"的独立开发规约 + 实现记录。AI 助手在构建此模块时，**禁止**引入与其他未开发模块（B–G）的硬编码业务逻辑耦合，严格遵循读写指定数据库表和全局调试器的原则。

> **状态**：✅ 已完成（18/18 Issue，全部 done）。本文是最终实现规格。

---

## 1. 系统架构

```
浏览器 SPA (corpus.html)
    │
    ├─ GET /api/stream/logs/corpus ── SSE 实时事件流
    ├─ REST API ── FastAPI (main.py)
    │     ├─ 配置: GET/PUT /api/corpus/config
    │     ├─ 视频: upload / list / detail / process / stop / delete / remerge / reprocess / save
    │     ├─ 数据库管理: db-path / db-schema / db-tables / db-query
    │     └─ Ollama 代理: /api/corpus/ollama/models
    └─ 后台工作线程 (daemon)
          ├─ FFmpeg 音频提取 (mono 16kHz WAV)
          ├─ ASR 转录 (双引擎: WhisperX / Faster-Whisper)
          ├─ LLM 段落聚合 (三种模式: llm / embedding / hybrid)
          └─ Embedding 语义精修
```

---

## 2. 数据模型

### 四张表

| 表 | 关键列 |
|----|--------|
| `videos` | `id PK`, `name`, `path`, `duration`, `file_size`, `status`, `error_message`, `uploaded_at` |
| `config` | `key TEXT PK`, `value TEXT` |
| `asr_sentences` | `id PK`, `video_id FK`, `paragraph_id FK NULL`, `sentence_index`, `start_time`, `end_time`, `text`, `gap_similarity REAL NULL` |
| `corpus_paragraphs` | `id PK`, `video_id FK`, `paragraph_index`, `start_time`, `end_time`, `text` |

### 状态机

```
pending ──▶ processing ──▶ done
  ▲            │              │
  │            ▼              │
  └────── failed ◀────────────┘
```

---

## 3. ASR 引擎（双引擎）

### 3.1 WhisperX (`asr_engine = "whisperx"`, 默认)

| 阶段 | 说明 |
|------|------|
| `whisperx.load_model()` | Whisper 模型 + pyannote VAD，`asr_options` 含 `repetition_penalty=1.2`, `no_repeat_ngram_size=3` |
| `model.transcribe()` | 批处理推理，`batch_size` 控制 GPU 并行度 |
| 词对齐（可选） | `whisperx.load_align_model()` + `whisperx.align()`，wav2vec2 强制对齐产生词级时间戳。~1-2x 实时 |
| `_split_segments_on_punctuation()` | 按 `[.!?。！？]\s*` 切句（无对齐时） |
| `_split_on_word_gaps()` | 词间停顿 > `asr_vad_silence` 则切（有对齐时） |
| `_merge_to_full_sentences()` | 按 `. ! ?` 强终止符合并成完整句，skip 缩写 |
| CJK fallback | 超长无标点段按 `、` `，` 切分 |

**WhisperX 专属参数**: `asr_batch_size`(32), `asr_vad_silence`(0.5), `asr_word_align`(false)

### 3.2 Whisper (`asr_engine = "whisper"`)

| 阶段 | 说明 |
|------|------|
| `WhisperModel(size, device, num_workers)` | CTranslate2 后端 |
| `model.transcribe(beam_size, vad_filter, repetition_penalty=1.2, no_repeat_ngram_size=3)` | **流式生成器**，逐句实时推送进度 |
| 无反重复参数 | `repetition_penalty=1.2`, `no_repeat_ngram_size=3` |
| 无后处理 | 原始分段直接入库 |

**Whisper 专属参数**: `asr_beam_size`(5), `asr_vad_filter`(false), `asr_num_workers`(1)

### 3.3 硬件适配

- `device != "cpu"` 时检测 `torch.cuda.is_available()`，不可用则静默回退 CPU
- WhisperX: GPU→`compute_type="float16"`, CPU→`"int8"`
- RTX 3090 24GB: `medium` batch≤64, `large-v3` batch≤32

---

## 4. LLM 段落聚合（三种模式）

`llm_merge_mode` 配置键控制。

### 4.1 LLM 模式 (`"llm"`)

Ollama `/api/chat` 流式调用。提示词采用 MIU 逐句判定策略：

```
对每句：能独立表达完整思想？→ YES → 新 MIU 起点
                           → NO  → 合并到上一 MIU
LLM 输出断点数组: [1, 4, 7, 12, 18]
```

- 自动分块（>30K 字符按句子边界切）
- 每块最多 3 次重试，temperature +0.1/次
- 4 层 JSON 解析：直接解析 → markdown 代码块 → 括号匹配 → 重试
- `_breakpoints_to_groups()` 从断点推导分组，100% 覆盖保证

### 4.2 Embedding 模式 (`"embedding"`)

本地 Embedding 模型对相邻句编码 → 余弦相似度 → 低语义连续性处切开。

**两种策略** (`llm_embedding_strategy`):

| 策略 | 算法 | 特点 |
|------|------|------|
| `stddev` | `threshold = mean - sensitivity × std` | 自适应文本连贯度 |
| `valley` | 局部极小点：`(peak - mid) / peak >= depth` | 只看趋势不看绝对值 |

**Embedding 模型可选** (通过 `llm_embedding_model` 配置):
- `paraphrase-multilingual-MiniLM-L12-v2` (118MB, 最快)
- `paraphrase-multilingual-mpnet-base-v2` (1GB)
- `BAAI/bge-m3` (2.2GB, 最推荐)
- `intfloat/multilingual-e5-large` (2.2GB)

**敏感度滑块** (`llm_embedding_threshold`): 5-95, 越高越碎。

### 4.3 Hybrid 模式 (`"hybrid"`)

LLM 粗切 → Embedding 精修（`_find_break_points`）。精修用的 Embedding 模型由 `llm_embedding_model` 指定，与 LLM 完全独立。

### 4.4 相似度可视化

Embedding 和 Hybrid 模式计算全篇相邻句余弦 → 写入 `asr_sentences.gap_similarity` → 前端段落卡每句后显示彩色标签：
- 🟢 `>0.7` 高相似（同话题内）
- 🟡 `0.5-0.7` 中等（过渡）
- 🔴 `<0.5` 低相似（语义跳跃点）

---

## 5. 配置系统（19 键）

| 键 | 默认值 | 分类 |
|----|--------|------|
| `asr_engine` | `whisperx` | ASR |
| `asr_model_size` | `medium` | ASR |
| `asr_device` | `auto` | ASR |
| `asr_language` | `auto` | ASR |
| `asr_batch_size` | `32` | WhisperX |
| `asr_vad_silence` | `0.5` | WhisperX (仅词对齐生效) |
| `asr_word_align` | `false` | WhisperX |
| `asr_beam_size` | `5` | Whisper |
| `asr_vad_filter` | `false` | Whisper |
| `asr_num_workers` | `1` | Whisper |
| `llm_endpoint` | `http://localhost:11434` | LLM |
| `llm_model` | `qwen2.5:14b-instruct` | LLM |
| `llm_temperature` | `0.0` | LLM |
| `llm_prompt` | MIU 提示词 | LLM (用户可编辑) |
| `llm_merge_mode` | `llm` | LLM |
| `llm_embedding_model` | `paraphrase-multilingual-MiniLM-L12-v2` | Embedding |
| `llm_embedding_threshold` | `30` | Embedding (敏感度) |
| `llm_embedding_strategy` | `stddev` | Embedding |
| `video_storage_path` | `../00-data/uploadvideo/` | 存储 |

`PUT /api/corpus/config` 仅接受白名单内的键，一次可写多个。

---

## 6. API 端点一览

### 视频

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/corpus/videos` | 视频列表（上载时间倒序） |
| POST | `/api/corpus/upload` | 上传 .mp4，ffprobe 提取时长 |
| POST | `/api/corpus/process/{id}` | 入队（须 pending/failed） |
| POST | `/api/corpus/stop/{id}` | 取消处理（须 processing） |
| DELETE | `/api/corpus/video/{id}` | 删除视频 + 动态 FK 级联 + .mp4 |
| POST | `/api/corpus/remerge/{id}` | 仅清段落，保留 ASR，重置 pending |
| POST | `/api/corpus/reprocess/{id}` | 全部清空，重置 pending |
| GET | `/api/corpus/detail/{id}` | 嵌套返回段落+句子（含 gap_similarity） |
| GET | `/api/corpus/video/{id}/file` | 视频流（Range 支持） |
| PUT | `/api/corpus/save/{id}` | 替换段落-句子结构 |

### 配置

| 方法 | 路径 | 功能 |
|------|------|------|
| GET/PUT | `/api/corpus/config` | 读写全量配置 |

### 日志

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/stream/logs/corpus` | SSE 实时事件流，30s 心跳 |

### 数据库管理

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/corpus/db-path` | DB 文件绝对路径 |
| GET | `/api/corpus/db-schema` | 用户表 schema |
| GET/POST | `/api/corpus/db-tables` / `db-query` | 浏览表 / 任意 SQL |

---

## 7. 前端架构

### 4 列布局 + 底部控制台

```
┌──────────┬──────────┬─────────────────┬──────────────────┐
│ 设置 220px│ 视频 200px│ ASR 句子 + 视频  │ 段落卡片           │
│ (可收起)  │          │ (40%, 可拖拽)   │ (flex-1)         │
└──────────┴──────────┴─────────────────┴──────────────────┘
│                    控制台 250px                            │
└──────────────────────────────────────────────────────────┘
```

### 关键交互

- 引擎切换时 WhisperX/Whisper 专属参数物理隔离 (`display:none`)
- 词对齐勾选联动 VAD 阈值显示
- 段落卡内句子可编辑，500ms 防抖自动存草稿
- **相似度标签**：每句后显示与下句的余弦值，绿/黄/红着色
- 句子拖拽仅在相邻段落间（`|index diff| ≤ 1`）
- **rerun (🔄)** = 仅重合并；**restart (▶ on failed)** = 完整重跑
- 进度条引擎感知（Whisper/WhisperX 标签随引擎切换）
- 三语 i18n: 中/英/日，Lang 按钮循环切换

---

## 8. 后台处理管线

```
FFmpeg (0-20%) → ASR (20-70%) → 释放 Whisper GPU
  → LLM Merge (70-100%) → 释放 Ollama GPU
```

### 取消检查点

FFmpeg 后、ASR 每 10 句、LLM 每 16 token、段落合并前。

### GPU 管理

- Whisper: `_whisper_model = None` + `torch.cuda.empty_cache()`
- Ollama: `keep_alive: 0` 请求

### 启动恢复

已禁用——不自动入队 pending 视频。

---

## 9. 辅助脚本（纯英文）

| 脚本 | 功能 |
|------|------|
| `setup.py` | 10 项环境检查 + 自动修复 |
| `start.py` | 停止旧服务 → uvicorn → 浏览器（已移除环境检查，加快启动；检查见 `setup.py`） |
| `stop.py` | 三种方式终止 uvicorn 进程 |

---

## 10. 实现偏差汇总

| # | 原设计 | 实际 |
|---|--------|------|
| 1 | 仅 Faster-Whisper | 双引擎 WhisperX + Faster-Whisper |
| 2 | 仅 LLM 段落合并 | 三种模式: llm / embedding / hybrid |
| 3 | 固定提示词 | 用户可编辑, MIU 逐句判定 |
| 4 | 无 Embedding 模型选择 | 4 个模型, 2 种策略 |
| 5 | `[{paragraph_index, sentence_indices}]` 输出 | 断点 `[1,5,8,15]` 输出 |
| 6 | 无词对齐 | WhisperX 词对齐可选 |
| 7 | 3 列布局 | 4 列: 设置 \| 视频 \| ASR \| 段落 |
| 8 | 三语脚本 | 纯英文 |
| 9 | DB 无 gap_similarity | 已加列 + 前端可视化 |
| 10 | 启动自动恢复 | 已禁用 |
| 11 | VAD 控制句子切分 | 后处理控制 (VAD 参数不穿透) |
| 12 | 百分位切分 | 标准差突降 + 谷底探测 |
| 13 | 无 GPU 管理 | 阶段完后主动释放 |
| 14 | confirm 弹窗恢复草稿 | 静默自动恢复 |
| 15 | rerun = 全重跑 | rerun = 仅重合并, restart = 全重跑 |
