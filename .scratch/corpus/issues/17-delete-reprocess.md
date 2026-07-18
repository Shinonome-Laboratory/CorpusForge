Status: done

## What to build

删除视频 + 重处理失败视频。

`DELETE /api/corpus/video/{video_id}`：
- 删除 `videos` 行、关联的 `asr_sentences` 和 `corpus_paragraphs`
- 同时删除本地磁盘上的 `.mp4` 文件
- 若视频正在处理中（processing），先调用停止逻辑再删除
- 返回 200

`POST /api/corpus/reprocess/{video_id}`：
- 清空该视频的 asr_sentences 和 corpus_paragraphs
- videos.status 重置为 'pending'，error_message 清空
- **不自动推入队列**——用户需手动点击 ▶
- 返回 202

前端按钮：
- pending 视频：▶（调 process API）+ 🗑（调 delete API）
- processing 视频：⏹（调 stop API）
- done 视频：🗑（调 delete API）
- failed 视频：▶（调 process API）+ 🗑（调 delete API）
- 各按钮调用对应 API 后刷新视频列表

## Acceptance criteria

- [x] 删除 done 视频 → DB 记录消失 + .mp4 文件删除
- [x] 删除 processing 视频 → 先中止 → 再删除
- [x] 重处理 failed 视频 → status 回 pending → 手动点 ▶ 后成功处理
- [x] 重处理后旧 asr_sentences 和 corpus_paragraphs 已清除
- [x] 前端按钮在对应状态下正确显示和调用 API

## Blocked by

- 02-video-upload-api
- 08-llm-paragraph-merge

## 2026-06-13 Comments

TDD 红-绿-重构完成。

**实现**：
- `DELETE /api/corpus/video/{video_id}`: 先检查 processing 状态并在 _state_lock 内执行停止逻辑（设 cancel flag + 清数据 + 重置状态），然后按 FK 顺序删除 asr_sentences → corpus_paragraphs → videos，最后 unlink .mp4。返回 200。
- `POST /api/corpus/reprocess/{video_id}`: 按 FK 顺序清除 asr_sentences 和 corpus_paragraphs，重置 status='pending' 并清空 error_message。不推入队列。返回 202。
- 前端按钮：删除调用 DELETE API，停止调用 /stop API，failed 的 ▶ 调用 /reprocess API（重置后列表刷新，用户再点 ▶ 启动处理）。

**FK 修复**：原始 stop 端点和本次新增端点均在删除时遵循 asr_sentences → corpus_paragraphs → videos 的顺序，避免 FOREIGN KEY constraint failed。

**测试**：`test/test_17_delete_reprocess.py` 共 10 个用例，覆盖 DELETE done/processing/nonexistent 和 POST reprocess 的状态重置/数据清除/不入队/404。全量回归 149 passed。
