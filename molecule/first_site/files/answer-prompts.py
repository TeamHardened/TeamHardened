#!/usr/bin/env python3
"""Run playbook.yml's first-run prompts as a person would, in a terminal.

Usage: answer-prompts.py <repository> <deployment> <log>

Runs `ansible-playbook playbook.yml --tags always` (the pre_tasks: checks,
prompts and the saved answers, no role) in <repository> under a
pseudo-terminal, because Ansible's pause prompts only wait for an answer on
one. Each prompt is answered by its wording (ANSWERS); a prompt the table
does not know stops the run, so a new prompt cannot pass unnoticed. Writes
everything the terminal showed to <log>, and exits with ansible-playbook's
status.
"""

import os
import pty
import re
import select
import sys
import time

# (pattern at the end of the prompt, answer). Enter ("") takes the default.
ANSWERS = [
    (r"Create a new deployment there\? \[yes\]", ""),
    (r"Enter the server FQDN", "site.molecule.test"),
    # The container's name: Ansible reaches it through Docker (TRANSPORT).
    (r"Address \[", "site-debian13"),
    (r"SSH port \[22\]", ""),
    (r"Subject prefix \[", ""),
    (r"Timezone \[", ""),
    (r"Enter the SMTP From address|From address \[", "alerts@molecule.test"),
    (r"Enter provider \[", ""),
    (r"SMTP host \[", "smtp.molecule.test"),
    (r"Press Enter to keep the default \[", ""),
    (r"Enter the Unix username for uid=", "opsadmin"),
    (r"Paste the full contents of your \.pub file below", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINY9gjOlPyLG7RwPzaordBJz87EeL9dzwFC5XjTLZQB2 opsadmin@molecule"),
    (r"to disable email alerts for this account", "opsadmin@molecule.test"),
    (r"Enter mode \[compose\]", ""),
    (r"fail2ban_ignoreip \[", "skip"),
    (r"or Enter to skip", "blog.molecule.test"),
    (r"Repository URL", "file:///srv/wordpress"),
    (r"Project name \[", ""),
    (r"Upstream port \[", ""),
    (r"Secrets \[", ""),
    (r"Allow outbound HTTPS", ""),
    (r"SMTP login \[", ""),
    (r"SMTP password", "molecule-smtp-password"),
    (r"Vault password \(again\)", "molecule-vault-password"),
    (r"Vault password", "molecule-vault-password"),
]
# Ansible's pause prompt ends with ":" and a space, after the prompt text.
PROMPT_END = re.compile(r":\s*$")


def main():
    repo, inventory, log_path = sys.argv[1:4]
    argv = ["ansible-playbook", "playbook.yml", "-i", inventory, "--tags", "always"]
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(repo)
        os.environ["ANSIBLE_FORCE_COLOR"] = "0"
        os.environ["ANSIBLE_NOCOLOR"] = "1"
        # A first run has no vault password yet: the prompts choose it.
        os.environ.pop("ANSIBLE_VAULT_PASSWORD_FILE", None)
        # The host the answers create is the test container, reached through
        # Docker as root (a real first run: SSH with -u root -k).
        os.environ["ANSIBLE_TRANSPORT"] = "community.docker.docker"
        os.environ["ANSIBLE_REMOTE_USER"] = "root"
        os.execvp(argv[0], argv)
    out, pending, asked = "", "", []
    deadline = time.time() + 1800
    with open(log_path, "w", encoding="utf-8") as log:
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 2)
            if r:
                try:
                    chunk = os.read(fd, 65536).decode("utf-8", "replace")
                except OSError:
                    break
                if not chunk:
                    break
                log.write(chunk)
                log.flush()
                out += chunk
                pending += chunk
                continue
            # Quiet for 2 s: a prompt waiting for an answer, or a slow task.
            lines = [l for l in pending.replace("\r", "").split("\n") if l.strip()]
            if not lines or not PROMPT_END.search(lines[-1]):
                continue
            # The prompt's last line, then ":" on a line of its own, or
            # "(output is hidden):" for a hidden answer.
            text = (lines[-2] if re.fullmatch(r"\s*(\(output is hidden\))?:\s*", lines[-1]) and len(lines) > 1
                    else lines[-1])
            for pattern, answer in ANSWERS:
                if re.search(pattern, text):
                    os.write(fd, (answer + "\r").encode())
                    asked.append(pattern)
                    log.write("\n[answered %r]\n" % ("<hidden>" if "password" in pattern.lower() else answer))
                    pending = ""
                    break
            else:
                log.write("\n[UNKNOWN PROMPT — stopping]\n")
                os.kill(pid, 15)
                break
        _, status = os.waitpid(pid, 0)
        log.write("\n[prompts answered: %d]\n" % len(asked))
    code = os.waitstatus_to_exitcode(status)
    if code != 0:
        # The end of what the terminal showed, for the test's own log.
        print(out[-6000:])
    sys.exit(code if code >= 0 else 1)


if __name__ == "__main__":
    main()
