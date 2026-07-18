Status: done

## What to build

配置读写 API。

- `GET /api/corpus/config`：返回全部 config 行的 JSON 对象 `{ key: value }`
- `PUT /api/corpus/config`：接收 `{ key: value }` JSON 对象，批量 UPSERT
- 支持所有 7 个配置 key：asr_model_size、asr_device、asr_language、llm_endpoint、llm_temperature、llm_prompt、video_storage_path
- 无效 key 返回 400

## Acceptance criteria

- [x] `GET /api/corpus/config` 返回完整配置对象，包含预置默认值
- [x] `PUT /api/corpus/config` 写入新值后，GET 确认落盘
- [x] 写入不存在的 key 返回 400
- [x] 重启服务后配置保持

## Blocked by

- 01-db-schema-fastapi-scaffold

## Comments

- **2026-06-13** — 自动开发完成。实现要点：在 main.py 新增 GET/PUT /api/corpus/config 两个端点，通过 VALID_CONFIG_KEYS 白名单校验，使用 database.py 新增的 get_db 函数获取连接，批量 UPSERT 使用 INSERT OR REPLACE。
