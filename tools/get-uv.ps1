param([string]$Version, [string]$Sha256, [string]$Target)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

New-Item -ItemType Directory -Force -Path $Target | Out-Null
$zip = Join-Path $Target "uv.zip"
$url = "https://github.com/astral-sh/uv/releases/download/$Version/uv-x86_64-pc-windows-msvc.zip"
Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
if ((Get-FileHash -Algorithm SHA256 $zip).Hash -ne $Sha256) {
  Remove-Item $zip
  throw "uv.zip: checksum mismatch"
}
Expand-Archive -Force -Path $zip -DestinationPath $Target
Remove-Item $zip
