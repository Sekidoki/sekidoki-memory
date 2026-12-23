# 遠端伺服器部署（Qdrant 僅監聽 loopback）

伺服器只跑 Qdrant；Embedding 與 MCP 都在用戶端執行。不要把 6333 或 Dashboard 公開到網際網路。

本目錄的 `compose.yaml`、`issue-memory-token.py`、`backup-qdrant.py` 是 2026-12-23 從正式伺服器 `/srv/ai-memory` 複製的原檔。

## 安裝

需要 Docker（含 Compose）、Python 3.11 以上、SSH 金鑰登入。以下假設帳號可寫入 `/srv/ai-memory`。

1. 複製 `compose.yaml`、`issue-memory-token.py`、`backup-qdrant.py` 到伺服器的 `/srv/ai-memory/`。
2. 依 `.env.example` 建立 `/srv/ai-memory/.env` 並 `chmod 600`。
3. 建立資料目錄並啟動：

   ```bash
   cd /srv/ai-memory
   mkdir -p qdrant-data snapshots
   sudo docker compose up -d
   ```

4. 建立 Collection（在伺服器上執行一次，金鑰不會離開伺服器，也不會出現在指令歷史）：

   ```bash
   KEY=$(sed -n 's/^QDRANT_API_KEY=//p' .env)
   curl -fsS -X PUT http://127.0.0.1:6333/collections/sekidoki_memory_multilingual_v1 \
     -H @<(printf 'api-key: %s' "$KEY") -H 'Content-Type: application/json' \
     -d '{"vectors":{"fast-paraphrase-multilingual-minilm-l12-v2":{"size":384,"distance":"Cosine"}}}'
   unset KEY
   ```

5. 回到用戶端，在 `.env` 設定 `SEKIDOKI_SSH_HOST`，執行 `uv run --no-sync sekidoki-memory probe`。

`issue-memory-token.py` 簽發 24 小時、僅限 `sekidoki_memory_multilingual_v1` 讀寫的 JWT。若要改 Collection 名稱，腳本內的名稱與用戶端的 `MEMORY_COLLECTION` 必須一起改。

## 備份（選用）

`backup-qdrant.py` 建立完整快照、驗證 SHA-256，保留最近 7 份。它使用固定路徑 `/srv/ai-memory` 與 `/srv/backups/ai-memory/qdrant`（需先建立後者），以 systemd timer 或 cron 每日執行。若 `/var/lib/qdrant-backup-meta/image.json` 不存在，只會在 manifest 標示 Docker metadata 不可用。

異地備份（另一台主機以唯讀 SSH 拉取）的腳本不在本版本庫。

## 還原

1. 驗證備份目錄的 `SHA256SUMS`。
2. 在隔離的空白 Qdrant（版本與 manifest 一致）以 `--storage-snapshot <檔案>` 啟動。
3. 確認 Collection 為 `green`、筆數正確，再切換用戶端。

金鑰不在備份內，復原後需重新產生 `.env`。
