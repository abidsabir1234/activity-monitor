# Creates a self-signed HTTPS certificate for this server (backend\certs\cert.pem + key.pem),
# valid for this computer's name, localhost and all of its IPv4 addresses.
# For a public domain, use a real certificate (e.g. Let's Encrypt via Caddy) instead.
param([string]$OutDir = (Join-Path $PSScriptRoot "certs"))
$ErrorActionPreference = "Stop"
$certDir = $OutDir
New-Item -ItemType Directory -Force $certDir | Out-Null

$openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
    foreach ($p in "C:\Program Files\Git\mingw64\bin\openssl.exe", "C:\Program Files\Git\usr\bin\openssl.exe") {
        if (Test-Path $p) { $openssl = $p; break }
    }
}
if (-not $openssl) { throw "OpenSSL not found. Install Git for Windows (includes OpenSSL) and try again." }

$hostName = $env:COMPUTERNAME
$ips = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "169.254*" } | Select-Object -ExpandProperty IPAddress
$san = @("DNS:$hostName", "DNS:localhost") + ($ips | ForEach-Object { "IP:$_" })
$sanText = $san -join ","

$env:MSYS2_ARG_CONV_EXCL = "*"          # stop Git's MSYS OpenSSL from rewriting "/CN=..." as a path
$ErrorActionPreference = "Continue"     # OpenSSL writes progress to stderr
& $openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 825 `
    -keyout (Join-Path $certDir "key.pem") -out (Join-Path $certDir "cert.pem") `
    -subj "/CN=$hostName" `
    -addext "subjectAltName=$sanText" `
    -addext "basicConstraints=critical,CA:FALSE" `
    -addext "keyUsage=critical,digitalSignature,keyEncipherment" `
    -addext "extendedKeyUsage=serverAuth" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { throw "OpenSSL failed to create the certificate." }
$ErrorActionPreference = "Stop"

Write-Host "Certificate created in $certDir"
Write-Host "Valid for: $sanText"
Write-Host ""
Write-Host "Next steps:"
Write-Host " 1. Restart run_server.bat - it will now use https://"
Write-Host " 2. Copy certs\cert.pem next to the agent on each PC, renamed to server_cert.pem"
Write-Host " 3. Register agents with https://<this-computer>:8000"
