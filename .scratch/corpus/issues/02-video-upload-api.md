Status: done

## What to build

视频上传 API `POST /api/corpus/upload`。

- 接收 `multipart/form-data`，保存 `.mp4` 到 `config.video_storage_path` 目录
- 使用 ffprobe 提取 duration（秒）和 file_size（字节）
- INSERT 到 `videos` 表（status='pending'，error_message=NULL）
- 不自动推入处理队列
- 返回 `202 Accepted` + `{ video_id }`

## Acceptance criteria

- [ ] `curl -F "file=@test.mp4" http://localhost:8000/api/corpus/upload` 返回 202
- [ ] videos 表新增一行，status='pending'，duration 和 file_size 不为空
- [ ] `.mp4` 文件存在于 video_storage_path 目录
- [ ] 同名文件使用唯一文件名避免覆盖

## Blocked by

- 01-db-schema-fastapi-scaffold

## Comments

- **2026-06-13** — 自动开发完成。实现要点：POST /api/corpus/upload 接收 multipart mp4，ffprobe 提取元数据，时间戳去重文件名，202 返回 video_id。
