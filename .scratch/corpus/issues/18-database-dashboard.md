Status: done

## What to build

数据库看板页面（页面二）。

顶部状态栏：
- SQLite 路径 + 统计摘要（视频数 / ASR 句子数 / 段落数）
- 从 `GET /api/corpus/videos` 统计

左侧视频选择器：
- 视频列表（文件名 + 句数/段数统计），点击选中高亮
- 选中后右侧加载对应视频的 ASR 和段落 JSON

右侧内容区（上下两栏）：
- 上半：ASR 句子 JSON — `contenteditable`，等宽字体，直接编辑
- 下半：段落 JSON — `contenteditable`，等宽字体，直接编辑
- 数据从 `GET /api/corpus/detail/{id}` 获取，格式化为 JSON 展示
- 底部「保存修改」按钮

导出功能：
- 导出下拉按钮（CSS `group-hover:block`），选项 JSON / CSV / XLSX
- 导出当前选中视频的 ASR 句子或段落数据

## Acceptance criteria

- [ ] 看板页面切换正常，工具栏显示统计摘要
- [ ] 选中视频后右侧 JSON 内容正确渲染
- [ ] JSON 内容可编辑、可保存
- [ ] 导出 JSON/CSV/XLSX 功能可用
- [ ] 切换回工作台页面数据不受影响

## Comments

- **2026-06-13** — 自动开发完成。实现要点：将 4 列文件浏览器重构为左侧视频选择器 + 右侧上下双层 JSON 编辑器的 2 面板看板布局，顶部状态栏展示 SQLite 路径与统计摘要，支持 API 调用与模拟数据降级，JS 实现视频列表加载/详情渲染/保存/导出(JSON/CSV/XLSX)全功能。

## Blocked by

- 01-db-schema-fastapi-scaffold
