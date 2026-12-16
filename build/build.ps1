# Got It! - monta o aplicativo e o instalador no Windows.
# Rode pelo GERAR_INSTALADOR.bat (duplo clique). Precisa de internet só nesta etapa.
#
#   1. instala o "uv" (gerenciador de Python, versão fixa conferida por SHA-256), se ainda não houver;
#   2. cria um ambiente Python 3.12 isolado na pasta .venv (não mexe no resto do PC);
#   3. empacota o aplicativo com o PyInstaller e confere o pacote;
#   4. instala o Inno Setup, se preciso, e gera o instalador em dist\.

param([switch]$CI)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "ERRO: $text" -ForegroundColor Red; exit 1 }

Step "Verificando o uv (gerenciador de Python)"
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    # Versão fixa, conferida por SHA-256 antes de rodar (0.2.0, como no Prumo 1.17.0). Antes, o script de
    # instalação do site do uv era baixado e executado sem conferência, antes de qualquer outra verificação.
    $uvVersion = "0.11.32"
    $uvSha256 = "acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984"
    Write-Host "Instalando o uv $uvVersion..."
    $uvZip = Join-Path $env:TEMP "uv-$uvVersion-windows.zip"
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/download/$uvVersion/uv-x86_64-pc-windows-msvc.zip" -OutFile $uvZip
    if ((Get-FileHash $uvZip -Algorithm SHA256).Hash.ToLower() -ne $uvSha256) {
        Remove-Item $uvZip -ErrorAction SilentlyContinue
        Fail "O uv baixado não confere com a soma SHA-256 esperada."
    }
    $uvDir = Join-Path $env:USERPROFILE ".local\bin"
    New-Item -ItemType Directory -Force $uvDir | Out-Null
    Expand-Archive -Path $uvZip -DestinationPath $uvDir -Force
    Remove-Item $uvZip -ErrorAction SilentlyContinue
    $env:Path = "$uvDir;$env:Path"
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) { Fail "Não foi possível instalar o uv. Feche esta janela, abra de novo e tente outra vez." }
}
Write-Host (& uv --version)

Step "Preparando o ambiente Python 3.12"
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & uv venv .venv --python 3.12
    if ($LASTEXITCODE -ne 0) { Fail "Falha ao criar o ambiente Python." }
}
# Versões exatas, com a soma SHA-256 de cada arquivo (build\requirements.lock): a montagem de hoje e a de
# amanhã usam as mesmas bibliotecas, e um pacote trocado na origem é recusado.
& uv pip install --python .venv\Scripts\python.exe --require-hashes -r build\requirements.lock
if ($LASTEXITCODE -ne 0) { Fail "Falha ao instalar as bibliotecas (versão ou soma SHA-256 diferente do esperado)." }
$Py = Join-Path $Root ".venv\Scripts\python.exe"

Step "Empacotando o aplicativo"
& $Py -m PyInstaller build\GotIt.spec --noconfirm --clean --distpath dist --workpath build\work
if ($LASTEXITCODE -ne 0) { Fail "Falha no PyInstaller." }

Step "Conferindo o pacote"
$report = Join-Path $env:TEMP "gotit_selftest.json"
Remove-Item $report -ErrorAction SilentlyContinue
$p = Start-Process -FilePath "dist\GotIt\GotIt.exe" -ArgumentList "--self-test", "`"$report`"" -Wait -PassThru
if (Test-Path $report) { Get-Content $report | Write-Host }
if ($p.ExitCode -ne 0) { Fail "O pacote não passou na conferência (veja acima)." }

if ($CI) {
    # Para a conferência de espaço: o tamanho do pacote e os 60 maiores arquivos.
    $files = Get-ChildItem "dist\GotIt" -Recurse -File
    $total = ($files | Measure-Object Length -Sum).Sum
    Write-Host ("Pacote: {0:N1} MB em {1} arquivos" -f ($total / 1MB), $files.Count)
    $files | Sort-Object Length -Descending | Select-Object -First 60 |
        ForEach-Object { Write-Host ("{0,8:N1} MB  {1}" -f ($_.Length / 1MB), $_.FullName.Substring((Resolve-Path "dist\GotIt").Path.Length + 1)) }
    # Por pasta de primeiro nível dentro de _internal.
    $internal = (Resolve-Path "dist\GotIt\_internal").Path
    Get-ChildItem $internal -Directory | ForEach-Object {
        $sum = (Get-ChildItem $_.FullName -Recurse -File | Measure-Object Length -Sum).Sum
        [pscustomobject]@{ MB = [math]::Round($sum / 1MB, 1); Pasta = $_.Name }
    } | Sort-Object MB -Descending | Select-Object -First 25 | Format-Table -AutoSize | Out-String | Write-Host
}

Step "Gerando o instalador"
function Find-ISCC {
    $cands = @(
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    foreach ($c in $cands) { if (Test-Path $c) { return $c } }
    return $null
}
$iscc = Find-ISCC
if (-not $iscc) {
    if ($CI) { choco install innosetup -y --no-progress | Out-Null; $iscc = Find-ISCC }
    if (-not $iscc) {
        winget install --id JRSoftware.InnoSetup -e -s winget --silent --accept-package-agreements --accept-source-agreements
        $iscc = Find-ISCC
    }
    if (-not $iscc) { Fail "Instale o Inno Setup (jrsoftware.org/isdl.php) e rode este script de novo." }
}
& $iscc "build\GotIt.iss"
if ($LASTEXITCODE -ne 0) { Fail "Falha ao gerar o instalador." }

$out = Get-ChildItem "dist\GotIt_Setup_*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Write-Host ""
Write-Host "PRONTO! Instalador gerado:" -ForegroundColor Green
Write-Host "  $($out.FullName)" -ForegroundColor Green
if (-not $CI) { explorer.exe "/select,`"$($out.FullName)`"" }
