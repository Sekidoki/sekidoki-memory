# Sekidoki Memory MCP

讓 Claude Code、Codex、Google Antigravity 等 AI 客戶端共用同一份長期記憶的 MCP server。

- 記憶存在 [Qdrant](https://qdrant.tech/)；Embedding 由本機 FastEmbed 計算（多語言、384 維），不呼叫外部推論服務。
- 寫入有 revision 條件更新、重複檢查、可逆封存；永久刪除一次一筆且需明確確認。
- 各 AI 保留自己的指令與設定，共用的只有這個 MCP 介面與資料庫。

```text
AI 客戶端 ──stdio── sekidoki-memory（本機 FastEmbed） ── 127.0.0.1:6333 ── Qdrant
                                                        └ 本機 Docker，或 SSH Tunnel 到遠端伺服器
```

## 需求

- [uv](https://docs.astral.sh/uv/)（會自動取得 Python 3.12）
- Git
- 模式 A：Docker。模式 B：一台可用 SSH 金鑰登入的伺服器
- 首次搜尋會下載約 235 MB 的 Embedding 模型到 `model-cache/`

## 快速開始

```bash
git clone <repo-url> sekidoki-memory
cd sekidoki-memory
uv sync --locked
cp .env.example .env      # PowerShell：Copy-Item .env.example .env
```

### 模式 A：Qdrant 跑在本機

在 `.env` 填入 `QDRANT_API_KEY`（任意長亂數字串），然後：

```bash
docker compose --env-file .env -f deploy/compose.yaml up -d
uv run --no-sync sekidoki-memory init     # 建立 Collection（已存在則不動）
uv run --no-sync sekidoki-memory probe    # 看到 MEMORY_V2_PROBE_OK 即完成
```

### 模式 B：Qdrant 跑在遠端伺服器

1. 伺服器端依 [deploy/vps/README.md](deploy/vps/README.md) 安裝。
2. 用戶端 `~/.ssh/config` 設好主機別名，並先手動 `ssh <別名>` 一次以登錄 host key。
3. 在 `.env` 填 `SEKIDOKI_SSH_HOST=<別名>`，然後：

```bash
uv run --no-sync sekidoki-memory probe
```

啟動器會在需要時開啟 Tunnel，並於每次啟動簽發新的限時 JWT；憑證只存在於程序環境，不寫入任何設定檔。

## 接上 AI 客戶端

`<repo>` 換成版本庫的絕對路徑。`MEMORY_CLIENT` 用來記錄寫入來源；`MEMORY_MODE` 預設 `read_only`，要寫入才設 `read_write`。

**Claude Code**

```bash
claude mcp add --scope user sekidoki-memory-v2 -e MEMORY_CLIENT=claude -e MEMORY_MODE=read_write -- uv run --project <repo> --no-sync sekidoki-memory
```

**Codex**（`~/.codex/config.toml`）

```toml
[mcp_servers.sekidoki-memory-v2]
command = "uv"
args = ["run", "--project", "<repo>", "--no-sync", "sekidoki-memory"]
env = { MEMORY_CLIENT = "codex", MEMORY_MODE = "read_write" }
```

**Google Antigravity**（`~/.gemini/config/mcp_config.json`）

```json
{
  "mcpServers": {
    "sekidoki-memory-v2": {
      "command": "uv",
      "args": ["run", "--project", "<repo>", "--no-sync", "sekidoki-memory"],
      "env": { "MEMORY_CLIENT": "antigravity", "MEMORY_MODE": "read_write" }
    }
  }
}
```

改完設定需重啟客戶端。

## 指令與設定

| 指令 | 作用 |
|---|---|
| `sekidoki-memory` | 以 stdio 啟動 MCP server（預設） |
| `sekidoki-memory probe` | 唯讀檢查連線、Collection 相容性與搜尋 |
| `sekidoki-memory init` | Collection 不存在時建立；需要管理權限的金鑰（模式 A） |
| `sekidoki-memory tunnel` | 前景維持 SSH Tunnel，斷線自動重連 |

Windows 可用 `scripts/windows/Install-TunnelTask.ps1` 把 Tunnel 註冊為登入時啟動的排程（選用）。

設定變數見 [.env.example](.env.example)；工具清單、資料格式與安全限制見 [docs/reference.md](docs/reference.md)。

## 遷移到新電腦

1. `git clone`、`uv sync --locked`。
2. 重新建立 `.env`（不在版本庫內），模式 B 另需搬移或新增 SSH 金鑰。
3. 執行 `probe`，再依上節設定各 AI 客戶端。
4. `model-cache/` 可直接複製，省去重新下載。

記憶資料在 Qdrant，不在本機版本庫。搬移資料庫請用 Qdrant 快照，見 [deploy/vps/README.md](deploy/vps/README.md#還原)。

## 開發

```bash
uv run --no-sync python -m unittest discover -s tests -v   # 單元測試，不需 Qdrant
uv run --no-sync ruff check
```

整合測試 `tests/integration_crud.py` 會寫入資料，只接受隔離環境（`127.0.0.1:16333`、Collection `sekidoki_memory_v2_test`），執行方式見 [docs/reference.md](docs/reference.md#整合測試)。

## 疑難排解

| 現象 | 處理 |
|---|---|
| `set SEKIDOKI_SSH_HOST or QDRANT_API_KEY` | 尚未建立 `.env`，或兩者都空白 |
| `tunnel did not come up` / `failed to obtain Qdrant token` | 手動 `ssh <別名>` 確認金鑰登入與 host key |
| `Qdrant returned HTTP 401/403` | 金鑰錯誤或過期；模式 B 重啟客戶端即重新簽發（Token 效期 24 小時） |
| 第一次搜尋很久 | 正在下載模型；先跑一次 `probe` |
| 客戶端找不到 `uv` | `command` 改用 `uv` 的絕對路徑 |

Windows 內建 OpenSSH 在部分網路過濾軟體下會失敗，偵測到 Git for Windows 時會優先使用它的 `ssh.exe`。
