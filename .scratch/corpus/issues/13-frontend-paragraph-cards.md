Status: done

## What to build

前端工作台右栏：段落卡片展示（只读）。

- 数据来源：`GET /api/corpus/detail/{id}` → `paragraphs[]`
- 每个卡片包含：
  - 段落编号 chip（`段落 #N`，accent 色）
  - 时间范围（`mm:ss – mm:ss`，等宽字体）
  - 句数统计
  - **句子条目列表**：每个句子为独立 `<div>`，显示文本（contenteditable 用在下一切片，此处先只读展示），带拖拽手柄图标（`⠿`）
- 点击左栏句子 → 对应段落卡片 `flash` 动画（边框闪烁）+ `scrollIntoView`
- 卡片竖向排列，`overflow-y: auto`

## Acceptance criteria

- [x] 选中已处理视频后，右栏正确渲染段落卡片
- [x] 每个卡片内句子条目正确归属
- [x] 点击左栏句子 → 对应卡片闪烁并滚动到可见区域
- [x] 卡片间距、阴影、圆角符合设计规范

## Blocked by

- 11-detail-and-video-stream-api

## Comments 2026-06-13

TDD 红-绿-重构循环完成。

Red: `test/test_13_paragraph_cards.py` — 21 个测试覆盖右栏段落卡片的所有关键行为（容器结构、JS API 调用、卡片 chip/时间/句数、句子条目+拖拽手柄、flash+scrollIntoView 联动、样式间距阴影圆角）。

Green: `corpus.html` 修改：
- 右栏 header 改为"段落卡片 · 只读"；静态占位卡替换为空占位提示
- 新增 CSS: `.sentence-entry`（flex 行，hover 高亮）、`.drag-handle`（grab 光标，surface 色）
- 新增 JS: `fetchWorkbenchDetail()` 共享缓存（消除重复 API 调用）、`loadWorkbenchParagraphs()` 从 detail API 拉取数据、`renderParagraphCard()` 动态构建卡片 DOM（chip + 时间 + 句数 + 句子条目⠿）
- 三个视频选中回调点均追加 `loadWorkbenchParagraphs()` 调用

Refactor: 引入 `workbenchDetailCache` + `fetchWorkbenchDetail()` 共享函数，`loadWorkbenchSentences` 和 `loadWorkbenchParagraphs` 均通过缓存获取数据，消除重复网络请求。

全量测试：185 passed（3 errors 为预存在的 corpus.db 文件锁问题，与本改动无关）。
