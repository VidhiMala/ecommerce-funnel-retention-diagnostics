<#
.SYNOPSIS
    Runs the Power BI reconciliation checks against the model open in Power BI Desktop (read-only).

.DESCRIPTION
    Power BI Desktop runs a local Analysis Services engine for the open file. This script connects to it and
      1. evaluates every row of pbi_checks with the model's own measures ([Check actual], [Check status]);
      2. re-derives PASS / FAIL itself from expected, tolerance and actual (a second, independent comparison);
      3. checks the model inventory: tables and row counts (vs powerbi/data/*.csv), measures, relationships
         (vs the TMDL definition), the DataRoot parameter (vs powerbi/model/power_query.m), no auto date tables.
    It changes nothing in the model. Results:
      reports/day10_powerbi_desktop_checks/reconciliation.csv
      reports/day10_powerbi_desktop_checks/summary.md
    Exit code 0 only if every check and every inventory item passes.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File powerbi\tools\run_checks.ps1

.NOTES
    Needs the ADOMD.NET client library. It uses the copy installed with Power BI Desktop when it can find one;
    otherwise it downloads Microsoft's official package (Microsoft.AnalysisServices.AdomdClient.retail.amd64)
    from nuget.org into %LOCALAPPDATA%\pbi-checks once.
#>
[CmdletBinding()]
param(
    [int]$Port = 0,             # optional: the Analysis Services port, if auto-detection fails
    [string]$AdomdPath = ''     # optional: path to Microsoft.AnalysisServices.AdomdClient.dll, if auto-detection fails
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
$inv = [System.Globalization.CultureInfo]::InvariantCulture
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$dataDir = Join-Path $repo 'powerbi\data'
$outDir = Join-Path $repo 'reports\day10_powerbi_desktop_checks'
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

function Invoke-Query($conn, [string]$query) {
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
            $t = Invoke-Query $c 'SELECT [Name] FROM $SYSTEM.TMSCHEMA_TABLES'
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

# ------------------------------------------------------------------ inventory
Write-Step 'Checking the model inventory'
$schema = Import-Csv -Path (Join-Path $dataDir '_schema.csv') -Encoding UTF8
$tables = @($schema | Select-Object -ExpandProperty table -Unique)
$mt = Invoke-Query $conn 'SELECT [ID], [Name] FROM $SYSTEM.TMSCHEMA_TABLES'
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
    $r = Invoke-Query $conn $q
    $n = $r.Rows[0]['n']
    $actual = 0
    if (-not ($n -is [System.DBNull])) { $actual = [int64]$n }
    if ($actual -ne $expected) { $rowProblems++; $problems.Add("Rows in ${t}: model $actual, CSV $expected (refresh the model?)") }
}
$inventory.Add("Row counts equal to the exported CSVs: $($tables.Count - $rowProblems) of $($tables.Count) tables")

$mm = Invoke-Query $conn 'SELECT [Name] FROM $SYSTEM.TMSCHEMA_MEASURES'
$expectedMeasures = @(Import-Csv -Path (Join-Path $repo 'powerbi\model\measures.csv') -Encoding UTF8).Count
$inventory.Add("Measures: $($mm.Rows.Count) (expected $expectedMeasures)")
if ($mm.Rows.Count -ne $expectedMeasures) { $problems.Add("Measure count $($mm.Rows.Count) differs from $expectedMeasures") }

$cols = Invoke-Query $conn 'SELECT [ID], [TableID], [ExplicitName] FROM $SYSTEM.TMSCHEMA_COLUMNS'
$tableName = @{}; foreach ($r in $mt.Rows) { $tableName[[string]$r['ID']] = [string]$r['Name'] }
$colName = @{}; foreach ($r in $cols.Rows) { $colName[[string]$r['ID']] = $tableName[[string]$r['TableID']] + '.' + [string]$r['ExplicitName'] }
$rels = Invoke-Query $conn 'SELECT [FromColumnID], [ToColumnID], [IsActive], [CrossFilteringBehavior], [FromCardinality], [ToCardinality] FROM $SYSTEM.TMSCHEMA_RELATIONSHIPS'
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

$ex = Invoke-Query $conn 'SELECT [Name], [Expression] FROM $SYSTEM.TMSCHEMA_EXPRESSIONS'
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
$res = Invoke-Query $conn $q
$summary = Invoke-Query $conn 'EVALUATE ROW ( "summary", [Checks summary], "passed", [Checks passed], "total", [Checks total] )'

$lines = New-Object System.Collections.Generic.List[string]
$lines.Add((ConvertTo-CsvLine @('check_id', 'page', 'description', 'expected', 'actual', 'dax_status', 'script_status')))
$daxPass = 0; $scriptPass = 0; $disagree = 0
foreach ($r in $res.Rows) {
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
$total = $res.Rows.Count
if ($daxPass -ne $total) { $problems.Add("DAX: $daxPass of $total checks pass") }
if ($scriptPass -ne $total) { $problems.Add("Independent comparison: $scriptPass of $total checks pass") }
if ($disagree -gt 0) { $problems.Add("$disagree checks where the DAX status and the independent comparison disagree") }

# ------------------------------------------------------------------ write results
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
[System.IO.File]::WriteAllLines((Join-Path $outDir 'reconciliation.csv'), $lines, $utf8)
$desktop = ''
try { $pd = Get-Process -Name PBIDesktop -ErrorAction SilentlyContinue | Select-Object -First 1; if ($pd) { $desktop = $pd.MainModule.FileVersionInfo.ProductVersion } } catch { }
$ok = $problems.Count -eq 0
$md = New-Object System.Collections.Generic.List[string]
$md.Add('# Day 10: reconciliation in Power BI Desktop')
$md.Add('')
$md.Add("Generated by ``powerbi/tools/run_checks.ps1`` on $((Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm', $inv)) UTC against the model open in Power BI Desktop $desktop.")
$md.Add('')
$md.Add("**Result: $(if ($ok) { 'PASS' } else { 'FAIL' }).** Card text: ""$([string]$summary.Rows[0]['summary'])"".")
$md.Add('')
$md.Add("- Reconciliation checks, DAX status: $daxPass of $total PASS")
$md.Add("- Reconciliation checks, independent comparison in this script: $scriptPass of $total PASS (disagreements: $disagree)")
foreach ($i in $inventory) { $md.Add("- $i") }
if (-not $ok) { $md.Add(''); $md.Add('## Problems'); $md.Add(''); foreach ($p in $problems) { $md.Add("- $p") } }
$md.Add('')
$md.Add('Per-check results: `reconciliation.csv` in this folder.')
[System.IO.File]::WriteAllLines((Join-Path $outDir 'summary.md'), $md, $utf8)
$conn.Close()

Write-Host ''
foreach ($i in $inventory) { Write-Host "    $i" }
Write-Host "    Reconciliation: DAX $daxPass / $total PASS, independent $scriptPass / $total PASS"
if ($ok) {
    Write-Host "PASS: $([string]$summary.Rows[0]['summary']). Results in reports\day10_powerbi_desktop_checks\" -ForegroundColor Green
    exit 0
}
Write-Host 'FAIL:' -ForegroundColor Red
foreach ($p in $problems) { Write-Host "    $p" -ForegroundColor Red }
Write-Host 'Results in reports\day10_powerbi_desktop_checks\ (push them so the failures can be checked).'
exit 1
