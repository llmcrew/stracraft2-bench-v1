# Developer uses Pi's provider profile; only the legacy Commander needs a game API key.
param([switch]$Commander, [string]$KeyName = 'key2')

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
if ($Commander) {
    $store = Get-Content -Raw "$HOME\.omp\agent\opencode-go-keys.json" | ConvertFrom-Json
    $key = ($store.keys | Where-Object name -eq $KeyName).key
    if (-not $key) { throw "No OpenCode Go key named '$KeyName'." }
    $env:SC2_MODEL = 'deepseek-v4.1-flash'
    $env:SC2_API_BASE = 'https://opencode.ai/inference/go/v1'
    $env:SC2_API_KEY = $key
    cargo run --locked --manifest-path operator-ui/Cargo.toml -- --commander
} else {
    if (-not $env:SC2_PI_AUTH_DIR) { $env:SC2_PI_AUTH_DIR = "$HOME\.pi\agent" }
    cargo run --locked --manifest-path operator-ui/Cargo.toml
}
exit $LASTEXITCODE
