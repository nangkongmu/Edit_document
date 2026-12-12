# 문서 일관성 검사기 설치 파일 만들기 (7단계)
#     powershell -ExecutionPolicy Bypass -File installer\build.ps1
#
# 1) PyInstaller 로 dist\EditDocument\ 폴더(onedir, 콘솔 창 없음, Kiwi 모델 동봉)를 만든다.
# 2) 설치 확인: 화면 없이 샘플을 분석해 네트워크 시도 0 인지 본다 (자세한 검사는 pytest tests\test_security.py -k frozen).
# 3) dist\EditDocument-<버전>-win64.zip 을 만든다 (압축을 풀고 EditDocument.exe 실행).
# 4) Inno Setup(iscc.exe)이 있으면 dist\EditDocument-<버전>-setup.exe 도 만든다. 없으면 건너뛴다 (자동 설치하지 않음).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"

& $py -m PyInstaller installer\EditDocument.spec --noconfirm --distpath dist --workpath build\pyinstaller
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 빌드 실패" }

$exe = Join-Path $root "dist\EditDocument\EditDocument.exe"
$samples = Get-ChildItem "src\edit_document\samples\resume\sample_*.txt" | ForEach-Object { $_.FullName }
$check = & $exe --self-check @samples | Out-String
$result = $check | ConvertFrom-Json
if (-not $result.ok -or $result.network_attempts -ne 0 -or $result.contradictions -lt 1) { throw "설치 확인 실패: $check" }
Write-Host "설치 확인: 문서 $($result.documents)개 · 모순 $($result.contradictions)건 · 네트워크 시도 $($result.network_attempts)"
# BYOK(8단계) 설치 확인: SDK·인증서·keyring 이 실행 파일 안에서 동작하는지 (네트워크·키 없이)
$bcheck = & $exe --byok-check | Out-String
$bresult = $bcheck | ConvertFrom-Json
if (-not $bresult.ok -or $bresult.network_attempts -ne 0) { throw "BYOK 설치 확인 실패: $bcheck" }
Write-Host "BYOK 확인: SDK $($bresult.sdk) · 인증서 $($bresult.ca_certs)개 · keyring $($bresult.keyring) · 네트워크 시도 $($bresult.network_attempts)"

$ver = (& $py -c "import sys; sys.path.insert(0, 'src'); import edit_document; print(edit_document.__version__)").Trim()
$zip = Join-Path $root "dist\EditDocument-$ver-win64.zip"
if (Test-Path $zip) { Remove-Item $zip -Confirm:$false }
Compress-Archive -Path "dist\EditDocument" -DestinationPath $zip
Write-Host "압축 파일: $zip"

$iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if (-not $iscc) {
    foreach ($p in @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
                     "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
        if (Test-Path $p) { $iscc = Get-Item $p; break }
    }
}
if ($iscc) {
    & $iscc.Source "/DAppVersion=$ver" installer\EditDocument.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup 실패" }
} else {
    Write-Host "Inno Setup 이 없어 setup.exe 는 만들지 않았습니다 (zip 은 그대로 배포할 수 있습니다)."
}
