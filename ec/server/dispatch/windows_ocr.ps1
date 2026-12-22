param([Parameter(Mandatory=$true)][string]$ImagePath)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
function Await-Result($Operation,$ResultType){
 $method=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'} | Select-Object -First 1
 $task=$method.MakeGenericMethod($ResultType).Invoke($null,@($Operation))
 $task.Wait()
 return $task.Result
}
$file=Await-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream=Await-Result ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try{
 $decoder=Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
 $bitmap=Await-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
 try{
  $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  if($null -eq $engine){$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages[0])}
  if($null -eq $engine){throw 'No installed OCR language'}
  $result=Await-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $words=@($result.Lines | ForEach-Object {$_.Words} | Sort-Object {$_.BoundingRect.Y},{$_.BoundingRect.X})
  $rows=New-Object 'System.Collections.Generic.List[object]'
  foreach($word in $words){
   $center=$word.BoundingRect.Y+$word.BoundingRect.Height/2
   $row=$rows | Where-Object {[Math]::Abs($_.Y-$center) -lt 16} | Select-Object -First 1
   if($null -eq $row){$row=@{Y=$center;Words=(New-Object 'System.Collections.Generic.List[object]')};$rows.Add($row)}
   $row.Words.Add($word)
  }
  $lines=@($rows | Sort-Object {$_.Y} | ForEach-Object {
   $line='';$right=-100
   foreach($word in ($_.Words | Sort-Object {$_.BoundingRect.X})){
    if($line.Length -gt 0 -and $word.BoundingRect.X-$right -ge 12){$line+=' '}
    $line+=$word.Text;$right=$word.BoundingRect.X+$word.BoundingRect.Width
   }
   $line
  })
  @{text=$lines -join "`n"} | ConvertTo-Json -Compress
 }finally{$bitmap.Dispose()}
}finally{$stream.Dispose()}
