# =============================================================================
# tcp-relay.ps1 — pipe ssh's connection to a host through Windows
#
# ssh in WSL starts this as its ProxyCommand (ansible-playbook-wsl.sh):
#   powershell.exe -File tcp-relay.ps1 <host> <port>
# It connects from Windows, which can reach Packer's SSH proxy on its own
# 127.0.0.1 and the VMs on Hyper-V's Default Switch, and copies bytes both
# ways between that connection and its own standard input and output, which
# WSL connects to ssh. ssh still encrypts end to end and checks the host's
# key: this only carries the bytes.
#
# WSL cannot connect itself: Windows' 127.0.0.1 is not WSL's, and WSL's
# network and the Default Switch are two NATs behind Windows, which does not
# forward between them (enabling that needs an administrator, and opens the
# path for every program).
# =============================================================================
param(
  [Parameter(Mandatory = $true)][string]$TargetHost,
  [Parameter(Mandatory = $true)][int]$Port
)
$ErrorActionPreference = 'Stop'

$client = New-Object System.Net.Sockets.TcpClient
$client.NoDelay = $true
$client.Connect($TargetHost, $Port)
$net = $client.GetStream()

# Raw streams: PowerShell's own pipeline would treat the bytes as text.
$stdin = [Console]::OpenStandardInput()
$stdout = [Console]::OpenStandardOutput()

$toHost = $stdin.CopyToAsync($net)
$fromHost = $net.CopyToAsync($stdout)

# ssh closed its side: tell the host no more is coming, then let the host's
# answer finish. The host closed: done.
$done = [System.Threading.Tasks.Task]::WaitAny(@($toHost, $fromHost))
if ($done -eq 0) {
  $client.Client.Shutdown([System.Net.Sockets.SocketShutdown]::Send)
  $fromHost.Wait()
}
$stdout.Flush()
$client.Close()
