Status: done

## Comments

**2026-06-13** -- Implementation complete (TDD red-green-refactor):

- Added `_cancel_set: set[int]` + `_state_lock` (threading.Lock) for cancel-signal coordination between the stop endpoint and the worker thread.
- Added `POST /api/corpus/stop/{video_id}` endpoint: validates video exists (404), validates status is 'processing' (400), then under lock sets cancel flag, clears asr_sentences, and resets status to 'pending'.
- Modified `_process_video_task()`: after FFmpeg subprocess completes, checks cancel flag early to abort; also checks again under lock right before the final status update to prevent TOCTOU races.
- Modified `lifespan()` startup: after `_ensure_worker()`, scans `videos` table for all status='pending' rows and pushes them into `_task_queue`.
- Tests: 7 tests in `test/test_10_stop_recovery.py` all pass. Existing `test_06_worker_ffmpeg.py` (9 tests) still pass -- no regressions.

## What to build

中止处理 + 服务器启动队列恢复。

中止处理 `POST /api/corpus/stop/{video_id}`：
- 向当前正在运行的 Whisper 子进程发送终止信号
- 清空该视频已写入的 asr_sentences 部分数据
- videos.status 重置为 'pending'
- 视频未在处理中（status 不为 processing）→ 返回 400

服务器启动恢复：
- FastAPI startup 事件中扫描 `videos` 表所有 status='pending' 的记录
- 自动推入内存队列
- 提醒：队列恢复不重复触发处理——pending 视频在启动时统一入队

## Acceptance criteria

- [x] 处理中调用 stop → whisper 进程终止 → status 回退为 pending → asr_sentences 已清空
- [x] 对非 processing 视频调用 stop 返回 400
- [x] 服务器重启后，之前 pending 的视频自动开始处理
- [x] 已完成的视频不受影响

## Blocked by

- 06-worker-ffmpeg
