<#
.SYNOPSIS
Create a Hyper-V VM for a TeamHardened server, or check (and fix) an existing one.

.DESCRIPTION
For servers installed by hand from a distribution's ISO, without Packer.
With no VM of that name, it creates one with the settings below, the ISO
attached, and stops: start it, install the distribution, then run this
again. On an existing VM it checks each setting and reports it:

  OK         as it should be
  FIXED      it was not; this run changed it
  NEEDS FIX  it is not; -CheckOnly left it
  STOP VM    it is not, and changing it needs the VM off: shut it down
             from inside, then run this again
  MANUAL     it is not, and this script cannot change it: the message says how
  FAILED     the change was refused: the message says why

The settings, and why (docs/servers-by-hand.md explains them for a reader
new to Hyper-V):
  - Generation 2 with Secure Boot and the Microsoft UEFI Certificate
    Authority template, which signs the Linux boot loaders (shim): the
    firmware refuses a boot loader or kernel nobody signed.
  - Static memory. The playbook sizes its services by the memory the guest
    sees; with dynamic memory that changes under it. Installers need more
    than the system they install (REQUIREMENTS.md, "To install"), so the VM
    gets -InstallMemoryGB until the distribution's boot entry exists (or
    -Installed is given), and -MemoryGB afterwards.
  - A static MAC address: the guest names its network by it, and Hyper-V
    Replica and DHCP reservations keep it.
  - DHCP guard and router guard on, MAC address spoofing off: a VM taken
    over cannot answer the network's DHCP requests, announce itself as the
    router, or send as another machine.
  - Automatic stop action ShutDown, not Save: a saved VM leaves its memory,
    with its keys and passwords in it, in a file on the host.
  - Production checkpoints only (or none), never standard ones, which save
    the memory too and, restored, roll the system back to an older state.
  - The Guest Service Interface off: it lets the host copy files into the
    guest, a way past every permission inside it.
  - A dynamic VHDX with 1 MB blocks, the size Microsoft advises for Linux
    file systems (the default 32 MB makes the file grow in large steps).
  - Once installed: the ISO ejected and the disk first in the boot order,
    so the installer cannot start again at a reboot. An installer writes the
    distribution's own boot entry, which is how this script tells; a VM
    made from a disk image (a cloud image, a copied VHDX) has none, as its
    disk boots through the fallback \EFI\BOOT\BOOTX64.EFI: pass -Installed. Only while the VM is
    off: ejecting while the installer runs leaves it unable to restart
    ("Failed to execute shutdown binary").

Pass the same parameters on every run (a small wrapper script per
deployment, listing each VM, keeps them): -MemoryGB, -CpuCount and -VlanId
are only checked when given.

Windows PowerShell 5.1 or later, run by a member of "Hyper-V
Administrators" (or an administrator, elevated).

.PARAMETER Name
The VM's name, which should be the host's name in the deployment's hosts.yml.

.PARAMETER IsoPath
The distribution's installer ISO. Needed to create the VM.

.PARAMETER SwitchName
The virtual switch for its network adapter. Needed to create the VM.

.PARAMETER VlanId
The VLAN, in access mode. 0 (the default) leaves the VLAN unchecked.

.PARAMETER MemoryGB
Memory once installed (REQUIREMENTS.md: 3 GB for the defaults, 4 GB
recommended). Default 4.

.PARAMETER InstallMemoryGB
Memory while the installer runs. Default 4; at least 2.

.PARAMETER CpuCount
Virtual processors. Default 2.

.PARAMETER DiskGB
The system disk's size, when creating. Default 40: the root needs about
16-20 GiB and the playbook's volumes the rest, left unallocated in the
installer (roles/base/README.md, "Installing by hand").

.PARAMETER DataDiskGB
A second disk for the playbook's volumes, instead of space left free on the
system disk. Set storage_disk in the host's settings to it (usually
/dev/sdb; check with lsblk). 0 (the default) adds none.

.PARAMETER Path
The folder for the VM's files. Default: the host's default virtual machine
folder.

.PARAMETER Installed
The system is installed though the firmware has no boot entry of its own:
a VM made from a disk image. Without it such a VM counts as not installed,
keeps its ISO and gets -InstallMemoryGB.

.PARAMETER CheckOnly
Report only; change nothing.

.PARAMETER Start
Start the VM afterwards, if it is off and the host has the memory free.

.EXAMPLE
.\Set-TeamHardenedVM.ps1 -Name web1 -IsoPath D:\iso\debian-13.8.0-amd64-netinst.iso -SwitchName LAN -VlanId 20 -MemoryGB 4 -Start

.EXAMPLE
.\Set-TeamHardenedVM.ps1 -Name web1 -CheckOnly

.EXAMPLE
.\Set-TeamHardenedVM.ps1 -Name web2 -Installed -MemoryGB 4
A VM made from a cloud image, after its first boot.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Name,
    [string]$IsoPath,
    [string]$SwitchName,
    [int]$VlanId = 0,
    [double]$MemoryGB = 4,
    [double]$InstallMemoryGB = 4,
    [int]$CpuCount = 2,
    [int]$DiskGB = 40,
    [int]$DataDiskGB = 0,
    [string]$Path,
    [switch]$Installed,
    [switch]$CheckOnly,
    [switch]$Start
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# The Guest Service Interface's ID, the same in every language of Windows
# (its display name is translated).
$GuestServiceId = '6C09BB55-D683-4DA0-8931-C9BF705F6480'
$SecureBootTemplate = 'MicrosoftUEFICertificateAuthority'

$script:Results = New-Object System.Collections.ArrayList

function Write-Result([string]$Status, [string]$Message) {
    [void]$script:Results.Add([pscustomobject]@{ Status = $Status; Message = $Message })
    $color = switch ($Status) {
        'OK' { 'Green' } 'FIXED' { 'Cyan' } 'FAILED' { 'Red' } default { 'Yellow' }
    }
    Write-Host ('{0,-10} {1}' -f $Status, $Message) -ForegroundColor $color
}

function Get-TheVM {
    $found = @(Get-VM -Name $Name -ErrorAction SilentlyContinue)
    if ($found.Count -gt 1) {
        throw "Hyper-V has $($found.Count) VMs named '$Name'; rename all but one."
    }
    if ($found.Count -eq 1) { return $found[0] }
    return $null
}

# One setting: $Test says whether it is right; $Fix changes it. With
# $NeedsOff, the change waits for the VM to be off.
function Test-Setting {
    param(
        [string]$What, [scriptblock]$Test, [scriptblock]$Fix,
        [string]$Wrong, [switch]$NeedsOff, [string]$Manual
    )
    if (& $Test) { Write-Result 'OK' $What; return }
    if ($Manual) { Write-Result 'MANUAL' "$What - $Wrong. $Manual"; return }
    if ($CheckOnly) { Write-Result 'NEEDS FIX' "$What - $Wrong"; return }
    if ($NeedsOff -and (Get-TheVM).State -ne 'Off') {
        Write-Result 'STOP VM' "$What - $Wrong; changing it needs the VM off"
        return
    }
    try {
        & $Fix
        if (& $Test) { Write-Result 'FIXED' $What }
        else { Write-Result 'FAILED' "$What - still $Wrong after the change" }
    } catch {
        Write-Result 'FAILED' "$What - $($_.Exception.Message)"
    }
}

# A MAC address from the host's own pool for VMs, not in use by any VM on
# this host.
function New-PoolMac {
    $vmHost = Get-VMHost
    $min = [Convert]::ToUInt64($vmHost.MacAddressMinimum, 16)
    $max = [Convert]::ToUInt64($vmHost.MacAddressMaximum, 16)
    $used = @{}
    Get-VM | Get-VMNetworkAdapter | ForEach-Object { $used[$_.MacAddress] = $true }
    $random = New-Object System.Random
    for ($i = 0; $i -lt 1000; $i++) {
        $offset = [UInt64]($random.NextDouble() * ($max - $min))
        $mac = ($min + $offset).ToString('X12')
        if (-not $used.ContainsKey($mac)) { return $mac }
    }
    throw 'No free MAC address found in the host pool.'
}

# The distribution's own boot entry (a file such as \EFI\debian\shimx64.efi),
# which its installer writes: the sign that it is installed.
function Get-OsBootEntry($vm) {
    return @((Get-VMFirmware -VM $vm).BootOrder |
        Where-Object { $_.BootType -eq 'File' }) | Select-Object -First 1
}

# The ISO files attached to the VM's DVD drives, read from Hyper-V's WMI
# classes: Get-VMDvdDrive keeps showing an ejected ISO for the rest of the
# PowerShell session that read it before.
function Get-AttachedIso {
    $id = (Get-TheVM).VMId.Guid
    return @(Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_StorageAllocationSettingData |
        Where-Object { $_.ResourceSubType -eq 'Microsoft:Hyper-V:Virtual CD/DVD Disk' -and
            $_.InstanceID -like "Microsoft:$id*" -and $_.HostResource })
}

# The entries the installed system boots from: its own boot entries, or with
# none (a disk image, -Installed) the hard disks, whose fallback loader boots.
function Test-SystemBootEntry($entry, $order) {
    if (@($order | Where-Object { $_.BootType -eq 'File' }).Count) { return $entry.BootType -eq 'File' }
    return ($entry.BootType -eq 'Drive' -and $entry.Device -and
        $entry.Device.GetType().Name -eq 'HardDiskDrive')
}

# --- Check what can be checked before anything is changed ------------------
try { $null = Get-VMHost } catch {
    Write-Error (('Hyper-V cannot be reached: {0} Run this as a member of ' +
        '"Hyper-V Administrators" (sign out and in after joining), or elevated.') -f $_.Exception.Message)
    exit 2
}
if ($InstallMemoryGB -lt 2) {
    Write-Error 'InstallMemoryGB must be at least 2: installers need more memory than the system they install (REQUIREMENTS.md, "To install").'
    exit 2
}

$vm = Get-TheVM

# --- Create the VM, when there is none --------------------------------------
if (-not $vm) {
    if ($CheckOnly) {
        Write-Result 'NEEDS FIX' "There is no VM named '$Name'."
        exit 1
    }
    if (-not $IsoPath -or -not (Test-Path -LiteralPath $IsoPath)) {
        Write-Error "To create '$Name', give -IsoPath, the installer ISO (not found: '$IsoPath')."
        exit 2
    }
    if (-not $SwitchName -or -not (Get-VMSwitch -Name $SwitchName -ErrorAction SilentlyContinue)) {
        Write-Error "To create '$Name', give -SwitchName, an existing virtual switch (Get-VMSwitch lists them)."
        exit 2
    }
    if (-not $Path) { $Path = (Get-VMHost).VirtualMachinePath }
    $vmDir = Join-Path $Path $Name
    $systemVhd = Join-Path $vmDir "$Name.vhdx"
    $dataVhd = Join-Path $vmDir "$Name-data.vhdx"
    if (Test-Path -LiteralPath $systemVhd) {
        Write-Error "$systemVhd already exists: a VM's disk without its VM. Move it away, or give another -Path."
        exit 2
    }
    # The disks are dynamic: they take room as the guest writes, up to their
    # size. Refuse when the volume could not hold them full, rather than let
    # a full volume pause the VM later.
    $needBytes = ([int64]$DiskGB + [int64]$DataDiskGB) * 1GB
    $root = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Path))
    $drive = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='{0}'" -f $root.TrimEnd('\'))
    if ($drive -and $drive.FreeSpace -lt $needBytes) {
        Write-Error ("{0} has {1:N0} GB free; the disks can grow to {2} GB. Free some room, or give -Path on another volume." -f
            $root, ($drive.FreeSpace / 1GB), ($DiskGB + $DataDiskGB))
        exit 2
    }

    Write-Host "Creating VM '$Name' in $vmDir"
    $null = New-Item -ItemType Directory -Force -Path $vmDir
    $null = New-VHD -Path $systemVhd -SizeBytes ([int64]$DiskGB * 1GB) -Dynamic -BlockSizeBytes 1MB
    $vm = New-VM -Name $Name -Generation 2 -Path $Path -VHDPath $systemVhd `
        -MemoryStartupBytes ([int64]($InstallMemoryGB * 1GB)) -SwitchName $SwitchName
    if ($DataDiskGB -gt 0) {
        $null = New-VHD -Path $dataVhd -SizeBytes ([int64]$DataDiskGB * 1GB) -Dynamic -BlockSizeBytes 1MB
        Add-VMHardDiskDrive -VM $vm -Path $dataVhd
    }
    $dvd = Add-VMDvdDrive -VM $vm -Path $IsoPath -Passthru
    # The installer first, until it has written the distribution's boot entry.
    Set-VMFirmware -VM $vm -FirstBootDevice $dvd
    Set-VMNetworkAdapter -VM $vm -StaticMacAddress (New-PoolMac)
    Write-Result 'FIXED' "Created '$Name' (Generation 2, ${DiskGB} GB dynamic disk with 1 MB blocks, ISO attached)"
}

if ($vm.Generation -ne 2) {
    Write-Result 'MANUAL' ("Generation 2 - this VM is generation 1, which has no Secure Boot. " +
        'A VM cannot change generation: create a new one and reinstall.')
}

# --- Firmware ----------------------------------------------------------------
if ($vm.Generation -eq 2) {
    Test-Setting -What "Secure Boot on, template $SecureBootTemplate" -NeedsOff `
        -Wrong 'it is off or uses another template (the Windows template refuses Linux boot loaders)' `
        -Test { $f = Get-VMFirmware -VM (Get-TheVM); $f.SecureBoot -eq 'On' -and $f.SecureBootTemplate -eq $SecureBootTemplate } `
        -Fix { Set-VMFirmware -VM (Get-TheVM) -EnableSecureBoot On -SecureBootTemplate $SecureBootTemplate }
}

# --- Memory and processors ---------------------------------------------------
$installed = $Installed.IsPresent
if (-not $installed -and $vm.Generation -eq 2) { $installed = [bool](Get-OsBootEntry $vm) }
$wantMemory = if ($installed) { $MemoryGB } else { [Math]::Max($InstallMemoryGB, $MemoryGB) }
$wantBytes = [int64]($wantMemory * 1GB)

Test-Setting -What 'Static memory' -NeedsOff `
    -Wrong 'dynamic memory is on' `
    -Test { -not (Get-VMMemory -VM (Get-TheVM)).DynamicMemoryEnabled } `
    -Fix { Set-VMMemory -VM (Get-TheVM) -DynamicMemoryEnabled $false }

if ($PSBoundParameters.ContainsKey('MemoryGB') -or -not $installed) {
    $phase = if ($installed) { 'installed' } else { 'while installing' }
    Test-Setting -What ("Memory {0} GB ({1})" -f $wantMemory, $phase) -NeedsOff `
        -Wrong ('it has {0} GB' -f ((Get-VMMemory -VM $vm).Startup / 1GB)) `
        -Test { (Get-VMMemory -VM (Get-TheVM)).Startup -eq $wantBytes } `
        -Fix { Set-VMMemory -VM (Get-TheVM) -StartupBytes $wantBytes }
}

if ($PSBoundParameters.ContainsKey('CpuCount')) {
    Test-Setting -What "$CpuCount virtual processors" -NeedsOff `
        -Wrong ('it has {0}' -f $vm.ProcessorCount) `
        -Test { (Get-TheVM).ProcessorCount -eq $CpuCount } `
        -Fix { Set-VMProcessor -VM (Get-TheVM) -Count $CpuCount }
}

# --- Network -----------------------------------------------------------------
$adapters = @(Get-VMNetworkAdapter -VM $vm)
if ($adapters.Count -eq 0) {
    Write-Result 'MANUAL' 'Network adapter - the VM has none. Add one: Add-VMNetworkAdapter -VMName <name> -SwitchName <switch>'
}
foreach ($adapter in $adapters) {
    $label = "Adapter '$($adapter.Name)'"
    $adapterName = $adapter.Name
    $get = { Get-VMNetworkAdapter -VM (Get-TheVM) -Name $adapterName }

    Test-Setting -What "$label static MAC address" -NeedsOff `
        -Wrong 'its MAC address is dynamic' `
        -Test { (& $get).DynamicMacAddressEnabled -eq $false } `
        -Fix {
            $current = (& $get).MacAddress
            if ($current -eq '000000000000') { $current = New-PoolMac }
            Set-VMNetworkAdapter -VMNetworkAdapter (& $get) -StaticMacAddress $current
        }
    Test-Setting -What "$label MAC address spoofing off" `
        -Wrong 'the VM may send as another machine' `
        -Test { (& $get).MacAddressSpoofing -eq 'Off' } `
        -Fix { Set-VMNetworkAdapter -VMNetworkAdapter (& $get) -MacAddressSpoofing Off }
    Test-Setting -What "$label DHCP guard on" `
        -Wrong 'the VM could answer other machines as a DHCP server' `
        -Test { (& $get).DhcpGuard -eq 'On' } `
        -Fix { Set-VMNetworkAdapter -VMNetworkAdapter (& $get) -DhcpGuard On }
    Test-Setting -What "$label router guard on" `
        -Wrong 'the VM could announce itself as the network''s router' `
        -Test { (& $get).RouterGuard -eq 'On' } `
        -Fix { Set-VMNetworkAdapter -VMNetworkAdapter (& $get) -RouterGuard On }
    if ($SwitchName) {
        Test-Setting -What "$label on switch '$SwitchName'" `
            -Wrong ("it is on '{0}'" -f $adapter.SwitchName) `
            -Test { (& $get).SwitchName -eq $SwitchName } `
            -Fix { Connect-VMNetworkAdapter -VMNetworkAdapter (& $get) -SwitchName $SwitchName }
    }
    if ($VlanId -gt 0) {
        Test-Setting -What "$label VLAN $VlanId, access mode" `
            -Wrong 'it is on another VLAN or mode' `
            -Test { $v = Get-VMNetworkAdapterVlan -VMNetworkAdapter (& $get); $v.OperationMode -eq 'Access' -and $v.AccessVlanId -eq $VlanId } `
            -Fix { Set-VMNetworkAdapterVlan -VMNetworkAdapter (& $get) -Access -VlanId $VlanId }
    }
}

# --- Host integration --------------------------------------------------------
Test-Setting -What 'Automatic stop action ShutDown' -NeedsOff `
    -Wrong ('it is {0}: a saved VM leaves its memory in a file on the host' -f $vm.AutomaticStopAction) `
    -Test { (Get-TheVM).AutomaticStopAction -eq 'ShutDown' } `
    -Fix { Set-VM -VM (Get-TheVM) -AutomaticStopAction ShutDown }

Test-Setting -What 'Production checkpoints only, or none' `
    -Wrong ('the type is {0}, which may save the memory' -f $vm.CheckpointType) `
    -Test { @('ProductionOnly', 'Disabled') -contains [string](Get-TheVM).CheckpointType } `
    -Fix { Set-VM -VM (Get-TheVM) -CheckpointType ProductionOnly }

$snapshots = @(Get-VMSnapshot -VM $vm -ErrorAction SilentlyContinue |
    Where-Object { $_.SnapshotType -eq 'Standard' })
if ($snapshots.Count -gt 0) {
    Write-Result 'MANUAL' (("Standard checkpoints - {0} exist, holding the VM's memory: " +
        'delete them once not needed (Remove-VMSnapshot).') -f $snapshots.Count)
}

Test-Setting -What 'Guest Service Interface off' `
    -Wrong 'it is on: the host can copy files into the guest' `
    -Test { -not @(Get-VMIntegrationService -VM (Get-TheVM) | Where-Object { $_.Id -like "*$GuestServiceId" -and $_.Enabled }).Count } `
    -Fix { Get-VMIntegrationService -VM (Get-TheVM) | Where-Object { $_.Id -like "*$GuestServiceId" } | Disable-VMIntegrationService }

# --- Disks -------------------------------------------------------------------
foreach ($drive in @(Get-VMHardDiskDrive -VM $vm)) {
    if (-not $drive.Path) { continue }
    try {
        $vhd = Get-VHD -Path $drive.Path
        if ($vhd.VhdType -eq 'Dynamic' -and $vhd.BlockSize -ne 1MB) {
            Write-Result 'MANUAL' (("Disk {0} - dynamic with {1} MB blocks; 1 MB suits Linux file systems. " +
                'Harmless; only a new or converted disk can change it.') -f
                (Split-Path -Leaf $drive.Path), ($vhd.BlockSize / 1MB))
        } else {
            Write-Result 'OK' ("Disk {0} ({1}, {2:N0} GB)" -f (Split-Path -Leaf $drive.Path), $vhd.VhdType, ($vhd.Size / 1GB))
        }
    } catch {
        Write-Result 'FAILED' ("Disk {0} - cannot read it: {1}" -f $drive.Path, $_.Exception.Message)
    }
}

# --- After the install: the ISO out, the disk first --------------------------
if ($vm.Generation -eq 2) {
    $dvds = @(Get-VMDvdDrive -VM $vm | Where-Object { $_.Path })
    if (-not $installed) {
        if ($dvds.Count -gt 0) {
            Write-Result 'OK' ('Not installed yet: the ISO stays attached and first (run this again once installed; ' +
                'a VM made from a disk image has no boot entry of its own: pass -Installed)')
        } else {
            Write-Result 'MANUAL' 'No installer: no distribution boot entry and no ISO attached. Give -IsoPath to a new VM, or attach one: Set-VMDvdDrive.'
        }
    } else {
        Test-Setting -What 'Installer ISO ejected' -NeedsOff `
            -Wrong 'an ISO is attached' `
            -Test { -not @(Get-AttachedIso).Count } `
            -Fix {
                # By controller and location: given the drive object (piped
                # or -VMDvdDrive), Set-VMDvdDrive -Path $null leaves the ISO.
                foreach ($dvd in @(Get-VMDvdDrive -VM (Get-TheVM) | Where-Object { $_.Path })) {
                    Set-VMDvdDrive -VMName $Name -ControllerNumber $dvd.ControllerNumber `
                        -ControllerLocation $dvd.ControllerLocation -Path $null
                }
            }
        Test-Setting -What 'The distribution boots first' -NeedsOff `
            -Wrong 'another device comes first' `
            -Test { $order = (Get-VMFirmware -VM (Get-TheVM)).BootOrder; Test-SystemBootEntry $order[0] $order } `
            -Fix {
                $order = (Get-VMFirmware -VM (Get-TheVM)).BootOrder
                $new = @($order | Where-Object { Test-SystemBootEntry $_ $order }) +
                    @($order | Where-Object { -not (Test-SystemBootEntry $_ $order) })
                Set-VMFirmware -VM (Get-TheVM) -BootOrder $new
            }
    }
}

# --- Start ---------------------------------------------------------------------
$vm = Get-TheVM
if ($Start -and -not $CheckOnly -and $vm.State -eq 'Off') {
    $freeBytes = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1KB
    $needBytes = (Get-VMMemory -VM $vm).Startup
    if ($freeBytes -lt $needBytes) {
        Write-Result 'FAILED' ("Start - the host has {0:N1} GB free; the VM needs {1:N1} GB. Not started." -f
            ($freeBytes / 1GB), ($needBytes / 1GB))
    } else {
        Start-VM -VM $vm
        Write-Result 'FIXED' 'Started'
    }
}

# --- Summary -----------------------------------------------------------------
$counts = $script:Results | Group-Object Status | ForEach-Object { '{0} {1}' -f $_.Count, $_.Name }
Write-Host ''
Write-Host ("'{0}': {1}" -f $Name, ($counts -join ', '))
if (-not $installed -and $vm.Generation -eq 2) {
    Write-Host 'Next: start the VM, install the distribution (leave the disk space the playbook needs, docs/servers-by-hand.md), then shut it down from inside and run this again.'
}
if ($DataDiskGB -gt 0 -or @(Get-VMHardDiskDrive -VM $vm).Count -gt 1) {
    Write-Host 'A second disk: set storage_disk for this host to it (usually /dev/sdb; check with lsblk).'
}
if ($script:Results | Where-Object { $_.Status -eq 'FAILED' }) { exit 2 }
if ($script:Results | Where-Object { @('NEEDS FIX', 'STOP VM') -contains $_.Status }) { exit 1 }
exit 0
