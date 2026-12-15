param(
    [string]$Text = 'What time is it?',
    [string]$OutputPath = (Join-Path $PSScriptRoot '../logs/what-time.wav')
)
# Offline Windows speech synthesis: writes a WAV, does not play on speakers.
Add-Type -AssemblyName System.Speech
$speaker = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        16000,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono
    )
    $speaker.SetOutputToWaveFile([System.IO.Path]::GetFullPath($OutputPath), $format)
    $speaker.Speak($Text)
} finally {
    $speaker.Dispose()
}
Write-Output "Created $OutputPath"
