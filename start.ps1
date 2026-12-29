$ErrorActionPreference = "Continue"

$ProjectRoot = $PSScriptRoot
if (-not $ProjectRoot) {
    $ProjectRoot = (Get-Location).Path
}

Push-Location -Path $ProjectRoot
try {
    # 1. Warn if Ollama is not running (do not install or start it automatically)
    $ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
    if (-not $ollamaCmd) {
        Write-Warning "Ollama command not found on PATH. The AI supplier will fall back to scripted lines unless Ollama is installed and running."
    } else {
        try {
            & ollama ps 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Ollama does not appear to be running. Start Ollama (or run 'ollama serve') before placing calls so the local AI supplier responds."
            }
        } catch {
            Write-Warning "Could not check Ollama status via 'ollama ps'. Verify Ollama is running for the local AI supplier."
        }
    }

    # 2. Build the React page only if app/static/index.html is missing (never installs packages)
    $indexPath = Join-Path -Path $ProjectRoot -ChildPath "app\static\index.html"
    if (-not (Test-Path -Path $indexPath -PathType Leaf)) {
        Write-Host "app/static/index.html is missing. Running: npm --prefix web run build"
        & npm --prefix web run build
        if ($LASTEXITCODE -ne 0) {
            Write-Error "Failed to build the frontend. If dependencies are not installed yet, run 'npm --prefix web install' manually and try again."
            exit $LASTEXITCODE
        }
    }

    # 3. Default PORT to 8000
    if (-not $env:PORT -or [string]::IsNullOrWhiteSpace($env:PORT)) {
        $env:PORT = "8000"
    }
    $port = $env:PORT.Trim()

    # 4. Print local URL and tunnel/preflight reminders before starting the server
    Write-Host ""
    Write-Host "Closing Check local URL: http://127.0.0.1:$port"
    Write-Host "In a second terminal, start a public HTTPS tunnel:"
    Write-Host "  cloudflared tunnel --url http://localhost:$port"
    Write-Host "  (or: ngrok http $port)"
    Write-Host "Then put the https:// tunnel address in .env as PUBLIC_URL (with your Twilio keys),"
    Write-Host "restart this script, and in the second terminal run:"
    Write-Host "  python connect_twilio.py --apply"
    Write-Host "  python preflight.py --call-ready"
    Write-Host "No Twilio account yet? python simulate_call.py --script tests the phone path."
    Write-Host ""

    # 5. Start the FastAPI server
    & python run.py
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
