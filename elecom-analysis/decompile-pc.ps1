param([string[]]$Names = @('DeviceControl','DeviceControlPropertyCollector','DeviceDetection','MacroInputProcess'))
$ErrorActionPreference = 'Stop'
$decompilerAssembly = Join-Path $PSScriptRoot 'tools/decompiler/ICSharpCode.Decompiler.dll'
[System.Reflection.Assembly]::LoadFrom($decompilerAssembly) | Out-Null
$outputDirectory = Join-Path $PSScriptRoot 'decompiled'
[System.IO.Directory]::CreateDirectory($outputDirectory) | Out-Null
$settings = [ICSharpCode.Decompiler.DecompilerSettings]::new()
$settings.ThrowOnAssemblyResolveErrors = $false
foreach ($name in $Names) {
    if ($name -notmatch '^[A-Za-z0-9]+$') { throw 'Invalid assembly name' }
    $inputFile = Join-Path 'C:\Program Files\ELECOM\MouseAssistant' ($name + '.dll')
    $reader = [ICSharpCode.Decompiler.CSharp.CSharpDecompiler]::new($inputFile, $settings)
    $source = $reader.DecompileWholeModuleAsString()
    [System.IO.File]::WriteAllText((Join-Path $outputDirectory ($name + '.cs')), $source)
    Write-Output "$name : $($source.Length) characters"
}
