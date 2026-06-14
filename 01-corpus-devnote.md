# DevNote — 经验教训

> 记录 2026-06-14 会话中暴露的问题、根因和预防措施。

---

## 1. 测试隔离：永远不要让测试触碰生产数据

### 问题

测试通过 FastAPI `TestClient` 直接操作生产数据库 `00-data/corpus.db`，导致：

- `test_05_settings_panel.py` 把 `llm_prompt` 写成 `"测试提示词"`
- `test_04_config_crud.py` 把 `asr_model_size` 写成 `"tiny"`、`asr_language` 写成 `"zh"`
- `autouse` fixture 用 `shutil.rmtree` 删除生产 `00-data/uploadvideo/` 目录
- 同理删除项目 `tmp/` 目录

### 根因

`main.py` 的路径是模块级常量，`TestClient` 直接复用：

```python
# main.py — 生产路径
DB_PATH = PROJECT_ROOT / "../00-data/corpus.db"
```

测试没有机制把路径切换到测试专用位置。

### 修复

环境变量覆盖 + `conftest.py`：

```python
# main.py
DB_PATH = Path(os.environ.get("CORPUS_DB_PATH", PROJECT_ROOT / "../00-data/corpus.db"))
```

```python
# test/conftest.py — 在 pytest 收集阶段、任何 import 之前执行
os.environ["CORPUS_DB_PATH"] = str(PROJECT_ROOT / "../00-data/corpus_test.db")
os.environ["CORPUS_VIDEO_PATH"] = str(PROJECT_ROOT / "../00-data/uploadvideo_test/")
os.environ["CORPUS_TMP_PATH"] = "tmp_test"
```

**原则：任何会产生副作用的资源路径（DB、文件存储、临时目录）都必须支持环境变量覆盖，conftest 统一设为 `_test` 后缀。**

---

## 2. 外键级联删除：不要硬编码表名

### 问题

`DELETE /api/corpus/video/{id}` 硬编码了清理顺序：`asr_sentences` → `corpus_paragraphs` → `videos`。

但生产数据库存在一个未在 schema 中声明的 `course_topics` 表，其 `video_id` 有 FK 指向 `videos(id)`。删除视频时触发 `FOREIGN KEY constraint failed`，用户点击删除按钮无效。

### 根因

增量开发中新增了表，但删除端点没有同步更新。硬编码表名列表必然产生遗漏。

### 修复

动态 FK 发现（[main.py:1070-1105](main.py#L1070-L1105)）：

```python
def _delete_video_children(conn, video_id: int) -> None:
    # 扫描 sqlite_master 中所有有 FK 指向 videos(id) 的表
    fk_tables = []
    for (tname,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name != 'videos'"
    ).fetchall():
        fks = conn.execute(f"PRAGMA foreign_key_list({tname})").fetchall()
        for fk in fks:
            if fk[2] == "videos" and fk[4] == "id":
                fk_tables.append(tname)
                break
    # 循环删除（重试 IntegrityError，处理表间 FK 依赖）
    ...
```

**原则：凡是涉及 FK 级联的操作，动态发现子表而非硬编码列表。**

### 额外教训

`PRAGMA foreign_key_list` 返回**元组**而非 Row 对象，必须用整数索引 `fk[2]`、`fk[4]`，不能用 `fk["table"]`。

---

## 3. 路径变更的影响面

### 问题

将视频存储从 `./videos/` 迁移到 `../00-data/uploadvideo/` 涉及 **16+ 个文件**：

| 层级 | 文件 |
|------|------|
| 默认值 | `database.py` |
| 运行时 | `main.py`（上传端点、回退路径） |
| 运维 | `setup.py` |
| 前端 | `db-viewer.html` |
| 版本控制 | `.gitignore` |
| 文档 | `README.md`（中/英/日 × 目录树 + 配置表 = 6 处） |
| 测试 | 10 个测试文件（`STORAGE_DIR` + 断言值） |

### 教训

路径常量应该**只在一处定义**，其他地方通过 `import` 引用。例如可以建一个 `paths.py`：

```python
# paths.py — 单一真相源
PROJECT_ROOT = Path(__file__).resolve().parent
DB_PATH = PROJECT_ROOT / "../00-data/corpus.db"
VIDEO_STORAGE_PATH = PROJECT_ROOT / "../00-data/uploadvideo"
TMP_PATH = PROJECT_ROOT / "tmp"
```

---

## 4. 测试预期值与数据库默认值的一致性

### 问题

`test_01_scaffold.py` 的 `EXPECTED_CONFIG` 与 `database.py` 的 `CONFIG_DEFAULTS` 不一致：

| 键 | 测试期望 | 数据库实际 |
|----|---------|-----------|
| `asr_model_size` | `large-v3` | `medium` |
| `asr_device` | `cuda` | `auto` |
| `llm_prompt` | `默认提示词` | 完整英文 prompt |
| `llm_model` | 缺失 | `qwen2.5:14b-instruct` |

测试直接逐个断言每个值，但没有从 `database.py` 导入 `CONFIG_DEFAULTS` 作为期望来源。一旦默认值变更，测试就会失败且失败信息无法明确指向根因。

### 应该怎么做

```python
# 好的做法：从源头导入
from database import CONFIG_DEFAULTS
EXPECTED_CONFIG = dict(CONFIG_DEFAULTS)
```

### 修复记录（2026-06-14）

已修复：
- `test_01_scaffold.py` — `EXPECTED_CONFIG` 改为 `dict(CONFIG_DEFAULTS)`
- `test_04_config_crud.py` — 默认值断言改为从 `CONFIG_DEFAULTS` 读取
- `main.py` — `system_msg` 移除冗余中文，仅保留英文 `"Output ONLY a JSON array, nothing else."`

---

## 5. Windows 文件锁

### 问题

`corpus.db` 被进程持有时（如服务器运行中、或上一个测试未正确清理），`unlink()` 抛出 `PermissionError: [WinError 32]`，pytest 收集阶段就有大量 ERROR。

### 对策

- 测试前确保服务器已停止
- `conftest.py` 中可以用 `atexit` 注册清理逻辑
- 或者用 `try/except PermissionError` 包裹 fixture 的 `unlink()`

---

## 变更清单（本次会话）

| 文件 | 变更 |
|------|------|
| `database.py` | `video_storage_path` 默认值 |
| `main.py` | 上传回退路径、DB_PATH/TMP_PATH 环境变量、动态 FK 删除 |
| `setup.py` | 目录检查映射 |
| `db-viewer.html` | 默认值显示 |
| `.gitignore` | 忽略规则 + 测试产物 |
| `README.md` | 三语 6 处路径 |
| `test/conftest.py` | **新建** — 3 个环境变量隔离 |
| `test/test_01~17` × 11 | `STORAGE_DIR` + `TMP_DIR` + `DB_PATH` 全部改为 `_test` 后缀 |

---

## 6. LLM 提示词格式：断点模式替代全文分组

### 问题

提示词让 LLM 输出 `[{"paragraph_index":1, "sentence_indices":[1,2]},...]`，要求它为每个句子标注所属段落。当句子数 > 100 时，输出 token 需要 300+，qwen2.5 在 ~190 token 就停止，导致 46 句遗漏 → 自动修复每句补为独立段落 → 段落数爆炸到 72。

### 根因

枚举式输出格式的 token 消耗随句子数线性增长，小模型容易中途截断。同时模型有"选择性输出"倾向——只输出它确信分组的句子，跳过不确定的。

### 修复

改为断点模式：[main.py:280-310](main.py#L280-L310) 的 `_breakpoints_to_groups()`。LLM 只输出段落起始句子的索引，如 `[1, 5, 8, 15]`，代码推导完整分组。Token 消耗降低 2/3，数学上保证 100% 覆盖——不会丢句子。

**原则：让 LLM 输出"决策边界"（断点），不要让它枚举分组。边界推导覆盖是确定性的，不会遗漏。**

---

## 7. WhisperX 词对齐：必须显式调用 align()

### 问题

`asr_options={"word_timestamps": True}` 传给了 `whisperx.load_model()`，但 `model.transcribe()` 返回的 segments 没有 `words` 字段。`_split_on_word_gaps` 拿不到词级时间戳，19 segments 进 19 出，等于没生效。

### 根因

WhisperX 的词对齐不是 `transcribe()` 的内置行为，需要单独三步：[main.py:326-350](main.py#L326-L350)

```python
model_a, metadata = whisperx.load_align_model(language_code=lang, device=device)
aligned = whisperx.align(segments, model_a, metadata, audio, device)
segments = aligned["segments"]  # 现在才有 "words" 键
```

`load_align_model` 会下载 ~360MB 的 wav2vec2 模型（首次）。

**原则：用 WhisperX 做词级处理时，transcribe → align 两步缺一不可。**

---

## 8. GPU 显存管理：WhisperX 和 Ollama 都要主动释放

### 问题

WhisperX 转录完后模型常驻显存（RTX 3090 上 large-v3 占 ~4-6GB）。Ollama 跑完 LLM 合并后模型也常驻。两者叠加可能 OOM。

### 修复

- **WhisperX**: ASR 完成后 `_whisper_model = None` + `torch.cuda.empty_cache()` [main.py:775-781](main.py#L775-L781)
- **Ollama**: LLM 完成后调 `/api/chat` 带 `keep_alive: 0`，Ollama 响应后立即卸载模型 [main.py:689-710](main.py#L689-L710)
- 释放放在 wav 清理之后，避免测试时序问题

**原则：GPU 任务完成后立即释放，下一个视频重载模型只需 5-8 秒，换来整个空闲期的显存释放。**

---

## 9. 前端 SSE [DONE] 重复渲染导致内容叠加

### 问题

用户点"重跑"后，段落框里新旧结果叠在一起。

### 根因

SSE `[DONE]` handler 直接调了 `loadWorkbenchSentences/Paragraphs`，然后又调 `loadWorkbenchVideos` ——后者内部的 selection-restore 逻辑再次调用了同样的加载函数。两次 async 无 await 的渲染并发执行，时序交错导致容器被清空后又被旧数据填充。

### 修复

[corpus.html:2655-2666](corpus.html#L2655-L2666)：SSE handler 里移除直接调用，统一由 `loadWorkbenchVideos` 负责所有刷新。同时 rerun handler 加 `clearDraft()` 清 localStorage 残留。

**原则：数据刷新走单一入口。SSE handler 只负责清缓存 + 触发顶层刷新函数，不要直接调子加载函数。**

---

## 10. 英文词拼接漏空格

### 问题

`_split_on_word_gaps` 用 `"".join(w["word"] for w in chunk)` 拼接词，输出 `"Heythere,thisisRené"`。

### 根因

WhisperX 的 word 对象的 `word` 字段不含前导空格。中文/日文不需要空格，但英文需要。

### 修复

改为 `" ".join(w["word"].strip() for w in chunk)` [main.py:258](main.py#L258)。

**原则：多语言场景下文本拼接要语言感知。至少用 `strip()` + `" ".join()` 覆盖英文。**

---

## 11. VAD 参数不控制句子切分

### 问题

用户把 `asr_vad_silence` 调到 0.1，句子长度没变化。`min_duration_off` 参数看起来无效。

### 根因

WhisperX 的 VAD（pyannote）只控制"有没有人在说话"的语音段边界，不控制 Whisper 转录后的句子级切分。`min_duration_off` 可能被 WhisperX 的 `VoiceActivitySegmentation(Inference)` 包装层吞掉。

### 修复

在转录 + 对齐拿到词级时间戳后，用两步后处理替代 VAD 调参：

1. `_split_on_word_gaps`：词间停顿 > 阈值 → 切开（替代 VAD 的句子边界检测）
2. `_merge_to_full_sentences`：按 `. ! ?` 强终止符合并碎句 → 形成完整句

**原则：不要把句子切分的期望寄托在 VAD 参数上。VAD 只管语音检测，句子切分靠词级后处理。**

### 额外教训

WhisperX 的 `vad_options` 通过 `**kwargs` 传递，不同版本的 pyannote 支持的参数名可能不同。`min_duration_off` 在 `VoiceActivityDetection` pipeline 层有效，但 WhisperX 包装的是 `VoiceActivitySegmentation(Inference)`，参数不透明。

---

## 12. PyTorch CUDA 检测：CPU 版本不能传 device="cuda"

### 问题

WhisperX 调用 `whisperx.load_model(device="cuda")` 报 `AssertionError: Torch not compiled with CUDA enabled`。

### 根因

用户环境安装的是 PyTorch CPU 版本（`torch 2.8.0+cpu`），从默认 pip 索引安装不会自动选 CUDA 版。需要显式指定 `--index-url https://download.pytorch.org/whl/cu128`。

### 修复

`_get_whisper_model` 里加了检测：[main.py:131-133](main.py#L131-L133)

```python
if device != "cpu" and not torch.cuda.is_available():
    device = "cpu"
```

CUDA 不可用时静默回退 CPU，`compute_type` 自动切 `int8`。

**原则：任何 GPU 相关代码都要先 `torch.cuda.is_available()` 再决定设备。**

---

## 13. Embedding 模型缓存不检查模型名

### 问题

用户切换 Embedding 模型（MiniLM → BGE-M3），`_get_embedding_model("BAAI/bge-m3")` 返回的仍是缓存的 MiniLM。四个模型跑出相同结果。

### 根因

缓存条件只检查 `_embedding_model is None`，不比对 `_embedding_model_name`。首次加载后 model_name 参数被无视。

### 修复

[main.py:177-186](main.py#L177-L186)：增加 `_embedding_model_name` 全局变量，`_get_embedding_model` 在 model_name 变化时重载。

**原则：任何带缓存的工厂函数，缓存 key 必须包含所有影响输出的参数。**

---

## 14. WhisperX 的 VAD 参数 `min_duration_off` 不生效

### 问题

前端 VAD 沉默阈值滑块调到 0.1 和 2.0 完全没区别。

### 根因

WhisperX 创建 `VoiceActivitySegmentation(Inference(...))`，`min_duration_off` 是 `VoiceActivityDetection` pipeline 的参数，被 `Inference` 层当作未知 kwargs 吞掉。参数传递链断裂。

### 修复

从 `vad_options` 中移除 `min_duration_off`。改用 `_split_on_word_gaps`（词对齐开启时）消费 `asr_vad_silence`。前端标签改为明确只在词对齐模式下有效。

**原则：第三方库的 `**kwargs` 传递链不可靠——验证每个参数是否真正到达目标层。**

---

## 15. `condition_on_previous_text=False` 破坏 Whisper 标点输出

### 问题

WhisperX 转录的英文日文都缺标点——多句话粘成一片，`_split_segments_on_punctuation` 找不到 `. ! ?` 无法切句。

### 根因

Whisper 依赖上文（previous text）来预测标点。关掉后模型失去标点生成能力。这个参数是为解决幻读加的，但副作用比问题更大。

### 修复

回退 `condition_on_previous_text=False`，只保留 `repetition_penalty=1.2` + `no_repeat_ngram_size=3`。标点恢复正常。

**原则：加反幻读参数时，验证标点输出不受影响。`condition_on_previous_text` 是双刃剑。**

---

## 16. 标点切割正则不支持日语

### 问题

日语 ASR 输出以 `。！？` 结尾，但 `_split_segments_on_punctuation` 的 regex 是 `(?<=[.!?])\s+`，日语标点全漏。

### 修复

改为 `(?<=[.!?。！？])\s*`——加入日语标点，且用 `\s*` 而非 `\s+`（日语段间可能无空格）。

---

## 17. FK 顺序：删父表前必须先断子表引用

### 问题

remerge 端点 `DELETE FROM corpus_paragraphs` 触发了 FK 约束失败，因为 `asr_sentences.paragraph_id` 仍引用着 `corpus_paragraphs.id`。

### 根因

SQL 顺序错误：先 DELETE 父表，后 UPDATE 子表清外键。正确顺序是先清子表引用，再删父表。

### 修复

`UPDATE asr_sentences SET paragraph_id=NULL` 必须排在 `DELETE FROM corpus_paragraphs` 之前。

**原则：FK 级联操作从子到父：先断引用，再删父行。**

---

## 18. `replace_all` 对多行 SQL 字符串无效

### 问题

`replace_all` 改了单行的 `SELECT ... FROM asr_sentences` 加入 `gap_similarity`，但 detail API 的实际 SQL 是多行字符串，没被匹配到。生产报 `IndexError: No item with that key`。

### 教训

多行 SQL 字符串需要用上下文匹配，或手动逐处检查。`replace_all` 只对精确字符串有效，跨行匹配极易遗漏。

---

## 19. Python `global` 声明必须在函数体最前面

### 问题

```python
def _process_video_task(...):
    ...
    engine_label = "WhisperX" if _whisper_engine == "whisperx" else "Whisper"  # ← 使用
    ...
    global _whisper_engine  # ← 声明在后面 → SyntaxError
```

### 修复

`global` 声明移到函数顶部第一行，在所有使用之前。

**原则：Python `global` 必须在函数内首次使用变量前声明，放在函数体开头最安全。**

---

## 20. `sqlite3.Row` 没有 `.get()` 方法

`row.get("key", default)` → `AttributeError`。`sqlite3.Row` 只支持 `row["key"]` 字典式访问和 `row.keys()`，不支持 `dict.get()`。需要 fallback 时用 `row["key"] if key in row.keys() else default`。

---

## 21. `int("35.0")` 解析失败

### 问题

前端 range slider 输出 `"35.0"`，`int("35.0")` 抛 `ValueError: invalid literal for int() with base 10: '35.0'`。

### 修复

`int(float(value))` — 先转 float 容忍小数，再转 int。

**原则：前端 slider/input 的值永远是字符串，可能带小数点。用 `int(float(...))` 防御。**

---

## 22. 百分比 vs 标准差突降——两种切分策略

### 百分位

取所有相似度的底部 N% 作为切分阈值。优点：跨模型一致。缺点：不同文档、不同模型同出 N 段，无法体现模型质量差异。

### 标准差突降

`threshold = mean - sensitivity × std`。优点：自适应每篇文档的连贯水平，讲者越跳跃切得越多。缺点：需要向量归一化才跨模型可比。

### 结论

两种策略互补。目前用标准差突降，用户控件改为"敏感度"（0.05–0.95），不再标百分比。

---

## 23. 前端设置面板设计：引擎专属参数 + 条件显隐

### 问题

Whisper 和 WhisperX 的参数不同，混在同一个面板里造成困惑——Whisper 用户看到 batch_size / VAD，WhisperX 用户看到 beam_size / num_workers。

### 方案

- `whisperx-only` div：包 VAD 阈值、batch_size、词对齐。选 WhisperX 时显示
- `whisper-only` div：包 beam_size、num_workers、VAD filter。选 Whisper 时显示
- `whisperx-align-only` div：包 VAD 阈值。只有词对齐勾上时才显示
- `toggleWhisperXOptions()`：引擎切换时联动；`toggleAlignOptions()`：词对齐勾选时联动

**原则：不同引擎的参数物理隔离到各自 div，通过 display:none 切换，不要用 JS 动态创建/销毁 DOM。**

---

## 24. 标准差突降公式与滑块方向

### 问题

敏感度滑块调到 5 切出大量段落，调到 95 反而几乎不切——行为与用户预期完全相反。

### 根因

`threshold = mean - sensitivity * std`。`sensitivity=0.05` 时阈值 = `mean - 0.05σ`，几乎等于 mean，相似度大面积低于阈值，全切开。`sensitivity=0.95` 时阈值 = `mean - 0.95σ`，远低于 mean，几乎不切。

公式本身没问题，但敏感度和切分数是**反向关系**。

### 修复

反转映射：`sensitivity = (100 - slider) / 100`。滑块 5 → sensitivity=0.95 → 很少切；滑块 95 → sensitivity=0.05 → 大量切。现在滑块越大 = 越碎。

**原则：用户直觉是"数值越大越碎"。任何"阈值"类参数映射时要验证方向。**

---

## 25. 谷底探测（Valley Detection）——不依赖绝对值的切分

### 原理

扫描相邻相似度序列 `[0.85, 0.81, 0.45, 0.78, 0.88]`。位置 2（`0.45`）是局部极小——左右都有更高的值——且跌幅显著。这个"谷底"就是段落边界，无论绝对值多少。

### 实现

[main.py:790-825](main.py#L790-L825)：`_valley_merge`。3-窗口滑过相似度序列，找中点最低的位置。`(peak - mid) / peak >= depth` 判断是否深到被计数。

### 与标准差突降的对比

| 特征 | 标准差突降 | 谷底探测 |
|------|----------|---------|
| 依赖绝对相似度值 | 是（依赖 mean/std） | 否 |
| 适合均匀文本 | 差（σ 小，几乎没有切分） | 好（局部极小仍可检测） |
| 适合波动文本 | 好 | 可能过度切分 |
| 跨模型一致性 | 差（绝对值不同） | 较好（趋势保留） |

---

## 26. CJK 文本在 fallback 切分中失败

### 问题

日语/中文的超长无标点段在 fallback 中不受影响——`txt.rfind(" ")` 在 CJK 文本中返回 -1，chunk 按字符边界不优雅地切断。

### 修复

[main.py:588-593]：`rfind(" ")` 之后加 `rfind("、")` 和 `rfind("，")`——CJK 逗号优先作为切分点，再不行才字符边界硬切。

**原则：字符串切分函数要处理无空格语言。检测 has-spaces 或用 CJK 标点作为 fallback 切分点。**

---

## 27. 词对齐不可并行——但进度条可以反映阶段

### 问题

`whisperx.align()` 是逐帧 wav2vec2 强制对齐，无回调，进度条停在 30% 不动直到完成。用户以为卡死了。

### 修复

[main.py:540-555]：对齐前推 `[PROGRESS] 32` 和 `[PROGRESS] 35`，对齐后推 `[PROGRESS] 40`。虽然中间无实时进度，但阶段跳变让用户知道系统在工作。

**原则：阻塞操作前后各推一次不同进度值，创建"阶段跳变"，避免进度条长时间不动。**

---

## 28. WhisperX batch_size 与显存的权衡

`batch_size` 是同时送入 GPU 的 30 秒音频块数。RTX 3090 24GB：

| 模型 | batch=16 | batch=32 | batch=64 |
|------|---------|---------|---------|
| small | ~3GB | ~5GB | ~8GB |
| medium | ~6GB | ~10GB | ~18GB |
| large-v3 | ~10GB | ~18GB | OOM |

**原则：`medium` 甜点在 32，`large-v3` 在 16。超过推荐值不会炸系统——WhisperX 抛 CUDA OOM 后视频状态变 failed，降回来重跑即可。**

---

## 29. 设置面板审计方法论

### 一次完整的审计只需三张表对账

1. `CONFIG_DEFAULTS` vs `VALID_CONFIG_KEYS` —— 确保每个键都有白名单
2. `data-config-key` vs `cfg.xxx` —— 确保前端控件都有加载逻辑
3. 后端 `SELECT value FROM config WHERE key=...` —— 确保每个键都被实际读取

发现并清除了 1 个死键 `llm_semantic_refine`（checkbox 已删除但 DB 残留）。

**原则：新增/删除 config 键后跑一遍三方对账，避免死键积累。**
