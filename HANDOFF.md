# HANDOFF — CorpusForge (`corpus`) 项目交接文档

> **目标读者**：下一个接手开发此项目的 AI Agent（Claude Code / 其他 LLM）。
>
> **核心原则**：本文档的第一优先级，是确保下一个应用能**精确、无误**地找到并操作 `corpus_paragraphs` 表——这是整个上游流水线的最终产出，也是所有下游应用的起点。

---

## ⚠️  核心产出表：`corpus_paragraphs` —— 下游应用唯一依赖

### 这张表是什么

`corpus_paragraphs` 是 **CorpusForge 处理管线的最终输出**。整条流水线——FFmpeg 提取音频 → Whisper 转写 → LLM 语义段落聚合 → Embedding 精修——**唯一的目的就是把视频变成这张表里的行**。

每一行 = **一组语义连贯的 ASR 句子，合成一个带时间戳的段落**。

### 在哪里

| 项目 | 值 |
|---|---|
| 数据库文件 | **`corpus.db`**（项目根目录） |
| 表名 | **`corpus_paragraphs`** ← 精确拼写，不要写成 paragraph/corpus_paragraph/Paragraphs |
| 定义位置 | `database.py` 第 57–65 行 |

### 表结构（精确！）

```sql
CREATE TABLE corpus_paragraphs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id        INTEGER NOT NULL,          -- 属于哪个视频 → videos.id
    paragraph_index INTEGER NOT NULL,          -- 段落序号（从 1 开始，cursor 所属视频内部）
    start_time      REAL    NOT NULL,          -- 段落起始时间（秒），派生自所含第一句
    end_time        REAL    NOT NULL,          -- 段落结束时间（秒），派生自所含最后一句
    text            TEXT    NOT NULL,          -- 段落全文 = 所含所有句子 text 按序拼接
    FOREIGN KEY (video_id) REFERENCES videos(id)
);
```

### 段落与句子的关系（必须理解！）

```
videos (视频)
  └── corpus_paragraphs (段落)     ← 下游直接读这里！
        └── asr_sentences (句子)    ← 段落的组成部分
```

- 一个视频 → 多个段落 → 每个段落包含多个句子
- `asr_sentences.paragraph_id` 指向 `corpus_paragraphs.id`
- 段落的 `text` 是由其下所有 `asr_sentences.text` 按 `sentence_index` 拼接而成的**派生字段**
- 段落的 `start_time` / `end_time` 同样派生自其所含首/尾句子
- **下游应用只读段落即可获得完整语料文本 + 时间锚点**——除非你需要逐句操作，否则不需要碰 `asr_sentences`

### 查询段落的标准 SQL

```sql
-- 1. 获取某个视频的所有段落（按段落序号排序）——最常用！
SELECT * FROM corpus_paragraphs
WHERE video_id = ?
ORDER BY paragraph_index;

-- 2. 获取已完成处理的视频的段落（跳过 failed/processing 的视频）
SELECT cp.*
FROM corpus_paragraphs cp
JOIN videos v ON v.id = cp.video_id
WHERE v.status = 'done'
ORDER BY cp.video_id, cp.paragraph_index;

-- 3. 按段落 ID 精确查一行
SELECT * FROM corpus_paragraphs WHERE id = ?;

-- 4. 统计每个视频的段落数和总时长
SELECT video_id, COUNT(*) AS para_count,
       MIN(start_time) AS first_para_start,
       MAX(end_time) AS last_para_end
FROM corpus_paragraphs
GROUP BY video_id;
```

### 通过 API 读取段落（调用方代码）

```javascript
// 方式一：detail 端点 —— 一次性拿到段落 + 嵌套句子
const detail = await (await fetch('http://127.0.0.1:8000/api/corpus/detail/' + videoId)).json();
// detail.paragraphs → [{ paragraph_index, start_time, end_time, text, sentences: [...] }, ...]

// 方式二：任意 SQL
const { rows } = await (await fetch('http://127.0.0.1:8000/api/corpus/db-table/_sql', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ sql: "SELECT * FROM corpus_paragraphs WHERE video_id = 1 ORDER BY paragraph_index" })
})).json();
// rows → [[id, video_id, paragraph_index, start_time, end_time, text], ...]

// 方式三：分页读表
const data = await (await fetch('http://127.0.0.1:8000/api/corpus/db-table/corpus_paragraphs?limit=100&offset=0')).json();
```

```python
# 后端：通过 Python sqlite3 直接读
from database import get_db
conn = get_db("corpus.db")
rows = conn.execute(
    "SELECT * FROM corpus_paragraphs WHERE video_id = ? ORDER BY paragraph_index",
    (video_id,)
).fetchall()
# 每行是 sqlite3.Row，用 row["text"], row["start_time"] 等访问
conn.close()
```

### 修改段落文本（注意！）

段落 `text` 是派生字段——改成只改 `text` 不改底层句子会导致数据不一致。本项目提供了**全量保存**接口来保障一致性：

```javascript
// 前端编辑后，saveDetail 一次性替换段落 + 句子全部数据
await api.saveDetail(videoId, {
  paragraphs: [
    { paragraph_index: 1, start_time: 0.5, end_time: 12.3, text: "修改后的段落文本", sentences: [...] },
    { paragraph_index: 2, start_time: 12.5, end_time: 28.1, text: "...", sentences: [...] },
  ]
});
```

**下游应用如果可以只读不改**，直接 SELECT 段落即可。
**下游应用如果需要修改段落内容**，必须同步更新对应的 `asr_sentences` 行，或通过 `PUT /api/corpus/save/{video_id}` 走事务全量替换。

---

## 1. 端口占用清单

**已占用端口——新应用请避开：**

| 端口 | 用途 | 定义位置 |
|---|---|---|
| **8000** | FastAPI / Uvicorn 主服务 | `main.py:1631`, `start.py:24` |
| **11434** | Ollama LLM API（外部服务，非本项目） | `database.py:21`（默认配置） |

本项目**没有**前端 dev server（前端是单文件 HTML，由 FastAPI 直接 serve）、没有 WebSocket、没有 Redis、没有 Docker。

**新应用建议端口范围**：8001+ 选取，确保不和现有 8000 冲突。如果新应用也需要 Ollama，11434 是 Ollama 默认端口，共用即可。

---

## 2. 数据库总览

### 2.1 数据库引擎

- **SQLite**，文件位于项目根目录 `./corpus.db`
- WAL 模式 + 外键约束已开启
- **无 ORM**，全部使用 Python `sqlite3` 模块 + `sqlite3.Row`（字典式访问）
- **无迁移系统**，建表使用 `CREATE TABLE IF NOT EXISTS`

### 2.2 获取数据库连接

```python
from database import get_db, init_db

# 获取读写连接（已开启 FK + WAL）
conn = get_db("corpus.db")
# conn.row_factory = sqlite3.Row 已设置，可用 row["column_name"] 访问

# 初始化数据库（建表 + 种子默认配置），幂等
init_db("corpus.db")
```

### 2.3 数据库路径

```python
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = PROJECT_ROOT / "corpus.db"   # 始终在项目根目录
```

没有 `.env` 文件，没有环境变量配置，路径硬编码。

### 2.4 全部六张表

| 表名 | 角色 | 关键列 |
|---|---|---|
| `teachers` | 授课教师 | `id`, `name`, `title`, `affiliation`, `email`, `note` |
| `courses` | 教师开设的课程 | `id`, `teacher_id` FK, `name`, `semester`, `note` |
| `videos` | 视频元数据 | `id`, `name`, `path`, `duration`, `status` (pending/processing/done/failed), **`course_id` FK（可 NULL = 未分类）** |
| **`corpus_paragraphs`** | **⭐ 最终产出：语义段落** | `id`, `video_id`, `paragraph_index`, `start_time`, `end_time`, `text` |
| `asr_sentences` | 句级颗粒（段落的子对象） | `id`, `video_id`, `paragraph_id` FK, `sentence_index`, `start_time`, `end_time`, `text` |
| `config` | 键值配置 | `key` PK, `value` |

> **下游应用**：你的主表就是 `corpus_paragraphs`。`asr_sentences` 只有在你需要逐句操作时才读。`videos` 用于过滤和元数据关联。`config` 除非你要自定义配置项，否则不需要碰。

#### ⚠️ 教师归属（2026-07-19 新增）—— 下游必读

在此之前，三个项目都隐式假设"全库 = 一位教师"。现在教师是**显式实体**了，`teachers` / `courses` 由 01-corpus 独家拥有和写入，**下游只读**。

```sql
-- 按教师取全部段落（02/03 做 within/between 教师对照时的标准写法）
SELECT cp.*
FROM corpus_paragraphs cp
JOIN videos   v ON v.id = cp.video_id
JOIN courses  c ON c.id = v.course_id
JOIN teachers t ON t.id = c.teacher_id
WHERE t.id = ?
ORDER BY cp.video_id, cp.paragraph_index;

-- 按课程聚合
SELECT c.name, COUNT(DISTINCT v.id) AS videos, COUNT(cp.id) AS paras
FROM courses c
LEFT JOIN videos v            ON v.course_id = c.id
LEFT JOIN corpus_paragraphs cp ON cp.video_id = v.id
GROUP BY c.id;
```

**注意事项：**

1. **`videos` 新增了 `course_id` 列。** 若你的代码写了 `SELECT * FROM videos` 并按**位置**取值，会错位——请改用列名访问。
2. **`course_id` 可以是 NULL**（未分类）。按教师聚合时用 `INNER JOIN` 会自动排除未分类视频；若要包含，用 `LEFT JOIN` 并处理 NULL。
3. **术语冲突警告**：02-outline 的 `course_topics` / `course_ckg` 里的 "course" 指**一节课的内容**（作用域 = 一个视频），与这里的 `courses`（教师开设的课，作用域 = 多个视频）**不是一回事**，两者之间没有外键，不要 JOIN。
4. 删除课程/教师**永远不会删除视频或语料**——只会把 `videos.course_id` 置 NULL。下游可以安全地缓存 `paragraph_id`。

### 2.5 事务模式

每次请求/操作获取新连接，用完即关：

```python
conn = get_db(DB_PATH)
try:
    conn.execute("...")
    conn.commit()
except Exception:
    conn.rollback()
    raise
finally:
    conn.close()
```

---

## 3. API 调用速查

### 3.1 基础信息

- **框架**：FastAPI（`main.py` 中的 `app = FastAPI(lifespan=lifespan)`）
- **启动**：`python start.py`（等价于 `uvicorn main:app --host 0.0.0.0 --port 8000`）
- **停止**：`python stop.py`
- **无 CORS 中间件**（前端同域 serve）

### 3.2 全部端点

#### 页面
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | Serve `corpus.html`（主 SPA） |
| GET | `/db-viewer.html` | Serve 独立 DB 查看器 |

#### 视频
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/videos` | 视频列表（含 para_count, asr_count） |
| GET | `/api/corpus/detail/{video_id}` | 视频详情（**段落嵌套句子**——下游读段落主要用这个） |
| POST | `/api/corpus/upload` | 上传 .mp4（multipart form, 返回 202） |
| POST | `/api/corpus/process/{video_id}` | 推入处理队列（202） |
| POST | `/api/corpus/stop/{video_id}` | 中止处理，重置为 pending |
| POST | `/api/corpus/reprocess/{video_id}` | 清空数据重置为 pending（不入队） |
| DELETE | `/api/corpus/video/{video_id}` | 级联删除（DB + 磁盘文件），204 |
| GET | `/api/corpus/video/{video_id}/file` | 视频流播放（支持 Range / 206） |
| PUT | `/api/corpus/save/{video_id}` | 全量保存编辑后的段落/句子结构 |

#### 配置
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/config` | 返回 `{key: value}` 对象 |
| PUT | `/api/corpus/config` | 批量 UPSERT（白名单校验 key） |

#### 实时日志
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/stream/logs/corpus` | SSE 事件流（category: info/asr/success/error + progress） |

#### 数据库管理
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/db-schema` | 所有表结构 |
| GET | `/api/corpus/db-table/{table_name}` | 分页读表（`?limit=100&offset=0`） |
| POST | `/api/corpus/db-table/_sql` | 执行任意 SQL（body: `{sql: "..."}`） |

#### 工具
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/corpus/ollama/models` | 代理 Ollama `/api/tags` |
| GET | `/corpus.db` | 下载 SQLite 数据库文件 |

### 3.3 前端调用示例

裸 `fetch` 即可，无需任何封装库（02/03 实际就是这么做的）：

```javascript
const BASE = 'http://127.0.0.1:8000';   // 同域时留空字符串

// 读段落（最重要）
const detail = await (await fetch(`${BASE}/api/corpus/detail/1`)).json();
// → { video_id, video_name, paragraphs: [{ paragraph_index, start_time, end_time, text, sentences: [...] }] }

// 任意 SQL
const { columns, rows } = await (await fetch(`${BASE}/api/corpus/db-table/_sql`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ sql: 'SELECT * FROM corpus_paragraphs WHERE video_id = 1 ORDER BY paragraph_index' })
})).json();

// 分页读表
const data = await (await fetch(`${BASE}/api/corpus/db-table/corpus_paragraphs?limit=100&offset=0`)).json();
```

### 3.4 SSE 实时推送

```javascript
const es = new EventSource('/api/stream/logs/corpus');
es.addEventListener('progress', (e) => {
    const { video_id, percent } = JSON.parse(e.data);
});
es.addEventListener('success', (e) => {
    const { video_id } = JSON.parse(e.data);  // 处理完成，段落已写入！
});
```

---

## 4. 项目架构约定

### 4.1 单体双文件

- **后端**：`main.py`（~1600 行）——所有路由 + 后台工作线程 + SSE
- **前端**：`corpus.html`（~2700 行）——单页应用，CDN Tailwind CSS + Vanilla JS
- **设计理念**：最小化 LLM 上下文窗口占用（Vibe Coding 策略）

### 4.2 开发命令

```bash
python setup.py              # 环境检查
python setup.py --fix        # 自动修复
python start.py              # 一键启动
python stop.py               # 一键停止
pytest test/ -v              # 18 个集成测试
```

### 4.3 无构建步骤

- 没有 `package.json`（不是 Node.js 项目）
- 没有 Docker
- 没有 `.env`——配置全在 SQLite `config` 表里
- 没有 `requirements.txt`——依赖在 `setup.py` 中硬编码检查

### 4.4 后台处理模型

- 单线程 daemon `threading.Thread` + `queue.Queue`（FIFO）
- **不是** asyncio 任务队列，**不是** Celery
- 取消机制：`_cancel_set` 集合，工作线程在关键点检查

### 4.5 Issue 追踪

Issue 文件位于 `.scratch/<feature-slug>/issues/` 下。当前 `corpus` 功能组 18 个 Issue 已全部完成。

---

## 5. 下一应用：教学动作标注系统

### 5.1 产品逻辑（用户视角）

```
视频列表 → 选中视频 → 展示该视频的段落表（corpus_paragraphs）
                              │
                              ▼
                    LLM 介入，逐段分析
                    （判断每段包含什么教学动作）
                              │
                              ▼
                    每个段落被打上教学动作标签
                    （讲解、提问、示范、纠错、练习…）
                              │
                              ▼
                    动作序列表（带标签 + 时间戳）
                    ——用户可检索、可统计、可对比
```

### 5.2 数据模型（机器视角）

**上游只读**：`corpus_paragraphs`（段落文本 + 时间戳）。每一行是一个分析单元。

**下游产出**：新表 `teaching_actions`，建在同一个 `corpus.db` 中：

```sql
-- ⚠️ 建议表名：teaching_actions（单数复数务必统一，不要混用 action_sequence / teaching_labels）
CREATE TABLE IF NOT EXISTS teaching_actions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    paragraph_id    INTEGER NOT NULL,          -- → corpus_paragraphs.id，分析单元
    video_id        INTEGER NOT NULL,          -- → videos.id，冗余以便直接过滤
    action_index    INTEGER NOT NULL,          -- 段落内部动作序号（从 1 开始）
    action_label    TEXT    NOT NULL,          -- 教学动作标签，例如 "讲解" "提问" "示范" "纠错" "组织练习" "总结"
    confidence      REAL    NOT NULL DEFAULT 1.0,  -- LLM 置信度 0.0–1.0
    start_time      REAL,                      -- 动作起始时间（秒），可派生自段落或更细粒度
    end_time        REAL,                      -- 动作结束时间（秒）
    evidence_text   TEXT,                      -- LLM 归类依据（摘取原文关键句，便于校验）
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);
```

**核心 JOIN**：`teaching_actions` 与 `corpus_paragraphs` 通过 `paragraph_id` 关联，一段落可对应多个教学动作（一个段落可能同时包含"提问"→"讲解"→"纠错"）。

### 5.3 LLM 处理模式

每个段落的文本送入 LLM，提示词要求输出结构化 JSON：

```json
[
  {"action_index": 1, "action_label": "提问", "evidence": "那么UDP的头部字段包含哪些内容呢"},
  {"action_index": 2, "action_label": "讲解", "evidence": "UDP头部一共8个字节，分为源端口、目的端口、长度和校验和四个字段"},
  {"action_index": 3, "action_label": "纠错", "evidence": "刚才有同学说是16字节，那是TCP的头部长度，不是UDP"}
]
```

LLM 返回后，逐条 INSERT 到 `teaching_actions` 表。处理是**段落级别**的——不需要回看视频，不需要逐句粒度。

### 5.4 新应用端口与其他约束

| 项目 | 约束 |
|---|---|
| **端口** | 不要用 8000（corpus 已占用），选 **8001** 或更高 |
| **数据库** | 共用 `corpus.db`，在同一个文件中新建 `teaching_actions` 表。**不要新建数据库文件**——两张表需要 JOIN |
| **段落表操作** | **只读**。不要增删改 `corpus_paragraphs` 的行。如果前端需要展示段落文本，JOIN 读取即可 |
| **配置隔离** | 新应用如需自己的配置项，在 `config` 表中用前缀区分（如 `ta_llm_model`、`ta_labels`） |
| **前端** | 新建单文件 HTML（如 `teaching.html`），用裸 `fetch` 调上面 §3.3 的端点读取数据 |
| **后端** | 新建 `main_teaching.py`（或直接在 corpus 的 `main.py` 中追加路由——如果团队选择合并部署） |
| **启动脚本** | 新应用提供自己的 `start_teaching.py` / `stop_teaching.py` |
| **共享资源** | Ollama（11434）和 FFmpeg 系统级共享 |
| **视频文件** | 如果新应用需要播放视频，通过 corpus 的 `GET /api/corpus/video/{id}/file` 流媒体端点获取，不需要直接读磁盘文件 |

### 5.5 数据流速览

```
corpus.db
├── videos                          -- 用户选视频的入口
├── corpus_paragraphs               -- ⭐ 上游输入：只读！
│     │
│     │  LLM 逐段分析
│     ▼
├── teaching_actions  (新建)        -- ⭐ 下游产出：增删改查
└── config                          -- 共享配置（新应用键加 ta_ 前缀）
```

### 5.6 关键 SQL 模板

```sql
-- 取出某视频的段落 + 已标注动作（联表）
SELECT cp.paragraph_index, cp.text, cp.start_time, cp.end_time,
       ta.id AS action_id, ta.action_label, ta.confidence, ta.evidence_text
FROM corpus_paragraphs cp
LEFT JOIN teaching_actions ta ON ta.paragraph_id = cp.id
WHERE cp.video_id = ?
ORDER BY cp.paragraph_index, ta.action_index;

-- 统计某视频中各类教学动作的分布
SELECT action_label, COUNT(*) AS cnt, AVG(confidence) AS avg_conf
FROM teaching_actions
WHERE video_id = ?
GROUP BY action_label
ORDER BY cnt DESC;

-- 插入一条标注结果
INSERT INTO teaching_actions (paragraph_id, video_id, action_index, action_label, confidence, start_time, end_time, evidence_text)
VALUES (?, ?, ?, ?, ?, ?, ?, ?);
```

---

*最后更新：2026-06-14*
