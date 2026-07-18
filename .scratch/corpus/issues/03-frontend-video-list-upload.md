Status: done

## What to build

前端侧边栏视频列表 + 上传按钮。

- 调用 `GET /api/corpus/videos` 填充列表（按 uploaded_at 倒序）
- 每条视频项显示：状态圆点（done=绿光晕 / processing=橙脉冲 / pending=灰 / failed=红光晕）、文件名、段落数或状态文字
- `pending` 视频显示 ▶ 开始转录 + 🗑 删除按钮
- `processing` 视频显示进度条（shimmer 动画）+ 百分比 + ⏹ 停止按钮
- `done` 视频显示 🗑 删除按钮
- `failed` 视频显示 ▶ 重新开始 + 🗑 删除按钮 + error_message
- 点击视频项高亮选中（active 样式）
- 底部 `+ 上传视频` 虚线按钮，触发 `POST /api/corpus/upload` 并更新列表
- 按钮用 `event.stopPropagation()` 防止触发父级点击

此切片只需按钮视觉和事件绑定——按钮调用的 API 在后继切片实现。

## Acceptance criteria

- [x] 页面加载时视频列表正确渲染，状态圆点颜色正确
- [x] 上传按钮触发文件选择 → 上传 → 列表自动刷新
- [x] 点击视频项切换高亮状态
- [x] processing 视频显示进度条动画
- [x] 各状态的操作按钮正确显示

## Blocked by

- 02-video-upload-api

## Comments

- **2026-06-13** — 自动开发完成。实现要点：新增 `GET /api/corpus/videos` API 端点（按 uploaded_at 倒序，含 para_count）；corpus.html 工作台侧边栏视频列表改为 JS 动态渲染（fetch API + DOM 构建），含 shimmer 进度条动画；上传按钮联动隐藏 file input 触发 POST /api/corpus/upload 上传后自动刷新列表；操作按钮使用 event.stopPropagation() 防冒泡。
