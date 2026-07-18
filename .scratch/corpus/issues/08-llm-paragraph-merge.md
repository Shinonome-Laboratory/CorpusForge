Status: done

## What to build

管线第三段：LLM 段落语义合并。

- 从 asr_sentences 读取当前视频全部句子（带 sentence_index、start_time、end_time、text）
- 组装 Prompt：config.llm_prompt + JSON 格式的句子序列
- 调用 Ollama API（endpoint=config.llm_endpoint，model=Qwen2.5-14B-Instruct，temperature=config.llm_temperature）
- LLM 返回 JSON 格式的分组结果：`[{ "paragraph_index": 1, "sentence_indices": [1,2,3] }, ...]`
- 验证返回的 sentence_indices 不重、不漏、全在有效范围内
- 事务内落盘：
  1. INSERT corpus_paragraphs（从 sentence_indices 计算 text/start_time/end_time）
  2. UPDATE asr_sentences.paragraph_id = 对应段落 id
  3. UPDATE videos.status = 'done'，error_message = NULL
- LLM 不可用、返回格式异常、超时 → status='failed'

## Acceptance criteria

- [x] 1 分钟教学视频经完整管线处理后 status='done'
- [x] corpus_paragraphs 表中段落 text/start_time/end_time 与 asr_sentences 中对应句子一致
- [x] 每个句子的 paragraph_id 已正确回填
- [x] LLM 返回格式错误时 status='failed'，不部分落盘
- [x] 多语视频（中日英混合）段落边界合理（LLM 处理，非代码层面验证）

## Blocked by

- 07-whisper-asr

## Comments

### 2026-06-13

TDD 红-绿-重构循环完成。实现要点：

1. **新增函数** (`main.py`):
   - `_validate_llm_response()` - 验证 LLM 返回的 sentence_indices 不重不漏在有效范围内
   - `_run_llm_paragraph_merge()` - 完整的 LLM 段落合并流程：读配置、读句子、组 prompt、调 Ollama API、验证、事务落盘

2. **修改 `_process_video_task()`**: 将 LLM placeholder 替换为真正的 `_run_llm_paragraph_merge()` 调用。LLM 事务内完成 status='done' 更新。

3. **修改 stop 端点**: 增加 `DELETE FROM corpus_paragraphs` 清理，与 `asr_sentences` 一起在取消时清除。

4. **测试** (`test/test_08_llm_merge.py`): 10 个测试全部通过，覆盖：
   - LLM 调用成功 → 段落生成正确
   - 段落 text/start_time/end_time 与句子一致
   - paragraph_id 正确回填 asr_sentences
   - LLM 返回格式错误 → status='failed'
   - 事务保护：失败不部分落盘
   - HTTP 错误 → status='failed'

5. **现有测试兼容**: 更新 test_06/test_07/test_10 的 mock 策略，用 `patch("main._run_llm_paragraph_merge")` 替代 httpx 级别 mock，避免与 TestClient 内部 httpx 调用冲突。修复 FK 删除顺序（asr_sentences 先于 corpus_paragraphs）。
