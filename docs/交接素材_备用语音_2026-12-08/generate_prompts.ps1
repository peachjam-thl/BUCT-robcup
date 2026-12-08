param([switch]$Force)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$manifestPath = Join-Path $PSScriptRoot 'prompts.json'
$promptSet = [IO.File]::ReadAllText($manifestPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
$entries = @($promptSet.PSObject.Properties)
if ($entries.Count -ne 17) { throw 'Expected exactly 17 prompts.' }
foreach ($entry in $entries) {
    $path = Join-Path $PSScriptRoot ($entry.Name + '.wav')
    if ((Test-Path -LiteralPath $path) -and -not $Force) {
        throw "Already exists (use -Force to regenerate): $path"
    }
}
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $synth.SelectVoice('Microsoft Huihui Desktop')
    $synth.Rate = 0
    $synth.Volume = 80
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo -ArgumentList @(
        16000,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono
    )
    foreach ($entry in $entries) {
        $path = Join-Path $PSScriptRoot ($entry.Name + '.wav')
        $synth.SetOutputToWaveFile($path, $format)
        $synth.Speak([string]$entry.Value)
        $synth.SetOutputToNull()
        Write-Output $entry.Name
    }
} finally {
    $synth.Dispose()
}
