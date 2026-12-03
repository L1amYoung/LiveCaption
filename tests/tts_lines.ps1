param([string]$Json, [string]$Dir)
Add-Type -AssemblyName System.Speech
$sc = Get-Content $Json -Raw -Encoding UTF8 | ConvertFrom-Json
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo 16000, ([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen), ([System.Speech.AudioFormat.AudioChannel]::Mono)
New-Item -ItemType Directory -Force $Dir | Out-Null
$i = 0
foreach ($l in $sc.lines) {
  $t = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $t.SelectVoice($l.voice); $t.Rate = [int]$sc.rate
  $t.SetOutputToWaveFile((Join-Path $Dir ("{0:D3}.wav" -f $i)), $fmt)
  $t.Speak($l.text); $t.Dispose(); $i++
}
"$i lines"
