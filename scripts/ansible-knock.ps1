# ansible-knock.ps1 — knock then run ansible-playbook (PowerShell / Windows)
#
# When port_knocking_enabled: true, the SSH port is closed to the public
# internet. This script sends the knock sequence to open SSH for this machine's
# IP before handing off to ansible-playbook. All arguments are forwarded as-is.
#
# Usage (from WSL or PowerShell with Ansible accessible via WSL):
#   .\scripts\ansible-knock.ps1 playbook.yml --ask-vault-pass
#   .\scripts\ansible-knock.ps1 playbook.yml --tags firewall,knockd --ask-vault-pass
#
# This script sends TCP knock packets natively using .NET sockets — no external
# knock client is required. Ansible is invoked via WSL (Windows Subsystem for
# Linux), which is the supported way to run Ansible on Windows.
#
# Override knock target or sequence via environment variables:
#   $env:KNOCK_HOST = "203.0.113.5"
#   $env:KNOCK_SEQUENCE = "7000 8000 9000"
#   .\scripts\ansible-knock.ps1 playbook.yml --ask-vault-pass

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir

# ---------------------------------------------------------------------------
# Read configuration from group_vars
# ---------------------------------------------------------------------------

if (-not $env:KNOCK_HOST) {
    $quickstartFiles = Get-ChildItem -Path "$RepoRoot\group_vars\all\*.yml" -ErrorAction SilentlyContinue
    $hostname = $null
    foreach ($file in $quickstartFiles) {
        foreach ($line in (Get-Content $file)) {
            if ($line -match '^\s*server_hostname:\s*"?([^"#]+)"?' -and $line -notmatch 'server\.example\.com') {
                $hostname = $Matches[1].Trim()
                break
            }
        }
        if ($hostname) { break }
    }
    if (-not $hostname) {
        Write-Error @"
Could not determine server_hostname from group_vars\all\quickstart.yml .
Set server_hostname in quickstart.yml, or set the environment variable:
  `$env:KNOCK_HOST = "your-server.example.com"
"@
        exit 1
    }
    $KnockHost = $hostname
} else {
    $KnockHost = $env:KNOCK_HOST
}

if (-not $env:KNOCK_SEQUENCE) {
    # Parse port_knocking_sequence from YAML using a simple regex approach
    # (avoids requiring a Python/YAML dependency in PowerShell).
    $inSequence = $false
    $ports = @()
    $allFiles = Get-ChildItem -Path "$RepoRoot\group_vars\all\*.yml" -ErrorAction SilentlyContinue
    foreach ($file in $allFiles) {
        foreach ($line in (Get-Content $file)) {
            if ($line -match '^\s*port_knocking_sequence:') {
                $inSequence = $true
                continue
            }
            if ($inSequence) {
                if ($line -match '^\s*-\s*(\d+)') {
                    $ports += $Matches[1]
                } elseif ($line -match '^\S') {
                    $inSequence = $false
                }
            }
        }
    }
    if ($ports.Count -eq 0) {
        Write-Error @"
Could not read port_knocking_sequence from group_vars\all\features.yml .
Set port_knocking_sequence there, or set the environment variable:
  `$env:KNOCK_SEQUENCE = "7000 8000 9000"
"@
        exit 1
    }
    $KnockSequence = $ports
} else {
    $KnockSequence = $env:KNOCK_SEQUENCE -split '\s+'
}

# ---------------------------------------------------------------------------
# Send the knock sequence using .NET TCP sockets
#
# Each knock is a TCP SYN to the target port. The connection will be refused
# (the ports are closed) — that's expected. knockd on the server sees the
# SYN in the firewall log and records it as part of the sequence. We use a
# short timeout and silently ignore the connection failure.
# ---------------------------------------------------------------------------

Write-Host "Knocking $KnockHost with sequence: $($KnockSequence -join ' ')"

foreach ($port in $KnockSequence) {
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $connect = $tcp.BeginConnect($KnockHost, [int]$port, $null, $null)
        # Wait up to 200ms — enough for the SYN to reach the server.
        # The connection will fail (port is closed) but the SYN is what matters.
        $null = $connect.AsyncWaitHandle.WaitOne(200, $false)
        $tcp.Close()
    } catch {
        # Connection refused is expected — the knock was received.
    }
    # Brief pause between knocks to ensure knockd processes them in order.
    Start-Sleep -Milliseconds 100
}

# Pause to allow the UFW rule to take effect before Ansible connects.
Start-Sleep -Seconds 1

# ---------------------------------------------------------------------------
# Run ansible-playbook via WSL
#
# Ansible does not run natively on Windows. WSL (Windows Subsystem for Linux)
# is the supported path — the Ubuntu distribution inside WSL has Ansible
# installed via apt. wsl.exe translates the Windows path to a Linux path
# automatically when the repo is on a Windows filesystem.
# ---------------------------------------------------------------------------

# Convert the repo root to a WSL-compatible path
$WslRepoRoot = wsl.exe wslpath -a ($RepoRoot -replace '\\', '/')

# Log in to each host once with its TOTP code (ansible-playbook cannot type
# it), while the knock still holds the port open; Ansible reuses these
# connections. The playbook's own -i/--inventory and -l/--limit apply.
$ConnectArgs = @()
for ($i = 0; $i -lt $args.Count; $i++) {
    if ($args[$i] -in @('-i', '--inventory', '-l', '--limit') -and $i + 1 -lt $args.Count) {
        $ConnectArgs += $args[$i], $args[$i + 1]
    } elseif ($args[$i] -match '^--(inventory|limit)=') {
        $ConnectArgs += $args[$i]
    }
}
& wsl.exe bash -c "cd '$WslRepoRoot' && scripts/ansible-connect.py $($ConnectArgs -join ' ')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Running: ansible-playbook $($args -join ' ')"
& wsl.exe bash -c "cd '$WslRepoRoot' && ansible-playbook $($args -join ' ')"
exit $LASTEXITCODE
