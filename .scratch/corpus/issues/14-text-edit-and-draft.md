Status: done

## What to build

句子文本编辑 + localStorage 草稿。

文本编辑：
- 段落卡片内的句子条目设为 `contenteditable="true"`
- 聚焦时蓝色内发光（`box-shadow: inset`）
- 编辑后触发 `input` 事件 → debounce 500ms → 写入 localStorage

草稿机制：
- localStorage 键名：`draft_video_{video_id}`
- 存储内容：JSON 序列化的段落+句子结构（id + 修改后的 text）
- 页面加载时自动检测草稿，提示恢复或放弃
- 切换视频时自动保存当前草稿、加载新视频草稿
- 保存成功后（后序切片）删除对应 localStorage 键

## Acceptance criteria

- [x] 点击句子条目进入编辑态，蓝色内发光可见
- [x] 修改文本 → 500ms 后 localStorage 有草稿数据
- [x] 刷新页面后草稿恢复，修改的文字仍在
- [x] 切换到另一个视频再切回，草稿仍然保持

## Blocked by

- 13-frontend-paragraph-cards

## Comments 2026-06-13

TDD 红-绿-重构循环完成。

**Red**: test/test_14_text_edit.py (13 测试) -- 初始 3 失败。
**Green**: corpus.html 修改：
  - `renderParagraphCard`: 句子文本 span 添加 `contenteditable="true"` + `data-sid` + `data-sentence-index`
  - CSS: `.sentence-entry [contenteditable]:focus` 蓝色内发光 (`box-shadow: inset` + 外光晕)
  - `gatherParagraphs()`: 提取段落句子结构（消除重复）
  - `saveDraft(videoId)` / `loadDraft(videoId)` / `clearDraft(videoId)`: 动态 video_id 键
  - 事件委托 debounce 500ms → localStorage
  - 视频切换时保存当前草稿 → 加载新视频草稿 (`loadDraft`)
  - 保存成功后 `clearDraft` 删除键
**Refactor**: `gatherParagraphs()` 消除 saveDraft 与保存按钮中的重复循环。
**Result**: 全部 13+21=34 测试通过。
