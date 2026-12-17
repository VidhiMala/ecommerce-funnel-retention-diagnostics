<#
.SYNOPSIS
    Runs the Power BI reconciliation checks against the model open in Power BI Desktop (read-only).

.DESCRIPTION
    Power BI Desktop runs a local Analysis Services engine for the open file. This script connects to it and
      1. evaluates every row of pbi_checks with the model's own measures ([Check actual], [Check status]);
      2. re-derives PASS / FAIL itself from expected, tolerance and actual (a second, independent comparison);
      3. checks the model inventory: tables and row counts (vs powerbi/data/*.csv), measures, relationships
         (vs the TMDL definition), the DataRoot parameter (vs powerbi/model/power_query.m), no auto date tables.
      4. checks that every measure compiles in the engine ($SYSTEM.TMSCHEMA_MEASURES State / ErrorMessage) and
         names any measure that does not, with the engine's own error message. Analysis Services replaces an
         invalid measure by the placeholder SYNTAXERROR, so any query that uses it fails with
         "Failed to resolve name 'SYNTAXERROR'"; this step says which measure and why. It also compares the
         length of every stored expression (non-blank characters) with powerbi/model/measures.csv, which shows a
         truncated expression or a model opened from an older version of the project.
    Every query is written to queries.log before it is sent (and echoed with -ShowQueries). A query that fails
    is reported with its text and the engine's message; the script never stops half-way without a summary.
    It changes nothing in the model. Results:
      reports/day10_powerbi_desktop_checks/reconciliation.csv
      reports/day10_powerbi_desktop_checks/measure_status.csv
      reports/day10_powerbi_desktop_checks/queries.log
      reports/day10_powerbi_desktop_checks/summary.md
    Exit code 0 only if every check and every inventory item passes.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File powerbi\tools\run_checks.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File powerbi\tools\run_checks.ps1 -ShowQueries

.NOTES
    Needs the ADOMD.NET client library. It uses the copy installed with Power BI Desktop when it can find one;
    otherwise it downloads Microsoft's official package (Microsoft.AnalysisServices.AdomdClient.retail.amd64)
    from nuget.org into %LOCALAPPDATA%\pbi-checks once.
#>
[CmdletBinding()]
param(
    [int]$Port = 0,             # optional: the Analysis Services port, if auto-detection fails
    [string]$AdomdPath = '',    # optional: path to Microsoft.AnalysisServices.AdomdClient.dll, if auto-detection fails
    [switch]$ShowQueries,       # optional: print every query immediately before it is sent
    [string]$OutDir = ''        # optional: results folder (default reports\day10_powerbi_desktop_checks)
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
$inv = [System.Globalization.CultureInfo]::InvariantCulture
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$dataDir = Join-Path $repo 'powerbi\data'
$outDir = if ($OutDir) { $OutDir } else { Join-Path $repo 'reports\day10_powerbi_desktop_checks' }
$modelDir = Join-Path $repo 'powerbi\ecommerce_funnel_retention.SemanticModel\definition'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

# ------------------------------------------------------------------ ADOMD.NET
function Get-AdomdAssembly {
    if ($AdomdPath) { return (Resolve-Path $AdomdPath).Path }
    $name = 'Microsoft.AnalysisServices.AdomdClient.dll'
    $isCore = $PSVersionTable.PSEdition -eq 'Core'
    if (-not $isCore) {
        $roots = @()
        $roots += Join-Path $env:ProgramFiles 'Microsoft Power BI Desktop\bin'
        try {
            $pkg = Get-AppxPackage -Name 'Microsoft.MicrosoftPowerBIDesktop' -ErrorAction SilentlyContinue
            if ($pkg) { $roots += $pkg.InstallLocation }
        } catch { }
        foreach ($p in @(Get-Process -Name msmdsrv -ErrorAction SilentlyContinue)) {
            try { if ($p.Path) { $roots += Split-Path $p.Path } } catch { }
        }
        foreach ($r in $roots) {
            if ($r -and (Test-Path $r)) {
                $f = Get-ChildItem -Path $r -Filter $name -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($f) { return $f.FullName }
            }
        }
    }
    # Fallback: Microsoft's official NuGet package (downloaded once).
    $cache = Join-Path $env:LOCALAPPDATA 'pbi-checks\adomd'
    $zip = Join-Path $cache 'adomd.zip'
    if (-not (Test-Path (Join-Path $cache 'lib'))) {
        Write-Step 'Downloading the ADOMD.NET client from nuget.org (Microsoft.AnalysisServices.AdomdClient.retail.amd64)'
        New-Item -ItemType Directory -Force -Path $cache | Out-Null
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri 'https://www.nuget.org/api/v2/package/Microsoft.AnalysisServices.AdomdClient.retail.amd64' -OutFile $zip
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $cache)
    }
    $libs = Get-ChildItem -Path (Join-Path $cache 'lib') -Directory | Sort-Object Name
    if ($isCore) { $lib = $libs | Where-Object { $_.Name -notlike 'net4*' } | Select-Object -Last 1 }
    else { $lib = $libs | Where-Object { $_.Name -like 'net4*' } | Select-Object -Last 1 }
    if (-not $lib) { throw 'No suitable ADOMD.NET library found in the NuGet package.' }
    $f = Get-ChildItem -Path $lib.FullName -Filter $name -Recurse | Select-Object -First 1
    if (-not $f) { throw "ADOMD.NET library not found under $($lib.Name)." }
    return $f.FullName
}

# ------------------------------------------------------------------ Analysis Services ports
function Get-CandidatePorts {
    $ports = New-Object System.Collections.Generic.List[int]
    if ($Port -gt 0) { $ports.Add($Port); return $ports }
    foreach ($p in @(Get-Process -Name msmdsrv -ErrorAction SilentlyContinue)) {
        try {
            foreach ($c in @(Get-NetTCPConnection -OwningProcess $p.Id -State Listen -ErrorAction SilentlyContinue)) {
                if (-not $ports.Contains([int]$c.LocalPort)) { $ports.Add([int]$c.LocalPort) }
            }
        } catch { }
    }
    $globs = @(
        (Join-Path $env:LOCALAPPDATA 'Microsoft\Power BI Desktop\AnalysisServicesWorkspaces\*\Data\msmdsrv.port.txt'),
        (Join-Path $env:USERPROFILE 'Microsoft\Power BI Desktop Store App\AnalysisServicesWorkspaces\*\Data\msmdsrv.port.txt'))
    foreach ($g in $globs) {
        foreach ($f in @(Get-ChildItem -Path $g -ErrorAction SilentlyContinue)) {
            $t = (Get-Content -Path $f.FullName -Encoding Unicode -Raw).Trim()
            $n = 0
            if ([int]::TryParse($t, [ref]$n) -and -not $ports.Contains($n)) { $ports.Add($n) }
        }
    }
    return $ports
}

$queryLog = New-Object System.Collections.Generic.List[string]

# Sends one query. The exact text is logged (and printed with -ShowQueries) before it is sent; a failure is
# re-thrown with the query's purpose and text so the caller can report it.
function Invoke-Query($conn, [string]$query, [string]$purpose = '') {
    $queryLog.Add("-- $purpose`n$query`n")
    if ($ShowQueries) { Write-Host "---- query ($purpose):" -ForegroundColor DarkGray; Write-Host $query -ForegroundColor DarkGray }
    try { return , (Invoke-QueryRaw $conn $query) }
    catch {
        $msg = $_.Exception.Message
        if ($_.Exception.InnerException) { $msg = $_.Exception.InnerException.Message }
        $queryLog.Add("-- FAILED: $msg`n")
        throw "Query failed ($purpose): $msg"
    }
}

# ObjectState values of Analysis Services (TOM ObjectState enum).
$stateNames = @{ 1 = 'Ready'; 3 = 'NoData'; 4 = 'CalculationNeeded'; 5 = 'SemanticError'; 6 = 'EvaluationError';
                 7 = 'DependencyError'; 8 = 'Incomplete'; 9 = 'SyntaxError'; 10 = 'ForceCalculationNeeded' }

function Invoke-QueryRaw($conn, [string]$query) {
    $cmd = $conn.CreateCommand()
    $cmd.CommandText = $query
    $cmd.CommandTimeout = 600
    $da = New-Object Microsoft.AnalysisServices.AdomdClient.AdomdDataAdapter($cmd)
    $dt = New-Object System.Data.DataTable
    [void]$da.Fill($dt)
    foreach ($c in $dt.Columns) { $c.ColumnName = ($c.ColumnName -replace '^.*\[', '' -replace '\]$', '') }
    return , $dt
}

function Format-Value($v) {
    if ($null -eq $v -or $v -is [System.DBNull]) { return '' }
    if ($v -is [double] -or $v -is [single]) { return ([double]$v).ToString('R', $inv) }
    if ($v -is [System.IFormattable]) { return $v.ToString($null, $inv) }
    return [string]$v
}

function ConvertTo-CsvLine([object[]]$values) {
    ($values | ForEach-Object { '"' + ([string]$_).Replace('"', '""') + '"' }) -join ','
}

# ------------------------------------------------------------------ connect
Write-Step 'Loading ADOMD.NET'
Add-Type -Path (Get-AdomdAssembly)

Write-Step 'Looking for the model open in Power BI Desktop'
$conn = $null
foreach ($p in (Get-CandidatePorts)) {
    try {
        $c = New-Object Microsoft.AnalysisServices.AdomdClient.AdomdConnection("Data Source=localhost:$p")
        $c.Open()
        $cats = $c.GetSchemaDataSet('DBSCHEMA_CATALOGS', $null).Tables[0]
        foreach ($row in $cats.Rows) {
            $c.ChangeDatabase([string]$row['CATALOG_NAME'])
            $t = Invoke-QueryRaw $c 'SELECT [Name] FROM $SYSTEM.TMSCHEMA_TABLES'
            if (@($t.Rows | Where-Object { $_['Name'] -eq 'pbi_checks' }).Count -gt 0) { $conn = $c; break }
        }
        if ($conn) { Write-Host "    connected on port $p"; break }
        $c.Close()
    } catch { }
}
if (-not $conn) {
    throw 'No open Power BI Desktop model with a pbi_checks table was found. Open powerbi\ecommerce_funnel_retention.pbip in Power BI Desktop, click Refresh, then run this script again.'
}

$problems = New-Object System.Collections.Generic.List[string]
$inventory = New-Object System.Collections.Generic.List[string]

# Defaults, so a summary is always written even if a step stops early.
$lines = New-Object System.Collections.Generic.List[string]
$statusLines = New-Object System.Collections.Generic.List[string]
$badMeasures = New-Object System.Collections.Generic.List[string]
$modelMeasures = @(); $resRows = @(); $total = 0; $daxPass = 0; $scriptPass = 0; $disagree = 0; $summaryText = ''

try {
# ------------------------------------------------------------------ inventory
Write-Step 'Checking the model inventory'
$schema = Import-Csv -Path (Join-Path $dataDir '_schema.csv') -Encoding UTF8
$tables = @($schema | Select-Object -ExpandProperty table -Unique)
$mt = Invoke-Query $conn 'SELECT [ID], [Name] FROM $SYSTEM.TMSCHEMA_TABLES' 'model tables'
$modelTables = @($mt.Rows | ForEach-Object { [string]$_['Name'] })
$missing = @($tables | Where-Object { $modelTables -notcontains $_ })
$extra = @($modelTables | Where-Object { $tables -notcontains $_ })
$inventory.Add("Tables: $($modelTables.Count) in the model, $($tables.Count) exported; missing: $($missing.Count); extra: $($extra.Count)")
if ($missing.Count -gt 0) { $problems.Add("Tables missing from the model: $($missing -join ', ')") }
if ($extra.Count -gt 0) { $problems.Add("Unexpected tables (auto date/time or autodetected?): $($extra -join ', ')") }

$rowProblems = 0
foreach ($t in $tables) {
    $expected = @(Import-Csv -Path (Join-Path $dataDir "$t.csv") -Encoding UTF8).Count
    $q = "EVALUATE ROW ( ""n"", COUNTROWS ( '" + $t.Replace("'", "''") + "' ) )"
    $actual = -1
    try {
        $r = Invoke-Query $conn $q "row count of $t"
        $n = $r.Rows[0]['n']
        $actual = 0
        if (-not ($n -is [System.DBNull])) { $actual = [int64]$n }
    } catch { $problems.Add([string]$_.Exception.Message) }
    if ($actual -ne $expected) { $rowProblems++; $problems.Add("Rows in ${t}: model $actual, CSV $expected (refresh the model?)") }
}
$inventory.Add("Row counts equal to the exported CSVs: $($tables.Count - $rowProblems) of $($tables.Count) tables")

$mm = Invoke-Query $conn 'SELECT [Name], [State], [ErrorMessage], [Expression] FROM $SYSTEM.TMSCHEMA_MEASURES' 'measures and their engine state'
$expectedRows = @(Import-Csv -Path (Join-Path $repo 'powerbi\model\measures.csv') -Encoding UTF8)
$expectedNames = @($expectedRows | ForEach-Object { [string]$_.measure })
$expectedLen = @{}; foreach ($e in $expectedRows) { $expectedLen[[string]$e.measure] = [int]$e.expression_nonblank_chars }
$modelMeasures = @($mm.Rows | ForEach-Object { [string]$_['Name'] })
$mMissing = @($expectedNames | Where-Object { $modelMeasures -notcontains $_ })
$mExtra = @($modelMeasures | Where-Object { $expectedNames -notcontains $_ })
$inventory.Add("Measures: $($modelMeasures.Count) in the model, $($expectedNames.Count) expected; missing: $($mMissing.Count); extra: $($mExtra.Count)")
if ($mMissing.Count -gt 0) { $problems.Add("Measures missing from the model: $($mMissing -join ', ')") }
if ($mExtra.Count -gt 0) { $problems.Add("Measures not in powerbi/model/measures.csv: $($mExtra -join ', ')") }

# Every measure must compile. An invalid one is stored by the engine as SYNTAXERROR.
# Every stored expression must be as long as the generated one (a truncated or older expression is not).
$lenDiff = New-Object System.Collections.Generic.List[string]
$statusLines.Add((ConvertTo-CsvLine @('measure', 'state', 'expression_nonblank_chars', 'expected_nonblank_chars', 'error_message')))
foreach ($r in $mm.Rows) {
    $name = [string]$r['Name']
    $st = 0; if (-not ($r['State'] -is [System.DBNull])) { $st = [int]$r['State'] }
    $sn = if ($stateNames.ContainsKey($st)) { $stateNames[$st] } else { "State $st" }
    $em = if ($r['ErrorMessage'] -is [System.DBNull]) { '' } else { [string]$r['ErrorMessage'] }
    $ex = if ($r['Expression'] -is [System.DBNull]) { '' } else { [string]$r['Expression'] }
    $len = ($ex -replace '\s', '').Length
    $want = if ($expectedLen.ContainsKey($name)) { [string]$expectedLen[$name] } else { '' }
    $statusLines.Add((ConvertTo-CsvLine @($name, $sn, [string]$len, $want, $em)))
    if ($st -ne 1) { $badMeasures.Add("[$name] $($sn): $em") }
    if ($want -ne '' -and [int]$want -ne $len) { $lenDiff.Add("[$name] $len vs $want") }
}
if ($lenDiff.Count -gt 0) {
    $problems.Add("Stored expression length differs from powerbi/model/measures.csv (non-blank characters, engine vs generated; " +
        "a truncated expression, or a model opened before the latest git pull): $($lenDiff -join '; ')")
}
$inventory.Add("Measures that compile in the engine (State = Ready): $($modelMeasures.Count - $badMeasures.Count) of $($modelMeasures.Count)")
foreach ($b in $badMeasures) { $problems.Add("Measure not valid in the engine: $b") }

$cols = Invoke-Query $conn 'SELECT [ID], [TableID], [ExplicitName] FROM $SYSTEM.TMSCHEMA_COLUMNS' 'model columns'
$tableName = @{}; foreach ($r in $mt.Rows) { $tableName[[string]$r['ID']] = [string]$r['Name'] }
$colName = @{}; foreach ($r in $cols.Rows) { $colName[[string]$r['ID']] = $tableName[[string]$r['TableID']] + '.' + [string]$r['ExplicitName'] }
$rels = Invoke-Query $conn 'SELECT [FromColumnID], [ToColumnID], [IsActive], [CrossFilteringBehavior], [FromCardinality], [ToCardinality] FROM $SYSTEM.TMSCHEMA_RELATIONSHIPS' 'relationships'
$actualRels = @($rels.Rows | ForEach-Object { $colName[[string]$_['FromColumnID']] + ' -> ' + $colName[[string]$_['ToColumnID']] } | Sort-Object)
$relText = [System.IO.File]::ReadAllText((Join-Path $modelDir 'relationships.tmdl'), $utf8)
$froms = [regex]::Matches($relText, 'fromColumn: (\S+)') | ForEach-Object { $_.Groups[1].Value }
$tos = [regex]::Matches($relText, 'toColumn: (\S+)') | ForEach-Object { $_.Groups[1].Value }
$expectedRels = @(for ($i = 0; $i -lt @($froms).Count; $i++) { @($froms)[$i] + ' -> ' + @($tos)[$i] }) | Sort-Object
$relDiff = @(Compare-Object -ReferenceObject $expectedRels -DifferenceObject $actualRels)
$inventory.Add("Relationships: $($actualRels.Count) (expected $(@($expectedRels).Count)); differences: $($relDiff.Count)")
if ($relDiff.Count -gt 0) { $problems.Add('Relationships differ from the definition: ' + (($relDiff | ForEach-Object { $_.SideIndicator + ' ' + $_.InputObject }) -join '; ')) }
$badRel = @($rels.Rows | Where-Object { -not $_['IsActive'] -or [int]$_['CrossFilteringBehavior'] -ne 1 -or [int]$_['FromCardinality'] -ne 2 -or [int]$_['ToCardinality'] -ne 1 })
if ($badRel.Count -gt 0) { $problems.Add("$($badRel.Count) relationships are not active, many-to-one, single direction") }

$ex = Invoke-Query $conn 'SELECT [Name], [Expression] FROM $SYSTEM.TMSCHEMA_EXPRESSIONS' 'DataRoot parameter'
$pq = [System.IO.File]::ReadAllText((Join-Path $repo 'powerbi\model\power_query.m'), $utf8)
$pinned = ([regex]::Match($pq, 'https://raw\.githubusercontent\.com/\S+/powerbi/data/')).Value
$dr = @($ex.Rows | Where-Object { $_['Name'] -eq 'DataRoot' })
$drOk = ($dr.Count -eq 1) -and ([string]$dr[0]['Expression']).Contains('"' + $pinned + '"')
$inventory.Add("DataRoot = pinned GitHub commit URL: $drOk")
if (-not $drOk) { $problems.Add('DataRoot is not the pinned GitHub URL from powerbi/model/power_query.m (a local path would leak your user name)') }

# ------------------------------------------------------------------ reconciliation
Write-Step 'Running the reconciliation checks'
$q = @'
EVALUATE
SELECTCOLUMNS (
    pbi_checks,
    "check_id", pbi_checks[check_id], "page", pbi_checks[page], "description", pbi_checks[description],
    "expected", pbi_checks[expected], "expect_blank", pbi_checks[expect_blank], "tolerance", pbi_checks[tolerance],
    "actual", [Check actual], "status", [Check status]
)
ORDER BY [check_id]
'@
$res = $null
try {
    $res = Invoke-Query $conn $q 'reconciliation checks'
    $summary = Invoke-Query $conn 'EVALUATE ROW ( "summary", [Checks summary], "passed", [Checks passed], "total", [Checks total] )' 'checks summary card'
    $summaryText = [string]$summary.Rows[0]['summary']
} catch {
    $problems.Add([string]$_.Exception.Message)
    if ($badMeasures.Count -eq 0) {
        # The engine reported every measure as Ready, yet the query failed: evaluate each measure on its own
        # so the report names the ones that fail.
        Write-Step 'Reconciliation query failed: evaluating each measure on its own'
        foreach ($name in $modelMeasures) {
            $ref = '[' + $name.Replace(']', ']]') + ']'
            try { [void](Invoke-Query $conn "EVALUATE ROW ( ""v"", $ref )" "measure $name") }
            catch { $problems.Add("Measure fails when evaluated: [$name] - $($_.Exception.Message)") }
        }
    }
}

$lines.Add((ConvertTo-CsvLine @('check_id', 'page', 'description', 'expected', 'actual', 'dax_status', 'script_status')))
$resRows = @(); if ($null -ne $res) { $resRows = @($res.Rows) }
foreach ($r in $resRows) {
    $a = $r['actual']
    $blank = ($a -is [System.DBNull]) -or ($null -eq $a)
    if ([int64]$r['expect_blank'] -eq 1) { $ok = $blank }
    else { $ok = (-not $blank) -and ([math]::Abs([double]$a - [double]$r['expected']) -le [double]$r['tolerance']) }
    if ($ok) { $s = 'PASS' } else { $s = 'FAIL' }
    if ([string]$r['status'] -eq 'PASS') { $daxPass++ }
    if ($ok) { $scriptPass++ }
    if ([string]$r['status'] -ne $s) { $disagree++ }
    $exp = ''; if ([int64]$r['expect_blank'] -eq 1) { $exp = '(blank)' } else { $exp = Format-Value $r['expected'] }
    $lines.Add((ConvertTo-CsvLine @([string]$r['check_id'], (Format-Value $r['page']), [string]$r['description'], $exp, (Format-Value $a), [string]$r['status'], $s)))
}
$total = $resRows.Count
if ($total -eq 0) { $problems.Add('No reconciliation check could be evaluated') }
elseif ($daxPass -ne $total) { $problems.Add("DAX: $daxPass of $total checks pass") }
if ($scriptPass -ne $total) { $problems.Add("Independent comparison: $scriptPass of $total checks pass") }
if ($disagree -gt 0) { $problems.Add("$disagree checks where the DAX status and the independent comparison disagree") }
} catch {
    $problems.Add("The checks stopped early: $($_.Exception.Message)")
}

# ------------------------------------------------------------------ write results
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
[System.IO.File]::WriteAllLines((Join-Path $outDir 'reconciliation.csv'), $lines, $utf8)
[System.IO.File]::WriteAllLines((Join-Path $outDir 'measure_status.csv'), $statusLines, $utf8)
[System.IO.File]::WriteAllLines((Join-Path $outDir 'queries.log'), $queryLog, $utf8)
$desktop = ''
try { $pd = Get-Process -Name PBIDesktop -ErrorAction SilentlyContinue | Select-Object -First 1; if ($pd) { $desktop = $pd.MainModule.FileVersionInfo.ProductVersion } } catch { }
$ok = $problems.Count -eq 0
$md = New-Object System.Collections.Generic.List[string]
$md.Add('# Day 10: reconciliation in Power BI Desktop')
$md.Add('')
$md.Add("Generated by ``powerbi/tools/run_checks.ps1`` on $((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm', $inv)) UTC against the model open in Power BI Desktop $desktop.")
$md.Add('')
$md.Add("**Result: $(if ($ok) { 'PASS' } else { 'FAIL' }).** Card text: ""$summaryText"".")
$md.Add('')
$md.Add("- Reconciliation checks, DAX status: $daxPass of $total PASS")
$md.Add("- Reconciliation checks, independent comparison in this script: $scriptPass of $total PASS (disagreements: $disagree)")
foreach ($i in $inventory) { $md.Add("- $i") }
if (-not $ok) { $md.Add(''); $md.Add('## Problems'); $md.Add(''); foreach ($p in $problems) { $md.Add("- $p") } }
$md.Add('')
$md.Add('Per-check results: `reconciliation.csv`; engine state of every measure: `measure_status.csv`; every query sent: `queries.log` (all in this folder).')
[System.IO.File]::WriteAllLines((Join-Path $outDir 'summary.md'), $md, $utf8)
$conn.Close()

Write-Host ''
foreach ($i in $inventory) { Write-Host "    $i" }
Write-Host "    Reconciliation: DAX $daxPass / $total PASS, independent $scriptPass / $total PASS"
if ($ok) {
    Write-Host "PASS: $summaryText. Results in reports\day10_powerbi_desktop_checks\" -ForegroundColor Green
    exit 0
}
Write-Host 'FAIL:' -ForegroundColor Red
foreach ($p in $problems) { Write-Host "    $p" -ForegroundColor Red }
Write-Host 'Results in reports\day10_powerbi_desktop_checks\ (push them so the failures can be checked).'
exit 1
