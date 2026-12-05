# archinstaller

> Русский: [README.ru.md](README.ru.md)

Unattended Arch Linux installer. `install` drives the stock Arch ISO live
environment over SSH — or a freshly provisioned local VirtualBox/libvirt VM,
from VM creation through a rebooted, SSH-reachable system. `workbook` renders
the same run as a copy-paste markdown runbook. Both render from one step model
(`archinstaller/steps.py`), so a workbook always matches what `install` runs.

## What the finished system gives you

- **Boot that survives anything**: GRUB registered in NVRAM *and* the
  signature-less `\EFI\BOOT\BOOTX64.EFI` fallback — stale boot entries, wiped
  disk-ids and VirtualBox NVRAM resets cannot trap the boot.
- **Key-only access**: created user with passwordless sudo, your
  `--ssh-pubkey` in `authorized_keys`, sshd password authentication disabled,
  a fresh ed25519 keypair generated on the target; passwords generated and
  printed in the final summary.
- **Curated package sets** distilled from the Arch ISO: base + console
  toolbox, `--devel` development tooling, `--graphical` Xlibre + Sonic DE with
  autologin (see *Graphical installs* below).
- **TRIM done right**: per-disk probe enables `fstrim.timer`, swap discard and
  (on VMs) continuous root discard; hypervisor-side forwarding is arranged for
  you (see *TRIM/discard* below).
- **Small disk footprint**: the pacman cache is pruned after every
  transaction; optionally served by a LAN cache mirror (`--local-mirror`) so
  reinstalls are cache hits.
- **Self-healing DNS**: lease DNS servers are used while any of them answers;
  when none does, systemd-resolved's public fallbacks take over, reverting
  automatically when the network heals.
- **Clock kept on time**: NTP via systemd-timesyncd (explicit servers) on
  every target except VirtualBox, where the enabled VBoxService keeps the
  guest clock on the host clock (hard-set past a 20-minute drift). After a
  host hibernate both hypervisors recover the guest clock on their own; NTP
  additionally steps physical machines to true UTC.
- **Sane baseline**: NetworkManager + systemd-resolved, firewalld enabled on
  every install.
- **VM-aware tuning**: guest agents per hypervisor, VirtualBox HDA fix,
  balloon-friendly memory sysctls, ACPI power button wired to a clean
  shutdown, screen locking off on VM desktops (physical machines keep it).
- **Optional opencode web server** as a systemd user service with its own
  generated password, behind a local-CA nginx TLS front (HTTPS + WebSocket
  upgrade on port 8444).
- **Optional ZCode** (`--zcode`): built **on the target itself** from
  zai-org/ZCode with the telemetry surface stripped — CLI/TUI plus the web
  service as a systemd user unit (token auth) behind the same local-CA nginx
  TLS front (port 8443), and the desktop app on graphical installs; a nightly
  rebuild timer keeps the local package repository current, so plain
  `pacman -Syu` picks up updates.
- **LAN web UIs in a secure context**: the opencode and zcode backends bind
  loopback; nginx terminates TLS with a per-install local CA, so browsers get
  WebCrypto, clipboard and service-worker APIs instead of the plain-HTTP
  insecure-context restrictions. The final summary prints the CA import
  instructions.

## Scenarios

```bash
poetry install   # Python >= 3.13; runtime dependency: paramiko

# fresh local desktop VM on libvirt, packages from the LAN cache mirror
poetry run archinstaller install --provision libvirt --graphical --local-mirror

# existing machine booted from the ISO (on the ISO console: passwd; note the IP)
poetry run archinstaller install --target 192.168.1.50 --graphical

# reinstall a VirtualBox VM with the host-side reboot assist
poetry run archinstaller install --target 192.168.1.51 --vbox-vm MyVM

# manual runbook instead of automation (add --provision to include VM creation)
poetry run archinstaller workbook --provision libvirt --graphical --local-mirror

# finish a previous run's post-reboot stage after an interruption
poetry run archinstaller resume archinstaller-state-<hostname>.json
```

`--provision` creates a VM named `--hostname`, boots the stock ISO and drives
it over its serial line — no target preparation at all. `--local-mirror`
points pacman at the sibling `arch-cache-mirror` container on this host (port
8282) for both the install and the installed system: repeated installs are LAN
cache hits instead of public-mirror downloads.

## Requirements

- UEFI boot, Secure Boot off (the GRUB build is unsigned).
- `--disk` is a plain `sdX`/`vdX`/`hdX` device — NVMe naming is not supported.
- The /24 fallback scan (see *Two-stage runs and recovery* below) probes 254
  addresses; use `--no-subnet-scan` where that is unwelcome (it never runs
  with a jump host or a non-IPv4 target).
- `--provision vbox`: VirtualBox on this host — Linux, macOS or Windows
  (see *Windows host support* below); Extension Pack optional, for
  USB 3.0. `--provision libvirt`: `virsh` with access to `qemu:///system`
  (Linux only).
- `--local-mirror`: the `arch-cache-mirror` container reachable from the
  target (bare flag: on this host at the derived address; or any mirror
  base URL passed to the flag); verified via `/healthz` before anything
  destructive.

## Windows host support

Windows is a supported host platform for the VirtualBox paths: `install
--provision vbox`, `install --target … --vbox-vm NAME`, `resume` and
`workbook` all run from a Windows host. `--provision libvirt` stays
Linux-only (`virsh`/`qemu:///system`).

Prerequisites:

- Python ≥ 3.13 + poetry (`poetry install`; runtime dependency: paramiko).
- VirtualBox. `VBoxManage` is looked up on `PATH` first; on Windows the
  installer directory is probed automatically (`VBOX_MSI_INSTALL_PATH`,
  then `Program Files\Oracle\VirtualBox`), and the
  `ARCHINSTALLER_VBOX_MANAGE` environment variable overrides everything.
- A passphrase-protected `--ssh-pubkey` key needs an ssh agent: on Windows
  that is the **OpenSSH Agent service** (paramiko talks to its named pipe;
  `SSH_AUTH_SOCK` does not exist there). Unencrypted keys need nothing.
- The OpenSSH *client* (an optional Windows feature) enables the automatic
  `known_hosts` cleanup; its absence is tolerated.

SSH keys:

- Install the **OpenSSH Client** optional feature — it ships `ssh-keygen`,
  `ssh-add` and the agent service (preinstalled on current Windows 10/11):
  Settings → Optional features, or from an elevated prompt
  `Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0`.
- Create the key pair in PowerShell: `ssh-keygen -t ed25519`, accept the
  default location — that is exactly the `~/.ssh/id_ed25519.pub` default
  this tool expects (`~` = `%USERPROFILE%`). Keys in the user profile need
  no `chmod` equivalent; existing PuTTY `.ppk` files must be exported first
  (PuTTYgen → Conversions → *Export OpenSSH key*).
- A passphrase-protected key needs the agent service running when stage two
  reconnects (the service is disabled by default):

  ```powershell
  Set-Service ssh-agent -StartupType Automatic
  Start-Service ssh-agent
  ssh-add $HOME\.ssh\id_ed25519
  ```

  Verify with `ssh-add -l`. Unencrypted keys need no agent.

Handled automatically on Windows: host-only adapter naming (an existing
"VirtualBox Host-Only Ethernet Adapter" on `192.168.56.x` is reused
instead of creating a second adapter that could not take `192.168.56.1`),
`ping` flags of the address-availability probe, the `netsh` firewall hint
for the fast mirror path, UTF-8 decoding of `VBoxManage` output
(non-ASCII VM names/paths survive the locale codepage), loss-tolerant
console output (characters a legacy code page cannot encode — e.g. `→`
in guest logs — are replaced instead of aborting the install), case
differences in recorded `.iso` attachment paths, and POSIX-normalized tar
member names in the zcode-build payload (a WindowsPath relative name would
otherwise extract `packaging/` as flat backslash filenames on the target).

Caveats:

- The `0600` file modes on `archinstaller-state-<hostname>.json` (it holds
  the passwords) and on `--with-passwords` workbooks have no NTFS
  equivalent — restrict them with ACLs instead.
- `hostonlyif create` / `hostonlyif ipconfig` can require an elevated
  shell on some Windows setups; if provisioning fails there, run the tool
  once from an elevated prompt.
- The workbook's copy-paste blocks are bash-flavoured (the manual path);
  the `vboxmanage` lines themselves run in cmd/PowerShell unchanged.

## How an install proceeds

1. Connect to the live ISO as `root` (`--login-*`; optional SSH jump host;
   stale `known_hosts` entries cleared automatically).
2. Preflights on the target: UEFI check, hypervisor detection
   (`systemd-detect-virt`, or pinned with `--virt`), disk discard probe (or
   `--discard`), DNS check with a public-resolver fallback, mirror health
   check.
3. Upload and run the generated script: release stale mounts/swap from any
   previous failed run → partition (1 GiB ESP + root) → mkfs/mount → pacstrap
   → fstab → chroot: passwords, hostname/locale, GRUB (NVRAM + `--removable`
   fallback) + initramfs, pacman.conf (Color, parallel downloads, IgnorePkg
   set, multilib, `xlibre-stable` + `sonicde` repos with locally-signed
   keys), cache-prune hook, sudo, swapfile, package sets, user + key + sshd
   hardening, network services, TRIM tuning, VM tuning, firewalld, and the
   graphical configuration when enabled.
4. Reboot: from inside the guest, or host-side — `--vbox-vm` (power off,
   NVRAM store backed up, disk before DVD, start) or a provisioned run (stop
   the VM, eject the ISO, boot the disk).
5. Stage two over SSH, authenticating with the private key that matches
   `--ssh-pubkey` (literal-key runs fall back to your agent/default keys):
   wait for the target (with a /24 hostname-scan fallback), `resolv.conf`
   stub + DNS repair, timezone, user keypair, opencode/zcode services, the
   local CA + nginx TLS front, then the final summary; the state file is
   deleted.

Guest adaptation by detected hypervisor:

| Target | Adaptation |
|---|---|
| physical | NTP via `systemd-timesyncd` (explicit `arch.pool.ntp.org` servers — pacstrap never evaluates systemd presets, so it would otherwise ship disabled) |
| kvm / qemu | `qemu-guest-agent` enabled; NTP via `systemd-timesyncd` on top of the kvm-clock host-following clock; graphical installs also enable the SPICE agent daemon (`spice-vdagentd.socket` has no `[Install]` section, so `systemctl add-wants` is used) and pin the GPU to DRM card0 (`initcall_blacklist=sysfb_init` in the kernel cmdline) so spice-vdagent's card-enumeration finds it and maps server displays to X outputs by PCI address |
| oracle (VirtualBox) | `virtualbox-guest-utils` (graphical) or `-nox` (console), `vboxservice` enabled (its timesync module keeps the guest clock on the host clock, hard-set past a 20-minute drift — NTP is deliberately left off), HDA `position_fix=1` pin |
| vmware | `open-vm-tools` on graphical installs; NTP via `systemd-timesyncd` |
| everything else | `hyperv` / `qemu-guest-agent` sit in the base list, inert; NTP via `systemd-timesyncd` |

Every VM target also gets `/etc/sysctl.d/90-small-cache.conf`
(`vm.watermark_scale_factor = 500`, `vm.vfs_cache_pressure = 20`): kswapd
wakes earlier and reclaims page cache in preference to the dentry/inode
caches, keeping memory available for the virtio balloon to hand back to the
host. VirtualBox targets additionally get
`options snd-hda-intel position_fix=1` — the emulated HDA's DMA position
buffer never advances, so with the default the first playback stalls the audio
graph and loops the last fragment on the host forever.

## Arguments

System configuration — shared by `install` and `workbook`:

| Argument | Default | Meaning |
|---|---|---|
| `--disk` | `/dev/vda` | disk to wipe; plain `sdX`/`vdX`/`hdX` or NVMe `nvmeXnY` devices |
| `--hostname` | `arch-host-YYYY-MM-DD` | also names a provisioned VM |
| `--username` | `nameless` | user to create (groups: video, scanner, optical, kvm, sys, wheel, uucp, games; +docker with `--devel`) |
| `--ssh-pubkey` | `~/.ssh/id_ed25519.pub` | literal key or path to a file; validated |
| `--locale` | `en_US.UTF-8` | |
| `--swap-size` | `16G` | `/swapfile` size |
| `--timezone` | `Asia/Bangkok` | applied after first boot |
| `--root-password`, `--user-password` | generated, printed in the summary | credentials for the installed system |
| `--graphical` | off | Xlibre + Sonic DE desktop; see *Graphical installs* below |
| `--devel` | off | append the development package lists (console always; graphical too with `--graphical`); the docker daemon is installed explicitly and `docker.service` enabled |
| `--opencode` | off | deploy the opencode web service behind nginx TLS with a local CA (port 8444); see *opencode service* below |
| `--zcode` | off | build ZCode on the target (telemetry-stripped) + its web service behind nginx TLS with a local CA (port 8443); see *ZCode* below |
| `--local-mirror` | off | pacman via the LAN cache mirror — bare flag derives the host address, or pass a custom base URL (`--local-mirror http://192.168.1.15:8282`, expanded internally with `/$repo/os/$arch`); see *local mirror* below |
| `--virt` | probe | pin `none\|kvm\|qemu\|oracle\|vmware\|microsoft` instead of probing |
| `--discard` | probe (off in workbook mode) | force TRIM/discard enablement |

Transport — `install` only:

| Argument | Default | Meaning |
|---|---|---|
| `--target HOST` | required without `--provision` | host running the live ISO (rejected with `--provision`) |
| `--target-port` | `22` | SSH port of the target |
| `--login-user` / `--login-password` | `root` / `local0instaLl` | live ISO credentials; with `--provision` the tool sets this password over serial itself |
| `--jump-host`, `--jump-port`, `--jump-user`, `--jump-password` | — | SSH jump, like `ssh -J` (password prompted when omitted) |
| `--install-timeout` | `7200` | seconds allowed for the install script |
| `--reboot-timeout` | `60` | seconds to wait for SSH after the reboot |
| `--no-subnet-scan` | off | disable the /24 hostname fallback scan |
| `--vbox-vm NAME` | — | host-side reboot assist for an existing VirtualBox VM (+ discard flags on its disk attachments); incompatible with `--provision` |

Provisioned-VM options (`install` and `workbook` with `--provision`):

| Argument | Default | Meaning |
|---|---|---|
| `--provision` | `none` | `vbox` or `libvirt`: create a fresh VM named `--hostname` and install into it; rejects `--target`, `--jump-*`, `--vbox-vm`, `--virt` |
| `--disk-size-gib` | `45` | provisioned disk size (GiB) |
| `--ram-gib` | `4` | guest memory (GiB) |
| `--cores` | `4` | guest vCPUs |
| `--iso-path` | `~/Downloads/archlinux.iso` | must be an existing, readable `.iso`; the stock ISO is used unmodified |

Workbook-only: `--out PATH` (default `archinstaller-workbook-<hostname>.md`),
`--with-passwords` and `--language ru` (render the prose in Russian; default
`en`).

## Provisioned runs (`--provision vbox|libvirt`)

Hardware provisioned per backend:

- **vbox**: UEFI, VMSVGA video (256 MB under `--graphical`, 16 MB console),
  NVMe VDI (host I/O cache enabled) attached with `--nonrotational on
  --discard on`, two virtio-net NICs — NAT (the internet uplink; an SSH
  port forward `127.0.0.1:<port>` → `10.0.2.15:22` is kept as the fallback
  path, free ports auto-picked in 23950–24000) and a host-only adapter (the
  fast host↔guest path: the SSH transport and the local package mirror ride
  it; the install pins its address with a static NetworkManager profile
  keyed by the NIC's MAC — VirtualBox's host-only DHCP server matches
  per-MAC configs against the client-id option NetworkManager sends, so a
  server-side binding alone is not honored), a serial
  port as a host TCP listener, HDA audio on the default host driver, UTC
  RTC, shared clipboard, USB 3.0 (xHCI) when the Extension Pack is
  installed. The host-only network (`vboxnet0` plus its DHCP server) is
  created automatically when missing.

  The split is throughput-driven (iperf2, VBox 7.2.22): every NAT path is
  capped by the userland NAT engine (~200–800 Mbit/s), while the host-only
  bridge carries 1.2–2.5 Gbit/s with the same virtio NIC (SSH single-stream:
  ~300 → ~630 Mbit/s). The NAT NIC stays the default route and the only DNS
  source — the host-only DHCP server hands out neither — so roaming
  behaviour is unchanged.
- **libvirt** (`qemu:///system`): q35 + UEFI, `host-passthrough` CPU with
  `migratable='off'` and topology mirroring the host SMT shape, vCPUs pinned
  1:1 to the high host CPUs so sibling vCPUs of a guest core share one
  physical core (emulator pinned to the whole core just below; shared-cpuset
  fallback when the host is too small), full memory from the start with a
  virtio balloon (`freePageReporting`, `autodeflate`), qcow2 on virtio with
  `discard='unmap' detect_zeroes='unmap'`, a guest-agent channel, virtio NIC
  on the first usable network (physical bridge → `lan-routed` → default NAT),
  ICH9 HD audio via the spice backend, spice with GL under `--graphical`
  (local GL-less spice otherwise), a `com.redhat.spice.0` spicevmc agent
  channel (the guest's spice-vdagent transport: clipboard sharing and
  console-resize resolution following), TCP serial. Before any VM state is
  created, the guest→host DHCP path is preflighted: when firewalld is
  running and the chosen network's bridge is bound to no zone, the guest's
  DHCP DISCOVERs are rejected on the host INPUT path (libvirt's own nft
  rules are forward-hook only) and the live ISO never gets an IPv4
  address — the run fails fast with the `firewall-cmd` binding remedy
  instead of burning three serial-poll boot attempts.

Boot and install flow: at the ISO's systemd-boot menu the tool blindly types
`e`, appends `console=ttyS0,115200` and boots (hypervisor keystrokes ~10 s
after start; a missed menu window is retried after a VM restart, 3 attempts).
The serial session logs in as root, sets the live root password
(`--login-password`) and reads the guest's DHCP address. The install then
runs over SSH exactly as with `--target`, with discard tuning always on
(both backends are provisioned for TRIM forwarding). Finally the tool
finalizes from the host side: stop the VM, eject the ISO, boot the installed
disk — VirtualBox flushes guest-written EFI entries on power-off, libvirt
pflash NVRAM survives destroy/start, so the installed GRUB boots directly in
both cases.

Name collisions (existing VM/domain or volume) are an error — pass another
`--hostname`. If the rebooted system is not reachable, stage two falls back
per backend: libvirt looks up the domain's DHCP lease by MAC; VirtualBox
first retries over the NAT port-forward (NIC1) before printing recovery
steps.

## Graphical installs (`--graphical`)

Package order is load-bearing: the Xlibre X server installs first
(`xlibre-xserver` Provides: `xorg-server`, so sonic-login-manager's
dependency resolves to the xlibre build instead of the conflicting stock
one), then `sonicde-meta` (conflicts with and provides the stock KDE/Plasma
packages, so later dependencies resolve to the sonic replacements), then the
graphical list.

The flag additionally configures:

- **sonic-login-manager** enabled with autologin for the created user; the
  session is auto-detected from the installed `.desktop` files (soniclogin
  refuses to autologin without a `Session=` entry).
- **ACPI power button shuts the machine down**: PowerDevil is seeded with the
  Shutdown action (for stacks where its button delivery works, e.g. Wayland);
  on VM targets the daemon is masked outright — its X11 button delivery is
  dead while its logind inhibitor blocks logind's default, making the button
  a no-op — so logind's `HandlePowerKey=poweroff` fires and host-side
  `acpipowerbutton` works. Physical targets keep normal locking and the
  daemon.
- **Baloo file indexing disabled** — `Indexing-Enabled=false` seeded into
  `baloofilerc` (the flag `balooctl6 disable` persists) and
  `kde-baloo.service` masked with the `/dev/null` symlink
  `systemctl --user mask` would create, so the indexer never starts from any
  path (session autostart, dbus activation); a CPU/IO-heavy daemon for search
  these installs do not use.
- **VM targets: screen locking disabled** — autolock and lock-on-resume off,
  the Meta+L Lock Session shortcut cleared, so muscle memory aimed at the
  host OS cannot lock the VM.
- **VirtualBox targets**: the full `virtualbox-guest-utils` (X11/Wayland
  integration) replaces the headless `-nox` build.

## TRIM/discard

Probed per target disk in the live environment (`discard_max_bytes > 0`;
rotational is reported for context only). Discard-capable → `fstrim.timer`
(weekly batch), the swapfile fstab entry gains `discard`, and VM targets
additionally mount root with continuous `discard` (genfstab persists it) so
freed extents unmap the hypervisor-side image at once. Not capable → nothing
is enabled.

- `--discard` forces this on without probing; workbook mode defaults to off.
- `--vbox-vm` re-attaches every hard-disk attachment with
  `--discard on --nonrotational on` host-side while the VM is powered off —
  VirtualBox shrinks a VDI in response to guest TRIM only with these flags.
  The flags land after the probe, so the guest is configured for discard
  regardless of the probe result; a failed flip only warns (e.g. IDE-attached
  disks cannot forward TRIM). Without `--vbox-vm`, set the two flags on the
  attachment yourself (VM Storage settings).
- Provisioned libvirt domains carry `discard='unmap' detect_zeroes='unmap'`.
  For your own libvirt domains: virtio-blk advertises discard out of the box;
  current stacks (libvirt ≥ 12.7.0 with QEMU ≥ 11.1.1) forward it in all
  modes unless the disk XML opts out with `discard='ignore'`, older stacks
  need the explicit `<driver ... discard='unmap'/>`. `detect_zeroes='unmap'`
  additionally compacts zero-heavy writes (such as a reinstall's fresh mkfs)
  live. Nothing needs re-running when forwarding appears — the enabled guest
  config starts unmapping on its next pass.

## Local package cache mirror (`--local-mirror`)

The sibling `arch-cache-mirror` container on the host running this tool
(published port `8282`) becomes the **only** pacman source for the live
environment and the installed system: the mirrorlist is replaced with a
single `Server = http://<mirror-host>:8282/$repo/os/$arch` line, and the
extra repos are rewritten to the mirror's own repo segments
(`/xlibre/os/$arch`, `/sonicde/os/$arch` — pacman requests the database named
after the pacman.conf section, so these cannot reuse the mirrorlist's `$repo`
template). Signing keys still come from their upstream `.asc` homes.

With the bare flag, `<mirror-host>` is derived: the guest's default gateway
for VM targets (the hypervisor host, static per backend — the URL survives
host network roams), the host-only gateway for provisioned VirtualBox
targets, and the host's primary-interface IPv4 for physical targets. Passing
a value instead (`--local-mirror http://192.168.1.15:8282`) uses that base
URL verbatim — no host-side derivation, no gateway rewrite, no fallback
probing; only the target-side `/healthz` reachability check still gates the
install. A trailing `/$repo/os/$arch` or `/` on the value is stripped (the
repo segments are appended internally). The mirror must serve the
arch-cache-mirror layout: `/$repo/os/$arch` plus the `/xlibre/os/$arch` and
`/sonicde/os/$arch` segments, or those repos 404.

Provisioned VirtualBox targets (bare flag) use the host-only gateway (NIC2's
`192.168.56.1` — the host itself at a forever-static address): the mirror
traffic rides the fast host-only path instead of the capped NAT engine. That
path ingresses on the host-only interface, so the host firewall needs a
one-time exception (the tool falls back to the slower NAT-hairpin URL with a
warning until it is in place); the opened port also serves physical LAN
targets, which reach the same mirror on the host's LAN address:

```bash
firewall-cmd --permanent --add-port=8282/tcp
firewall-cmd --reload
```

On a Windows host the equivalent one-time rule is:

```powershell
netsh advfirewall firewall add rule name="arch-cache-mirror" dir=in action=allow protocol=TCP localport=8282
```

Either way, reachability is verified via `/healthz` before anything
destructive; there is no public fallback, so a mirror that dies mid-install
fails the install.

## opencode service (`--opencode`)

After the first boot the tool enables `loginctl enable-linger` for the user,
installs `~/.config/systemd/user/opencode.service` running
`opencode serve --hostname 127.0.0.1 --port 49374` with a separately generated
`OPENCODE_SERVER_PASSWORD` and starts it (`--no-block` + `is-active` polling).
The backend is loopback-only; the shared nginx TLS front exposes it on
`https://<target>:8444` with WebSocket/SSE passthrough. opencode v2 protects
the server with HTTP basic auth and hardcodes the username to `opencode`; the
summary prints the HTTPS address, username, password and the local-CA import
instructions.

## ZCode (`--zcode`)

Installs [ZCode](https://github.com/zai-org/ZCode) (Z.ai's coding agent
workspace) by **building it on the target itself** from upstream — no
external package repository, no AUR, no third-party fork code. The build
scripts live inside the archinstaller package
(`archinstaller/zcode_build/`, see its README) and are uploaded to the
target as `~/zcode-build/`.

What the flag does on the target (stage two, over SSH):

- installs the build dependencies (`base-devel git python`, plus
  `ruby ruby-rubygems` for electron-builder's fpm on graphical installs);
- runs the on-target build: checkout of the latest upstream **tagged
  release**, **telemetry strip**
  (assert-anchored — a drifted upstream fails the run instead of shipping
  telemetry back), `pnpm build:zcode` with the pinned Node runtime
  vendored into the package, and — with `--graphical` — the Electron
  desktop app; a post-build gate verifies the artifacts are clean. The
  first build took ~14 min on the reference 4 vCPU / 8 GiB libvirt target
  (warm pnpm store; ~20 min fully cold) and lands several GB of caches in
  `~/zcode-build/cache/`, making re-runs incremental;
- publishes the packages into a **local pacman repository**
  (`~/zcode-build/out`, registered in `/etc/pacman.conf` as a `file://`
  server) and installs `zcode` (+ `zcode-desktop` when `--graphical`)
  from it — from here on plain `pacman -Syu` upgrades zcode like any
  other package;
- enables `zcode-update.timer` (systemd user unit, nightly 03:17,
  `Persistent=true`): rebuilds the latest upstream **tagged release** into
  the same local repository — and early-exits after the fetch while that
  tag is already built and the build scripts are unchanged, so quiet
  nights cost nothing; logs in `journalctl --user -u zcode-update`;
- deploys `~/.config/systemd/user/zcode-web.service` running
  `zcode --web --host 127.0.0.1 --port 8290 --no-open --token <token>`
  with a token equivalent to `openssl rand -base64 24 | tr '/+' '_-'`
  (32 URL-safe chars; generated host-side, stored in the state file,
  printed in the summary), started with `--no-block` + `is-active`
  polling; the backend is loopback-only and the shared nginx TLS front
  exposes it on `https://<target>:8443` — the same service path as
  opencode. The token equals agent-level access — the URL in the summary
  already carries it as `?token=...`.

Manual runs / pinning on the target: `~/zcode-build/build.sh` rebuilds on
demand (`ZCODE_REF=<tag>` pins a release, `ZCODE_DESKTOP=1` includes the
desktop app), then `pacman -Syu` installs the result.

## TLS front (opencode and zcode)

Both web services bind loopback; one nginx instance terminates TLS for the
LAN and forwards WebSocket upgrades and SSE streams. `--opencode` and/or
`--zcode` install `nginx`, `openssl` and `ca-certificates-utils`, generate a
local CA and a server certificate on the target, trust the CA in the system
store, and enable `nginx.service`:

| Service | Backend | HTTPS |
|---|---|---|
| opencode | `127.0.0.1:49374` | `https://<target>:8444` |
| zcode | `127.0.0.1:8290` | `https://<target>:8443` |

Only the nginx TLS ports are opened in firewalld. The certificate carries the
hostname, `<hostname>.local`, `localhost`, `127.0.0.1` and every global IPv4
address as SANs, so the address used in the summary matches. Files live in
`/etc/archinstaller-tls/` (`ca.crt`, `ca.key` 0600, `server.crt`,
`server.key` 0600); the CA is also installed as
`/etc/ca-certificates/trust-source/anchors/archinstaller-<hostname>-ca.crt`
and `update-ca-trust` runs, so curl and other system clients trust it.
Arch's stock `/etc/nginx/nginx.conf` does not include `conf.d/` (only
`modules.d/` at the main context), so the installer adds
`include /etc/nginx/conf.d/*.conf;` inside `http` before enabling nginx and
verifies it with `nginx -T`.

Clients need the CA once (the summary prints the exact `scp` command and the
SHA-256 fingerprint):

- **Firefox**: Settings → Privacy & Security → Certificates → View
  Certificates → Authorities → Import, check "Trust this CA to identify
  websites". Desktop Firefox on Linux uses its own NSS store; Windows/macOS
  pick up user-installed OS roots automatically.
- **Android (Fennec/Chrome)**: Settings → Security → Encryption &
  credentials → Install a certificate → CA certificate. Firefox 120+ imports
  user-added CAs by default; on older builds enable Settings → About Firefox
  (tap the logo five times) → Secret Settings → "Use third party CA
  certificates".
- **iOS**: install the profile, then Settings → About → Certificate Trust
  Settings → enable full trust.

The CA is generated per install: reinstalling the target creates a new one, so
re-import it and remove the old anchor on clients. Stage-two re-runs reissue
the leaf from the same CA, so clients do not change.

## Workbook (`workbook`)

Renders the identical run — provisioning (optional), partitioning, chroot
configuration, post-boot steps — as numbered markdown sections with rationale
and copy-paste blocks; the install script's `retry` helper is unwrapped so
every block runs standalone. With `--language ru` the prose — headings,
rationales and notes — renders in Russian; commands stay as-is.

It shares the system-configuration arguments with `install` and needs no
target: the two probe-derived facts are pinned by flags (defaults
`--virt none`, no discard) and verified by a rendered "Target facts" step 0 —
re-render with matching `--virt`/`--discard` when the machine disagrees.
With `--provision vbox|libvirt` the workbook instead renders the backend's
exact commands and domain XML (host facts like free ports, machine folder and
libvirt network are probed at render time) plus manual replacements for the
automated boot/serial session.

Passwords render as `{{ROOT_PASSWORD}}`-style placeholders so the file stays
shareable. `--with-passwords` embeds explicit values and generates the
missing ones: the file is written with mode `0600`, carries a caution header,
and the generated passwords are printed to stdout once — treat the file as a
secret and rotate the passwords when convenient.

## Two-stage runs and recovery

The install and the post-boot configuration are two stages. Before the reboot
the tool writes `archinstaller-state-<hostname>.json` (mode `0600` — it holds
the passwords) into the working directory and deletes it once stage two
completes.

If the rebooted target does not answer within `--reboot-timeout`, the tool
scans the surrounding /24 for an SSH host that authenticates with the install
key and reports the configured hostname (disabled by `--no-subnet-scan`;
never runs with a jump host or a non-IPv4 target). If that fails too,
recovery steps are printed and the tool exits non-zero, keeping the state
file. Once the machine is reachable again (at any address):

```bash
poetry run archinstaller resume archinstaller-state-<hostname>.json
```

VirtualBox note behind `--vbox-vm` (and provisioned runs): boot entries the
guest writes survive power-off only — a guest-initiated reboot loses them,
and a stale `BootOrder` can trap the machine in the firmware UI. Rebooting
from the host lets the ESP fallback bootloader bring the installed system up
directly: the power-off flushes NVRAM (with `--vbox-vm` the store is also
backed up for fresh firmware defaults and the disk is ordered before the
DVD).

## Test

```bash
poetry run pytest
```
