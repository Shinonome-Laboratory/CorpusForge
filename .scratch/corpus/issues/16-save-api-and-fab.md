Status: done

## What to build

保存 API `PUT /api/corpus/save/{video_id}` + 前端保存 FAB 按钮。

后端：
- 接收全量结构：`[{ paragraph_index, sentences: [{ id, text }] }]`
- 事务内操作：DELETE 旧 `corpus_paragraphs` 和 `asr_sentences`` → 按提交结构重新 INSERT（重新计算 text/start_time/end_time 派生字段写入 corpus_paragraphs）→ 跳过空段落
- 返回 `200` + 新生成的段落/句子 ID 映射

前端 FAB：
- 右下悬浮绿色按钮（`● 保存同步`）
- 点击后收集所有段落卡片数据 → 组装为全量 JSON → 调用 PUT API
- 成功 → Toast「✓ 已保存 N 个段落」→ 清除 localStorage 草稿
- 失败 → Toast 错误信息
- FAB 仅在「工作台」页面可见（切换看板时隐藏）

## Acceptance criteria

- [x] 修改句子文本 + 拖拽移动句子 → 点击保存 → API 返回 200
- [x] 刷新页面后文本修改和句子归属均保持
- [x] 空段落不会被写入数据库
- [x] 保存成功后 localStorage 草稿被清除
- [x] 并发保存请求不会造成数据不一致（事务保护）
- [x] 切换到数据库看板页面时 FAB 隐藏

## Blocked by

- 14-text-edit-and-draft
- 15-sentence-drag

## Comments

2026-06-13: TDD 红-绿-重构完成。14 个测试全部通过。后端端点 `PUT /api/corpus/save/{video_id}` 使用 SQLite 事务确保原子性（DELETE+INSERT），跳过空段落，返回新 ID 映射。前端 `gatherParagraphs` 扩展为包含 start_time/end_time，`loadDraft` 改为使用 paragraph_index 查找卡片。保存按钮实际调用 API 并处理成功/错误情况。
