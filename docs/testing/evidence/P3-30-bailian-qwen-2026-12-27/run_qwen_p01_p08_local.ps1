param(
    [Parameter(Mandatory = $true)][string]$RepoDir,
    [Parameter(Mandatory = $true)][string]$KeyFile,
    [string]$PythonExe = "python",
    [string]$TestDatabaseUrl = "",
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
$repoFull = (Resolve-Path -LiteralPath $RepoDir).Path
$keyFull = (Resolve-Path -LiteralPath $KeyFile).Path
$scriptRepoDir = Join-Path $repoFull "backend\tests\integration\test_prompt_eval_real.py"
if (-not (Test-Path -LiteralPath $scriptRepoDir)) {
    throw "Not a HeritageLink repo root (missing backend/tests/integration/test_prompt_eval_real.py): $repoFull"
}
if ($keyFull.StartsWith($repoFull + "\", [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "KeyFile must be stored OUTSIDE the Git repo directory."
}

if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    $OutputDir = Join-Path $PSScriptRoot ("output\" + (Get-Date -Format "yyyyMMdd-HHmmss"))
} else {
    $OutputDir = [System.IO.Path]::GetFullPath($OutputDir)
}
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null

if (-not [string]::IsNullOrWhiteSpace($TestDatabaseUrl)) {
    $m = [regex]::Match($TestDatabaseUrl, '^postgres(?:ql)?(?:\+[a-z0-9]+)?://(?:[^@/]*@)?([^/:?]+)')
    if (-not $m.Success) { throw "Cannot parse TestDatabaseUrl host." }
    $hostName = $m.Groups[1].Value.ToLowerInvariant()
    if ($hostName -notin @("localhost", "127.0.0.1", "::1")) {
        throw "Refuse non-local TEST_DATABASE_URL (TRUNCATE risk). Host=$hostName"
    }
}

$key = (Get-Content -LiteralPath $keyFull -Raw -Encoding UTF8).Trim()
if ([string]::IsNullOrWhiteSpace($key) -or $key.Length -lt 20) {
    throw "Key file empty or too short; put only the raw Bailian API Key inside it."
}

$env:RUN_REAL_LLM_EVAL = "1"
$env:APP_ENV = "test"
$env:APP_BASE_URL = "http://localhost:8000"
$env:CORS_ORIGINS = "http://localhost:5173"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:LLM_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
$env:LLM_API_KEY = $key
$env:LLM_TEXT_MODEL = "qwen-plus"
$env:LLM_TEXT_FALLBACK = "qwen-max"
$env:LLM_VL_MODEL = "qwen3-vl-plus"
$env:LLM_VL_FALLBACK = "qwen3-vl-plus"
$env:LLM_THINKING_DISABLED = "false"
$env:LLM_BUDGET_ENABLED = "false"
$env:LLM_SESSION_COST_LIMIT = "0.50"
$env:LLM_USER_DAILY_COST_LIMIT = "2.0"
$env:LLM_GLOBAL_DAILY_COST_LIMIT = "2.0"
Remove-Item Env:\LLM_PROVIDERS_JSON -ErrorAction SilentlyContinue
Remove-Item Env:\DATABASE_URL -ErrorAction SilentlyContinue

if (-not [string]::IsNullOrWhiteSpace($TestDatabaseUrl)) {
    $env:TEST_DATABASE_URL = $TestDatabaseUrl
    $dbMode = "explicit_local_test_database"
} else {
    Remove-Item Env:\TEST_DATABASE_URL -ErrorAction SilentlyContinue
    $dbMode = "ephemeral_pgserver_fixture"
}

$env:PROMPT_EVAL_OUTPUT = Join-Path $OutputDir "p3-30-bailian-qwen-result.json"
$startedAt = (Get-Date).ToUniversalTime().ToString("o")
$gitCommit = (& git -C $repoFull rev-parse HEAD | Out-String).Trim()
$gitBranch = (& git -C $repoFull branch --show-current | Out-String).Trim()
$pyVersion = (& $PythonExe --version 2>&1 | Out-String).Trim()

Write-Host "Starting real Bailian Qwen P-01..P-08 run (single full pass, timeout may take several minutes)..."
Push-Location (Join-Path $repoFull "backend")
try {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $raw = & $PythonExe -m pytest -q tests/integration/test_prompt_eval_real.py -s 2>&1
    $testExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
} finally {
    Pop-Location
}
$finishedAt = (Get-Date).ToUniversalTime().ToString("o")

$consolePath = Join-Path $OutputDir "console-output.txt"
$raw | ForEach-Object { $_.ToString() } | Set-Content -LiteralPath $consolePath -Encoding UTF8
$raw | ForEach-Object { Write-Host $_.ToString() }

$resultPath = $env:PROMPT_EVAL_OUTPUT
$pass8 = $false
$passed = $null
$total = $null
$modelsSeen = @()
$fallbackCalls = 0
$hasGlmModel = $false
$resultHash = $null

if (Test-Path -LiteralPath $resultPath) {
    $resultHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $resultPath).Hash.ToLowerInvariant()
    $report = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $passed = $report.passed
    $total = $report.total
    $allCasePass = (@($report.cases | Where-Object { $_.status -eq "passed" }).Count -eq 8)
    $pass8 = ($passed -eq 8 -and $total -eq 8 -and $allCasePass)
    $modelsSeen = @($report.cases | ForEach-Object { @($_.model_calls) } | Where-Object { $null -ne $_ } | ForEach-Object { $_.model } | Sort-Object -Unique)
    $fallbackCalls = @($report.cases | ForEach-Object { @($_.model_calls) } | Where-Object { $null -ne $_ -and $_.used_fallback }).Count
    $hasGlmModel = @($modelsSeen | Where-Object { "$_".ToLowerInvariant() -like "*glm*" }).Count -gt 0
}

$testScriptHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $scriptRepoDir).Hash.ToLowerInvariant()
$runnerHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $PSCommandPath).Hash.ToLowerInvariant()
$consoleHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $consolePath).Hash.ToLowerInvariant()

$meta = [ordered]@{
    record = "P3-30 P-01..P-08 real Bailian Qwen rerun on Member A local machine (agent-assisted Python execution)"
    started_at_utc = $startedAt
    finished_at_utc = $finishedAt
    host_name = $env:COMPUTERNAME
    python_version = $pyVersion
    git_commit = $gitCommit
    git_branch = $gitBranch
    database_mode = $dbMode
    llm_base_url = $env:LLM_BASE_URL
    text_models_config = @("qwen-plus", "qwen-max")
    vl_models_config = @("qwen3-vl-plus", "qwen3-vl-plus")
    thinking_disabled_flag = $false
    image_inference = "FakeInference (per script; VL inference not re-measured here)"
    knowledge_boundary = "local seed_knowledge inside test script (check per-case degraded flag)"
    pytest_exit_code = $testExit
    summary_passed = $passed
    summary_total = $total
    pass_8_of_8 = $pass8
    actual_models_seen = $modelsSeen
    used_fallback_calls = $fallbackCalls
    contains_glm_model = $hasGlmModel
    test_script_sha256 = $testScriptHash
    runner_sha256 = $runnerHash
    result_json_sha256 = $resultHash
    console_sha256 = $consoleHash
}
$metaPath = Join-Path $OutputDir "run-meta.json"
$meta | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metaPath -Encoding UTF8

@(
    "$testScriptHash  test_prompt_eval_real.py",
    "$runnerHash  run_qwen_p01_p08.ps1",
    "$consoleHash  console-output.txt",
    "$resultHash  p3-30-bailian-qwen-result.json"
) | Set-Content -LiteralPath (Join-Path $OutputDir "SHA256SUMS.txt") -Encoding UTF8

Write-Host ""
Write-Host "Result directory: $OutputDir"
Write-Host ("pytest_exit={0}, passed={1}/{2}, pass_8_of_8={3}, models={4}, fallback_calls={5}" -f $testExit, $passed, $total, $pass8, ($modelsSeen -join ","), $fallbackCalls)

if ($testExit -eq 0 -and $pass8 -and -not $hasGlmModel) { exit 0 } else { exit 1 }
