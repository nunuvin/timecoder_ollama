param(
    [Alias('f')][switch]$Files,
    [Alias('h','?')][switch]$Help,
    [string]$Path = '.',
    [string[]]$Extensions = @(
    '.md', '.txt', '.ahk', '.ps1', '.json',  # General/Scripting
    '.sh', '.zsh',                          # Shell
    '.py', '.pl',                           # Python and Perl
    '.c', '.cpp', '.h', '.hpp',             # C and C++ (including headers)
    '.go', '.rs',                           # Go and Rust
    '.js', '.ts',                           # JavaScript and TypeScript
    '.java', '.cs',                         # Java and C#
    '.rb', '.php'                           # Ruby and PHP
    ),
    [string[]]$ExcludeFiles = @("wc.ps1")
)

# Print help and exit when requested
function Show-Help() {
    Write-Host "Usage: .\wc.ps1 [-f] [-Path <path>] [-Extensions <ext1,ext2,...>] [-ExcludeFiles <name1,name2,...>] [-h]" -ForegroundColor Cyan
    Write-Host "" 
    Write-Host "Options:" -ForegroundColor Yellow
    Write-Host "  -f, -Files           Include individual files in the tree output (default shows folders only)"
    Write-Host "  -Path <path>         Root path to analyze (default: current directory)"
    Write-Host "  -Extensions <list>   Comma-separated extensions to count (include leading dot)." 
    Write-Host "                       Default: a broad set of common source and script extensions."
    Write-Host "  -ExcludeFiles <list> Filenames (name+ext) to ignore entirely when counting (case-insensitive)." 
    Write-Host "                       Example: -ExcludeFiles wc.ps1,build.ps1"
    Write-Host "  -h, -?               Show this help and exit"
    Write-Host "" 
    Write-Host "Examples:" -ForegroundColor Yellow
    Write-Host "  .\wc.ps1                # show folder totals for default extensions"
    Write-Host "  .\wc.ps1 -f             # include files in output"
    Write-Host "  .\wc.ps1 -Extensions .go,.ps1 -ExcludeFiles wc.ps1" 
}

if ($Help.IsPresent) { Show-Help; exit 0 }

function Normalize-RelPath([string]$root, [string]$full) {
    $rootN = [System.IO.Path]::GetFullPath($root).TrimEnd([char]'\', [char]'/')
    $fullN = [System.IO.Path]::GetFullPath($full)
    if ($fullN.Length -le $rootN.Length) { return '' }
    # Only slice if the full path is actually under root (case-insensitive).
    if (-not $fullN.StartsWith($rootN, [System.StringComparison]::OrdinalIgnoreCase)) {
        return ($fullN -replace '\\','/')
    }
    $rel = $fullN.Substring($rootN.Length).TrimStart([char]'\', [char]'/')
    return ($rel -replace '\\','/')
}

function Read-GitignoreDirRules([string]$root) {
    $rules = [PSCustomObject]@{
        IgnorePrefixes = New-Object System.Collections.Generic.List[string]
        AllowPrefixes  = New-Object System.Collections.Generic.List[string]
    }
    $rules.IgnorePrefixes.Add('.git') | Out-Null

    $gitignore = Join-Path $root '.gitignore'
    if (-not (Test-Path -LiteralPath $gitignore)) {
        return $rules
    }

    $lines = Get-Content -LiteralPath $gitignore -ErrorAction SilentlyContinue
    foreach ($line in $lines) {
        $l = $line.Trim()
        if ($l -eq '' -or $l.StartsWith('#')) { continue }
        $neg = $false
        if ($l.StartsWith('!')) { $neg = $true; $l = $l.Substring(1).Trim() }
        if ($l -eq '') { continue }
        # We only interpret directory-ish patterns as path prefixes.
        # Supported examples:
        #   tmp/
        #   .vscode/
        #   bin/*
        #   bin/**
        #   !bin/mock/
        #   !bin/mock/**
        if ($l.Contains('?') -or $l.Contains('[')) { continue }
        # ignore file-only patterns like *.exe
        if ($l.StartsWith('*.')) { continue }

        $l = $l -replace '\\','/'
        $l = $l.TrimStart('/')
        $prefix = $null
        if ($l.EndsWith('/**')) {
            $prefix = $l.Substring(0, $l.Length - 3)
        } elseif ($l.EndsWith('/*')) {
            $prefix = $l.Substring(0, $l.Length - 2)
        } elseif ($l.EndsWith('/')) {
            $prefix = $l.TrimEnd('/')
        } else {
            # If it contains a slash and also a wildcard, treat the part before the wildcard as a prefix.
            if ($l.Contains('/') -and $l.Contains('*')) {
                $prefix = $l.Split('*')[0].TrimEnd('/')
            } else {
                # Bare name: treat as a directory prefix.
                $prefix = $l
            }
        }
        if ([string]::IsNullOrWhiteSpace($prefix)) { continue }
        $prefix = $prefix.TrimEnd('/')
        if ($neg) {
            $rules.AllowPrefixes.Add($prefix) | Out-Null
        } else {
            $rules.IgnorePrefixes.Add($prefix) | Out-Null
        }
    }
    return $rules
}

function Should-SkipDir([string]$relDir, $rules) {
    if ([string]::IsNullOrWhiteSpace($relDir)) { return $false }
    $relDir = $relDir.Trim('/')
    # If this dir is a prefix of any allow rule, we must keep it to reach the allowed subtree.
    foreach ($a in $rules.AllowPrefixes) {
        if ($a -eq $relDir -or $a.StartsWith($relDir + '/', [System.StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
    }
    $ignored = $false
    foreach ($p in $rules.IgnorePrefixes) {
        if ($p -eq $relDir -or $relDir.StartsWith($p + '/', [System.StringComparison]::OrdinalIgnoreCase)) {
            $ignored = $true
            break
        }
    }
    if (-not $ignored) { return $false }
    # Allow can also match this directory directly.
    foreach ($a in $rules.AllowPrefixes) {
        if ($a -eq $relDir -or $relDir.StartsWith($a + '/', [System.StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
    }
    return $true
}

function Count-LinesFast([string]$path) {
    # Fast streaming line count; avoids loading whole file.
    try {
        $fs = [System.IO.File]::Open($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    } catch {
        return 0
    }
    try {
        $sr = New-Object System.IO.StreamReader($fs, $true)
        $buf = New-Object char[] 65536
        $lines = 0
        $lastCharWasNewline = $false
        while (($n = $sr.Read($buf, 0, $buf.Length)) -gt 0) {
            for ($i=0; $i -lt $n; $i++) {
                if ($buf[$i] -eq "`n") { $lines++; $lastCharWasNewline = $true } else { $lastCharWasNewline = $false }
            }
        }
        # If file had content and didn't end with newline, count last line.
        if ($fs.Length -gt 0 -and -not $lastCharWasNewline) { $lines++ }
        return $lines
    } finally {
        try { $sr.Dispose() } catch {}
        try { $fs.Dispose() } catch {}
    }
}

function Format-Cell([int]$lines, [int]$files, [switch]$ShowZero) {
    if (-not $ShowZero.IsPresent -and $lines -eq 0 -and $files -eq 0) { return '' }
    return "$lines[$files]"
}

function Format-AvgLPF([int]$lines, [int]$files, [switch]$ShowZero) {
    if ($files -le 0) {
        if ($ShowZero.IsPresent) { return '0' }
        return ''
    }
    $avg = ($lines / [double]$files)
    $r1 = [Math]::Round($avg, 1)
    $r0 = [Math]::Round($avg, 0)
    if ([Math]::Abs($r1 - $r0) -lt 0.00001) {
        return ([int]$r0).ToString()
    }
    return $r1.ToString('0.0')
}

function Build-TreePivotRows(
    [string]$root,
    $childrenMap,
    $totalsMap,
    [string[]]$topExts,
    [switch]$IncludeFiles,
    $fileLinesMap
) {
    $rows = New-Object System.Collections.Generic.List[object]

    function Recurse([string]$dir, [string]$prefix, [bool]$isLast)
    {
        $t = $totalsMap[$dir]
        # Prune directories that have no counted files anywhere below them.
        if ($dir -ne $root -and $t.Files -eq 0 -and $t.Lines -eq 0) {
            return
        }
        $name = Split-Path -Leaf $dir
        if ($name -eq '') { $name = $dir }
        $branch = if ($prefix -eq '') { '└── ' } elseif ($isLast) { '└── ' } else { '├── ' }
        $disp = "$prefix$branch$name"

        $cells = @{}
        foreach ($ext in $topExts) {
            $st = $t.ByExt[$ext]
            if ($st) {
                $cells[$ext] = Format-Cell $st.Lines $st.Files
            } else {
                $cells[$ext] = ''
            }
        }
        $rows.Add([PSCustomObject]@{
            Kind='dir'
            Display=$disp
            Cells=$cells
            TotalLines=[int]$t.Lines
            TotalFiles=[int]$t.Files
            Path=$dir
        }) | Out-Null

        if ($IncludeFiles.IsPresent) {
            $files = $fileLinesMap[$dir]
            if ($files) {
                foreach ($f in $files) {
                    $childPrefix = if ($prefix -eq '') { '    ' } elseif ($isLast) { "$prefix    " } else { "$prefix│   " }
                    $fcells = @{}
                    foreach ($ext in $topExts) {
                        if ($f.Ext -and $f.Ext.Equals($ext, [System.StringComparison]::OrdinalIgnoreCase)) {
                            $fcells[$ext] = Format-Cell $f.Lines 1 -ShowZero
                        } else {
                            $fcells[$ext] = ''
                        }
                    }
                    $rows.Add([PSCustomObject]@{
                        Kind='file'
                        Display="$childPrefix→ $($f.Name)"
                        Cells=$fcells
                        TotalLines=[int]$f.Lines
                        TotalFiles=1
                        Path=$f.Path
                    }) | Out-Null
                }
            }
        }

        $kids = $childrenMap[$dir]
        if (-not $kids) { return }
        for ($i=0; $i -lt $kids.Count; $i++) {
            $k = $kids[$i]
            $kLast = ($i -eq $kids.Count - 1)
            $nextPrefix = if ($prefix -eq '') { '    ' } elseif ($isLast) { "$prefix    " } else { "$prefix│   " }
            Recurse $k $nextPrefix $kLast
        }
    }

    Recurse $root '' $true
    return $rows
}

# Resolve and normalize root
$root = (Resolve-Path -LiteralPath $Path | Select-Object -First 1 -ExpandProperty Path)
if (-not (Test-Path -LiteralPath $root)) {
    Write-Host "Path not found: $Path" -ForegroundColor Red
    exit 1
}

$extSet = New-Object System.Collections.Generic.HashSet[string]([System.StringComparer]::OrdinalIgnoreCase)
foreach ($e in $Extensions) {
    $ee = $e.Trim()
    if ($ee -eq '') { continue }
    if (-not $ee.StartsWith('.')) { $ee = '.' + $ee }
    $extSet.Add($ee.ToLower()) | Out-Null
}

# Build filename exclude set (match file name only, case-insensitive)
$excludeSet = New-Object System.Collections.Generic.HashSet[string]([System.StringComparer]::OrdinalIgnoreCase)
foreach ($n in $ExcludeFiles) {
    $nn = $n.Trim()
    if ($nn -ne '') { $excludeSet.Add($nn) | Out-Null }
}

$gitRules = Read-GitignoreDirRules $root

# Data structures
$dirDirect = @{}        # dir -> @{Lines; Files}
$dirDirectByExt = @{}   # dir -> ext -> @{Lines; Files}
$dirTotals = @{}        # dir -> @{Lines; Files} (after aggregation)
$children = @{}         # dir -> List[string] children dirs
$parent = @{}           # dir -> parent dir
$extTotals = @{}
$extFiles = @{}
$fileLinesByDir = @{}   # dir -> list of @{Name; Path; Lines}

# Traverse directories without descending into skipped names
$stack = New-Object System.Collections.Generic.Stack[string]
$stack.Push($root)
$allDirs = New-Object System.Collections.Generic.List[string]

while ($stack.Count -gt 0) {
    $dir = $stack.Pop()
    $relSelf = Normalize-RelPath $root $dir
    if ($relSelf -ne '' -and (Should-SkipDir $relSelf $gitRules)) {
        continue
    }
    $allDirs.Add($dir) | Out-Null
    if (-not $children.ContainsKey($dir)) { $children[$dir] = New-Object System.Collections.Generic.List[string] }

    # enumerate subdirs
    $subdirs = @()
    try {
        $subdirs = [System.IO.Directory]::EnumerateDirectories($dir)
    } catch {
        $subdirs = @()
    }
    foreach ($sd in $subdirs) {
        $rel = Normalize-RelPath $root $sd
        if (Should-SkipDir $rel $gitRules) { continue }
        $children[$dir].Add($sd) | Out-Null
        $parent[$sd] = $dir
        $stack.Push($sd)
    }

    # enumerate files for this dir
    if (-not $dirDirect.ContainsKey($dir)) { $dirDirect[$dir] = @{ Lines = 0; Files = 0 } }
    if (-not $dirDirectByExt.ContainsKey($dir)) { $dirDirectByExt[$dir] = @{} }
    try {
        foreach ($fp in [System.IO.Directory]::EnumerateFiles($dir)) {
            $fname = [System.IO.Path]::GetFileName($fp)
            if ($excludeSet.Contains($fname)) { continue }
            $ext = [System.IO.Path]::GetExtension($fp)
            if (-not $extSet.Contains($ext)) { continue }
            $lc = Count-LinesFast $fp
            $dirDirect[$dir].Lines += $lc
            $dirDirect[$dir].Files += 1

            if (-not $dirDirectByExt[$dir].ContainsKey($ext)) {
                $dirDirectByExt[$dir][$ext] = @{ Lines = 0; Files = 0 }
            }
            $dirDirectByExt[$dir][$ext].Lines += $lc
            $dirDirectByExt[$dir][$ext].Files += 1

            if (-not $extTotals.ContainsKey($ext)) { $extTotals[$ext] = 0; $extFiles[$ext] = 0 }
            $extTotals[$ext] += $lc
            $extFiles[$ext] += 1
            if (-not $fileLinesByDir.ContainsKey($dir)) { $fileLinesByDir[$dir] = New-Object System.Collections.Generic.List[object] }
            $fileLinesByDir[$dir].Add([PSCustomObject]@{ Name = [System.IO.Path]::GetFileName($fp); Path = $fp; Lines = $lc; Ext = $ext }) | Out-Null
        }
    } catch {
        # ignore
    }
}

# Sort children lists
foreach ($k in $children.Keys) {
    $sorted = $children[$k] | Sort-Object { [System.IO.Path]::GetFileName($_) }
    $children[$k].Clear()
    foreach ($v in $sorted) { $children[$k].Add($v) | Out-Null }
}

# Compute totals via memoized post-order traversal.
foreach ($d in $allDirs) {
    if (-not $dirDirect.ContainsKey($d)) {
        $dirDirect[$d] = @{ Lines = 0; Files = 0 }
    }
}

$dirTotals = @{}
function Get-DirTotals([string]$dir) {
    if ($dirTotals.ContainsKey($dir)) { return $dirTotals[$dir] }
    $byExt = @{}
    if ($dirDirectByExt.ContainsKey($dir)) {
        foreach ($ek in $dirDirectByExt[$dir].Keys) {
            $st = $dirDirectByExt[$dir][$ek]
            $byExt[$ek] = @{ Lines = $st.Lines; Files = $st.Files }
        }
    }
    $totLines = $dirDirect[$dir].Lines
    $totFiles = $dirDirect[$dir].Files

    $kids = $children[$dir]
    if ($kids) {
        foreach ($k in $kids) {
            $ct = Get-DirTotals $k
            $totLines += $ct.Lines
            $totFiles += $ct.Files
            foreach ($ek in $ct.ByExt.Keys) {
                if (-not $byExt.ContainsKey($ek)) {
                    $byExt[$ek] = @{ Lines = 0; Files = 0 }
                }
                $byExt[$ek].Lines += $ct.ByExt[$ek].Lines
                $byExt[$ek].Files += $ct.ByExt[$ek].Files
            }
        }
    }
    $dirTotals[$dir] = [PSCustomObject]@{ Lines = $totLines; Files = $totFiles; ByExt = $byExt }
    return $dirTotals[$dir]
}

[void](Get-DirTotals $root)

if ($extTotals.Keys.Count -eq 0) {
    Write-Host "No matching files found for extensions: $($Extensions -join ', ')" -ForegroundColor Yellow
    exit 0
}

$topExts = @( ($extTotals.GetEnumerator() | Sort-Object -Property Value -Descending | Select-Object -First 8 | ForEach-Object { $_.Key }) )

$totalFiles = ($extFiles.Values | Measure-Object -Sum).Sum
$totalLines = ($extTotals.Values | Measure-Object -Sum).Sum

Write-Host "" 
Write-Host "Folder stats (counted extensions only; totals include subfolders):" -ForegroundColor Yellow

$treeRows = Build-TreePivotRows $root $children $dirTotals $topExts -IncludeFiles:$Files $fileLinesByDir

# Pre-compute AvgLPF row (by extension + overall) so we can size columns correctly.
$avgByExt = @{}
foreach ($ext in $topExts) {
    $l = 0
    $f = 0
    if ($extTotals.ContainsKey($ext)) { $l = [int]$extTotals[$ext] }
    if ($extFiles.ContainsKey($ext)) { $f = [int]$extFiles[$ext] }
    $avgByExt[$ext] = Format-AvgLPF $l $f
}
$avgTotal = Format-AvgLPF $totalLines $totalFiles -ShowZero

# Total column is rendered as two aligned sub-fields:
#   base:  lines[files]  (with aligned subparts)
#   avg:   AvgLPF (avg lines per file)
$totalLineDigitsWidth = ($treeRows | ForEach-Object { $_.TotalLines.ToString().Length } | Measure-Object -Maximum).Maximum
$totalFileDigitsWidth = ($treeRows | ForEach-Object { $_.TotalFiles.ToString().Length } | Measure-Object -Maximum).Maximum
if (-not $totalLineDigitsWidth) { $totalLineDigitsWidth = 1 }
if (-not $totalFileDigitsWidth) { $totalFileDigitsWidth = 1 }
if ($totalLines.ToString().Length -gt $totalLineDigitsWidth) { $totalLineDigitsWidth = $totalLines.ToString().Length }
if ($totalFiles.ToString().Length -gt $totalFileDigitsWidth) { $totalFileDigitsWidth = $totalFiles.ToString().Length }
$totalBaseWidth = $totalLineDigitsWidth + 2 + $totalFileDigitsWidth

$totalAvgWidth = ($treeRows | Where-Object { $_.Kind -eq 'dir' } | ForEach-Object {
    (Format-AvgLPF $_.TotalLines $_.TotalFiles).Length
} | Measure-Object -Maximum).Maximum
if (-not $totalAvgWidth) { $totalAvgWidth = 0 }
if ($avgTotal.Length -gt $totalAvgWidth) { $totalAvgWidth = $avgTotal.Length }

$nameHeader = 'Path'
$nameWidth = [Math]::Max($nameHeader.Length, ($treeRows | ForEach-Object { $_.Display.Length } | Measure-Object -Maximum).Maximum)
if (-not $nameWidth) { $nameWidth = $nameHeader.Length }

$colWidths = @{}
foreach ($ext in $topExts) {
    $maxCell = ($treeRows | ForEach-Object {
        $c = ''
        if ($_.Cells -and $_.Cells.ContainsKey($ext)) { $c = $_.Cells[$ext] }
        $c.Length
    } | Measure-Object -Maximum).Maximum
    if (-not $maxCell) { $maxCell = 0 }
    $avgLen = 0
    if ($avgByExt.ContainsKey($ext) -and $avgByExt[$ext]) { $avgLen = $avgByExt[$ext].Length }
    $colWidths[$ext] = [Math]::Max($ext.Length, [Math]::Max($maxCell, $avgLen))
}

$totalHeader = 'Total'
$avgHdr = 'AVGLPF'
$totalLeft = $totalHeader + (' ' * [Math]::Max(0, ($totalBaseWidth - $totalHeader.Length)))
$totalRight = (' ' * [Math]::Max(0, ($totalAvgWidth - $avgHdr.Length))) + $avgHdr
$totalHeaderText = $totalLeft + '  ' + $totalRight
$totalWidth = [Math]::Max($totalHeaderText.Length, ($totalBaseWidth + 2 + $totalAvgWidth))

function Pad-Left([string]$s, [int]$w) {
    if ($null -eq $s) { $s = '' }
    if ($s.Length -ge $w) { return $s }
    return (' ' * ($w - $s.Length)) + $s
}

function Pad-Right([string]$s, [int]$w) {
    if ($null -eq $s) { $s = '' }
    if ($s.Length -ge $w) { return $s }
    return $s + (' ' * ($w - $s.Length))
}

function Write-PivotHeader([int]$nameWidth, [string[]]$topExts, $colWidths, [int]$totalWidth) {
    $h = (Pad-Right $nameHeader $nameWidth)
    foreach ($ext in $topExts) {
        $h += '  ' + (Pad-Left $ext $colWidths[$ext])
    }
    $h += '  ' + (Pad-Right $totalHeaderText $totalWidth)
    Write-Host $h -ForegroundColor Cyan

    $s = ('-' * $nameWidth)
    foreach ($ext in $topExts) {
        $s += '  ' + ('-' * $colWidths[$ext])
    }
    $s += '  ' + ('-' * $totalWidth)
    Write-Host $s -ForegroundColor DarkGray
}

Write-PivotHeader $nameWidth $topExts $colWidths $totalWidth

function Write-Spaces([int]$n) {
    if ($n -le 0) { return }
    Write-Host (' ' * $n) -NoNewline
}

function Write-CountCellColored(
    [string]$cell,
    [int]$width,
    [ConsoleColor]$lineColor,
    [ConsoleColor]$fileColor,
    [switch]$Muted
) {
    if ($null -eq $cell) { $cell = '' }
    if ($cell -eq '') {
        Write-Spaces $width
        return
    }
    $pad = $width - $cell.Length
    if ($pad -gt 0) { Write-Spaces $pad }

    if ($Muted.IsPresent) {
        Write-Host $cell -NoNewline -ForegroundColor DarkGray
        return
    }

    $m = [regex]::Match($cell, '^(?<l>\d+)\[(?<f>\d+)\]$')
    if (-not $m.Success) {
        Write-Host $cell -NoNewline -ForegroundColor $lineColor
        return
    }

    Write-Host $m.Groups['l'].Value -NoNewline -ForegroundColor $lineColor
    Write-Host '[' -NoNewline -ForegroundColor DarkGray
    Write-Host $m.Groups['f'].Value -NoNewline -ForegroundColor $fileColor
    Write-Host ']' -NoNewline -ForegroundColor DarkGray
}

function Write-AvgCellColored(
    [string]$avg,
    [int]$width,
    [ConsoleColor]$avgColor,
    [switch]$Muted
) {
    if ($null -eq $avg) { $avg = '' }
    $pad = $width - $avg.Length
    if ($pad -gt 0) { Write-Spaces $pad }
    if ($Muted.IsPresent) {
        Write-Host $avg -NoNewline -ForegroundColor DarkGray
    } else {
        Write-Host $avg -NoNewline -ForegroundColor $avgColor
    }
}

function Write-CountCellPartsColored(
    [int]$lines,
    [int]$files,
    [int]$lineDigitsWidth,
    [int]$fileDigitsWidth,
    [ConsoleColor]$lineColor,
    [ConsoleColor]$fileColor,
    [switch]$Muted
) {
    $l = $lines.ToString()
    $f = $files.ToString()
    $lp = $lineDigitsWidth - $l.Length
    if ($lp -gt 0) { Write-Spaces $lp }

    if ($Muted.IsPresent) {
        Write-Host $l -NoNewline -ForegroundColor DarkGray
        Write-Host '[' -NoNewline -ForegroundColor DarkGray
        $fp = $fileDigitsWidth - $f.Length
        if ($fp -gt 0) { Write-Spaces $fp }
        Write-Host $f -NoNewline -ForegroundColor DarkGray
        Write-Host ']' -NoNewline -ForegroundColor DarkGray
        return
    }

    Write-Host $l -NoNewline -ForegroundColor $lineColor
    Write-Host '[' -NoNewline -ForegroundColor DarkGray
    $fp = $fileDigitsWidth - $f.Length
    if ($fp -gt 0) { Write-Spaces $fp }
    Write-Host $f -NoNewline -ForegroundColor $fileColor
    Write-Host ']' -NoNewline -ForegroundColor DarkGray
}

function Write-TotalCellColored(
    [int]$lines,
    [int]$files,
    [ConsoleColor]$lineColor,
    [ConsoleColor]$fileColor,
    [ConsoleColor]$avgColor,
    [switch]$ShowAvg,
    [switch]$Muted
) {
    $avg = ''
    if ($ShowAvg.IsPresent) {
        $avg = Format-AvgLPF $lines $files
    }
    Write-CountCellPartsColored -lines $lines -files $files -lineDigitsWidth $totalLineDigitsWidth -fileDigitsWidth $totalFileDigitsWidth -lineColor $lineColor -fileColor $fileColor -Muted:$Muted
    Write-Spaces 2
    Write-AvgCellColored -avg $avg -width $totalAvgWidth -avgColor $avgColor -Muted:$Muted
}

foreach ($r in $treeRows) {
    $isFile = ($r.Kind -eq 'file')
    $pathCell = (Pad-Right $r.Display $nameWidth)
    if ($isFile) {
        Write-Host $pathCell -NoNewline -ForegroundColor DarkGray
    } else {
        Write-Host $pathCell -NoNewline
    }

    foreach ($ext in $topExts) {
        Write-Spaces 2
        Write-CountCellColored -cell $r.Cells[$ext] -width $colWidths[$ext] -lineColor Green -fileColor Blue -Muted:$isFile
    }

    Write-Spaces 2
    if ($isFile) {
        Write-TotalCellColored -lines $r.TotalLines -files $r.TotalFiles -lineColor Green -fileColor Blue -avgColor Magenta -Muted
    } else {
        Write-TotalCellColored -lines $r.TotalLines -files $r.TotalFiles -lineColor Green -fileColor Blue -avgColor Magenta -ShowAvg
    }

    Write-Host ''
}

Write-Host ''
Write-Host (Pad-Right 'TOTAL' $nameWidth) -NoNewline -ForegroundColor Green
foreach ($ext in $topExts) {
    $tL = 0
    $tF = 0
    if ($extTotals.ContainsKey($ext)) { $tL = [int]$extTotals[$ext] }
    if ($extFiles.ContainsKey($ext)) { $tF = [int]$extFiles[$ext] }
    Write-Spaces 2
    Write-CountCellColored -cell (Format-Cell $tL $tF -ShowZero) -width $colWidths[$ext] -lineColor Green -fileColor Blue
}
Write-Spaces 2
Write-TotalCellColored -lines $totalLines -files $totalFiles -lineColor Green -fileColor Blue -avgColor Magenta
Write-Host ''

Write-Host (Pad-Right 'AVGLPF' $nameWidth) -NoNewline -ForegroundColor Green
foreach ($ext in $topExts) {
    Write-Spaces 2
    Write-AvgCellColored -avg $avgByExt[$ext] -width $colWidths[$ext] -avgColor Magenta
}
Write-Spaces 2
Write-Spaces $totalBaseWidth
Write-Spaces 2
Write-AvgCellColored -avg $avgTotal -width $totalAvgWidth -avgColor Magenta
Write-Host ''

