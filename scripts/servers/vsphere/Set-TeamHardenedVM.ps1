<#
.SYNOPSIS
Create a vSphere VM for a TeamHardened server, or check (and fix) an existing one.

.DESCRIPTION
For servers installed by hand from a distribution's ISO, without Packer.
Needs VMware PowerCLI (Install-Module VCF.PowerCLI, or VMware.PowerCLI) and
a connection made first: Connect-VIServer <vcenter or esxi host>.

With no VM of that name, it creates one with the settings below, the ISO
connected, and stops: power it on, install the distribution, shut it down
from inside, then run this again with -Installed. On an existing VM it
checks each setting and reports it:

  OK         as it should be
  FIXED      it was not; this run changed it
  NEEDS FIX  it is not; -CheckOnly left it
  STOP VM    it is not, and changing it needs the VM powered off
  MANUAL     it is not, and this script cannot change it: the message says how
  FAILED     the change was refused: the message says why

The settings, and why (docs/servers-by-hand.md explains them):
  - EFI firmware with Secure Boot: the firmware refuses a boot loader or
    kernel nobody signed.
  - VMXNET3 network and paravirtual SCSI: the drivers every supported
    distribution ships, without emulating old hardware.
  - No floppy, serial or parallel port and no USB controller: devices a
    server does not use, each code in the hypervisor a guest can reach.
  - The isolation settings of VMware's security configuration guide: no
    copy and paste or drag and drop through the console, no disk shrinking
    or wiping started from the guest, the guest cannot disconnect its
    devices, one console connection at a time, the host's details hidden
    from the guest, the guest's messages to the host limited in size, and
    the VM's logs rotated.
  - CPU and memory hot add off: a server's size is set while it is off.
  - No snapshots with the VM's memory, which holds its keys and passwords.
  - Once -Installed: the ISO disconnected, so the installer cannot start
    again. Only while powered off: ejecting while the installer runs leaves
    it unable to restart.
  - The port group's security policy (promiscuous mode, MAC changes and
    forged transmits rejected) is checked, not changed: it is shared by
    every VM on it.

Pass the same parameters every time (a small wrapper per deployment keeps
them): -MemoryGB and -CpuCount are only checked when given.

Not yet tried on a real vSphere: report what goes wrong.

.PARAMETER Name
The VM's name: the host's name in the deployment's hosts.yml.

.PARAMETER IsoPath
The installer ISO on a datastore, e.g. "[datastore1] iso/debian-13.8.0-amd64-netinst.iso". Needed to create.

.PARAMETER VMHost
The ESXi host or cluster (resource pool) for a new VM. Needed to create.

.PARAMETER Datastore
The datastore for a new VM's disks. Needed to create.

.PARAMETER PortGroup
The network (port group) for a new VM. Needed to create.

.PARAMETER GuestId
The guest OS type for a new VM. Default other6xLinux64Guest (any Linux with
a 6.x kernel); a closer one (debian12_64Guest, ubuntu64Guest,
rockylinux_64Guest, sles16_64Guest) changes only the defaults vSphere offers.

.PARAMETER MemoryGB
Memory once installed. Default 4.

.PARAMETER InstallMemoryGB
Memory while installing. Default 4; at least 2.

.PARAMETER CpuCount
Virtual CPUs. Default 2.

.PARAMETER DiskGB
The system disk's size, thin. Default 40.

.PARAMETER DataDiskGB
A second disk for the playbook's volumes (storage_disk). 0 adds none.

.PARAMETER Installed
The distribution is installed: disconnect the ISO and lower the memory.

.PARAMETER CheckOnly
Report only; change nothing.

.PARAMETER Start
Power on the VM afterwards, if it is off.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$IsoPath,
    [string]$VMHost,
    [string]$Datastore,
    [string]$PortGroup,
    [string]$GuestId = 'other6xLinux64Guest',
    [double]$MemoryGB = 4,
    [double]$InstallMemoryGB = 4,
    [int]$CpuCount = 2,
    [int]$DiskGB = 40,
    [int]$DataDiskGB = 0,
    [switch]$Installed,
    [switch]$CheckOnly,
    [switch]$Start
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# VMware's security configuration guide's advanced settings for a VM.
$AdvancedSettings = [ordered]@{
    'isolation.tools.copy.disable'         = 'TRUE'
    'isolation.tools.paste.disable'        = 'TRUE'
    'isolation.tools.dnd.disable'          = 'TRUE'
    'isolation.tools.diskShrink.disable'   = 'TRUE'
    'isolation.tools.diskWiper.disable'    = 'TRUE'
    'isolation.device.connectable.disable' = 'TRUE'
    'RemoteDisplay.maxConnections'         = '1'
    'tools.guestlib.enableHostInfo'        = 'FALSE'
    'tools.setInfo.sizeLimit'              = '1048576'
    'log.keepOld'                          = '10'
    'log.rotateSize'                       = '2048000'
}

$script:Results = New-Object System.Collections.ArrayList
function Write-Result([string]$Status, [string]$Message) {
    [void]$script:Results.Add([pscustomobject]@{ Status = $Status; Message = $Message })
    $color = switch ($Status) { 'OK' { 'Green' } 'FIXED' { 'Cyan' } 'FAILED' { 'Red' } default { 'Yellow' } }
    Write-Host ('{0,-10} {1}' -f $Status, $Message) -ForegroundColor $color
}

function Get-TheVM {
    $found = @(Get-VM -Name $Name -ErrorAction SilentlyContinue)
    if ($found.Count -gt 1) { throw "vSphere has $($found.Count) VMs named '$Name'; rename all but one." }
    if ($found.Count -eq 1) { return $found[0] }
    return $null
}

function Test-Setting {
    param([string]$What, [scriptblock]$Test, [scriptblock]$Fix, [string]$Wrong, [switch]$NeedsOff, [string]$Manual)
    if (& $Test) { Write-Result 'OK' $What; return }
    if ($Manual) { Write-Result 'MANUAL' "$What - $Wrong. $Manual"; return }
    if ($CheckOnly) { Write-Result 'NEEDS FIX' "$What - $Wrong"; return }
    if ($NeedsOff -and (Get-TheVM).PowerState -ne 'PoweredOff') {
        Write-Result 'STOP VM' "$What - $Wrong; changing it needs the VM powered off"
        return
    }
    try {
        & $Fix
        if (& $Test) { Write-Result 'FIXED' $What } else { Write-Result 'FAILED' "$What - still $Wrong after the change" }
    } catch { Write-Result 'FAILED' "$What - $($_.Exception.Message)" }
}

function Set-Spec([scriptblock]$Fill) {
    $spec = New-Object VMware.Vim.VirtualMachineConfigSpec
    & $Fill $spec
    (Get-TheVM).ExtensionData.ReconfigVM($spec)
}

if (-not (Get-Command Get-VM -Module VMware.VimAutomation.Core -ErrorAction SilentlyContinue)) {
    Write-Error 'PowerCLI is not installed: Install-Module VCF.PowerCLI -Scope CurrentUser'
    exit 2
}
if (-not $global:DefaultVIServer) {
    Write-Error 'Not connected to vSphere: Connect-VIServer <vcenter or esxi host> first.'
    exit 2
}
if ($InstallMemoryGB -lt 2) {
    Write-Error 'InstallMemoryGB must be at least 2 (REQUIREMENTS.md, "To install").'
    exit 2
}

$vm = Get-TheVM

# --- Create the VM, when there is none --------------------------------------
if (-not $vm) {
    if ($CheckOnly) { Write-Result 'NEEDS FIX' "There is no VM named '$Name'."; exit 1 }
    foreach ($need in 'IsoPath', 'VMHost', 'Datastore', 'PortGroup') {
        if (-not (Get-Variable -Name $need -ValueOnly)) { Write-Error "To create '$Name', give -$need."; exit 2 }
    }
    $memory = [Math]::Max($InstallMemoryGB, $MemoryGB)
    Write-Host "Creating VM '$Name'"
    $vm = New-VM -Name $Name -VMHost $VMHost -Datastore $Datastore -DiskGB $DiskGB -DiskStorageFormat Thin `
        -MemoryGB $memory -NumCpu $CpuCount -GuestId $GuestId -NetworkName $PortGroup -CD
    # Paravirtual SCSI and VMXNET3 instead of the defaults the guest type chose.
    Get-ScsiController -VM $vm | Set-ScsiController -Type ParaVirtual | Out-Null
    Get-NetworkAdapter -VM $vm | Set-NetworkAdapter -Type Vmxnet3 -Confirm:$false | Out-Null
    if ($DataDiskGB -gt 0) { New-HardDisk -VM $vm -CapacityGB $DataDiskGB -StorageFormat Thin | Out-Null }
    Get-CDDrive -VM $vm | Set-CDDrive -IsoPath $IsoPath -StartConnected:$true -Confirm:$false | Out-Null
    Write-Result 'FIXED' "Created '$Name' (${DiskGB} GB thin disk, ISO connected)"
}

# --- Firmware ----------------------------------------------------------------
Test-Setting -What 'EFI firmware' `
    -Wrong 'it boots with BIOS, which has no Secure Boot' `
    -Test { (Get-TheVM).ExtensionData.Config.Firmware -eq 'efi' } `
    -Fix { Set-Spec { param($s) $s.Firmware = 'efi' } } -NeedsOff `
    -Manual $(if ($Installed) { 'Changing the firmware of an installed system stops it booting: create a new VM and reinstall' } else { '' })
Test-Setting -What 'Secure Boot on' -NeedsOff `
    -Wrong 'it is off' `
    -Test { $b = (Get-TheVM).ExtensionData.Config.BootOptions; $b -and $b.EfiSecureBootEnabled } `
    -Fix { Set-Spec { param($s) $s.BootOptions = New-Object VMware.Vim.VirtualMachineBootOptions; $s.BootOptions.EfiSecureBootEnabled = $true } }

# --- Memory and CPUs ---------------------------------------------------------
$wantMemory = if ($Installed) { $MemoryGB } else { [Math]::Max($InstallMemoryGB, $MemoryGB) }
if ($PSBoundParameters.ContainsKey('MemoryGB') -or -not $Installed) {
    Test-Setting -What ("Memory {0} GB" -f $wantMemory) -NeedsOff `
        -Wrong ('it has {0} GB' -f $vm.MemoryGB) `
        -Test { (Get-TheVM).MemoryGB -eq $wantMemory } `
        -Fix { Set-VM -VM (Get-TheVM) -MemoryGB $wantMemory -Confirm:$false | Out-Null }
}
if ($PSBoundParameters.ContainsKey('CpuCount')) {
    Test-Setting -What "$CpuCount virtual CPUs" -NeedsOff `
        -Wrong ('it has {0}' -f $vm.NumCpu) `
        -Test { (Get-TheVM).NumCpu -eq $CpuCount } `
        -Fix { Set-VM -VM (Get-TheVM) -NumCpu $CpuCount -Confirm:$false | Out-Null }
}
Test-Setting -What 'CPU and memory hot add off' -NeedsOff `
    -Wrong 'one of them is on' `
    -Test { $c = (Get-TheVM).ExtensionData.Config; -not $c.CpuHotAddEnabled -and -not $c.MemoryHotAddEnabled } `
    -Fix { Set-Spec { param($s) $s.CpuHotAddEnabled = $false; $s.MemoryHotAddEnabled = $false } }

# --- Devices -----------------------------------------------------------------
foreach ($nic in @(Get-NetworkAdapter -VM $vm)) {
    $nicName = $nic.Name
    Test-Setting -What "$nicName VMXNET3" -NeedsOff `
        -Wrong ('it is {0}' -f $nic.Type) `
        -Test { (Get-NetworkAdapter -VM (Get-TheVM) -Name $nicName).Type -eq 'Vmxnet3' } `
        -Fix { Get-NetworkAdapter -VM (Get-TheVM) -Name $nicName | Set-NetworkAdapter -Type Vmxnet3 -Confirm:$false | Out-Null }

    # The port group's security policy: checked only, as other VMs share it.
    try {
        $pg = $nic.NetworkName
        $policy = $null
        $vdpg = Get-VDPortgroup -Name $pg -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($vdpg) {
            $p = Get-VDSecurityPolicy -VDPortgroup $vdpg
            $policy = @($p.AllowPromiscuous, $p.MacChanges, $p.ForgedTransmits)
        } else {
            $vpg = Get-VirtualPortGroup -VM (Get-TheVM) -Name $pg -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($vpg) {
                $p = Get-SecurityPolicy -VirtualPortGroup $vpg
                $policy = @($p.AllowPromiscuous, $p.MacChanges, $p.ForgedTransmits)
            }
        }
        if ($null -eq $policy) {
            Write-Result 'MANUAL' "Port group '$pg' - its security policy could not be read; check that promiscuous mode, MAC changes and forged transmits are rejected"
        } elseif ($policy -contains $true) {
            Write-Result 'MANUAL' (("Port group '$pg' - promiscuous {0}, MAC changes {1}, forged transmits {2}: " +
                'reject all three unless a VM on it needs them, so a VM taken over cannot read or send as others') -f
                $policy[0], $policy[1], $policy[2])
        } else {
            Write-Result 'OK' "Port group '$pg' rejects promiscuous mode, MAC changes and forged transmits"
        }
    } catch { Write-Result 'MANUAL' "Port group - could not be read: $($_.Exception.Message)" }
}

foreach ($ctrl in @(Get-ScsiController -VM $vm)) {
    $ctrlName = $ctrl.Name
    Test-Setting -What "$ctrlName paravirtual" -NeedsOff `
        -Wrong ('it is {0}; changing it on an installed system is safe only if the distribution has the pvscsi driver in its start-up image' -f $ctrl.Type) `
        -Test { (Get-ScsiController -VM (Get-TheVM) -Name $ctrlName).Type -eq 'ParaVirtual' } `
        -Fix { Get-ScsiController -VM (Get-TheVM) -Name $ctrlName | Set-ScsiController -Type ParaVirtual | Out-Null } `
        -Manual $(if ($Installed) { 'Leave it, or change it with the VM off and test that it boots' } else { '' })
}

foreach ($kind in 'VirtualFloppy', 'VirtualSerialPort', 'VirtualParallelPort', 'VirtualUSBController', 'VirtualUSBXHCIController') {
    $kindName = $kind
    Test-Setting -What ("No {0}" -f ($kind -replace '^Virtual', '')) -NeedsOff `
        -Wrong 'one is attached, which a server does not use' `
        -Test { -not @((Get-TheVM).ExtensionData.Config.Hardware.Device | Where-Object { $_.GetType().Name -eq $kindName }).Count } `
        -Fix {
            $spec = New-Object VMware.Vim.VirtualMachineConfigSpec
            $changes = @()
            foreach ($dev in @((Get-TheVM).ExtensionData.Config.Hardware.Device | Where-Object { $_.GetType().Name -eq $kindName })) {
                $c = New-Object VMware.Vim.VirtualDeviceConfigSpec
                $c.Operation = 'remove'
                $c.Device = $dev
                $changes += $c
            }
            $spec.DeviceChange = $changes
            (Get-TheVM).ExtensionData.ReconfigVM($spec)
        }
}

# --- Isolation settings ------------------------------------------------------
foreach ($key in $AdvancedSettings.Keys) {
    $want = $AdvancedSettings[$key]
    $settingKey = $key
    Test-Setting -What "$key = $want" `
        -Wrong 'it is not set so' `
        -Test { $a = Get-AdvancedSetting -Entity (Get-TheVM) -Name $settingKey; $a -and [string]$a.Value -eq $want } `
        -Fix { New-AdvancedSetting -Entity (Get-TheVM) -Name $settingKey -Value $want -Force -Confirm:$false | Out-Null }
}

# --- Snapshots with memory ---------------------------------------------------
$memorySnapshots = @(Get-Snapshot -VM $vm -ErrorAction SilentlyContinue | Where-Object { $_.PowerState -eq 'PoweredOn' })
if ($memorySnapshots.Count -gt 0) {
    Write-Result 'MANUAL' (("Snapshots with memory - {0} hold the VM's memory, with its keys and passwords: " +
        'delete them once not needed (Remove-Snapshot).') -f $memorySnapshots.Count)
} else {
    Write-Result 'OK' "No snapshots holding the VM's memory"
}

# --- After the install: the ISO out -------------------------------------------
foreach ($cd in @(Get-CDDrive -VM $vm)) {
    if ($Installed) {
        $cdName = $cd.Name
        Test-Setting -What "$cdName ISO disconnected" -NeedsOff `
            -Wrong 'an ISO is still connected' `
            -Test { $d = Get-CDDrive -VM (Get-TheVM) -Name $cdName; -not $d.IsoPath -and -not $d.ConnectionState.StartConnected } `
            -Fix { Get-CDDrive -VM (Get-TheVM) -Name $cdName | Set-CDDrive -NoMedia -StartConnected:$false -Confirm:$false | Out-Null }
    } else {
        Write-Result 'OK' "$($cd.Name): the installer ISO stays until -Installed"
    }
}

# --- Start ---------------------------------------------------------------------
if ($Start -and -not $CheckOnly -and (Get-TheVM).PowerState -eq 'PoweredOff') {
    Start-VM -VM (Get-TheVM) | Out-Null
    Write-Result 'FIXED' 'Powered on'
}

$counts = $script:Results | Group-Object Status | ForEach-Object { '{0} {1}' -f $_.Count, $_.Name }
Write-Host ''
Write-Host ("'{0}': {1}" -f $Name, ($counts -join ', '))
if (-not $Installed) {
    Write-Host 'Next: power on, install the distribution (leave the disk space the playbook needs, docs/servers-by-hand.md), install open-vm-tools, shut it down from inside, then run this again with -Installed.'
}
if (@(Get-HardDisk -VM (Get-TheVM)).Count -gt 1) {
    Write-Host 'A second disk: set storage_disk for this host to it (usually /dev/sdb; check with lsblk).'
}
if ($script:Results | Where-Object { $_.Status -eq 'FAILED' }) { exit 2 }
if ($script:Results | Where-Object { @('NEEDS FIX', 'STOP VM') -contains $_.Status }) { exit 1 }
exit 0
