# Host resources: time limits sized to the host, and features that fit

**Status:** decided and built (2026-11-29). Decisions: measure, then learn; warn on every run, never stop; size the long jobs' limits and Ansible's connection and sudo timeout, not sshd's `LoginGraceTime`.

## The problem

Fixed limits and a feature set chosen without looking at the host failed one after another on the test servers (an emulated CPU, 2–3.5 GB of memory):

- **Ansible's 10, then 30 seconds for sudo's prompt,** passed while the first AIDE and Samhain baselines kept the CPU busy: "Timeout (32s) waiting for privilege escalation prompt", halfway through a first run.
- **AIDE's 30-minute first baseline** took 43 minutes on Debian 13 and 71 minutes on Ubuntu 26.04. A failed baseline fails the run.
- **The package updater's hour** ran out during the AIDE refresh that follows an upgrade.
- **Memory:** the WAF, MariaDB, the blog and the weekly ClamAV scan together did not fit in 2 GB.

A larger fixed limit only moves the problem: an hour is far too long to wait for a hung job on a fast server, and still too short on a slow one.

## The design

**Every limit defaults to `auto`.** `aide_timeout_minutes`, `projects_start_timeout_minutes` and `connection_timeout_seconds` are `auto` unless the deployment's `settings.yml` sets a number, which always wins (and so does `ansible_timeout` in `hosts.yml`).

**Measure.** At the start of every run, the playbook's pre_tasks ([tasks/host-resources.yml](../../tasks/host-resources.yml)) hash 1 MB buffers with SHA-512 for one second, in Python. Hashing is the main cost of an AIDE scan, which hashes every file several times over. It reads no disk and writes nothing, so it can run on every run. A busy host measures slower than it is, which only makes the limits longer.

**Learn.** `/usr/local/sbin/record-duration` (base role) keeps the last 10 durations of each long job in `/var/lib/host-resources/durations`:

- every AIDE scan: the first baseline, the daily check, and the refresh after updates;
- every successful project start (an `ExecStartPost=` of its unit).

The pre_tasks read the file on the next run.

**Work out each limit where it is used** ([roles/common/vars/main.yml](../../roles/common/vars/main.yml), "Time limits sized to the host"):

| Limit | With records | Without (a first run) | Bounds |
|---|---|---|---|
| AIDE baseline, refresh and daily check | 3 × the longest AIDE scan recorded | 3 × (MB in use on the local file systems ÷ MB/s hashed) ÷ 2 | 30 minutes to a day |
| A project's start | 3 × the longest start recorded | 60 minutes × how many times slower than a small VPS (100 MB/s) the host hashes, at most 6 | 60 minutes to 12 hours |
| Ansible's connection and sudo wait | — | 30 seconds × the same factor | 30 to 120 seconds |
| The package updater | an hour plus the AIDE limit, when AIDE is on | | |

The AIDE estimate is calibrated on the Ubuntu 26.04 test server: 11.6 GB in use, 1.4 MB/s of SHA-512, a 71-minute baseline. That gives about half a second per MB per MB/s; the limit is three times that. The disk in use is read again right before the first baseline, once the packages and images are installed.

The limits never go below the old fixed defaults, so a fast host behaves as before. The recorded durations follow the host as its data grows or it moves to other hardware: the oldest records drop out.

**Check that the features fit.** [roles/common/defaults/main/resources.yml](../../roles/common/defaults/main/resources.yml) gives each feature a rough memory and disk figure, taken from [REQUIREMENTS.md](../../REQUIREMENTS.md). Each project counts what its `memory_mb` and `disk_mb` say, or its sample's figures, or a default, plus its engine's memory. When the enabled features add up to more memory than is installed, or more disk than the local file systems hold together with the space still free in their LVM volume groups (where the base role makes its audit and container volumes), the run warns: it lists what needs the most, and the setting that turns each one off. It never stops the run, because the figures are estimates and a false alarm must cost nothing. A host whose hardware facts are missing is not judged.

## Left out

- **A disk speed test.** Reading cold data needs the page cache dropped or direct I/O, which disturbs the server. AIDE is mostly bound by hashing, and the recorded durations capture a slow disk anyway.
- **sshd's `LoginGraceTime`.** A longer grace time gives unfinished logins longer to hold a connection slot.
- **Stopping the run** when the features do not fit: decided against, as above.
