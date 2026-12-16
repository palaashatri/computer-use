# Stands in for a full-screen game: sits on top, keeps focus, and logs any input that reaches it.
param([string]$Log)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$f = New-Object Windows.Forms.Form
$f.Text = 'Pretend Game'; $f.Size = '900,700'; $f.StartPosition = 'CenterScreen'; $f.TopMost = $true
$f.BackColor = 'Black'; $f.KeyPreview = $true
$f.Add_KeyDown({ Add-Content -Path $Log -Value ('key ' + $_.KeyCode) })
$f.Add_MouseDown({ Add-Content -Path $Log -Value 'mouse' })
$f.Add_Shown({ $f.Activate(); Add-Content -Path $Log -Value 'shown' })
$timer = New-Object Windows.Forms.Timer; $timer.Interval = 90000; $timer.Add_Tick({ $f.Close() }); $timer.Start()
[void]$f.ShowDialog()
