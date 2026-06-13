/**
 * corpus-api.js  —  01-corpus 项目数据库接口客户端
 * =====================================================
 *
 * 封装了所有 /api/corpus/* 端点的增删改查操作，统一错误处理。
 * 零依赖，浏览器 / Deno / Node 18+ 均可使用。
 *
 * 用法：
 *   // 同域（直接放在 corpus.html 的 <script> 里）
 *   const api = new CorpusAPI();
 *
 *   // 跨域调用
 *   const api = new CorpusAPI('http://127.0.0.1:8000');
 *
 *   // 视频列表
 *   const videos = await api.listVideos();
 *
 *   // 视频详情（含段落 → 句子嵌套）
 *   const detail = await api.getDetail(1);
 *
 *   // 任意 SQL
 *   const result = await api.sql("SELECT * FROM videos WHERE status='done'");
 *
 * 端点一览：
 *   ── 视频 ──
 *   listVideos()               GET  /api/corpus/videos
 *   getDetail(id)              GET  /api/corpus/detail/{id}
 *   uploadVideo(file)          POST /api/corpus/upload
 *   processVideo(id)           POST /api/corpus/process/{id}
 *   stopProcessing(id)         POST /api/corpus/stop/{id}
 *   reprocessVideo(id)         POST /api/corpus/reprocess/{id}
 *   deleteVideo(id)            DELETE /api/corpus/video/{id}
 *   getVideoFileUrl(id)        →    /api/corpus/video/{id}/file
 *   saveDetail(id, payload)    PUT  /api/corpus/save/{id}
 *
 *   ── 配置 ──
 *   getConfig()                GET  /api/corpus/config
 *   updateConfig(obj)          PUT  /api/corpus/config
 *
 *   ── 数据库 ──
 *   getSchema()                GET  /api/corpus/db-schema
 *   getTable(name, limit?, offset?) GET /api/corpus/db-table/{name}
 *   sql(statement)             POST /api/corpus/db-table/_sql
 *
 *   ── 其他 ──
 *   getOllamaModels()          GET  /api/corpus/ollama/models
 *   getSSEUrl()                →    /api/stream/logs/corpus
 *   getDBUrl()                 →    /corpus.db
 *
 * @version 1.0.0
 * @license MIT
 */

class CorpusAPI {
  /**
   * @param {string} [baseURL='']  API 服务器地址，默认空字符串表示同域
   * @param {object} [options]
   * @param {function} [options.onError]  全局错误回调 (status, body) => void
   */
  constructor(baseURL = '', options = {}) {
    this.baseURL = baseURL.replace(/\/+$/, '');
    this.onError = options.onError || null;
  }

  // ═══════════════════════════════════════════════════════════════
  // 内部工具
  // ═══════════════════════════════════════════════════════════════

  /** @param {string} path  例如 "/api/corpus/videos" */
  _url(path) { return this.baseURL + path; }

  async _request(path, { method = 'GET', body, headers = {} } = {}) {
    const opts = { method, headers };
    if (body != null) {
      if (body instanceof FormData) {
        opts.body = body; // fetch 自动设 Content-Type + boundary
      } else {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
    }
    const res = await fetch(this._url(path), opts);
    if (!res.ok) {
      let detail = '';
      try { const e = await res.json(); detail = e.detail || JSON.stringify(e); } catch (_) { detail = res.statusText; }
      const err = new Error(`[${res.status}] ${detail}`);
      err.status = res.status;
      err.body = detail;
      if (this.onError) this.onError(res.status, detail);
      throw err;
    }
    // 204 No Content
    if (res.status === 204) return null;
    // JSON
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) return res.json();
    // 其他（如 SSE、文件流）返回 Response 对象由调用方处理
    return res;
  }

  // ═══════════════════════════════════════════════════════════════
  // 视频
  // ═══════════════════════════════════════════════════════════════

  /**
   * 获取所有视频及其统计信息。
   * @returns {Promise<Array<{id, name, path, duration, file_size, status, error_message, uploaded_at, para_count, asr_count}>>}
   */
  listVideos() {
    return this._request('/api/corpus/videos');
  }

  /**
   * 获取视频详情（段落 → 句子嵌套数据）。
   * @param {number|string} videoId
   * @returns {Promise<{id, name, paragraphs: Array<{paragraph_index, start_time, end_time, text, sentences: Array}>}>}
   */
  getDetail(videoId) {
    return this._request(`/api/corpus/detail/${videoId}`);
  }

  /**
   * 上传 .mp4 视频文件。
   * @param {File|Blob} file  文件对象（来自 <input type="file"> 或 FormData）
   * @param {string} [filename]  文件名（Blob 无 name 时必填）
   * @returns {Promise<{video_id: number}>}
   */
  uploadVideo(file, filename) {
    const fd = new FormData();
    fd.append('file', file, filename || file.name || 'video.mp4');
    return this._request('/api/corpus/upload', { method: 'POST', body: fd });
  }

  /**
   * 将视频推入处理队列（FFmpeg → ASR → LLM 段落合并）。
   * @param {number|string} videoId
   * @returns {Promise<{status: string}>}
   */
  processVideo(videoId) {
    return this._request(`/api/corpus/process/${videoId}`, { method: 'POST' });
  }

  /**
   * 中止正在进行的处理任务。
   * @param {number|string} videoId
   * @returns {Promise<{status: string}>}
   */
  stopProcessing(videoId) {
    return this._request(`/api/corpus/stop/${videoId}`, { method: 'POST' });
  }

  /**
   * 清除已完成的处理数据并将视频重置为 pending，以便重新处理。
   * @param {number|string} videoId
   * @returns {Promise<{status: string}>}
   */
  reprocessVideo(videoId) {
    return this._request(`/api/corpus/reprocess/${videoId}`, { method: 'POST' });
  }

  /**
   * 删除视频及其关联的 ASR 句子、段落数据、磁盘文件。
   * @param {number|string} videoId
   * @returns {Promise<null>}  204 No Content
   */
  deleteVideo(videoId) {
    return this._request(`/api/corpus/video/${videoId}`, { method: 'DELETE' });
  }

  /**
   * 获取视频文件的播放 URL（支持 Range 请求，用于 <video> 播放器）。
   * @param {number|string} videoId
   * @returns {string}  URL 字符串，可直接用作 <video src="...">
   */
  getVideoFileUrl(videoId) {
    return this._url(`/api/corpus/video/${videoId}/file`);
  }

  /**
   * 保存编辑后的段落/句子结构。
   * @param {number|string} videoId
   * @param {object} payload  { paragraphs: [{ paragraph_index, start_time, end_time, text, sentences: [...] }] }
   * @returns {Promise<{status: string, paragraphs_saved: number}>}
   */
  saveDetail(videoId, payload) {
    return this._request(`/api/corpus/save/${videoId}`, { method: 'PUT', body: payload });
  }

  // ═══════════════════════════════════════════════════════════════
  // 配置
  // ═══════════════════════════════════════════════════════════════

  /**
   * 获取所有配置项。
   * @returns {Promise<Object<string, string>>}  例如 { asr_model_size: "large-v3", llm_model: "qwen3:0.5b", … }
   */
  getConfig() {
    return this._request('/api/corpus/config');
  }

  /**
   * 批量更新配置项（UPSERT）。
   * @param {Object<string, string>} kv  例如 { asr_language: "en", llm_temperature: "0.3" }
   * @returns {Promise<{status: string}>}
   */
  updateConfig(kv) {
    return this._request('/api/corpus/config', { method: 'PUT', body: kv });
  }

  // ═══════════════════════════════════════════════════════════════
  // 数据库
  // ═══════════════════════════════════════════════════════════════

  /**
   * 获取所有用户表的 schema。
   * @returns {Promise<Array<{name, columns: Array<{name, type, pk, nn}>, foreign_keys: Array}>>}
   */
  getSchema() {
    return this._request('/api/corpus/db-schema');
  }

  /**
   * 分页读取某个表的数据。
   * @param {string} tableName  "videos" | "asr_sentences" | "corpus_paragraphs" | "config"
   * @param {number} [limit=100]
   * @param {number} [offset=0]
   * @returns {Promise<{columns: string[], rows: any[][], total: number, limit: number, offset: number}>}
   */
  getTable(tableName, limit = 100, offset = 0) {
    const params = new URLSearchParams({ limit, offset });
    return this._request(`/api/corpus/db-table/${tableName}?${params}`);
  }

  /**
   * 执行任意 SQL 语句。
   *  SELECT → 返回 { type: "select", columns, rows, total }
   *  INSERT/UPDATE/DELETE → 返回 { type: "write", affected }
   * @param {string} statement  SQL 语句
   * @returns {Promise<{type: "select"|"write", columns?: string[], rows?: any[][], total?: number, affected?: number}>}
   *
   * @example
   *   // 查
   *   const { columns, rows } = await api.sql("SELECT text FROM asr_sentences WHERE video_id=1");
   *   // 删
   *   const { affected } = await api.sql("DELETE FROM config WHERE key='test'");
   */
  sql(statement) {
    return this._request('/api/corpus/db-table/_sql', { method: 'POST', body: { sql: statement } });
  }

  // ═══════════════════════════════════════════════════════════════
  // 工具
  // ═══════════════════════════════════════════════════════════════

  /**
   * 获取 Ollama 模型列表。
   * @returns {Promise<Array<{name: string}>>}
   */
  getOllamaModels() {
    return this._request('/api/corpus/ollama/models');
  }

  /**
   * 获取 SSE 实时日志流的 URL（用于 EventSource）。
   * @returns {string}
   */
  getSSEUrl() {
    return this._url('/api/stream/logs/corpus');
  }

  /**
   * 获取 SQLite 数据库文件的下载 URL（可用于 sql.js 直接读取）。
   * @returns {string}
   */
  getDBUrl() {
    return this._url('/corpus.db');
  }
}

// ── 同时支持浏览器 <script> 和 ES module ──
if (typeof module !== 'undefined' && module.exports) {
  module.exports = { CorpusAPI };
} else if (typeof window !== 'undefined') {
  window.CorpusAPI = CorpusAPI;
}
