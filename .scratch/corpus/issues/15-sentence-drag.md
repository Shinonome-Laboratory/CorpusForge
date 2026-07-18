Status: done

## What to build

句子拖拽移动：在相邻段落卡片之间移动句子条目。

拖拽规则：
- 使用 HTML Drag and Drop API（`draggable="true"`、`dragstart`、`dragover`、`drop`）
- **仅相邻段落**可拖入（相邻 = paragraph_index 差值 ≤ 1）
- 拖入目标段落的**首部或尾部**（由 drop 位置决定：靠近卡片上半 = 首部，下半 = 尾部）
- 拖拽时源卡片和目标卡片显示视觉反馈（半透明源、目标高亮边框）
- 句子全部拖走后，空段落卡片自动消失
- 拖拽结束后更新卡片内句子顺序和时间信息

前端状态管理：
- 维护内存中的段落-句子结构（从 detail API 初始化）
- 拖拽操作先修改内存结构，不立即调 API（保存由下一切片负责）

## Acceptance criteria

- [x] 句子条目可拖拽，拖拽手柄可见
- [x] 拖到相邻段落首部或尾部，句子正确移动
- [x] 非相邻段落不接受 drop
- [x] 段落内所有句子拖走后卡片消失
- [x] 同一段落内不允许拖拽排序

## Blocked by

- 13-frontend-paragraph-cards

## Comments

2026-06-13 — TDD 红-绿-重构完成。16 个测试全部通过，无回归。实现在 `corpus.html` 中，包括：
- `renderParagraphCard`：句子条目 `draggable="true"` + `dragstart`/`dragend` 事件
- `paragraph-list` 事件委托：`dragover`（相邻检查 + 上半/下半位置）、`drop`（内存状态修改）、`dragleave`
- `refreshParagraphCards`：从 `workbenchDetailCache` 重渲染，自动跳过空段落
- `updateParagraphTimes`：根据句子重算 start_time/end_time
- CSS：`.drag-over`（高亮边框）、`.dragging`（半透明）、`.dragging-source`（源条目减淡）
