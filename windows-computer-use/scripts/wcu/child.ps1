# Hosts the Remote Desktop control connected to this user's child session, then starts the worker inside it.
param(
    [string]$Dir, [string]$Python, [string]$Cli,
    [int]$Width = 1568, [int]$Height = 882,
    [switch]$Check   # build the control and set it up, but do not connect
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[ComImport, Guid("302D8188-0052-4807-806A-362B628F9AC5"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMsRdpExtendedSettings {
    void set_Property([MarshalAs(UnmanagedType.BStr)] string name, [In, MarshalAs(UnmanagedType.Struct)] ref object value);
    [return: MarshalAs(UnmanagedType.Struct)] object get_Property([MarshalAs(UnmanagedType.BStr)] string name);
}

public class RdpHost : AxHost {
    public RdpHost() : base("8b918b82-7985-4c24-89df-c33ad2bbfbcd") { }
    public object Control_ { get { return GetOcx(); } }
    public void UseChildSession() {
        object yes = true;
        ((IMsRdpExtendedSettings)GetOcx()).set_Property("ConnectToChildSession", ref yes);
    }
}

public class QuietForm : Form {   // appears without taking the keyboard from whatever the user is doing
    protected override bool ShowWithoutActivation { get { return true; } }
}

public static class Sessions {
    [DllImport("wtsapi32.dll", SetLastError = true)] public static extern bool WTSGetChildSessionId(out uint id);
}
'@

$form = New-Object QuietForm
$form.Text = 'WCU Child Desktop'
$form.ClientSize = New-Object Drawing.Size($Width, $Height)
$rdp = New-Object RdpHost
$rdp.Dock = 'Fill'
$form.Controls.Add($rdp)
$null = $form.Handle
$null = $rdp.Handle   # CreateControl does nothing while the window is hidden

$ocx = $rdp.Control_
if ($null -eq $ocx) { throw 'the Remote Desktop control could not be created' }
$ocx.Server = 'localhost'
$ocx.DesktopWidth = $Width
$ocx.DesktopHeight = $Height
$ocx.AdvancedSettings9.EnableCredSspSupport = $true
$ocx.AdvancedSettings9.RedirectClipboard = $false   # the agent must not touch the user's clipboard
$ocx.AdvancedSettings9.RedirectDrives = $false
$ocx.AdvancedSettings9.RedirectPrinters = $false
$ocx.SecuredSettings3.AudioRedirectionMode = 2      # play nothing
$rdp.UseChildSession()
if ($Check) { 'control ready'; $rdp.Dispose(); $form.Dispose(); return }

function Write-State($state, $detail) {
    @{ state = $state; detail = "$detail"; host = $PID } | ConvertTo-Json -Compress |
        Set-Content -Path (Join-Path $Dir 'host.json') -Encoding ascii
}

function Start-Worker($session) {
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $task = $service.NewTask(0)
    $task.Principal.LogonType = 3                   # the signed-in user's own token, no password stored
    $task.Settings.DisallowStartIfOnBatteries = $false
    $task.Settings.StopIfGoingOnBatteries = $false
    $task.Settings.ExecutionTimeLimit = 'PT0S'
    $action = $task.Actions.Create(0)
    $action.Path = $Python
    $action.Arguments = "`"$Cli`" child-worker `"$Dir`""
    $folder = $service.GetFolder('\')
    $registered = $folder.RegisterTaskDefinition('WCU child worker', $task, 6, $null, $null, 3)
    try { $null = $registered.RunEx($null, 4, $session, $null) }   # 4 = run in that session
    finally { $folder.DeleteTask('WCU child worker', 0) }
}

$script:started = 0
$script:elapsed = 0
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 1000
$timer.Add_Tick({
    $script:elapsed++
    try {
        if ($ocx.Connected -eq 1) {
            $id = [uint32]0
            if ([Sessions]::WTSGetChildSessionId([ref]$id) -and $script:elapsed - $script:started -ge 10 `
                    -and -not (Test-Path (Join-Path $Dir 'worker.json'))) {
                $script:started = $script:elapsed
                Start-Worker ([int]$id)
            }
            Write-State 'connected' "session $id"
        } elseif ($ocx.Connected -eq 0 -and $script:elapsed -gt 5) {
            Write-State 'failed' "disconnect reason $($ocx.ExtendedDisconnectReason)"
            $timer.Stop(); $form.Close()
        }
    } catch { Write-State 'error' $_.Exception.Message }
})
$form.Add_Shown({ Write-State 'connecting' ''; $ocx.Connect(); $timer.Start() })
[Windows.Forms.Application]::Run($form)
