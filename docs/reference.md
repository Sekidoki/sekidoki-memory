# 參考：工具、資料格式與安全限制

安裝與設定見 [README](../README.md)。

| 變數 | 說明 |
|---|---|
| `QDRANT_URL` | 預設 `http://127.0.0.1:6333`；僅允許 HTTP loopback，拒絕 redirect 與 proxy |
| `QDRANT_API_KEY` | 本機模式填在 `.env`；SSH 模式由啟動器簽發，只存在於程序環境 |
| `MEMORY_COLLECTION` | 預設 `sekidoki_memory_multilingual_v1` |
| `MEMORY_CLIENT` | 例如 codex、claude、antigravity；記錄寫入來源，並非身分認證 |
| `MEMORY_MODE` | 預設 `read_only`；要寫入才設 `read_write` |
| `FASTEMBED_CACHE_PATH` | 模型快取位置，啟動器預設為版本庫下的 `model-cache/` |

MCP 使用 Python SDK v2（`MCPServer`）。SDK 只把 `ToolError` 的訊息傳給客戶端，其他例外一律換成籠統的錯誤；新增工具時用 `server.py` 的 `@tool`，它會把 `MemoryToolError` 轉成 `ToolError`。

## 各工具

- `memory_info`：目前 Collection、模式、向量相容性。
- `memory_get`：依 UUID／uint64 ID 取回一筆記憶，包括 revision。
- `memory_search`：向量搜尋，加上單層 metadata 精確篩選。
- `memory_list`：分頁列出，使用 next_page_offset 繼續。
- `memory_stats`：精確計數。
- `memory_find_duplicates`：列出可能重複內容，供 Agent 判斷；不自動合併。可給文字，或給既有記憶的 `id`（結果排除自己）；每筆附 `score` 與 `identical_text`。
- `memory_add`：新增，檢查完全相同文字或 memory_key；若有相同記錄則回傳現有項目。若同範圍（scope／project）內有語意相近（cosine ≥ 0.88）的啟用中記憶，仍會新增，但回傳 `similar` 清單供檢視，不自動阻擋或合併。
- `memory_update`：透過 ID 與 expected_revision 更新文字或 metadata。若改動會讓同範圍內出現相同 memory_key 或相同文字（含已封存者），回傳衝突並指出既有記憶 ID；revision 衝突訊息會附上預期與目前 revision。
- `memory_archive`、`memory_restore`：可逆封存與恢復，預設搜尋不顯示已封存項目。
- `memory_delete`：永久刪除一個已封存項目。需 ID、目前 revision、精確字串 `DELETE <id>`，不支援大量刪除或刪除 Collection。

### 資料格式與並行保護

保留既有 Qdrant payload 的 `document` 與 `metadata`；新增獨立的 `_sekidoki` 欄位儲存 revision、狀態、時間及作者。舊資料可讀，未具有管理欄位的舊記錄視為 revision 0。只有第一次更新時才添加新版欄位，不執行全庫遷移。文字更改後在本地重新 embedding，只有 metadata 改變時保留既有向量。

條件更新使用 Qdrant 的 update_filter 與 update_only，檢查版本並在寫入後重新讀取。永久刪除必須同時符合特定 ID、revision 和 archived 狀態。若發生衝突，重新讀取並評估，不能直接重試。新版工具之間的並行保護依賴使用此介面；直接透過舊工具或 REST API 改寫 payload 可能繞過保護。新增去重不是跨程序的完整交易：無 memory_key 的同時新增仍可能重複；帶有穩定 memory_key 的新增使用確定性 UUID 和 insert_only。memory_key 建議保持穩定。

不強制全域分類或共同 AGENTS.md 預設政策，metadata 由個別 AI 自行決定。分開的 MEMORY_CLIENT 和 metadata 只作為管理資訊，不是資料存取隔離。每個 Qdrant JWT 的真實權限仍由伺服器決定，工具的 read_only 模式也不是防止程序自行使用 JWT 的安全邊界。

秘密偵測僅封鎖部分典型憑證格式，無法取代人類或 Agent 的敏感資訊判斷。永久刪除的歷史資料仍可能存在於快照、NAS 或回收筒直到相應保留期到期。

## 整合測試

會啟動兩個真實 MCP 程序做完整 CRUD，只能對拋棄式的 Qdrant 執行。腳本本身會拒絕其他 URL 與 Collection。
另開一個終端機，且暫時不要在 `.env` 設定 `SEKIDOKI_SSH_HOST`（腳本不經啟動器，直接讀環境變數）。

```bash
export QDRANT_API_KEY=integration-test-only-key QDRANT_PORT=16333
export QDRANT_URL=http://127.0.0.1:16333 MEMORY_COLLECTION=sekidoki_memory_v2_test
docker compose -p sekidoki-memory-test -f deploy/compose.yaml up -d
uv run --no-sync python -m sekidoki_memory.init_collection
uv run --no-sync python tests/integration_crud.py     # 最後應輸出 MEMORY_V2_INTEGRATION_OK
docker compose -p sekidoki-memory-test -f deploy/compose.yaml down -v
```
