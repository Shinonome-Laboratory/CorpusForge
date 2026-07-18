Status: done

## What to build

后台处理管线的第一段：Worker 框架 + FFmpeg 音频提取。

Worker 框架：
- 单一后台线程（`threading.Thread`），从 `queue.Queue` 阻塞获取 video_id
- `POST /api/corpus/process/{video_id}`：校验 status 为 pending 或 failed → 推入队列 → 立即返回 202
- 处理开始前：`videos.status → processing`，完成后 `→ done`，异常时 `→ failed` 并写入 error_message

FFmpeg：
- 使用 ffmpeg-python 或 subprocess 调用 FFmpeg
- 抽离单声道 16kHz `.wav` 到 `./tmp/` 目录
- 成功后继续下一步（后继切片实现）
- FFmpeg 失败 → status='failed'，error_message 记录原因
- 成功后 `.wav` 自动删除；失败时保留以便排查

## Acceptance criteria

- [x] `POST /api/corpus/process/{video_id}` 返回 202
- [x] status 流转 pending → processing 可观测（GET videos）
- [x] FFmpeg 成功生成 .wav 文件
- [x] FFmpeg 失败时 status='failed'，error_message 有内容，.wav 保留
- [x] 队列串行处理：同时触发两个视频，第二个等待第一个完成才处理

## Blocked by

- 02-video-upload-api
- 04-config-crud-api

## Comments

### 2026-06-13

TDD 红-绿-重构循环完成。实现内容：

1. **Worker 框架** (`main.py`):
   - 单例后台线程，通过 `queue.Queue` 接收 video_id
   - `_ensure_worker()` 使用 `threading.Lock` 保证只启动一次
   - `_worker_loop()` 捕获所有异常，防止单个任务失败导致 worker 退出
   - lifespan 启动时调用 `_ensure_worker()` 初始化 worker

2. **POST /api/corpus/process/{video_id}** (`main.py`):
   - 校验视频存在 (404) 及状态为 pending/failed (400)
   - 推入队列后立即返回 202
   - status 流转: pending/failed → processing → done | failed

3. **FFmpeg 音频提取** (`main.py` `_process_video_task`):
   - subprocess 调用 ffmpeg，抽离单声道 16kHz wav 到 `./tmp/`
   - 成功: 删除 wav，status → done
   - 失败: 保留 wav 用于排查，status → failed + error_message

4. **测试** (`test/test_06_worker_ffmpeg.py`), 9 个测试全部通过:
   - test_process_returns_202_for_pending_video
   - test_process_returns_202_for_failed_video
   - test_process_rejects_non_pending_or_failed
   - test_process_returns_404_for_nonexistent_video
   - test_status_flows_pending_to_processing
   - test_ffmpeg_success_cleans_up_wav
   - test_ffmpeg_failure_sets_failed_status
   - test_ffmpeg_failure_preserves_wav_file
   - test_queue_serial_processing

全部 96 个已有测试通过，无回归。
