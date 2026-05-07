# install.ps1 — Zotero MCP one-click installer
# Run from PowerShell: Right-click → "Run with PowerShell"
# Or: powershell -ExecutionPolicy Bypass -File install.ps1

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$PackageDir  = $PSScriptRoot                          # folder containing this script
$ConfigPath  = "$env:APPDATA\Claude\claude_desktop_config.json"

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Zotero MCP Installer" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# ── 1. Find Python ────────────────────────────────────────────────────────────
Write-Host "[1/3] Locating Python..." -ForegroundColor Yellow

$PythonCmd = $null
foreach ($cmd in @("python", "python3", "py")) {
    try {
        $ver = & $cmd --version 2>&1
        if ($ver -match "Python 3\.(\d+)" -and [int]$Matches[1] -ge 10) {
            $PythonCmd = $cmd
            Write-Host "      Found: $ver  ($cmd)" -ForegroundColor Green
            break
        }
    } catch { }
}

if (-not $PythonCmd) {
    Write-Host "ERROR: Python 3.10+ not found on PATH." -ForegroundColor Red
    Write-Host "       Install Python from https://www.python.org/downloads/ and re-run."
    Read-Host "Press Enter to exit"
    exit 1
}

# Resolve full Python path (needed for config)
$PythonPath = (Get-Command $PythonCmd).Source
Write-Host "      Path   : $PythonPath" -ForegroundColor DarkGray

# ── 2. pip install ────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "[2/3] Installing zotero-mcp package..." -ForegroundColor Yellow

& $PythonCmd -m pip install -e $PackageDir --quiet
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: pip install failed (exit $LASTEXITCODE)." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}
Write-Host "      Package installed OK" -ForegroundColor Green

# Verify the console script is findable
$ZoteroMcpScript = $null
try {
    $ZoteroMcpScript = (Get-Command "zotero-mcp" -ErrorAction Stop).Source
    Write-Host "      Script : $ZoteroMcpScript" -ForegroundColor DarkGray
} catch {
    # Fall back to python -m invocation if the script isn't on PATH
    Write-Host "      (zotero-mcp not on PATH — will use 'python -m zotero_mcp.server')" -ForegroundColor DarkYellow
}

# ── 3. Update claude_desktop_config.json ─────────────────────────────────────
Write-Host ""
Write-Host "[3/3] Updating Claude Desktop config..." -ForegroundColor Yellow

if (-not (Test-Path $ConfigPath)) {
    Write-Host "      Config not found — creating new file at:" -ForegroundColor DarkYellow
    Write-Host "      $ConfigPath" -ForegroundColor DarkGray
    New-Item -ItemType File -Path $ConfigPath -Force | Out-Null
    '{"mcpServers":{}}' | Set-Content $ConfigPath -Encoding UTF8
}

# Read existing config
$raw  = Get-Content $ConfigPath -Raw -Encoding UTF8
$cfg  = $raw | ConvertFrom-Json

# Ensure mcpServers key exists
if (-not (Get-Member -InputObject $cfg -Name "mcpServers" -MemberType NoteProperty)) {
    $cfg | Add-Member -MemberType NoteProperty -Name "mcpServers" -Value ([PSCustomObject]@{})
}

# Build the new server entry
if ($ZoteroMcpScript) {
    $serverEntry = [PSCustomObject]@{
        command = $ZoteroMcpScript
        args    = @("--transport", "stdio")
        env     = [PSCustomObject]@{
            ZOTERO_API_KEY  = ""
            ZOTERO_USER_ID  = ""
        }
    }
} else {
    $serverEntry = [PSCustomObject]@{
        command = $PythonPath
        args    = @("-m", "zotero_mcp.server", "--transport", "stdio")
        env     = [PSCustomObject]@{
            ZOTERO_API_KEY  = ""
            ZOTERO_USER_ID  = ""
        }
    }
}

# Add or replace "zotero" entry
if (Get-Member -InputObject $cfg.mcpServers -Name "zotero" -MemberType NoteProperty) {
    $cfg.mcpServers.zotero = $serverEntry
    Write-Host "      Updated existing 'zotero' entry" -ForegroundColor Green
} else {
    $cfg.mcpServers | Add-Member -MemberType NoteProperty -Name "zotero" -Value $serverEntry
    Write-Host "      Added new 'zotero' entry" -ForegroundColor Green
}

# Write back with nice formatting
$cfg | ConvertTo-Json -Depth 10 | Set-Content $ConfigPath -Encoding UTF8
Write-Host "      Saved   : $ConfigPath" -ForegroundColor DarkGray

# ── Done ──────────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Installation complete!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Next steps:" -ForegroundColor White
Write-Host "  1. Open Zotero and go to Edit → Preferences → Advanced → API"
Write-Host "     to generate a local API key."
Write-Host "  2. Edit the config and paste the key into ZOTERO_API_KEY:"
Write-Host "     $ConfigPath"
Write-Host "  3. Restart Claude Desktop — the 'zotero' MCP server will appear."
Write-Host ""
Write-Host "  (Zotero must be running whenever you use the MCP tools.)"
Write-Host ""
Read-Host "Press Enter to close"
