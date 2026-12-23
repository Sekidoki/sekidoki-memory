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

- [uv](https://docs.astral.sh/uv/)（會自動取得 Python 3.14）
- Git
- 模式 A：Docker。模式 B：一台可用 SSH 金鑰登入的伺服器
- 首次搜尋會下載約 235 MB 的 Embedding 模型到 `model-cache/`

| 平台 | 支援範圍 |
|---|---|
| Windows x64 | 登入排程腳本需要 PowerShell 7 |
| macOS | 僅 Apple Silicon，macOS 14 以上；Intel Mac 裝不起來（`onnxruntime` 沒有提供） |
| Linux x86_64／arm64 | glibc 2.28 以上；不支援 Alpine 等 musl 發行版；Tunnel 自動啟動需要 systemd |

## 快速開始

```bash
git clone https://github.com/Sekidoki/sekidoki-memory.git
cd sekidoki-memory
uv sync --locked
cp .env.example .env      # PowerShell：Copy-Item .env.example .env
```

### 模式 A：Qdrant 跑在本機

在 `.env` 填入 `QDRANT_API_KEY`（任意長亂數字串；macOS／Linux 另執行 `chmod 600 .env`），然後：

```bash
docker compose --env-file .env -f deploy/compose.yaml up -d
uv run --no-sync sekidoki-memory init     # 建立 Collection（已存在則不動）
uv run --no-sync sekidoki-memory probe    # 看到 MEMORY_V2_PROBE_OK 即完成
```

### 模式 B：Qdrant 跑在遠端伺服器

1. 伺服器端依 [deploy/vps/README.md](deploy/vps/README.md) 安裝。
2. 每台用戶端用自己的 SSH 金鑰（`ssh-keygen -t ed25519`），把公鑰加到伺服器帳號的 `~/.ssh/authorized_keys`。
3. 用戶端 `~/.ssh/config`（Windows 為 `%USERPROFILE%\.ssh\config`）設好主機別名，並先手動 `ssh <別名>` 一次以登錄 host key：

   ```text
   Host <別名>
     HostName <伺服器位址>
     User <帳號>
     IdentityFile ~/.ssh/id_ed25519
   ```

4. 在 `.env` 填 `SEKIDOKI_SSH_HOST=<別名>`，然後：

```bash
uv run --no-sync sekidoki-memory probe
```

啟動器會在需要時開啟 Tunnel，並於每次啟動簽發新的限時 JWT；憑證只存在於程序環境，不寫入任何設定檔。

## Tunnel 登入時自動啟動（模式 B，選用）

啟動器只在啟動當下開 Tunnel；中途斷線後，要重啟 AI 客戶端才會再開。下列背景服務會在斷線後自動重連。

### Windows

```powershell
.\scripts\windows\Install-TunnelTask.ps1          # -WhatIf 只預覽、-Force 覆蓋既有排程
Start-ScheduledTask SekidokiMemory-Tunnel         # 不想等下次登入就先啟動
Unregister-ScheduledTask SekidokiMemory-Tunnel    # 移除
```

### macOS／Linux

```bash
uv run --no-sync sekidoki-memory service install     # --dry-run 只印出設定檔、--force 覆蓋
uv run --no-sync sekidoki-memory service status
uv run --no-sync sekidoki-memory service uninstall
```

`install` 會立刻啟動服務。搬移版本庫或重建 `.venv` 後，要用 `install --force` 重裝。

| | macOS | Linux |
|---|---|---|
| 服務設定檔 | `~/Library/LaunchAgents/com.sekidoki.memory-tunnel.plist` | `~/.config/systemd/user/sekidoki-memory-tunnel.service` |
| 錯誤訊息 | `tunnel.log`、`tunnel.err.log` | `tunnel.log`、`journalctl --user -u sekidoki-memory-tunnel` |
| 金鑰有密語時 | `ssh-add --apple-use-keychain <金鑰>`，並在該主機設定加 `UseKeychain yes`、`AddKeysToAgent yes` | 背景服務不一定拿得到 ssh-agent；可改用此機專用、無密語的金鑰（能讀你帳號檔案的人就能使用它） |
| 沒有人登入時 | 服務不執行 | 要持續執行：`loginctl enable-linger` |

背景服務以非互動方式執行 `ssh`，無法當場輸入密語。

## 接上 AI 客戶端

`<repo>` 換成版本庫的絕對路徑（在 Windows 的 JSON／TOML 裡用 `/`，或把 `\` 寫成 `\\`）。`MEMORY_CLIENT` 用來記錄寫入來源；`MEMORY_MODE` 預設 `read_only`，要寫入才設 `read_write`。

macOS／Linux 的圖形介面程式通常讀不到 shell 的 `PATH`，設定檔的 `command` 請填 `command -v uv` 顯示的絕對路徑。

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
| `sekidoki-memory service install｜status｜uninstall` | macOS／Linux 的背景 Tunnel 服務（見上文） |

設定變數見 [.env.example](.env.example)；工具清單、資料格式與安全限制見 [docs/reference.md](docs/reference.md)。

## 更新版本

AI 客戶端直接執行版本庫裡的程式。`git pull` 之後、`uv sync` 完成之前啟動的客戶端可能起不來，所以更新前先關閉所有使用記憶 MCP 的客戶端。

### Windows

`.venv` 被任何程序佔用時，`uv sync` 會中途失敗並留下壞掉的環境（關閉程序後重跑即可修復）。

```powershell
Stop-ScheduledTask SekidokiMemory-Tunnel          # 有安裝排程才需要
# 關閉所有 AI 客戶端後，確認下一行沒有列出任何程序
Get-Process | Where-Object Path -like "$PWD\.venv\*"
git pull
uv sync --locked
uv run --no-sync sekidoki-memory probe
Start-ScheduledTask SekidokiMemory-Tunnel
```

### macOS／Linux

```bash
git pull
uv sync --locked
uv run --no-sync sekidoki-memory probe
uv run --no-sync sekidoki-memory service install --force    # 有安裝背景服務才需要
```

## 遷移到新電腦

1. `git clone`、`uv sync --locked`。
2. 重新建立 `.env`（不在版本庫內），模式 B 另需在新電腦建立 SSH 金鑰並登錄到伺服器。
3. 執行 `probe`，再依上節設定各 AI 客戶端；需要的話安裝 Tunnel 背景服務。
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
