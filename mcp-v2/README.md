# Sekidoki Memory MCP v2（0.2.0，測試版）

Codex、Claude Code 與 Google Antigravity 各自使用獨立設定；本專案只提供共用 Qdrant 記憶操作介面。不會修改任何 AI 的原生配置、不會部署 VPS 模型、不會重新建立 Collection。

## 安裝（Windows PowerShell 7）

將 ZIP 解壓縮至獨立的 `%LOCALAPPDATA%\SekidokiMemory\mcp-v2`，不覆蓋原有 `memory.ps1` 或 `Start-SekidokiMemory.ps1`。在解壓後包含 `pyproject.toml` 的目錄執行：

```powershell
Set-Location "$env:LOCALAPPDATA\SekidokiMemory\mcp-v2"
uv sync --python 3.12
uv run --no-sync python -m unittest discover -s tests -v
```

此 ZIP 未附第三方套件、模型權重或憑證，也未預先產生 lockfile。首次安裝需要連線下載依賴；uv 會建立本地 `uv.lock`。日後保留該 lockfile，使用 `uv sync --locked` 重新建立相同依賴版本。MCP 使用 Python SDK v1（FastMCP），不混用不相容的 SDK v2。

## 在使用原有 SSH Tunnel 與 JWT 的工作階段做唯讀驗證

先按照既有方式啟動 `Start-SekidokiMemory`；在已載入 Qdrant JWT 且能連線至本機轉送連接埠的 PowerShell 執行：

```powershell
Test-Path Env:\QDRANT_API_KEY
Test-NetConnection 127.0.0.1 -Port 6333
$env:QDRANT_URL = "http://127.0.0.1:6333"
$env:MEMORY_COLLECTION = "sekidoki_memory_multilingual_v1"
$env:MEMORY_MODE = "read_only"
$env:MEMORY_CLIENT = "manual"
Set-Location "$env:LOCALAPPDATA\SekidokiMemory\mcp-v2"
uv run --no-sync python -m sekidoki_memory.probe
```

`Test-Path` 應為 True，TCP 測試應成功。probe 先檢查 Collection、指定向量名稱、384 維和 Cosine，再用本地 FastEmbed 做一次只讀搜尋；不輸出記憶內容或 JWT。初次 embedding 可能下載相容的本地模型；原有 FastEmbed cache 可由 `FASTEMBED_CACHE_PATH` 指定。預期輸出 `MEMORY_V2_PROBE_OK`。JWT 到期時，重新使用原本的啟動流程取得 Token。不要將 Token 值寫進 MCP 設定或貼給任何 AI。

## MCP 設定參數

| 變數 | 說明 |
|---|---|
| `QDRANT_URL` | 本地 SSH Tunnel，預設 `http://127.0.0.1:6333`；僅允許 HTTP loopback，拒絕 HTTP redirect 與 proxy |
| `QDRANT_API_KEY` | 既有 24 小時 JWT，從本機程序環境繼承，不包含在本專案 |
| `MEMORY_COLLECTION` | 固定 Collection，預設 `sekidoki_memory_multilingual_v1` |
| `MEMORY_CLIENT` | 例如 codex、claude、antigravity；自動記錄寫入來源，並非防冒用的身分認證 |
| `MEMORY_MODE` | 預設 `read_only`；隔離環境通過測試後，才明確切換 `read_write` |
| `FASTEMBED_CACHE_PATH` | 選填，已下載的 FastEmbed 模型快取 |

STDIO 命令：（請將 project 路徑換為實際位置）

```text
uv run --project C:\Users\Taiwania\AppData\Local\SekidokiMemory\mcp-v2 --no-sync sekidoki-memory-mcp
```

在各 AI 的原生 MCP 設定中分別建立新名稱 `sekidoki-memory-v2`，使用各自的 MEMORY_CLIENT 並繼承 JWT。舊名稱 `sekidoki-memory` 先保留，不必改動。若 AI 由 GUI 啟動，需確定該程序也繼承有效的 JWT 與 SSH Tunnel 環境。MCP server 輸出為 stdio 協定，不應直接從終端輸入交互命令；手動驗證請使用 probe。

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

## 驗收計畫

1. 用 Python 3.12 執行純本地單元測試。
2. 在正式 Collection 僅執行 read_only probe。舊 MCP 不修改也不移除。
3. 複製隔離的測試環境或建立專用測試 Collection，使用只授權測試資料庫的連線；再設定 read_write。
4. 測試新增、取得、語意搜尋、metadata 更新、revision 衝突、封存、恢復、單筆刪除，以及兩個 AI 的互操作。
5. 完成後才切換正式客戶端；不要使用直接 REST 或舊工具寫入來繞過新版 revision 保護。

本版本的純 Python 模擬 Qdrant 單元測試已執行，但尚未安裝 SDK / FastEmbed 或連線實際 Qdrant v1.20.4；須經上述真實整合測試才能視為正式部署完成。
