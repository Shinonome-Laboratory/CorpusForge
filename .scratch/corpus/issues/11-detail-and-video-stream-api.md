Status: done

## What to build

视频详情 API + 视频文件流式 API。

`GET /api/corpus/detail/{video_id}`：
- 返回视频元数据 + 段落嵌套句子的完整 JSON
- 结构：`{ video_id, video_name, status, paragraphs: [{ id, paragraph_index, start_time, end_time, text, sentences: [{ id, sentence_index, start_time, end_time, text }] }] }`
- 按 paragraph_index 升序排列，段落内句子按 sentence_index 升序
- 视频不存在返回 404

`GET /api/corpus/video/{video_id}/file`：
- 流式返回 `video/mp4`（FastAPI StreamingResponse）
- 支持 `206 Partial Content` / Range 请求（供 `<video>` 标签拖拽进度条）
- 文件不存在返回 404

## Acceptance criteria

- [x] `GET /api/corpus/detail/1` 返回嵌套的段落+句子结构，数据正确
- [x] 已处理视频返回完整段落数据，未处理视频返回空 paragraphs
- [x] `GET /api/corpus/video/1/file` 在浏览器中可播放
- [x] Range 请求正确支持 video 标签 seek

## 2026-06-13 Comments

TDD 红-绿-重构完成。

**Red**：`test/test_11_detail_api.py` 6 个测试，覆盖详情嵌套结构、无段落、404、视频文件流、Range 206、文件 404。

**Green**：在 `main.py` 新增两个端点：
- `GET /api/corpus/detail/{video_id}` — 联表查询 videos + corpus_paragraphs + asr_sentences，按 paragraph_index / sentence_index 升序排列，返回嵌套 JSON
- `GET /api/corpus/video/{video_id}/file` — StreamingResponse 流式返回视频文件，解析 Range 头支持 206 Partial Content

**Refactor**：移除未使用的 `Response` 导入，代码简洁无冗余。全量 136 测试通过，无回归。

## Blocked by

- 08-llm-paragraph-merge
