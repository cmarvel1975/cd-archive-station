Add-Type -A System.Windows.Forms,System.Drawing
$b=[Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp=New-Object Drawing.Bitmap $b.Width,$b.Height
$g=[Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size)
$p=Get-Process powershell | ? MainWindowTitle -like 'CD Archive Station*' | select -First 1
Add-Type 'using System;using System.Runtime.InteropServices;public struct RECT{public int L,T,R,B;}public static class W{[DllImport("user32.dll")]public static extern bool GetWindowRect(IntPtr h,out RECT r);}' -EA 0
$r=New-Object RECT; if($p){[void][W]::GetWindowRect($p.MainWindowHandle,[ref]$r)} else {$r.L=0;$r.T=0;$r.R=$b.Width;$r.B=$b.Height}
$rect=New-Object Drawing.Rectangle([Math]::Max(0,$r.L),[Math]::Max(0,$r.T),($r.R-$r.L),($r.B-$r.T))
$crop=$bmp.Clone($rect,$bmp.PixelFormat)
$enc=[Drawing.Imaging.ImageCodecInfo]::GetImageEncoders()|?{$_.MimeType -eq 'image/jpeg'}
$ep=New-Object Drawing.Imaging.EncoderParameters 1; $ep.Param[0]=New-Object Drawing.Imaging.EncoderParameter([Drawing.Imaging.Encoder]::Quality,[long]70)
$crop.Save('C:\Users\chris\cdarchive\shot.jpg',$enc,$ep); "OK $($rect.Width)x$($rect.Height)"
