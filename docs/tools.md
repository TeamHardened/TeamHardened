# Tools that help

Apps, devices and services that make looking after a server safer and easier: on your phone, for your domain name, and for following the news. None is required, and nobody paid to be listed. Each says whether it is open source; **proprietary** marks one that is not.

**Last checked: 24 December 2026.** Apps change owners, prices and policies. Check an entry before you rely on it, and [open an issue](../CONTRIBUTING.md#where-to-start) when one is out of date.

## On your phone

| For | Open source | Proprietary |
|---|---|---|
| **One-time codes** for SSH and every account's two-factor login | [Aegis 🡽](https://getaegis.app/) (Android), [2FAS Auth 🡽](https://2fas.com/) (Android, iOS), [Ente Auth 🡽](https://ente.com/auth/) (Android, iOS, desktop; encrypted sync between devices) | |
| **Passwords**: the vault password, recovery codes, accounts | [Bitwarden 🡽](https://bitwarden.com/) (every platform; [Vaultwarden 🡽](https://github.com/dani-garcia/vaultwarden) is an unofficial server to host it yourself); or one KeePass file opened by [KeePassXC 🡽](https://keepassxc.org/) (desktop), [KeePassDX 🡽](https://github.com/Kunzisoft/KeePassDX) (Android) and [KeePassium 🡽](https://keepassium.com/) (iOS) | |
| **SSH** in an emergency: read an alert, restart a project | [Termux 🡽](https://termux.dev/) (Android; install it from F-Droid or GitHub, whose builds are its main ones), [ConnectBot 🡽](https://github.com/connectbot/connectbot) (Android), [Blink Shell 🡽](https://blink.sh/) (iOS, paid) | [Termius 🡽](https://termius.com/) (every platform, free tier) |
| **VPN** to a host with [WireGuard](../roles/wireguard/README.md), [strongSwan](../roles/strongswan/README.md) or [Tailscale](../roles/tailscale/README.md) | [WireGuard 🡽](https://www.wireguard.com/install/) (every platform), [strongSwan 🡽](https://docs.strongswan.org/docs/latest/os/androidVpnClient.html) (Android; iOS, macOS and Windows have IKEv2 built in), [Tailscale 🡽](https://tailscale.com/opensource) (Linux and Android clients) | the interface of Tailscale's Windows and macOS apps, and its coordination server ([Headscale](../roles/tailscale/README.md) replaces the server) |
| **Tor**, for [SSH as an onion service](../roles/tor/README.md) | [Orbot 🡽](https://guardianproject.info/apps/org.torproject.android/) (Android) | |

**Back up your one-time codes.** Aegis and Ente Auth export them encrypted, and Ente Auth syncs them between devices. Without a backup, a lost phone locks you out until another superuser resets your code ([ssh: TOTP enrollment](../roles/ssh/README.md#totp-enrollment)), or until you use the provider's console.

**Treat SSH on the phone as an emergency tool.** An SSH key on a phone is one more copy to steal. Use the phone for reading alerts and restarting a project, and your workstation for everything else.

## Hardware security keys

A hardware key holds a private key that never leaves the device, and asks for a touch at each use: malware on your laptop cannot copy it, and a phishing page cannot use it. Use one for SSH (`ssh-keygen -t ed25519-sk`; [ssh: Hardware security keys only](../roles/ssh/README.md#hardware-security-keys-only-optional)) and for the two-factor login of your provider, registrar and git host.

- [Nitrokey 3 🡽](https://www.nitrokey.com/) and [SoloKeys Solo 2 🡽](https://solokeys.com/): open-source firmware.
- [YubiKey 🡽](https://www.yubico.com/): **proprietary** firmware, the most widely supported.

Register a second key, kept somewhere safe, wherever an account allows two. For SSH, each admin lists one key, so plan the way back in for a lost one: another superuser, or the provider's console.

## Your domain name

A registrar rents you the name your visitors type. Whoever controls your account there decides where it points, so it deserves the same care as the server. Whichever you choose, turn on:

- **two-factor login**, a hardware key if it accepts one;
- **the transfer lock**, so the name cannot be moved to another registrar without you;
- **auto-renew**, with a card that will not expire unnoticed: a lapsed name can be bought by anyone;
- **DNSSEC** where your registrar and DNS host offer it, so resolvers can tell a forged answer from yours;
- a **CAA record** (`example.com. CAA 0 issue "letsencrypt.org"`), so only [Let's Encrypt 🡽](https://letsencrypt.org/docs/caa/), which the WAF uses, may issue certificates for your name.

A few registrars, all **proprietary** services:

| Registrar | Worth knowing |
|---|---|
| [Cloudflare Registrar 🡽](https://www.cloudflare.com/products/registrar/) | sells at cost; locks domains by default; one-click DNSSEC; [its domains must use Cloudflare's DNS 🡽](https://developers.cloudflare.com/registrar/faq/) |
| [Porkbun 🡽](https://porkbun.com/) | free WHOIS privacy and DNS hosting |
| [Gandi 🡽](https://www.gandi.net/) | in business since 2000; DNSSEC |
| [INWX 🡽](https://www.inwx.com/) | a German registrar with over 2,200 endings |

Your country's own registrars are worth a look too, especially for its country code (`.de`, `.nl`, `.ca`).

## Following the news

Updates install themselves, but a fix you have not heard of cannot be hurried along. A feed reader collects the announcements in one place:

- [Thunderbird 🡽](https://www.thunderbird.net/) reads feeds beside your email.
- [NetNewsWire 🡽](https://netnewswire.com/) (macOS, iOS) and [Feeder 🡽](https://github.com/spacecowboy/Feeder) (Android) are apps.
- [FreshRSS 🡽](https://github.com/FreshRSS/FreshRSS) and [Miniflux 🡽](https://github.com/miniflux/v2) run on a server of your own, so every device reads the same list.

All of them are open source. [Where vulnerabilities are announced](security-updates.md#where-vulnerabilities-are-announced) lists the feeds to subscribe to: your distributions, the services that face the network, and the providers you depend on.

## Learning more

- [Linux Upskill Challenge 🡽](https://linuxupskillchallenge.org/): a free course of daily lessons in running a Linux server from the command line.
- [The Linux Command Line 🡽](https://linuxcommand.org/tlcl.php): William Shotts's book, free to download.
- [Getting started with Ansible 🡽](https://docs.ansible.com/ansible/latest/getting_started/index.html): what the playbook is made of.
- [OWASP Top 10 🡽](https://owasp.org/www-project-top-ten/): the most common ways web applications are attacked, which this playbook leaves to each application.
