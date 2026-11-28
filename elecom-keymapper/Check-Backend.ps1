param([Parameter(Mandatory=$true)][string]$DefinitionPath)
$ErrorActionPreference = 'Stop'
# Pure preset lookup and array conversion in this process only. No driver calls.
$mapperInstall = Join-Path $env:ProgramFiles 'ELECOM\MouseAssistant'
foreach ($mapperDll in @('ReferenceSource','JsonIO','Newtonsoft.Json','LogProvider','ShortcutDefinitionReader','MacroInputProcess')) {
    [System.Reflection.Assembly]::LoadFrom((Join-Path $mapperInstall ($mapperDll + '.dll'))) | Out-Null
}
$mapperDefinitions = [Newtonsoft.Json.JsonConvert]::DeserializeObject([IO.File]::ReadAllText($DefinitionPath), [ShortcutDefinitionReader.ShortcutDefinition[]])
$mapperFlags = [System.Reflection.BindingFlags]'NonPublic,Static'
$mapperLoaderType = [ShortcutDefinitionReader.InputKeyLoader]
$mapperLoaderType.GetField('_assigningFunction',$mapperFlags).SetValue($null,$mapperDefinitions)
$mapperLoader = [System.Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($mapperLoaderType)
$mapperRows = foreach ($mapperN in 13..24) {
    $mapperNumber = 0xFF00 + 96 + $mapperN
    $mapperKeys = $mapperLoader.SearchFunctionInputKey($mapperNumber)
    $mapperConverted = [MacroInputProcess.MultiInputConverter]::ToMappFunctionConfigData($mapperKeys)
    if ($mapperKeys.Count -ne 2 -or $mapperKeys[0] -ne ('Down KB_F' + $mapperN) -or $mapperConverted[8] -ne (8303 + $mapperN)) {
        throw ('Backend conversion failed for F' + $mapperN)
    }
    @{ key = ('F' + $mapperN); function_number = $mapperNumber; commands = $mapperKeys; converted = $mapperConverted }
}
$mapperRows | ConvertTo-Json -Depth 5
