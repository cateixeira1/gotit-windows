# Empacota o Got It! (pasta dist\GotIt, do PyInstaller) em MSIX para a Microsoft Store. 1.0.0, igual ao Prumo PDF.
#
#   .\build\msix.ps1                       pacote de TESTE: identidade provisória, assinado com certificado
#                                          autoassinado (instala só em computador que confie no .cer gerado)
#   .\build\msix.ps1 -IdentityName "..." -Publisher "CN=..." -PublisherDisplayName "..." -Store
#                                          pacote para a Microsoft Store, com os valores do Partner Center
#                                          (Gerenciamento de produto > Identidade do produto), SEM assinatura:
#                                          a Microsoft assina ao aceitar o envio
param(
    [string]$IdentityName = "GotIt.Teste",
    [string]$Publisher = "CN=Got It Teste",
    [string]$PublisherDisplayName = "Got It! (teste)",
    [string]$DisplayName = "Got It!",
    [switch]$Store,
    [string]$OutDir = "dist\msix"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
function Fail($m) { Write-Host "ERRO: $m" -ForegroundColor Red; exit 1 }

if (-not (Test-Path "dist\GotIt\GotIt.exe")) { Fail "Rode antes o build\build.ps1 (falta dist\GotIt)." }

# versão: 1.0.0 (do instalador) -> 1.0.0.0 (o MSIX exige quatro partes; a Store pede a última em 0)
$iss = Get-Content "build\GotIt.iss" -Raw
if ($iss -notmatch '#define AppVersion "(\d+)\.(\d+)\.(\d+)"') { Fail "Não achei a versão em build\GotIt.iss." }
$Version = "$($Matches[1]).$($Matches[2]).$($Matches[3]).0"

# ferramentas do Windows SDK
$kits = "${env:ProgramFiles(x86)}\Windows Kits\10\bin"
$bin = Get-ChildItem $kits -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^10\.' } |
    Sort-Object { [version]$_.Name } -Descending | Where-Object { Test-Path "$($_.FullName)\x64\makeappx.exe" } | Select-Object -First 1
if (-not $bin) { Fail "makeappx.exe não encontrado (instale o Windows SDK)." }
$makeappx = "$($bin.FullName)\x64\makeappx.exe"
$signtool = "$($bin.FullName)\x64\signtool.exe"
Write-Host "Windows SDK: $($bin.Name)"

# pasta do pacote: o app + manifesto + logos
$stage = Join-Path $Root "build\work\msix_stage"
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $stage | Out-Null
Copy-Item -Recurse -Force "dist\GotIt\*" $stage
# Um arquivo chamado [Content_Types].xml no conteúdo colide com o do próprio pacote (MSIX é um ZIP no formato OPC) e o
# makeappx recusa o pacote (0x8007007b). O python-docx traz um assim na pasta de onde o default.docx foi montado;
# em uso ele só lê o default.docx, então essa pasta fica fora do pacote.
Remove-Item -Recurse -Force "$stage\_internal\docx\templates\default-docx-template" -ErrorAction SilentlyContinue
$opc = Get-ChildItem $stage -Recurse -File -Filter "[[]Content_Types[]].xml" -ErrorAction SilentlyContinue
if ($opc) { Fail "Arquivo com nome reservado do pacote: $($opc[0].FullName)" }
New-Item -ItemType Directory -Force -Path "$stage\Assets" | Out-Null

$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
& $py "build\msix_assets.py" "assets\icon-256.png" "$stage\Assets"
if ($LASTEXITCODE -ne 0) { Fail "Falha ao gerar os logos." }

function Esc($s) { [System.Security.SecurityElement]::Escape($s) }
$xml = Get-Content "build\msix\AppxManifest.template.xml" -Raw -Encoding UTF8
$xml = $xml.Replace("@IDENTITY_NAME@", (Esc $IdentityName)).Replace("@PUBLISHER@", (Esc $Publisher)).
    Replace("@VERSION@", $Version).Replace("@DISPLAY_NAME@", (Esc $DisplayName)).
    Replace("@PUBLISHER_DISPLAY_NAME@", (Esc $PublisherDisplayName))
[System.IO.File]::WriteAllText("$stage\AppxManifest.xml", $xml, (New-Object System.Text.UTF8Encoding($false)))

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$name = if ($Store) { "GotIt_$Version`_Store_sem_assinatura.msix" } else { "GotIt_$Version`_teste.msix" }
$msix = Join-Path $OutDir $name
Remove-Item $msix -ErrorAction SilentlyContinue
& $makeappx pack /d $stage /p $msix /o
if ($LASTEXITCODE -ne 0) { Fail "makeappx falhou." }

if (-not $Store) {
    $cert = New-SelfSignedCertificate -Type Custom -Subject $Publisher -KeyUsage DigitalSignature `
        -FriendlyName "Got It! (teste)" -CertStoreLocation "Cert:\CurrentUser\My" `
        -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
    $pwd = ConvertTo-SecureString -String ([guid]::NewGuid().ToString()) -Force -AsPlainText
    $pfx = Join-Path $OutDir "teste.pfx"
    Export-PfxCertificate -Cert $cert -FilePath $pfx -Password $pwd | Out-Null
    Export-Certificate -Cert $cert -FilePath (Join-Path $OutDir "GotIt_teste.cer") | Out-Null
    $plain = [System.Net.NetworkCredential]::new("", $pwd).Password
    & $signtool sign /fd SHA256 /f $pfx /p $plain $msix
    if ($LASTEXITCODE -ne 0) { Fail "signtool falhou." }
    Remove-Item $pfx -Force
    Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)" -Force
}

Write-Host ""
Write-Host "PRONTO: $msix" -ForegroundColor Green
Write-Host ("Tamanho: {0:N0} MB" -f ((Get-Item $msix).Length / 1MB))
