# Local Windows APIs only. The parent supplies a numeric HWND and an operation.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Drawing, System.Runtime.WindowsRuntime
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MonitorWindow {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Rect rect);
    public struct Rect {public int left, top, right, bottom;}
}
'@

function Get-BrowserAddress([IntPtr]$handle) {
    $root = [Windows.Automation.AutomationElement]::FromHandle($handle)
    $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
    $pending = [Collections.Queue]::new()
    $pending.Enqueue($root)
    # Visit browser chrome only, never enter a web document or inspect its controls.
    $budget = 220
    while ($pending.Count -and $budget -gt 0) {
        $node = $walker.GetFirstChild($pending.Dequeue())
        while ($node -and $budget-- -gt 0) {
            $info = $node.Current
            $type = $info.ControlType.ProgrammaticName
            if ($type -eq 'ControlType.Edit' -and !$info.IsPassword -and !$info.HasKeyboardFocus -and
                ($info.AutomationId -in 'addressEditBox','urlbar-input','omnibox','address-bar' -or
                 $info.Name -match 'address and search|search or enter address|address bar|地址和搜索|搜索或输入地址|地址栏')) {
                return $node.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
            }
            if ($type -notin 'ControlType.Document','ControlType.Tab','ControlType.List','ControlType.Menu','ControlType.Edit') {
                $pending.Enqueue($node)
            }
            $node = $walker.GetNextSibling($node)
        }
    }
}

function Wait-WindowsOperation($operation, [Type]$resultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'
    } | Select-Object -First 1
    return $method.MakeGenericMethod($resultType).Invoke($null, @($operation)).GetAwaiter().GetResult()
}

function Read-LocalBitmap([Drawing.Bitmap]$bitmap) {
    $null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if (!$engine) { throw 'OCR unavailable' }
    $memory = [IO.MemoryStream]::new()
    try {
        $bitmap.Save($memory, [Drawing.Imaging.ImageFormat]::Bmp)
        $memory.Position = 0
        $stream = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
        $decoder = Wait-WindowsOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $image = Wait-WindowsOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-WindowsOperation ($engine.RecognizeAsync($image)) ([Windows.Media.Ocr.OcrResult])
        return $result.Text
    } finally {
        if ($image) { $image.Dispose() }
        if ($stream) { $stream.Dispose() }
        $memory.Dispose()
    }
}

function Read-WindowKeywords([IntPtr]$handle) {
    $rect = [MonitorWindow+Rect]::new()
    if (![MonitorWindow]::GetWindowRect($handle, [ref]$rect)) { return }
    $width = $rect.right - $rect.left
    $height = $rect.bottom - $rect.top
    if ($width -lt 30 -or $height -lt 30 -or $width -gt 4096 -or $height -gt 4096) { return }
    $bitmap = [Drawing.Bitmap]::new($width, $height, [Drawing.Imaging.PixelFormat]::Format32bppRgb)
    try {
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        $dc = $graphics.GetHdc()
        try { $ok = [MonitorWindow]::PrintWindow($handle, $dc, 2) }
        finally { $graphics.ReleaseHdc($dc); $graphics.Dispose() }
        if ($ok -and [MonitorWindow]::GetForegroundWindow() -eq $handle) { Read-LocalBitmap $bitmap }
    } finally { $bitmap.Dispose() }
}

while ($line = [Console]::ReadLine()) {
    $answer = ''
    try {
        $action, $number = $line.Split(' ')
        $handle = [IntPtr]::new([long]$number)
        if ($handle -ne [IntPtr]::Zero -and [MonitorWindow]::GetForegroundWindow() -eq $handle) {
            if ($action -eq 'address') { $answer = Get-BrowserAddress $handle }
            if ($action -eq 'ocr') { $answer = Read-WindowKeywords $handle }
        }
    } catch { $answer = $null }
    [Console]::WriteLine((ConvertTo-Json -InputObject $answer -Compress))
    $answer = $null
}
