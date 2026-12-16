# A throwaway window for live tests; logs what happens to it.
param([string]$Log)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object Windows.Forms.Form
$f.Text = 'WCU Test Form'; $f.Size = '520,360'; $f.StartPosition = 'CenterScreen'; $f.TopMost = $true
function Add($type, $x, $y, $w, $text, $name) {
    $c = New-Object "Windows.Forms.$type"
    $c.Location = "$x,$y"; $c.Width = $w; $c.Text = $text; if ($name) { $c.AccessibleName = $name }
    $f.Controls.Add($c); $c
}
$null = Add Label 20 20 80 'Subject'
$subject = Add TextBox 110 18 360 '' 'Subject'
$null = Add Label 20 60 80 'Password'
$pw = Add TextBox 110 58 360 '' 'Password'; $pw.UseSystemPasswordChar = $true
$save = Add Button 20 110 120 'Save'
$del = Add Button 160 110 160 'Delete everything'
$status = Add Label 20 160 450 'Idle'
# A toolbar button has no window of its own: only a posted click or an accessibility command reaches it.
$bar = New-Object Windows.Forms.ToolStrip; $bar.Dock = 'Bottom'
$ping = $bar.Items.Add('Ping'); $ping.Add_Click({ Add-Content -Path $Log -Value 'ping' -Encoding utf8 })
$f.Controls.Add($bar)
$save.Add_Click({ $status.Text = 'Saved: ' + $subject.Text; Add-Content -Path $Log -Value ('saved:' + $subject.Text) -Encoding utf8 })
$del.Add_Click({ Add-Content -Path $Log -Value 'deleted' -Encoding utf8 })
$f.Add_Shown({ $f.Activate(); $subject.Focus(); Add-Content -Path $Log -Value 'shown' -Encoding utf8 })
$timer = New-Object Windows.Forms.Timer; $timer.Interval = 90000; $timer.Add_Tick({ $f.Close() }); $timer.Start()
[void]$f.ShowDialog()
