param([string]$ImagePath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$fileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$ocrType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$languageType = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$bridge = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Read-Operation($Operation, $Result) {
    $task = $bridge.MakeGenericMethod($Result).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}
$engine = $ocrType::TryCreateFromLanguage($languageType::new('zh-Hans'))
if (-not $engine) { return }
if ($ImagePath) {
    $file = Read-Operation ($fileType::GetFileFromPathAsync($ImagePath)) $fileType
    $stream = Read-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) $streamType
} else {
    $memory = [System.IO.MemoryStream]::new()
    [Console]::OpenStandardInput().CopyTo($memory)
    $memory.Position = 0
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
}
try {
    $decoder = Read-Operation ($decoderType::CreateAsync($stream)) $decoderType
    $bitmap = Read-Operation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
    $result = Read-Operation ($engine.RecognizeAsync($bitmap)) $resultType
    foreach ($line in $result.Lines) {
        foreach ($word in $line.Words) {
            $r = $word.BoundingRect
            [PSCustomObject]@{t=$word.Text; x=[int]$r.X; y=[int]$r.Y; w=[int]$r.Width; h=[int]$r.Height} | ConvertTo-Json -Compress
        }
        Write-Output ''
    }
} finally {
    $stream.Dispose()
}
