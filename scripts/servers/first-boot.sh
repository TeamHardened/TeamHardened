#!/bin/bash
# <UDF name="ADMIN_NAME" label="Your admin account's name, as in admin_users (e.g. alice)" />
# <UDF name="ADMIN_SSH_KEY" label="Its SSH public key (one line: ssh-ed25519 AAAA... you@laptop)" />
# =============================================================================
# first-boot.sh — close the gap between a stock server's first boot and the
# playbook's first run
#
# A server made from a provider's stock image (Linode, Hetzner Cloud) boots
# with root logins over SSH, on Linode with a password, and with whatever
# ports the distribution opens. Bots try new cloud addresses within minutes,
# so the hours until the playbook's first run matter. This script, run once
# as root at first boot, leaves the server reachable only with your key:
#
#   1. creates your first admin account (ADMIN_NAME, the name it has in the
#      deployment's admin_users) with your SSH key, and lets it use sudo
#      without a password, in /etc/sudoers.d/90-teamhardened-first-boot,
#      which the first run needs because the account has no password yet;
#   2. turns off root logins and password logins over SSH, in
#      /etc/ssh/sshd_config.d/00-teamhardened-first-boot.conf, and checks
#      that the running sshd took them;
#   3. lets the firewall allow SSH only (UFW where the distribution has or
#      can install it, else firewalld's zone with SSH alone).
#
# Then run the playbook as that account, with your key and no password:
#
#   ansible-playbook playbook.yml -i inventories/<name> -u <ADMIN_NAME>
#
# At its end the playbook removes the passwordless sudo
# (roles/users/tasks/image_account_sudo.yml) and this script's sshd file
# (roles/ssh), and your account enrolls TOTP and sets its sudo password at
# its next login, as every admin does.
#
# HOW TO USE IT
#   Linode StackScript: create a StackScript from this file (Cloud Manager,
#     StackScripts, Create), for the supported images; when creating a
#     Linode, choose it and fill in the two fields. Linode passes them as
#     ADMIN_NAME and ADMIN_SSH_KEY.
#   Hetzner Cloud, or Linode's user data: fill in the two values below and
#     paste the whole file as the server's "Cloud config" / user data;
#     cloud-init runs a user-data file that starts with #! once, at first
#     boot.
# Its log: /var/log/teamhardened-first-boot.log . Running it again changes
# nothing that is already right.
#
# Full guide: docs/servers-by-hand.md in the TeamHardened repository.
# =============================================================================
set -euo pipefail

# For user data (Hetzner, Linode): fill these in. A StackScript's fields win.
: "${ADMIN_NAME:=}"
: "${ADMIN_SSH_KEY:=}"

SUDOERS_FILE=/etc/sudoers.d/90-teamhardened-first-boot
SSHD_DROPIN=/etc/ssh/sshd_config.d/00-teamhardened-first-boot.conf
LOG=/var/log/teamhardened-first-boot.log

exec > >(tee -a "$LOG") 2>&1
echo "==> first-boot.sh, $(date -u '+%Y-%m-%d %H:%M:%S UTC')"

die() { echo "FAILED: $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run this as root"

# --- Check the two values before changing anything ---------------------------
# The name becomes a login account: the rules useradd keeps on every
# supported distribution (a lowercase letter or _, then up to 31 of
# lowercase letters, digits, _ and -).
[[ "$ADMIN_NAME" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] \
  || die "ADMIN_NAME '${ADMIN_NAME}' is empty or not a valid account name"
[ "$ADMIN_NAME" != root ] || die "ADMIN_NAME must be your own account, not root"
# One public key on one line. Without a key nobody could log in once
# password logins are off, except on the provider's console.
ADMIN_SSH_KEY="$(printf '%s' "$ADMIN_SSH_KEY" | tr -d '\r' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
[[ "$ADMIN_SSH_KEY" =~ ^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com|ssh-rsa)\ [A-Za-z0-9+/=]+(\ .*)?$ ]] \
  || die "ADMIN_SSH_KEY is empty or not an SSH public key (one line: ssh-ed25519 AAAA... comment)"
[[ "$ADMIN_SSH_KEY" != *$'\n'* ]] || die "ADMIN_SSH_KEY must be one key on one line"

# --- 1. The first admin, with the key and passwordless sudo ------------------
echo "==> Account ${ADMIN_NAME}"
if id "$ADMIN_NAME" >/dev/null 2>&1; then
  echo "    exists"
else
  # No password: the account logs in with its key only. The playbook's
  # users role makes it a full admin, and its first login sets the sudo
  # password.
  useradd -m -s /bin/bash "$ADMIN_NAME"
  echo "    created"
fi
home="$(getent passwd "$ADMIN_NAME" | cut -d: -f6)"
group="$(id -gn "$ADMIN_NAME")"
install -d -m 700 -o "$ADMIN_NAME" -g "$group" "$home/.ssh"
keys="$home/.ssh/authorized_keys"
touch "$keys"
grep -qxF "$ADMIN_SSH_KEY" "$keys" || printf '%s\n' "$ADMIN_SSH_KEY" >> "$keys"
chown "$ADMIN_NAME:$group" "$keys"
chmod 600 "$keys"
# SELinux (Rocky, openSUSE): files created here get their labels from the
# policy only through restorecon; sshd refuses keys in a file labelled
# wrongly.
if command -v restorecon >/dev/null 2>&1; then
  restorecon -R "$home/.ssh" || true
fi

echo "==> Passwordless sudo for ${ADMIN_NAME}, until the playbook's first run"
# Checked by visudo before it is put in place: a broken sudoers file would
# stop sudo for everyone.
tmp="$(mktemp)"
printf '# Written by first-boot.sh; the playbook removes it at the end of its first run.\n%s ALL=(ALL:ALL) NOPASSWD: ALL\n' "$ADMIN_NAME" > "$tmp"
visudo -cqf "$tmp" || { rm -f "$tmp"; die "visudo refused the sudo rule"; }
install -m 440 -o root -g root "$tmp" "$SUDOERS_FILE"
rm -f "$tmp"

# --- 2. SSH: no root logins, no passwords ------------------------------------
echo "==> SSH: key logins only, root refused"
# sshd keeps the first value it reads for each setting, and every supported
# distribution's sshd_config includes sshd_config.d/*.conf at its top, so a
# file named 00-… wins over the provider's own (50-cloud-init.conf with
# PasswordAuthentication yes, for example).
install -d -m 755 /etc/ssh/sshd_config.d
cat > "$SSHD_DROPIN" <<'EOF'
# Written by first-boot.sh; the playbook's ssh role removes it.
# Root logs in no more: each admin has their own account.
PermitRootLogin no
# Passwords can be guessed; keys cannot.
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
EOF
chmod 600 "$SSHD_DROPIN"
sshd_bin="$(command -v sshd || echo /usr/sbin/sshd)"
# Debian's sshd -t wants its privilege separation directory, which only a
# running sshd creates.
install -d -m 755 /run/sshd
"$sshd_bin" -t || { rm -f "$SSHD_DROPIN"; die "sshd refused the settings; nothing changed"; }
# Check that sshd reads them (an sshd_config without the Include would
# ignore the file), before relying on them.
effective="$("$sshd_bin" -T 2>/dev/null)"
for want in "permitrootlogin no" "passwordauthentication no" "kbdinteractiveauthentication no"; do
  grep -qix "$want" <<<"$effective" \
    || die "sshd does not take '$want' from $SSHD_DROPIN: its sshd_config may not include sshd_config.d"
done
# Reload, not restart: open sessions (the provider's console helper, an
# admin already logged in) keep running.
if systemctl is-active --quiet ssh; then
  systemctl reload ssh
elif systemctl is-active --quiet sshd; then
  systemctl reload sshd
else
  echo "    sshd is not running yet; it reads the file when it starts"
fi

# --- 3. Firewall: SSH only ---------------------------------------------------
echo "==> Firewall: SSH only"
# The playbook's firewall role takes over afterwards (UFW on every family,
# firewalld masked), so this only has to hold until the first run.
if ! command -v ufw >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
  # Debian's images have no firewall at all; UFW is what the playbook uses.
  DEBIAN_FRONTEND=noninteractive apt-get -qq update
  DEBIAN_FRONTEND=noninteractive apt-get -qq -y -o Dpkg::Use-Pty=0 install ufw >/dev/null
fi
if command -v ufw >/dev/null 2>&1 && ! systemctl is-active --quiet firewalld; then
  ufw default deny incoming
  ufw default allow outgoing
  ufw limit 22/tcp comment 'SSH, until the playbook first runs'
  ufw --force enable
  ufw status verbose
elif command -v firewall-cmd >/dev/null 2>&1; then
  # Rocky and openSUSE run firewalld: its default zone keeps ssh and loses
  # everything else (cockpit, dhcpv6-client and the like), now and after a
  # reboot. dhcpv6-client stays: without it a host whose IPv6 address comes
  # from DHCPv6 would lose it.
  systemctl enable --now firewalld
  zone="$(firewall-cmd --get-default-zone)"
  for svc in $(firewall-cmd --permanent --zone="$zone" --list-services); do
    case "$svc" in
      ssh | dhcpv6-client) ;;
      *) firewall-cmd --permanent --zone="$zone" --remove-service="$svc" ;;
    esac
  done
  for port in $(firewall-cmd --permanent --zone="$zone" --list-ports); do
    firewall-cmd --permanent --zone="$zone" --remove-port="$port"
  done
  firewall-cmd --permanent --zone="$zone" --add-service=ssh
  firewall-cmd --reload
  firewall-cmd --zone="$zone" --list-all
else
  echo "WARNING: no firewall found (neither UFW nor firewalld); only SSH is hardened until the playbook's first run"
fi

echo "==> Done. Log in as ${ADMIN_NAME} with your key, and run the playbook with -u ${ADMIN_NAME}."
