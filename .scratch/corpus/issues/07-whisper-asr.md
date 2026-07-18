Status: done

## What to build

管线第二段：Faster-Whisper ASR 推理。

- 从 config 读取 asr_model_size、asr_device、asr_language
- 加载 Faster-Whisper 模型（首次慢，后续复用）
- 调用 `model.transcribe(audio_path, beam_size=5)`
- 逐句获取 `segment.start`、`segment.end`、`segment.text`
- 按 sentence_index 升序批量 `INSERT` 到 `asr_sentences` 表（paragraph_id 此时为 NULL）
- Whisper 推理异常 → status='failed'，error_message 记录 traceback

## Acceptance criteria

- [x] Whisper 成功转写 1 分钟测试视频，生成句子行
- [x] asr_sentences 表中 start_time/end_time 递增无交叠
- [x] paragraph_id 字段全部为 NULL（此时尚未做段落合并）
- [x] Whisper 不可用时（模型未加载等）status='failed'

## Blocked by

- 06-worker-ffmpeg

## Comments

**2026-06-13** — 实现完成。TDD 红-绿-重构循环：

- **Red**: 创建 `test/test_07_whisper_asr.py`，8 个测试覆盖：Whisper 调用验证、asr_sentences 行数/内容、sentence_index 递增、start_time/end_time 递增无交叠、paragraph_id 全 NULL、Whisper 异常处理、模型复用。
- **Green**: 修改 `main.py`：
  - 添加 `_whisper_model` / `_whisper_model_config` 全局缓存
  - 添加 `_get_whisper_model(conn)` 从 config 读取并缓存模型
  - 添加 `_run_whisper_asr(conn, video_id, wav_path)` 执行转写并原子性插入 asr_sentences（显式 BEGIN/COMMIT/ROLLBACK）
  - 在 `_process_video_task()` 中 FFmpeg 成功后调用 Whisper，然后清理 wav
  - error_message 改用 `traceback.format_exc()` 记录完整 traceback
- **Refactor**: 提取 `_cfg()` 内部辅助消除 config 查询重复；更新 `_process_video_task` docstring。
- 同步更新 `test_06` 和 `test_10` 中 mock FFmpeg 成功的测试，增加 WhisperModel mock 和 dummy wav。
