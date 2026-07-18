Status: done

## What to build

前端工作台左栏：ASR 句子列表 + 视频播放器。

句子列表：
- 数据来源：`GET /api/corpus/detail/{id}` → `paragraphs[].sentences[]` 扁平化后按 sentence_index 排序
- 每行显示：时间码 `mm:ss`（等宽字体）+ 文本（截断）
- 点击句子 → 高亮该句（蓝色左边框 + 淡蓝底）+ 触发视频 seek
- 头部固定，内容区 `overflow-y: auto`

视频播放器（ASR 下方）：
- `<video>` 标签，源 = `GET /api/corpus/video/{id}/file`
- 原生播放控件
- 显示当前时间 / 总时长（`mm:ss` 格式，总时长来自 `videos.duration`）
- 点击句子 → `video.currentTime = sentence.start_time` 跳转

## Acceptance criteria

- [x] 选中已处理视频后，左栏显示完整句子列表
- [x] 时间码格式正确（mm:ss），字体等宽
- [x] 点击句子高亮 + 视频跳转到对应时间
- [x] 视频可正常播放、暂停、拖拽进度条
- [x] 切换视频时列表和播放器同步刷新

## Blocked by

- 11-detail-and-video-stream-api

## Comments 2026-06-13

TDD 红-绿-重构循环完成。17 个测试全部通过，整体套件 185/188 通过（3 个预存在的 PermissionError 与本次无关）。

### 修改内容

**corpus.html**:
- `<video id="workbench-video" controls>` 替换了占位符视频面板，source 来自 `GET /api/corpus/video/{id}/file`
- `loadWorkbenchSentences(videoId)` — 从 detail API 获取句子，扁平化 `paragraphs[].sentences[]`，按 `sentence_index` 排序后渲染
- `formatTimecode(sec)` — 秒数转 `mm:ss`，处理 null/NaN 边界情况
- `escapeHtml(text)` — XSS 防护
- `setWorkbenchVideoSrc(videoId)` — 提取重复的视频 src 设置逻辑
- 视频 item 点击/Auto-select 触发句子加载 + 视频 src 更新
- 句子点击 → `video.currentTime = sentence.start_time` + 高亮 `.sentence.active`
- `timeupdate` / `loadedmetadata` 事件更新 mm:ss 时间显示
- 移除 9 个硬编码示例句子

**test/test_12_sentence_list.py** — 17 个测试:
