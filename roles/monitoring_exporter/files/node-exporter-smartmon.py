#!/usr/bin/python3 -I
# =============================================================================
# node-exporter-smartmon.py — S.M.A.R.T. disk health for node_exporter
# Installed by Ansible (role: monitoring_exporter); local changes are
# overwritten on the next run.
#
# WHY: disks announce many failures in advance — reallocated and pending
# sectors climb, NVMe "critical warning" bits are set, the drive's own health
# self-assessment flips to FAILED. Noticing that early is the difference
# between replacing a disk and restoring from backup.
#
# WHAT: asks smartctl (smartmontools, JSON output) about every device it can
# open and writes Prometheus metrics to the file given as the only argument,
# for node_exporter's textfile collector. Run hourly by
# node-exporter-smartmon.timer as root (raw disk access needs it).
#
# The file is replaced atomically (temporary file in the same directory,
# then rename), so node_exporter never reads a half-written file.
#
# Hosts without S.M.A.R.T.-capable disks (most VMs and containers) are
# handled cleanly: smartmon_devices 0 and no per-device metrics — not an
# error, nothing to alert on.
#
# Metrics (label "device" = the device path smartctl uses, e.g. /dev/sda):
#   smartmon_devices                               devices found
#   smartmon_device_info{device,type,model,serial,firmware} 1
#   smartmon_device_smartctl_exit_status{device}   smartctl's exit bit mask
#                                                  (bit 3: disk failing, bit 4:
#                                                  pre-fail attribute at threshold)
#   smartmon_device_standby{device}                1 = asleep, not woken up
#   smartmon_device_smart_available{device}        1 = health data readable
#   smartmon_device_smart_healthy{device}          drive's overall self-assessment
#   smartmon_device_temperature_celsius{device}
#   smartmon_device_power_on_hours{device}
#   smartmon_device_reallocated_sectors{device}    ATA attribute 5
#   smartmon_device_pending_sectors{device}        ATA attribute 197
#   smartmon_device_offline_uncorrectable{device}  ATA attribute 198
#   smartmon_nvme_critical_warning{device}         NVMe critical warning bits
#   smartmon_nvme_media_errors{device}
#   smartmon_nvme_percentage_used{device}          NVMe wear estimate (%)
#   smartmon_nvme_available_spare_percent{device}
#   smartmon_last_run_timestamp_seconds            when this script last ran
# =============================================================================
import json
import os
import subprocess
import sys
import tempfile
import time

SMARTCTL = '/usr/sbin/smartctl'
ATA_ATTRIBUTES = {
    5: 'smartmon_device_reallocated_sectors',
    197: 'smartmon_device_pending_sectors',
    198: 'smartmon_device_offline_uncorrectable',
}
NVME_FIELDS = {
    'critical_warning': 'smartmon_nvme_critical_warning',
    'media_errors': 'smartmon_nvme_media_errors',
    'percentage_used': 'smartmon_nvme_percentage_used',
    'available_spare': 'smartmon_nvme_available_spare_percent',
}
HELP = {
    'smartmon_devices': 'Devices smartctl could open.',
    'smartmon_device_info': 'Device identity (always 1).',
    'smartmon_device_smartctl_exit_status': 'smartctl exit status bit mask (see smartctl(8) RETURN VALUES).',
    'smartmon_device_standby': '1 if the device was in standby and was not woken up.',
    'smartmon_device_smart_available': '1 if S.M.A.R.T. health data could be read.',
    'smartmon_device_smart_healthy': 'Overall S.M.A.R.T. self-assessment (1 = PASSED).',
    'smartmon_device_temperature_celsius': 'Current drive temperature.',
    'smartmon_device_power_on_hours': 'Power-on time in hours.',
    'smartmon_device_reallocated_sectors': 'ATA attribute 5 raw value (Reallocated_Sector_Ct).',
    'smartmon_device_pending_sectors': 'ATA attribute 197 raw value (Current_Pending_Sector).',
    'smartmon_device_offline_uncorrectable': 'ATA attribute 198 raw value (Offline_Uncorrectable).',
    'smartmon_nvme_critical_warning': 'NVMe critical warning bits (0 = none).',
    'smartmon_nvme_media_errors': 'NVMe media and data integrity errors.',
    'smartmon_nvme_percentage_used': 'NVMe vendor estimate of life used (%).',
    'smartmon_nvme_available_spare_percent': 'NVMe available spare capacity (%).',
    'smartmon_last_run_timestamp_seconds': 'Unix time this collector last ran.',
}


def smartctl(args):
    """Run smartctl with JSON output; return (parsed dict, exit status)."""
    try:
        proc = subprocess.run([SMARTCTL, '--json=c'] + args, capture_output=True,
                              text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}, 255
    try:
        return json.loads(proc.stdout), proc.returncode
    except ValueError:
        return {}, proc.returncode


def label_value(value):
    """Escape a Prometheus label value."""
    return str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


def labels(**kv):
    return '{' + ','.join(f'{k}="{label_value(v)}"' for k, v in kv.items()) + '}'


def collect():
    samples = []  # (metric name, label string, value)
    scan, _ = smartctl(['--scan-open'])
    devices = [d for d in scan.get('devices', []) if d.get('name')]
    samples.append(('smartmon_devices', '', len(devices)))

    for dev in devices:
        name, dtype = dev['name'], dev.get('type', 'auto')
        lbl = labels(device=name)
        # -n standby: do not spin up a sleeping disk just to read its health;
        # it is read on the next run when the disk is awake anyway.
        data, rc = smartctl(['--info', '--health', '--attributes', '--nocheck=standby',
                             '-d', dtype, name])
        samples.append(('smartmon_device_smartctl_exit_status', lbl, rc))
        messages = ' '.join(m.get('string', '') for m in data.get('smartctl', {}).get('messages', []))
        standby = 'STANDBY' in messages.upper()
        samples.append(('smartmon_device_standby', lbl, int(standby)))
        if standby:
            continue
        samples.append(('smartmon_device_info', labels(
            device=name, type=dtype, model=data.get('model_name', ''),
            serial=data.get('serial_number', ''), firmware=data.get('firmware_version', '')), 1))

        status = data.get('smart_status', {})
        available = 'passed' in status
        samples.append(('smartmon_device_smart_available', lbl, int(available)))
        if available:
            samples.append(('smartmon_device_smart_healthy', lbl, int(bool(status['passed']))))

        temp = data.get('temperature', {}).get('current')
        if isinstance(temp, (int, float)):
            samples.append(('smartmon_device_temperature_celsius', lbl, temp))
        hours = data.get('power_on_time', {}).get('hours')
        if isinstance(hours, (int, float)):
            samples.append(('smartmon_device_power_on_hours', lbl, hours))

        for attr in data.get('ata_smart_attributes', {}).get('table', []):
            metric = ATA_ATTRIBUTES.get(attr.get('id'))
            raw = attr.get('raw', {}).get('value')
            if metric and isinstance(raw, (int, float)):
                samples.append((metric, lbl, raw))

        nvme = data.get('nvme_smart_health_information_log', {})
        for field, metric in NVME_FIELDS.items():
            if isinstance(nvme.get(field), (int, float)):
                samples.append((metric, lbl, nvme[field]))

    samples.append(('smartmon_last_run_timestamp_seconds', '', int(time.time())))
    return samples


def render(samples):
    out, seen = [], set()
    for metric in [s[0] for s in samples]:
        if metric in seen:
            continue
        seen.add(metric)
        out.append(f'# HELP {metric} {HELP[metric]}')
        out.append(f'# TYPE {metric} gauge')
        out.extend(f'{m}{lbl} {val}' for m, lbl, val in samples if m == metric)
    return '\n'.join(out) + '\n'


def main():
    if len(sys.argv) != 2 or not sys.argv[1].endswith('.prom'):
        sys.exit('usage: node-exporter-smartmon.py <output .prom file>')
    target = sys.argv[1]
    text = render(collect())
    # Temporary name without the .prom suffix: node_exporter ignores it.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix='.smartmon.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise


if __name__ == '__main__':
    main()
