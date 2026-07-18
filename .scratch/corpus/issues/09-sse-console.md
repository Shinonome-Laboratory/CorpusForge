Status: done

## What to build

SSE 日志事件推送 + 前端控制台面板。

后端 SSE（`GET /api/stream/logs/corpus`）：
- 推送事件类别：`[INFO]`、`[ASR]`、`[LLM]`、`[DONE]`、`[ERROR]`、`[PROGRESS]`
- `[INFO]`：FFmpeg 进度关键节点
- `[ASR]`：模型加载、GPU 显存、推理进度百分比
- `[LLM]`：正在调用的模型名称、聚合进度
- `[DONE]`：Whisper 完成（N 句）+ 段落合并完成（N 段）
- `[ERROR]`：完整 traceback
- `[PROGRESS]`：综合进度 0–100（FFmpeg 20% + Whisper 50% + LLM 30%）

前端控制台（协程使用 SSE）：
- 页面底部 250px 固定高度，暗色终端风格 `#0b1120`
- `new EventSource('/api/stream/logs/corpus')`
- 日志格式：`[时间戳] [级别] 消息`
- 着色：INFO 蓝 / ASR 紫 / DONE 绿 / ERROR 红粗体 / 时间戳灰
- 底部绿色竖线 blink 闪烁光标
- `overflow-y: auto` 可查看历史

## Acceptance criteria

- [x] SSE 连接成功，事件实时推送到前端
- [x] 完整管线处理过程中，所有 6 种事件类别均出现过
- [x] ERROR 事件红色粗体显示完整 traceback
- [x] PROGRESS 推送的百分比值连贯上升
- [x] 页面刷新后控制台重新连接 SSE

## Blocked by

- 06-worker-ffmpeg

## Comments

### 2026-06-13

TDD red-green-refactor 完成。

**后端实现：**
- 全局 `asyncio.Queue` 广播架构：每个 SSE 客户端分配独立队列，`push_sselog()` 扇出到所有订阅者。
- 线程安全：`threading.Lock` 保护订阅者列表，`asyncio.run_coroutine_threadsafe` 桥接同步工作线程与异步事件循环。
- `_process_video_task()` 管线全阶段埋点：FFmpeg (0-20%)、Whisper ASR (20-70%)、LLM (70-100%)，每个节点推送 `[PROGRESS]`。
- `[ERROR]` 推送完整 `traceback.format_exc()`。
- 优雅关闭：lifespan shutdown 阶段向所有订阅队列发送 `None` 哨兵，SSE 生成器检测后退出。
- 30 秒心跳 (`: heartbeat\n\n`) 防止代理断开连接。

**前端实现：**
- `corpus.html` 底部 250px 暗色终端 `#0b1120` 控制台，CSS 已在之前定义。
- `new EventSource('/api/stream/logs/corpus')` 连接后端 SSE。
- 6 种命名事件类型 (`info`/`asr`/`llm`/`done`/`error`/`progress`) 各自 `addEventListener`。
- 颜色映射：INFO 蓝 `.info` / ASR 紫 `.asr` / DONE 绿 `.success` / ERROR 红粗体 `.error` / 时间戳灰 `.dim`。
- 绿色竖线 blink 闪烁光标 `.cursor`。
- 页面可见性变化时自动重连 SSE。

**测试覆盖 (13 项全通过)：**
- 路由注册验证
- SSE 事件生成器格式（event: + data: + JSON payload）
- 全部 6 种事件类别
- `push_sselog` payload 格式（category/message/timestamp）
- 广播到多个订阅队列
- 控制台 HTML 元素、CSS 类、颜色映射、光标动画、高度
- EventSource JavaScript 存在性
