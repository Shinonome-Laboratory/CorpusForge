Status: done

## What to build

建立项目的技术骨架：SQLite 数据库建表、FastAPI 应用工厂、前端 HTML 壳子（Tailwind + I18N + 页面导航）。

Schema 层：
- `videos` 表（id, name, path, duration, file_size, status, error_message, uploaded_at）
- `config` 表（key, value），预置 7 条默认配置（asr_model_size / asr_device / asr_language / llm_endpoint / llm_temperature / llm_prompt / video_storage_path）
- `asr_sentences` 表（id, video_id, paragraph_id, sentence_index, start_time, end_time, text）——paragraph_id 可为 NULL
- `corpus_paragraphs` 表（id, video_id, paragraph_index, start_time, end_time, text）

前端壳子（corpus.html）：
- CDN Tailwind + 设计系统（accent indigo / surface slate）
- 字体：Inter / Noto Sans SC / Noto Sans JP / JetBrains Mono
- 顶部导航栏：品牌名「● 转写段落处理」+ 工作台/数据库看板 Tab + 语言切换下拉（zh/en/ja）
- 两个 `<div>` 页面容器，通过 Tab 切换显示/隐藏
- I18N 字典（zh/en/ja）和 `t()` 函数
- 全局样式：细滚动条、Toast 动画、状态圆点 CSS

## Acceptance criteria

- [ ] `python main.py` 启动 FastAPI 在 `http://localhost:8000`
- [ ] SQLite 数据库文件自动创建，4 张表结构正确
- [ ] 前端 HTML 在浏览器中加载，导航栏可见，Tab 切换不刷新页面
- [ ] I18N 字典覆盖 zh/en/ja 三种语言的导航文本
- [ ] config 表预置 7 条默认值

## Blocked by

None - can start immediately

## Comments

- **2026-06-13** — 自动开发完成。实现要点：创建 database.py（SQLite 建表+7条config预设+FK约束+WAL模式）和 main.py（FastAPI lifespan 初始化+corpus.html 静态服务），11 个测试全部通过。
