Status: done

## What to build

前端侧边栏"模型设置"面板 + 提示词编辑器。

设置面板（可折叠，点击标题栏展开/收起）：
- **Whisper 卡**：模型等级 `<select>`、推理设备 `<select>`、语言 `<select>`
- **LLM 卡**：Ollama 端点 `<input>`、Temperature `<input type="range">`（0.0–2.0，联动显示当前值，默认 0.0）、提示词文本预览（3 行截断）+ `[编辑]` 按钮

提示词编辑器模态框：
- 弹出大文本框，显示完整 prompt
- 支持编辑、保存（写入 `PUT /api/corpus/config`）、取消
- 保存后同步更新预览区和 sidebar 显示
- 默认 prompt 文本见 PRD §4.2.1

页面加载时从 `GET /api/corpus/config` 恢复所有设置值。修改任何控件时自动保存到后端。

## Acceptance criteria

- [x] 设置面板可折叠/展开
- [x] 所有下拉和输入控件正确绑定 config 值
- [x] Temperature 滑块拖动时数值实时更新
- [x] 点击 `[编辑]` 弹出模态框，显示完整 prompt
- [x] 保存 prompt 后调用 PUT config API，预览区同步更新
- [x] 刷新页面后所有设置值保持不变

## Blocked by

- 04-config-crud-api

## Comments

2026-06-13:
- TDD 红-绿-重构循环完成。测试文件：test/test_05_settings_panel.py（26 个测试全部通过）
- 为所有设置控件添加了 id 和 data-config-key 属性，绑定到 config API 的键名
- 实现了 loadConfig() 函数：页面加载时从 GET /api/corpus/config 恢复所有设置值，API 不可用时回退到 localStorage
- 实现了 autoSaveConfig() 函数：任何控件变化时自动调用 PUT /api/corpus/config 保存到后端
- 提示词编辑器模态框保存时调用 PUT /api/corpus/config 持久化 llm_prompt
- Temperature 滑块默认值 0.0，拖动时实时联动显示数值标签
