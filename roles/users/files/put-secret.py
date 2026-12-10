#!/usr/bin/python3 -I
# /usr/local/bin/put-secret
# Managed by Ansible (users role) — do not edit manually.
# §doc users.put-secret — Putting a secret in place without showing it
#
# Puts a new secret into a file without it ever being shown on screen,
# given on a command line or recorded:
#
#   put-secret FILE                    the whole file is the secret
#   put-secret FILE NAME               the line NAME='...' of an env file (.env)
#   put-secret --generate FILE [NAME]  a new random secret, never shown at all
#
# Where the secret comes from, and why that keeps it out of every record:
#   - typed at a prompt that does not echo it (twice, to catch a typo). The
#     session input logging skips input typed with echo off on the admin's
#     own terminal, and sudo runs this program there, not in a terminal of
#     its own, with its session recording off (sudoers, 10-admins);
#   - or read from a pipe, such as a password manager's command-line tool:
#     nothing is typed at all;
#   - or, with --generate, made here: 40 letters and digits, like the
#     projects role's generated secrets, and shown to nobody.
# Never as an argument: arguments are in the audit log's command record and
# in the process list, so this program takes none that could be a secret.
#
# The file is rewritten in place, not replaced by a new one, so it keeps its
# owner, mode, ACLs and SELinux label, and a container that has it mounted
# sees the same file. A new file is made 0600, owned by whoever runs this
# (root under sudo). The whole-file form writes the secret exactly, with no
# newline at the end, as the generated secrets are. The NAME form writes
# NAME='value' (single quotes: Compose reads the value literally, so a $ in
# it is not taken for a variable), replacing every earlier NAME= line.
#
# A value identical to the one it replaces is refused: a secret that was
# exposed is only safe again once it has been replaced by a new one.
# Learn: roles/users/README.md#a-secret-that-was-seen-is-replaced

import argparse
import getpass
import os
import re
import secrets
import stat
import string
import sys

GENERATED_LENGTH = 40
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def fail(message):
    print("put-secret: " + message, file=sys.stderr)
    sys.exit(1)


def new_secret(generate):
    if generate:
        alphabet = string.ascii_letters + string.digits
        return "".join(secrets.choice(alphabet) for _ in range(GENERATED_LENGTH))
    if not sys.stdin.isatty():
        # From a pipe: one value, without the newline that ends it.
        value = sys.stdin.read()
        if value.endswith("\n"):
            value = value[:-1]
        if value.endswith("\r"):
            value = value[:-1]
        return value
    for _ in range(3):
        first = getpass.getpass("New secret (not shown): ")
        if first == getpass.getpass("The same again: "):
            return first
        print("They differ. Try again.", file=sys.stderr)
    fail("the two entries never matched; nothing was changed.")


def read_existing(path):
    """The file's text, or None if it does not exist. Never follows a link."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        fail(f"{path} is a symbolic link: give the file it points to.")
    if not stat.S_ISREG(st.st_mode):
        fail(f"{path} is not a regular file.")
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def set_env_line(text, name, value):
    """Return (new text, every earlier value, how many lines were dropped)."""
    line_re = re.compile(r"^(\s*)(export\s+)?" + re.escape(name) + r"\s*=(.*)$")
    out, olds, done, dropped = [], set(), False, 0
    for line in (text or "").splitlines(keepends=True):
        m = line_re.match(line.rstrip("\r\n"))
        if not m:
            out.append(line)
            continue
        old = m.group(3).strip()
        if len(old) >= 2 and old[0] == old[-1] and old[0] in "'\"":
            old = old[1:-1]
        olds.add(old)
        if done:
            dropped += 1
            continue
        out.append(f"{m.group(1)}{m.group(2) or ''}{name}='{value}'\n")
        done = True
    if not done:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(f"{name}='{value}'\n")
    return "".join(out), olds, dropped


def write_in_place(path, content, exists):
    flags = os.O_WRONLY | os.O_NOFOLLOW | (0 if exists else os.O_CREAT | os.O_EXCL)
    fd = os.open(path, flags, 0o600)
    try:
        data = content.encode("utf-8", errors="surrogateescape")
        os.ftruncate(fd, 0)
        written = 0
        while written < len(data):
            written += os.write(fd, data[written:])
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(
        prog="put-secret",
        description="Put a new secret into a file without showing or recording it. "
        "Type it at the prompt (it is not shown), pipe it in, or let --generate make one. "
        "Never give the secret itself as an argument.",
    )
    parser.add_argument("--generate", action="store_true",
                        help=f"make a new random secret ({GENERATED_LENGTH} letters and digits); it is never shown")
    parser.add_argument("file", metavar="FILE", help="the file to put it in")
    parser.add_argument("name", metavar="NAME", nargs="?",
                        help="in an env file (.env), the variable to set: NAME='...'")
    args, extra = parser.parse_known_args()
    if extra:
        fail("too many arguments. Never give a secret as an argument: the command line is "
             "recorded in the audit log and shown in the process list. If one of these was "
             "a secret, it is exposed: run put-secret without it, and put a NEW one in place.")

    if args.name is not None and not NAME_RE.match(args.name):
        fail(f"{args.name!r} is not a variable name (letters, digits and _, not starting with a digit).")
    path = os.path.abspath(args.file)
    if not os.path.isdir(os.path.dirname(path)):
        fail(f"{os.path.dirname(path)} is not a directory you can reach.")
    text = read_existing(path)

    value = new_secret(args.generate)
    if not value:
        fail("the secret is empty; nothing was changed.")
    if "\0" in value:
        fail("the secret contains a NUL character; nothing was changed.")

    if args.name is None:
        olds, content, dropped = {text} if text is not None else set(), value, 0
    else:
        if "\n" in value or "\r" in value or "'" in value:
            fail("a value in an env file cannot contain a newline or a single quote (') "
                 "here; nothing was changed. --generate makes one without either.")
        content, olds, dropped = set_env_line(text, args.name, value)

    if value in olds:
        fail("that is the secret already there. A secret that was exposed is safe "
             "again only once a NEW one replaces it everywhere it is used; nothing was changed.")

    try:
        write_in_place(path, content, text is not None)
    except PermissionError:
        fail(f"you may not write {path}. A file of a project's account: sudo -u ct-<project> put-secret ...; "
             "a file of root's: sudo put-secret ... (superusers).")
    except OSError as e:
        fail(f"could not write {path}: {e.strerror}; nothing was changed.")

    what = f"{args.name} in {path}" if args.name else path
    how = "a generated secret" if args.generate else "the new secret"
    print(f"Put {how} ({len(value)} characters) in {what}; it was not shown or recorded.")
    if dropped:
        print(f"Removed {dropped} more {args.name}= line(s), which would have overridden it.")
    print("Next: restart what reads it, and replace it wherever else the old one is used "
          "(the other end of a password, the service that issued a key).")


if __name__ == "__main__":
    main()
