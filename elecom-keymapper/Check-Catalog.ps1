param([Parameter(Mandatory=$true)][string]$DefinitionPath)
$ErrorActionPreference='Stop'
# Pure conversion only. No manufacturer device/driver objects are constructed.
$mapperInstall=Join-Path $env:ProgramFiles 'ELECOM\MouseAssistant'
foreach($mapperDll in @('ReferenceSource','JsonIO','Newtonsoft.Json','LogProvider','ShortcutDefinitionReader','MacroInputProcess')) {
 [System.Reflection.Assembly]::LoadFrom((Join-Path $mapperInstall ($mapperDll+'.dll'))) | Out-Null
}
$mapperDefinitions=[Newtonsoft.Json.JsonConvert]::DeserializeObject([IO.File]::ReadAllText($DefinitionPath),[ShortcutDefinitionReader.ShortcutDefinition[]])
$mapperLoaderType=[ShortcutDefinitionReader.InputKeyLoader]
$mapperLoaderType.GetField('_assigningFunction',[System.Reflection.BindingFlags]'NonPublic,Static').SetValue($null,$mapperDefinitions)
$mapperLoader=[System.Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($mapperLoaderType)
$mapperPlain=Get-Content -LiteralPath $DefinitionPath -Raw | ConvertFrom-Json
$mapperRows=foreach($mapperGroup in $mapperPlain | Where-Object { $_.high_order -in @(4,255) }) {
 foreach($mapperItem in $mapperGroup.lower_item) {
  $mapperNumber=([int]$mapperGroup.high_order -shl 8)+[int]$mapperItem.low_order
  try {
   $mapperKeys=$mapperLoader.SearchFunctionInputKey($mapperNumber)
   $mapperConverted=[MacroInputProcess.MultiInputConverter]::ToMappFunctionConfigData($mapperKeys)
   @{number=$mapperNumber;meta=$mapperItem.meta;commands=$mapperKeys;converted=$mapperConverted;nonzero=(@($mapperConverted | Where-Object {$_ -ne 0}).Count -gt 0)}
  } catch { @{number=$mapperNumber;meta=$mapperItem.meta;error=$_.Exception.Message;nonzero=$false} }
 }
}
$mapperRows | ConvertTo-Json -Depth 5
