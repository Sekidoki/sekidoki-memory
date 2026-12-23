function Start-SekidokiMemory {
    $listeners = Get-NetTCPConnection `
        -LocalPort 6333 `
        -State Listen `
        -ErrorAction SilentlyContinue

    if ($listeners) {
        foreach ($listener in $listeners) {
            if ((Get-Process -Id $listener.OwningProcess).ProcessName -ne "ssh") {
                throw "Port 6333 is occupied by another application."
            }
        }
    } else {
        Start-Process -FilePath "C:\Program Files\Git\usr\bin\ssh.exe" `
            -ArgumentList @(
                "-NT",
                "-o", "BatchMode=yes",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "-L", "127.0.0.1:6333:127.0.0.1:6333",
                "vultr"
            ) `
            -WindowStyle Hidden

        Start-Sleep -Seconds 3
    }

    Remove-Item Env:QDRANT_API_KEY -ErrorAction SilentlyContinue

    $token = & "C:\Program Files\Git\usr\bin\ssh.exe" -o BatchMode=yes vultr `
        "python3 /srv/ai-memory/issue-memory-token.py"

    if ($LASTEXITCODE -ne 0 -or
        $token -isnot [string] -or
        $token -notmatch '^[\w-]+\.[\w-]+\.[\w-]+$') {
        throw "Failed to obtain Qdrant token."
    }

    $env:QDRANT_API_KEY = $token.Trim()

    try {
        Invoke-RestMethod `
            -Uri "http://127.0.0.1:6333/collections/sekidoki_memory_multilingual_v1" `
            -Headers @{"api-key" = $env:QDRANT_API_KEY} `
            -TimeoutSec 5 | Out-Null

        Write-Host "Sekidoki Memory Connected" -ForegroundColor Green
    } catch {
        Remove-Item Env:QDRANT_API_KEY -ErrorAction SilentlyContinue
        throw
    }
}

