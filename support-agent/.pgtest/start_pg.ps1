# Test-only helper: runs a throwaway Postgres 16 + pgvector from this folder (no install).
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$bin  = Join-Path $root 'whl\pgserver\pginstall\bin'
$data = Join-Path $root 'data'
$pw   = Join-Path $root 'pw.txt'
$log  = Join-Path $root 'start_pg.out.txt'
"start $(Get-Date -Format o)" | Set-Content $log

if (-not (Test-Path (Join-Path $data 'PG_VERSION'))) {
    Set-Content -LiteralPath $pw -Value 'support' -NoNewline
    & "$bin\initdb.exe" -D $data -U support "--pwfile=$pw" -A scram-sha-256 -E UTF8 --locale=C *>> $log
    "initdb exit: $LASTEXITCODE" | Add-Content $log
}

& "$bin\pg_ctl.exe" -D $data -l (Join-Path $root 'pg.log') -o "-p 5432 -h 127.0.0.1" -w -t 60 start *>> $log
"pg_ctl exit: $LASTEXITCODE" | Add-Content $log

$env:PGPASSWORD = 'support'
$exists = & "$bin\psql.exe" -h 127.0.0.1 -p 5432 -U support -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='support_agent'"
if ($exists -ne '1') {
    & "$bin\psql.exe" -h 127.0.0.1 -p 5432 -U support -d postgres -c "CREATE DATABASE support_agent" *>> $log
}
& "$bin\psql.exe" -h 127.0.0.1 -p 5432 -U support -d support_agent -tAc "SELECT version()" *>> $log
"done" | Add-Content $log
