# 매일 자정 — 수집 → 영향 분석 → 화면 생성 → 검증 → 배포 (#045).
#
# 작업 스케줄러가 이 파일을 부른다 (KIC-regwatch-midnight, 매일 00:05).
#
# **이 파일은 UTF-8 BOM 으로 저장해야 한다.** Windows PowerShell 5.1 은 BOM 없는 .ps1 을
# cp949 로 읽어 한글 리터럴이 깨진다 — 로그가 통째로 ???? 가 됐다(#045).
#
# **로그는 이 스크립트가 직접 쓴다.** /TR 문자열에 `>>` 를 넣으면 스케줄러가 리디렉션을
# 셸 없이 넘겨 기록이 남지 않는다. 매일 도는 작업에서 기록 없는 실패는 조용한 실패다(#037).
#
# **네이티브 명령에 `2>&1` + ErrorActionPreference='Stop' 을 함께 쓰지 않는다.**
# PS 5.1 은 stderr 한 줄 한 줄을 ErrorRecord 로 감싸고, Stop 이면 그게 종료 오류가 된다.
# vercel 은 진행 상황을 stderr 로 찍어서, 배포가 성공해도 스크립트가 죽었다(#045).
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONUTF8 = "1"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

$log = Join-Path (Get-Location) "analysis\watch.stdout.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null

function Write-Log([string]$text) {
  $line = "[{0:yyyy-MM-dd HH:mm:ss}] {1}" -f (Get-Date), $text
  Add-Content -Path $log -Value $line -Encoding utf8
  Write-Output $line
}

function Step([string]$name, [scriptblock]$body) {
  $t0 = Get-Date
  Write-Log "시작 $name"
  $code = 0
  try {
    # 네이티브 명령은 stderr 를 오류로 올리지 않게 Continue 로 두고 종료 코드로만 판단한다
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $out = & $body 2>&1
    $code = if ($LASTEXITCODE -ne $null) { $LASTEXITCODE } else { 0 }
    $ErrorActionPreference = $prev
    foreach ($line in $out) { Add-Content -Path $log -Value "    $line" -Encoding utf8 }
  } catch {
    # **예외도 반드시 남긴다.** 전에는 여기서 조용히 죽어 로그에 아무것도 없었다.
    Add-Content -Path $log -Value "    예외: $($_.Exception.Message)" -Encoding utf8
    $code = 1
  }
  $sec = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
  if ($code -ne 0) { Write-Log "실패 $name (종료 $code, ${sec}초)"; Write-Log "──────── 끝 (실패)"; exit $code }
  Write-Log "완료 $name (${sec}초)"
}

Write-Log "──────── 자정 실행 시작"
Step "1 수집·영향 분석"  { python scripts/watch.py }
Step "2 화면 데이터 생성" { python scripts/build_app.py }
Step "3 화면 로직 검증"   { node tests/regwatch.mjs }
Step "4 운영 배포"        { npx.cmd --yes vercel deploy --prod --yes --archive=tgz }
Write-Log "──────── 끝 (성공)"
exit 0
