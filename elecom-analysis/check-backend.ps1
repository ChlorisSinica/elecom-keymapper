$ErrorActionPreference = 'Stop'
# Read a conversion map and run a pure array converter. No driver installer,
# device write, key injection, or live application configuration is invoked.
$assembly = [System.Reflection.Assembly]::LoadFrom('C:\Program Files\ELECOM\MouseAssistant\MacroInputProcess.dll')
$flags = [System.Reflection.BindingFlags]'Public,NonPublic,Static'
$type = $assembly.GetType('MacroInputProcess.KeyTypeConverter')
$map = $type.GetField('KeyNameToDriverFuncMap', $flags).GetValue($null)
$converterType = $assembly.GetType('MacroInputProcess.MultiInputConverter')
$method = $converterType.GetMethod('ToMappFunctionConfigData', [System.Reflection.BindingFlags]'Public,NonPublic,Static,Instance')
$target = if ($method.IsStatic) { $null } else { [Activator]::CreateInstance($converterType, $true) }
$rows = foreach ($key in @('KB_F12','KB_F13','KB_F24')) {
    $arguments = [object[]]::new(1)
    $arguments[0] = [string[]]@("Down $key", "Up $key")
    $data = $method.Invoke($target, $arguments)
    [pscustomobject]@{ Key=$key; Exists=$map.ContainsKey($key); DriverFunction=$map[$key].ToString(); Number=[int]$map[$key]; ConvertedData=$data }
}
$rows | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'backend-conversion.json') -Encoding utf8
$rows | Format-List
