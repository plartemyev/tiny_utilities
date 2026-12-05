"""Single source of truth for everything archinstaller executes.

`install_steps` / `post_boot_steps` describe the run as a list of `Step`
objects; `script.py` renders them to the bash install script and
`workbook.py` renders them to a markdown workbook. Command text lives
here and nowhere else.
"""
from __future__ import annotations

import base64
import dataclasses
import io
import re
import tarfile
from pathlib import Path, PurePath

_SHELL_DIR = Path(__file__).parent / "shell"


def shell_lines(name: str) -> list[str]:
    """Lines of a static shell snippet shipped in archinstaller/shell/.

    The files are kept as real .sh files (readable, shellcheck-able) and
    their content is emitted verbatim into generated scripts — keep them
    free of comments and keep their trailing newline.
    """
    return (_SHELL_DIR / name).read_text(encoding="utf-8").splitlines()


_PACKAGES_DIR = Path(__file__).parent / "packages"


def package_list(name: str) -> str:
    """Whitespace-joined package names from archinstaller/packages/<name>.txt.

    The lists live as one-package-per-line .txt files (readable, clean
    git diffs); blank lines and '#' comment lines are skipped and the
    rest is returned as a single space-joined string.
    """
    lines = (_PACKAGES_DIR / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    return " ".join(line.strip() for line in lines
                    if line.strip() and not line.lstrip().startswith("#"))

BASE_PACKAGES = package_list("base")

CONSOLE_PACKAGES = package_list("console")

# Development tooling split out of the console list; appended only with --devel
# (console-devel always; graphical-devel additionally with --graphical).
CONSOLE_DEVEL_PACKAGES = package_list("console-devel")

# Installed before SONICDE_PACKAGES: xlibre-xserver Provides: xorg-server, and
# sonic-login-manager (a sonicde-meta dependency) Requires: xorg-server — with
# the server installed first that dependency resolves to the xlibre build
# instead of pulling in the conflicting stock xorg-server.
XLIBRE_PACKAGES = package_list("xlibre")

# Installed before GRAPHICAL_PACKAGES: the sonic packages conflict with (and
# provide) the stock KDE/Plasma ones, so having them installed first makes
# pacman resolve those dependencies to the sonic replacements.
SONICDE_PACKAGES = package_list("sonicde")

GRAPHICAL_PACKAGES = package_list("graphical")

# Development tooling split out of the graphical list; appended only with
# --devel (in addition to console-devel, and only when --graphical is set).
GRAPHICAL_DEVEL_PACKAGES = package_list("graphical-devel")

IGNORE_PKG = package_list("ignore")
XLIBRE_KEY_ID = "B97F7C613F359424"
SONICDE_KEY_ID = "3B87898C73F11DF5"
# Base membership for the created user. Every group below is created by the
# sysusers.d defaults of the base meta-package's own packages (systemd:
# basic.conf — wheel, kvm, optical, uucp, video; filesystem: arch.conf —
# sys, games, scanner), so none of them can be missing. docker is appended
# only with --devel: its group is created by the docker package, which the
# devel list installs explicitly (docker-compose/buildx carry no dependency
# on it — only drone-runner-docker did, transitively), and useradd exits 6
# on a missing group.
USER_GROUPS = "video,scanner,optical,kvm,sys,wheel,uucp,games"
OPENCODE_PORT = 49374
OPENCODE_TLS_PORT = 8444
OPENCODE_UNIT_PATH = ".config/systemd/user/opencode.service"
# zcode-web listens on the target; 8290 is unassigned by IANA, unprivileged,
# below the Linux ephemeral range (32768-60999) and not claimed by popular
# services (zcode's own default 3030 is a web-dev favorite and sits in the
# busy 3xxx block).
ZCODE_WEB_PORT = 8290
ZCODE_TLS_PORT = 8443
ZCODE_UNIT_PATH = ".config/systemd/user/zcode-web.service"
# The opencode and zcode web UIs are plain HTTP on loopback; nginx terminates
# TLS for the LAN with a per-install local CA. The CA is generated on the
# target and also installed into the system trust store, so curl and other
# system clients trust the certificate; browsers on client machines need the
# CA imported once (the summary prints the copy command).
TLS_DIR = "/etc/archinstaller-tls"
TLS_CA_PATH = f"{TLS_DIR}/ca.crt"
TLS_CERT_PATH = f"{TLS_DIR}/server.crt"
TLS_KEY_PATH = f"{TLS_DIR}/server.key"
TLS_NGINX_CONF = "/etc/nginx/conf.d/archinstaller-tls.conf"
# On-target zcode build (archinstaller/zcode_build package data). The build
# tree lands in the created user's home; the published packages live in
# /var/cache/zcode-build/out — pacman's download sandbox (DownloadUser=alpm,
# enabled by stock pacman.conf on current Arch) fetches file:// repositories
# as the unprivileged 'alpm' user, which cannot traverse a 0700 home.
ZCODE_BUILD_HOME = "zcode-build"
ZCODE_REPO_DIR = "/var/cache/zcode-build/out"
ZCODE_BUILD_TIMEOUT = 3 * 60 * 60  # first build: checkout + pnpm + electron
ZCODE_UPDATE_TIMER = "03:17"       # off the busy hour marks, like the old nightly

# Stage-two DNS repair, as executed by the dispatcher hook itself (cli kicks
# the hook with sudo): probes the connection's lease DNS servers on every
# network event and keeps ignore-auto-dns off (router DNS, search domains and
# split-DNS all apply) while at least one server answers; flips it on only
# while they are all dead, so systemd-resolved's fallback resolvers take over.
# Self-reverts on the next event after the network heals.
DNS_FALLBACK_WORKER = ("/etc/NetworkManager/dispatcher.d/90-archinstaller-dns-fallback"
                       " \"$(ip route show default | awk '{print $5; exit}')\" manual --worker")

# Installed into the new system (see DNS_FALLBACK_WORKER for the policy);
# the body lives in shell/dns-fallback-hook.sh, emitted into the dispatcher
# file verbatim. Runs detached from the dispatcher (NM kills slow scripts);
# flock serializes overlapping runs, and the no-op check prevents reapply
# event loops.
_DNS_FALLBACK_HOOK = shell_lines("dns-fallback-hook.sh")

# Installed into the new system (see the prune step below for the policy);
# prunes every cached package file and pacman's leftover download-* staging
# directories after each pacman transaction. rm, not `pacman -Scc`:
# PostTransaction hooks run while the parent transaction still holds
# /var/lib/pacman/db.lck, so the nested pacman would fail with "unable to
# lock database" on every transaction (verified on a current archlinux
# container), while plain rm needs nothing beyond coreutils. Staging dirs
# hold no resumable state: pacman >= 6.1 keeps .part files inside them and
# they do not survive the transaction anyway (only a killed pacman leaves
# one behind; the next transaction's hook run prunes it). Unmatched globs
# exit 0 through rm -f/-rf.
PACKAGE_CACHE_PRUNE_HOOK = "\n".join([
    "[Trigger]",
    "Operation = Install",
    "Operation = Upgrade",
    "Operation = Remove",
    "Type = Package",
    "Target = *",
    "",
    "[Action]",
    "Description = Pruning the pacman package cache",
    "When = PostTransaction",
    ("Exec = /usr/bin/sh -c 'rm -rf -- /var/cache/pacman/pkg/download-*"
     " /var/cache/pacman/pkg/*.pkg.tar.*'"),
]) + "\n"

# Where a step's commands run: "live" is the booted ISO environment, "chroot"
# is inside the mounted new system, "post-boot" is the installed system over
# SSH after the first reboot.
LIVE = "live"
CHROOT = "chroot"
POST_CHROOT = "post-chroot"  # live env again, after the chroot heredoc exits
POST_BOOT = "post-boot"


@dataclasses.dataclass(frozen=True)
class Step:
    """One titled unit of work; the atom of both renderers.

    title: rendered as the bash `log` line and the workbook heading; None
        marks a continuation that belongs to the neighboring section (no log
        line, no heading).
    rationale: workbook prose (distilled from the installer's comments).
    commands: shell commands; a single command may span lines (heredocs).
    root: post-boot only — run through passwordless sudo; sudo is prefixed
        to each command individually, so keep every privileged operation in
        one simple command (a `cmd || privileged-cmd` fallback would run
        unprivileged).
    timeout: post-boot only — per-command SSH timeout in seconds (None =
        the cli default of 60); long steps like the on-target zcode build
        override it.
    id: optional hook for cli-side orchestration (e.g. polling after the
        opencode unit is started); renderers ignore it.
    """

    title: str | None
    commands: tuple[str, ...] = ()
    rationale: str = ""
    context: str = LIVE
    root: bool = False
    id: str | None = None
    timeout: int | None = None
    # Renderers emit a blank line before the step (section separator); False
    # glues it to the previous block (continuations, and the partitioning
    # step whose leftover-release commands precede its log marker).
    spaced: bool = True


@dataclasses.dataclass(frozen=True)
class InstallConfig:
    disk: str
    hostname: str
    locale: str
    swap_size: str
    username: str
    root_password: str
    user_password: str
    public_key: str
    graphical: bool
    # --devel: append the development package lists on top of the regular
    # ones (console-devel always; graphical-devel additionally with
    # --graphical).
    devel: bool = False
    virt: str = "oracle"
    # The target disk accepts discards (SSD/NVMe hardware, or a VM disk whose
    # hypervisor forwards guest TRIM): enables fstrim.timer and the swapfile
    # fstab discard option; VM targets additionally mount root with the
    # continuous discard option so freed extents unmap the drive image at once.
    discard: bool = False
    # Base URL of the local arch-cache-mirror (http://<mirror-host>:8282)
    # when --local-mirror is set: the sole pacman source for the live
    # environment and the installed system, extra-repo Server lines
    # included. For VM targets <mirror-host> is the guest's default gateway
    # (the hypervisor host, static per backend); physical targets get the
    # host's LAN IP.
    local_mirror: str | None = None
    # Stage-two parameters (post_boot_steps); unused by the install script.
    timezone: str = ""
    opencode: bool = False
    opencode_password: str | None = None
    # --zcode: build zcode on the target itself (archinstaller/zcode_build
    # payload: upstream checkout, telemetry strip, pacman packages published
    # into a local file:// repository) and deploy the zcode web service as a
    # systemd user unit in stage two.
    zcode: bool = False
    zcode_token: str | None = None
    # VirtualBox dual-NIC: the host-only NIC's MAC and the static address
    # (CIDR) pinned for it. Empty on every other target: no profile is
    # written. The static profile (not a DHCP lease) is what keeps the
    # address deterministic — VirtualBox's host-only DHCP server matches
    # per-MAC fixed-address configs against the DHCP client-id option,
    # which NetworkManager sends, so a server-side binding goes unheard.
    hostonly_mac: str = ""
    hostonly_address: str = ""


def opencode_unit(opencode_password: str) -> str:
    return "\n".join([
        "[Unit]",
        "Description=OpenCode web server",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        f"Environment=OPENCODE_SERVER_PASSWORD={opencode_password}",
        f"ExecStart=/usr/bin/opencode serve --hostname 127.0.0.1 --port {OPENCODE_PORT}",
        "Restart=on-failure",
        "",
        "[Install]",
        "WantedBy=default.target",
    ]) + "\n"


def zcode_web_unit(zcode_token: str) -> str:
    """The zcode web service unit (user's draft, token + port filled in).

    The zcode runner spawns its HTTP/WebSocket backend with
    ZCODE_SERVER_AUTH_TOKEN from --token; the backend binds loopback and the
    nginx TLS front exposes it on ZCODE_TLS_PORT, and --no-open keeps it
    from trying to launch a browser on a headless system.
    """
    return "\n".join([
        "[Unit]",
        "Description=ZCode web (LAN, token auth)",
        "After=network-online.target",
        "",
        "[Service]",
        # headless servers have no Secret Service: zcode's credential store
        # needs an explicit secret file (0600, 32-4096 bytes) or it refuses
        # to start (CREDENTIAL_SECURE_STORAGE_UNAVAILABLE)
        "Environment=ZCODE_CREDENTIAL_SECRET_FILE=%h/.zcode/v2/credential-secret",
        f"ExecStart=/usr/bin/zcode --web --host 127.0.0.1 --port {ZCODE_WEB_PORT}"
        f" --no-open --token {zcode_token}",
        "Restart=on-failure",
        "",
        "[Install]",
        "WantedBy=default.target",
    ]) + "\n"


def nginx_tls_conf(opencode: bool, zcode: bool) -> str:
    """nginx server blocks for the enabled web services.

    Both backends speak plain HTTP on loopback; nginx terminates TLS for the
    LAN. The WebSocket upgrade map and the long read/send timeouts are what
    keep zcode's /ws connection and opencode's SSE streams alive behind the
    proxy; buffering is off so streamed events are not held back.
    """
    def server(port: int, backend_port: int, name: str) -> list[str]:
        return [
            "server {",
            f"    # {name}",
            f"    listen {port} ssl;",
            "    server_name _;",
            f"    ssl_certificate {TLS_CERT_PATH};",
            f"    ssl_certificate_key {TLS_KEY_PATH};",
            "    ssl_protocols TLSv1.2 TLSv1.3;",
            "    ssl_session_cache shared:archinstaller_tls:10m;",
            "    ssl_session_timeout 1d;",
            "    client_max_body_size 0;",
            "",
            "    location / {",
            f"        proxy_pass http://127.0.0.1:{backend_port};",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Upgrade $http_upgrade;",
            "        proxy_set_header Connection $connection_upgrade;",
            "        proxy_set_header Host $http_host;",
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            "        proxy_set_header X-Forwarded-Proto $scheme;",
            "        proxy_set_header X-Forwarded-Host $http_host;",
            "        proxy_read_timeout 1d;",
            "        proxy_send_timeout 1d;",
            "        proxy_buffering off;",
            "        proxy_request_buffering off;",
            "    }",
            "}",
            "",
        ]

    lines = [
        "map $http_upgrade $connection_upgrade {",
        "    default upgrade;",
        "    '' close;",
        "}",
        "",
    ]
    if zcode:
        lines += server(ZCODE_TLS_PORT, ZCODE_WEB_PORT, "zcode web")
    if opencode:
        lines += server(OPENCODE_TLS_PORT, OPENCODE_PORT, "opencode web")
    return "\n".join(lines)


_ZCODE_BUILD_DIR = Path(__file__).parent / "zcode_build"


def _archive_member_name(rel: PurePath) -> str:
    """Tar member name, always POSIX-separated.

    tar paths use "/" only; str(WindowsPath) emits backslashes, which extract
    as flat filenames (observed on a Windows host: build.sh arrived, the
    whole packaging/ tree did not, and the build died at its tools-hash cat).
    """
    return rel.as_posix()


def zcode_build_payload() -> str:
    """base64(gzip tar) of the zcode_build package-data tree.

    Uploaded as one text file to the target (SSH upload_text) and extracted
    by the stage-two step into ~/zcode-build. Shell scripts carry the
    execute bit; everything else lands 0644. The README is repo docs and
    regression/ holds the dev-side regression tests (tracked in git) —
    neither belongs in the payload; tmp/ is per-run scratch, target- and
    dev-side alike.
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in sorted(_ZCODE_BUILD_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(_ZCODE_BUILD_DIR)
            if rel.parts[0] in ("README.md", "tmp", "regression"):
                continue
            info = tarfile.TarInfo(_archive_member_name(rel))
            info.size = path.stat().st_size
            info.mode = 0o755 if path.name.endswith(".sh") else 0o644
            info.mtime = 0
            with path.open("rb") as fh:
                tar.addfile(info, fh)
    return base64.b64encode(buf.getvalue()).decode()


def zcode_update_units(desktop: bool) -> tuple[str, str]:
    """The nightly rebuild oneshot service + timer (user units, as a pair).

    Re-runs build.sh nightly so the local [zcode] repository tracks the
    latest tagged release; pacman -Syu then upgrades zcode like any other
    package. Persistent=true catches up on nights the machine was powered
    off.
    """
    desktop_env = "Environment=ZCODE_DESKTOP=1\n" if desktop else ""
    service = (
        "[Unit]\n"
        "Description=Nightly zcode rebuild (telemetry-stripped upstream build)\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"{desktop_env}"
        f"Environment=ZCODE_OUT={ZCODE_REPO_DIR}\n"
        f"ExecStart=/bin/bash %h/{ZCODE_BUILD_HOME}/build.sh\n"
    )
    timer = (
        "[Unit]\n"
        "Description=Nightly zcode rebuild schedule\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar=*-*-* {ZCODE_UPDATE_TIMER}:00\n"
        "Persistent=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def install_steps(cfg: InstallConfig) -> list[Step]:
    steps = [
        Step(None, (
            "swapoff -a 2>/dev/null || true",
            "umount -R /mnt/new-root 2>/dev/null || true",
        )),
        Step(f"Partitioning {cfg.disk} (1G ESP + rest for root)", (
            f"wipefs -af {_sh(cfg.disk)}",
            _heredoc(f"sfdisk {_sh(cfg.disk)} <<'SFDISK'",
                     "label: dos", ",1G,0xef", ",,", "SFDISK"),
        ), rationale=(
            "A previous failed run can leave /mnt/new-root (plus its /boot ESP) mounted"
            " and its swapfile active; sfdisk refuses to repartition a busy disk. Both"
            " release commands are no-ops on a fresh system."
        ), spaced=False),
        _formatting_step(cfg),
        _local_mirror_step(cfg),
        Step("Bootstrapping base system with pacstrap (long step)", (
            ("pacstrap -K /mnt/new-root \\\n"
             f"    {_wrapped(_select_guest_utils(BASE_PACKAGES, cfg))}"),
        ), rationale=(
            "Base system plus a console toolbox. The VirtualBox guest-utils variant is"
            " chosen per target (the two variants conflict): the headless -nox build on"
            " console installs, the full build on graphical ones, and neither anywhere"
            " else."
        )),
        Step("Generating /etc/fstab", (
            "genfstab -U /mnt/new-root >> /mnt/new-root/etc/fstab",
        ), rationale="UUID-based fstab for the new system."),
    ]
    steps.extend(_chroot_steps(cfg))
    steps.append(
        Step("Releasing the target mounts and swap", (
            "swapoff -a 2>/dev/null || true",
            "umount -R /mnt/new-root 2>/dev/null || true",
        ), rationale=(
            "The script exits with the installed filesystem unmounted, so the"
            " host-side poweroff (clean or forced) never races a pending write;"
            " the same commands double as the pre-install cleanup at the top."
        ), context=POST_CHROOT, spaced=False),
    )
    return steps


def _partition(disk: str, number: int) -> str:
    """Partition n of disk: NVMe controllers need the 'p' name separator."""
    if re.fullmatch(r"nvme\d+n\d+", disk.rsplit("/", 1)[-1]):
        return f"{disk}p{number}"
    return f"{disk}{number}"


def _formatting_step(cfg: InstallConfig) -> Step:
    options = " -o discard" if cfg.discard and cfg.virt != "none" else ""
    return Step("Creating filesystems and mounting", (
        f"mkfs.fat -F 32 {_sh(_partition(cfg.disk, 1))}",
        f"mkfs.ext4 -F {_sh(_partition(cfg.disk, 2))}",
        f"mount --mkdir{options} {_sh(_partition(cfg.disk, 2))} /mnt/new-root",
        f"mount --mkdir {_sh(_partition(cfg.disk, 1))} /mnt/new-root/boot",
    ), rationale=(
        "On VM targets whose hypervisor forwards TRIM, root is mounted with the"
        " continuous 'discard' option so freed extents unmap the hypervisor-side drive"
        " image at once; genfstab copies the option into fstab. Physical SSDs get the"
        " weekly fstrim.timer batch instead (enabled below when the disk accepts"
        " discards)."
    ))


def _local_mirror_step(cfg: InstallConfig) -> Step:
    if cfg.local_mirror is None:
        return Step(None, ())
    return Step("Pointing the live pacman mirrorlist at the local cache mirror", (
        f"printf '%s\\n' {_sh(_mirrorlist_line(cfg))} > /etc/pacman.d/mirrorlist",
    ), rationale=(
        "Sole mirrorlist entry for the live environment: pacstrap downloads the"
        " official repos through the local arch-cache-mirror, so reinstalls hit its"
        " package cache instead of the public mirrors."
    ))


def _chroot_steps(cfg: InstallConfig) -> list[Step]:
    user = _sh(cfg.username)
    home = f"/home/{cfg.username}"
    steps: list[Step] = [
        Step("Setting root password, enabling sshd", (
            f"printf 'root:%s\\n' {_sh(cfg.root_password)} | chpasswd",
            "systemctl enable sshd",
        )),
        Step(f"Setting hostname {_sh(cfg.hostname)} and locale {_sh(cfg.locale)}", (
            f"printf '%s\\n' {_sh(cfg.hostname)} > /etc/hostname",
            f"sed -i 's/^#{_sed_regex(cfg.locale)} UTF-8$/{cfg.locale} UTF-8/' /etc/locale.gen",
            "locale-gen",
            f"printf 'LANG=%s\\n' {_sh(cfg.locale)} > /etc/locale.conf",
        ), rationale=(
            "The locale line is uncommented in /etc/locale.gen before locale-gen; the"
            " sed pattern escapes the dots in the locale name."
        )),
        *([
            Step("Reserving DRM card0 for the guest GPU (spice agent mapping)", (
                ("sed -i 's/^GRUB_CMDLINE_LINUX=.*/"
                 "GRUB_CMDLINE_LINUX=\"initcall_blacklist=sysfb_init\"/'"
                 " /etc/default/grub"),
            ), rationale=(
                "Built-in simpledrm registers DRM minor 0 at boot and is kicked off"
                " by the real GPU driver's aperture takeover afterwards, leaving the"
                " GPU as card1 with no card0. spice-vdagent enumerates cards"
                " card0..card9 but stops at the first missing index, so its"
                " server-display to X-output PCI mapping fails and the agent drops"
                " to output-index matching (single display only). Blacklisting the"
                " sysfb_init initcall stops the firmware framebuffer device from"
                " ever registering, so the GPU driver takes minor 0 = card0."
                " Must land before the grub-mkconfig in the next step."
            )),
        ] if cfg.graphical and cfg.virt in ("kvm", "qemu") else []),
        Step("Installing GRUB bootloader", (
            "grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=GRUB",
            "grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=GRUB --removable",
            "grub-mkconfig -o /boot/grub/grub.cfg",
            "mkinitcpio -P",
        ), rationale=(
            "The NVRAM entry alone is unreliable: every wipe randomizes the MBR disk-id"
            " so older entries stop resolving, and VirtualBox EFI drops guest-written"
            " boot entries on guest-initiated reboots. The second, --removable install"
            " additionally provides the signature-less /EFI/BOOT/BOOTX64.EFI fallback"
            " that boots without any NVRAM entry."
        )),
        Step("Tuning /etc/pacman.conf", (
            "sed -i 's/^#Color/Color/' /etc/pacman.conf",
            "sed -i 's/^#ParallelDownloads.*/ParallelDownloads = 10/' /etc/pacman.conf",
            f"sed -i '/^\\[options\\]$/a IgnorePkg = {IGNORE_PKG}' /etc/pacman.conf",
            "sed -i 's/^#\\[multilib\\]/[multilib]/' /etc/pacman.conf",
            "sed -i '/^\\[multilib\\]$/,/^$/ s/^#Include/Include/' /etc/pacman.conf",
        ), rationale=(
            "Color, parallel downloads, an IgnorePkg set and the multilib repo, then"
            " the two third-party repositories are appended."
        )),
        *([
            Step(f"Pointing pacman at the local cache mirror ({cfg.local_mirror})", (
                f"printf '%s\\n' {_sh(_mirrorlist_line(cfg))} > /etc/pacman.d/mirrorlist",
            ), rationale=(
                "Same sole source for the installed system as for the live environment."
            )),
        ] if cfg.local_mirror else []),
        Step(None, (
            ("cat >> /etc/pacman.conf <<'REPOS'\n"
             "\n"
             "[xlibre-stable]\n"
             f"{_extra_repo_servers(cfg)[0]}\n"
             "\n"
             "[sonicde]\n"
             f"{_extra_repo_servers(cfg)[1]}\n"
             "REPOS"),
        ), spaced=False),
        Step("Installing the package-cache prune hook", (
            "mkdir -p /etc/pacman.d/hooks",
            _heredoc("cat > /etc/pacman.d/hooks/90-archinstaller-prune-cache.hook <<'PRUNE'",
                     *PACKAGE_CACHE_PRUNE_HOOK.splitlines(), "PRUNE"),
        ), rationale=(
            "Empties the package cache after every pacman transaction. Arch's"
            " default keeps at least one compressed copy of every installed"
            " package in /var/cache/pacman/pkg forever (plus every downloaded"
            " version until manually cleaned); here the cache never duplicates"
            " the installed set. Deleted bytes are genuinely reclaimed through"
            " the discard handling above (continuous root discard on VMs,"
            " weekly fstrim on SSDs); on --local-mirror targets re-downloads"
            " come from the host LAN mirror. The cost is offline rollback:"
            " downgrades need the package re-fetched (the Arch archives carry"
            " the official repos; the third-party repos may not keep old"
            " versions). Plain rm instead of pacman -Scc: PostTransaction hooks"
            " run while the parent transaction still holds"
            " /var/lib/pacman/db.lck, so the nested pacman would fail with"
            " 'unable to lock database' on every run, while rm needs nothing"
            " beyond coreutils (pacman-contrib is not installed). Interrupted"
            " downloads leave nothing to resume: pacman >= 6.1 stages partial"
            " downloads under temporary download-* directories inside the"
            " cache and they do not survive the transaction; the hook clears"
            " those leftovers too (only a killed pacman leaves one behind, and"
            " the next transaction's hook run prunes it)."
        )),
        Step("Fetching and signing third-party repository keys", (
            "retry curl -O https://xlibre-arch.github.io/xlibre-archlinux.asc",
            "pacman-key --add xlibre-archlinux.asc",
            f"pacman-key --finger {XLIBRE_KEY_ID}",
            f"pacman-key --lsign-key {XLIBRE_KEY_ID}",
            "retry curl -O https://sonicde-arch.github.io/sonicde-archlinux.asc",
            "pacman-key --add sonicde-archlinux.asc",
            f"pacman-key --finger {SONICDE_KEY_ID}",
            f"pacman-key --lsign-key {SONICDE_KEY_ID}",
        ), rationale=(
            "The signing keys are fetched from their upstream homes (the cache mirror"
            " proxies repository files only, not key .asc files) and locally signed."
        )),
        Step("Granting wheel group sudo rights", (
            "printf '%s\\n' '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/10-wheel",
            "chmod 440 /etc/sudoers.d/10-wheel",
        )),
        Step(f"Creating {cfg.swap_size} swap file", (
            f"mkswap -U clear --size {cfg.swap_size} --file /swapfile",
            "swapon /swapfile",
            f"printf '%s\\n' {_sh(_swap_fstab_line(cfg))} >> /etc/fstab",
        ), rationale=(
            "Fixed-size swapfile with a random clear UUID. On discard-capable disks the"
            " fstab line carries 'discard' so swapon trims unused swap blocks (a full"
            " trim at every swapon, plus frees as pages are released)."
        )),
        Step("Installing console packages (long step)", (
            ("retry pacman -Sy --needed --noconfirm \\\n"
             f"    {_wrapped(_select_guest_utils(CONSOLE_PACKAGES, cfg))}"),
        ), rationale=(
            "The console toolbox. Sound is explicit (pipewire, wireplumber,"
            " pipewire-pulse) instead of left to transitive dependencies."
        )),
    ]
    if cfg.devel:
        steps.append(
            Step("Installing console development packages (long step)", (
                f"retry pacman -Sy --needed --noconfirm \\\n    {_wrapped(CONSOLE_DEVEL_PACKAGES)}",
            ), rationale=(
                "Requested with --devel: compilers and SDKs, language servers,"
                " containers, CI/CD, cloud/IaC, VM host tooling, reverse"
                " engineering and security tooling on top of the console toolbox."
            )),
        )
        steps.append(
            Step("Enabling the docker service", (
                "systemctl enable docker.service",
            ), rationale=(
                "Requested with --devel: docker ships its unit without a preset"
                " and nothing evaluates presets during pacstrap, so the daemon"
                " would otherwise never start at boot. docker.socket stays off —"
                " the service creates the socket itself, so socket activation"
                " would be redundant."
            )),
        )
    if cfg.opencode and not cfg.devel:
        # opencode sits in CONSOLE_DEVEL_PACKAGES; without this step
        # --opencode would still create the user unit in stage two, whose
        # ExecStart then dies with status 203/EXEC (no binary).
        steps.append(
            Step("Installing opencode (long step)", (
                "retry pacman -Sy --needed --noconfirm opencode",
            ), rationale=(
                "Requested with --opencode: the stage-two user service needs"
                " the /usr/bin/opencode binary, which otherwise only ships"
                " with --devel."
            )),
        )
    if cfg.opencode or cfg.zcode:
        steps.append(
            Step("Installing nginx for the TLS front (long step)", (
                "retry pacman -S --needed --noconfirm nginx openssl"
                " ca-certificates-utils",
            ), rationale=(
                "The opencode and zcode web UIs are served over HTTPS on the"
                " LAN: a local CA signs a certificate for this host, and nginx"
                " terminates TLS and upgrades WebSockets. The backends bind"
                " loopback only; openssl generates the CA and leaf, and"
                " ca-certificates-utils provides update-ca-trust for the"
                " system trust store."
            )),
        )
    if cfg.graphical:
        steps.extend([
            Step("Installing Xlibre X server (long step)", (
                "retry pacman -S --needed --noconfirm \\\n" + f"    {_wrapped(XLIBRE_PACKAGES)}",
            ), rationale=(
                "Installed before the sonic packages: xlibre-xserver Provides:"
                " xorg-server, and sonic-login-manager Requires: xorg-server — with the"
                " server installed first that dependency resolves to the xlibre build"
                " instead of pulling in the conflicting stock xorg-server."
            )),
            Step("Installing Sonic DE base (long step)", (
                "retry pacman -S --needed --noconfirm \\\n" + f"    {_wrapped(SONICDE_PACKAGES)}",
            ), rationale=(
                "Installed before the graphical list: the sonic packages conflict with"
                " (and provide) the stock KDE/Plasma ones, so later dependencies resolve"
                " to the sonic replacements."
            )),
            Step("Installing graphical packages (long step)", (
                ("retry pacman -S --needed --noconfirm \\\n"
                 f"    {_wrapped(_select_graphical_packages(GRAPHICAL_PACKAGES, cfg))}"),
            ), rationale=(
                "open-vm-tools is kept only on VMware targets; elsewhere it is dead"
                " weight."
            )),
        ])
        if cfg.devel:
            steps.append(
                Step("Installing graphical development packages (long step)", (
                    f"retry pacman -S --needed --noconfirm \\\n    {_wrapped(GRAPHICAL_DEVEL_PACKAGES)}",
                ), rationale=(
                    "Requested with --devel: VM management, graphics debugging and"
                    " benchmarks, 3D content creation, Vulkan development on top of"
                    " the graphical set."
                )),
            )
        steps.extend([
            Step("Enabling sonic-login-manager display manager", (
                "systemctl enable soniclogin",
            )),
            Step(f"Enabling sonic-login-manager autologin for {cfg.username}", (
                "mkdir -p /etc/soniclogin.conf.d",
                # || true: find exits 1 when one of the two directories is missing
                # (the current sonicde set ships no Wayland session file), and
                # pipefail + set -e would abort before the empty check below.
                ("session=$(find /usr/share/xsessions /usr/share/wayland-sessions"
                 " -maxdepth 1 -name '*.desktop' 2>/dev/null | sort | head -n 1"
                 " || true)"),
                "if [ -z \"$session\" ]; then",
                "    echo 'no session desktop files found' >&2",
                "    exit 1",
                "fi",
                "session_name=$(basename \"$session\")",
                (f"printf '%s\\n' '[Autologin]' 'User={cfg.username}'"
                 " \"Session=$session_name\""
                 " > /etc/soniclogin.conf.d/10-archinstaller.conf"),
            ), rationale=(
                "soniclogin refuses to autologin without a Session= entry; the session"
                " is auto-detected from the installed .desktop files. The find carries"
                " || true because the current session set is X11-only: find exits 1 on"
                " the missing wayland directory and set -e would abort before the empty"
                " check."
            )),
        ])
    steps.extend([
        Step(f"Creating user {cfg.username}", (
            f"useradd -m --groups {_user_groups(cfg)} {user}",
            f"printf '%s:%s\\n' {user} {_sh(cfg.user_password)} | chpasswd",
        )),
        Step(f"Granting passwordless sudo to {cfg.username}", (
            f"printf '%s\\n' '{cfg.username} ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/20-archinstaller",
            "chmod 440 /etc/sudoers.d/20-archinstaller",
            f"install -d -m 700 -o {user} -g {user} {home}/.ssh",
            f"printf '%s\\n' {_sh(cfg.public_key)} > {home}/.ssh/authorized_keys",
            f"chmod 600 {home}/.ssh/authorized_keys",
            f"chown {user}:{user} {home}/.ssh/authorized_keys",
        ), rationale=(
            "The created user gets passwordless sudo and the provided public key for"
            " initial access. Root-owned files in a user's home make sshd (StrictModes)"
            " refuse them, hence the explicit chown."
        )),
    ])
    if cfg.graphical:
        steps.extend(_graphical_config_steps(cfg))
    steps.extend([
        Step("Disabling sshd password authentication", (
            "mkdir -p /etc/ssh/sshd_config.d",
            ("printf '%s\\n' 'PasswordAuthentication no' 'KbdInteractiveAuthentication no'"
             " > /etc/ssh/sshd_config.d/10-archinstaller.conf"),
        ), rationale=(
            "Landed after the user and its authorized_keys exist, so post-reboot access"
            " is public-key only."
        )),
        Step("Enabling network services", (
            "systemctl disable systemd-networkd",
            "systemctl enable systemd-resolved",
            "systemctl enable NetworkManager",
            *(["systemctl enable qemu-guest-agent"] if cfg.virt in ("kvm", "qemu") else []),
            *(["systemctl enable vboxservice"] if cfg.virt == "oracle" else []),
        ), rationale=(
            "NetworkManager and systemd-resolved replace the ISO's network stack;"
            " without vboxservice the host never sends video-mode hints and"
            " VBoxClient blanks the screen on VirtualBox."
        )),
        *([
            Step("Enabling weekly batch TRIM (fstrim.timer)", (
                "systemctl enable fstrim.timer",
            ), rationale=(
                "Low wear and no per-delete latency on real SSDs; on VM disks it still"
                " unmaps free space (compacting the drive image) on top of the"
                " continuous root discard."
            )),
        ] if cfg.discard else []),
        *([
            Step("Tuning guest memory pressure (small page cache)", (
                "printf '%s\\n' 'vm.watermark_scale_factor = 500'"
                " 'vm.vfs_cache_pressure = 20'"
                " > /etc/sysctl.d/90-small-cache.conf",
            ), rationale=(
                "The VM boots with its full RAM (current = max) and the virtio balloon"
                " returns pages to the host only when the guest notices pressure:"
                " freePageReporting hands back free-page hints and autodeflate inflates"
                " the balloon under host pressure. watermark_scale_factor = 500 wakes"
                " kswapd at 5% free memory (0.1% default) and the lowered"
                " vfs_cache_pressure makes reclaim target the page cache rather than"
                " the dentry/inode caches, keeping memory the hypervisor could reuse."
                " (The pagecache-limit sysctls are SUSE out-of-tree, not mainline.)"
            )),
        ] if cfg.virt != "none" else []),
        *([
            Step("Working around the frozen VirtualBox HDA DMA position reporting", (
                ("printf '%s\\n' 'options snd-hda-intel position_fix=1'"
                 " > /etc/modprobe.d/90-archinstaller-vbox-audio.conf"),
            ), rationale=(
                "VirtualBox's emulated HDA advertises a DMA position buffer that never"
                " advances: the guest reads hw_ptr stuck at 0, the audio graph stalls on"
                " the first playback and the emulated controller keeps looping whatever"
                " sits in the ALSA ring buffer — a short fragment repeats indefinitely."
                " position_fix=1 reads the LPIB register instead, which the emulation"
                " keeps accurate."
            )),
        ] if cfg.virt == "oracle" else []),
        *([
            Step("Pinning the host-only network address", (
                _heredoc("cat > /etc/NetworkManager/system-connections/hostonly.nmconnection <<'HOSTONLY'",
                         "[connection]",
                         "id=hostonly",
                         "type=ethernet",
                         "[ethernet]",
                         f"mac-address={_mac_colons(cfg.hostonly_mac)}",
                         "[ipv4]",
                         "method=manual",
                         f"address1={cfg.hostonly_address}",
                         "[ipv6]",
                         "method=disabled",
                         "HOSTONLY"),
                "chmod 600 /etc/NetworkManager/system-connections/hostonly.nmconnection",
            ), rationale=(
                "The host-only NIC is the fast host<->guest path (SSH transport, local"
                " mirror). Its address is pinned statically, keyed by MAC: VirtualBox's"
                " host-only DHCP server matches per-MAC fixed-address configs against"
                " the DHCP client-id option, which NetworkManager sends, so a"
                " server-side binding alone is not honored. The profile hands out no"
                " gateway or DNS — both stay on the NAT NIC, keeping roaming behaviour"
                " unchanged."
            )),
        ] if cfg.virt == "oracle" and cfg.hostonly_mac else []),
        Step("Installing the DNS fallback NetworkManager dispatcher", (
            _heredoc("cat > /etc/NetworkManager/dispatcher.d/90-archinstaller-dns-fallback <<'DNS_HOOK'",
                     *_DNS_FALLBACK_HOOK, "DNS_HOOK"),
            "chmod 755 /etc/NetworkManager/dispatcher.d/90-archinstaller-dns-fallback",
        ), rationale=(
            "Probes the connection's DHCP DNS servers on every network event and uses"
            " them only while at least one answers, so router DNS, search domains and"
            " split-DNS all apply; when none answers, DHCP DNS is ignored so"
            " systemd-resolved's fallback resolvers take over. Self-reverting on the"
            " next event after the network heals."
        )),
        Step("Installing and enabling firewalld", (
            "retry pacman -S --needed --noconfirm firewalld",
            "systemctl enable firewalld",
        )),
        *([
            Step("Enabling network time synchronization", (
                ("printf '%s\\n' '[Time]'"
                 " 'NTP=0.arch.pool.ntp.org 1.arch.pool.ntp.org'"
                 " '2.arch.pool.ntp.org 3.arch.pool.ntp.org'"
                 " > /etc/systemd/timesyncd.conf"),
                "systemctl enable systemd-timesyncd.service",
            ), rationale=(
                "Nothing on a pacstrap install keeps the clock on time:"
                " pacstrap never evaluates systemd presets, so"
                " systemd-timesyncd ships disabled, and Arch's compiled-in"
                " fallback server list would stay invisible config. The server"
                " list is therefore written out explicitly. The daemon steps"
                " the clock to true UTC and recovers it after long host"
                " hibernations; on kvm/qemu the kvm-clock guest clock follows"
                " the hypervisor host and NTP disciplines it to true time on"
                " top. VirtualBox targets are excluded: the enabled VBoxService"
                " periodically syncs the guest clock to the host itself"
                " (hard-set beyond a 20-minute drift), and NTP would fight it."
            )),
        ] if cfg.virt != "oracle" else []),
    ])
    return [dataclasses.replace(step, context=CHROOT) for step in steps]


def _graphical_config_steps(cfg: InstallConfig) -> list[Step]:
    user = _sh(cfg.username)
    home = f"/home/{cfg.username}"
    return [
        Step("Making the ACPI power button shut down", (
            # PowerDevil takes a block inhibitor on handle-power-key, so
            # logind's default (poweroff) never fires; the non-mobile default
            # action is the logout dialog, which stalls host-side
            # `VBoxManage controlvm acpipowerbutton` on an autologin desktop.
            # 8 = PowerDevil PowerButtonAction::Shutdown.
            # mkdir: this is the first ~/.config writer and the directory does
            # not exist after useradd -m (no skel entry; XDG dirs appear at
            # first session start only).
            f"mkdir -p {home}/.config",
            (f"printf '%s\\n' '[AC][HandleButtonLid]' 'powerButtonAction=8'"
             " '[Battery][HandleButtonLid]' 'powerButtonAction=8'"
             " '[LowBattery][HandleButtonLid]' 'powerButtonAction=8'"
             f" > {home}/.config/powerdevilrc"),
        ), rationale=(
            "Seeds PowerDevil's Shutdown action (8) for stacks where its button"
            " delivery works (e.g. Wayland); logind's inhibitor would otherwise leave"
            " the button on the logout-dialog default."
        )),
        Step("Disabling the baloo file indexer", (
            f"mkdir -p {home}/.config/systemd/user",
            (f"printf '%s\\n' '[Basic Settings]' 'Indexing-Enabled=false'"
             f" > {home}/.config/baloofilerc"),
            # the chroot has no user manager, so `systemctl --user mask` cannot
            # run; the /dev/null symlink is the exact mask it would create.
            f"ln -s /dev/null {home}/.config/systemd/user/kde-baloo.service",
        ), rationale=(
            "Baloo re-indexes every file churn: a CPU/IO-heavy daemon whose search"
            " results these installs do not use. The write is the flag `balooctl6"
            " disable` persists (its daemon-stop half needs a session bus, absent in"
            " the chroot — nothing runs yet anyway); the /dev/null symlink is the"
            " mask `systemctl --user mask` creates, so kde-baloo.service can never"
            " start — not from session autostart, not by dbus activation."
        )),
        *([
            Step("Handing ACPI power buttons to logind (VM target)", (
                f"mkdir -p {home}/.config/systemd/user",
                f"ln -s /dev/null {home}/.config/systemd/user/plasma-powerdevil.service",
            ), rationale=(
                "On X11 sessions PowerDevil's button delivery is dead (its"
                " kglobalaccel grabs never fire a configured action) while its logind"
                " inhibitor blocks the default poweroff: the button becomes a no-op."
                " VMs have no battery or backlight, so the daemon is masked and logind's"
                " HandlePowerKey=poweroff shuts the machine down."
            )),
            Step("Disabling screen locking (VM target)", (
                (f"printf '%s\\n' '[Daemon]' 'Autolock=false' 'LockOnResume=false'"
                 f" > {home}/.config/kscreenlockerrc"),
                # none,none is how kglobalaccel stores a user-cleared shortcut;
                # a missing entry would re-apply the built-in Meta+L default.
                ("printf '%s\\n' '[ksmserver]' 'Lock Session=none,none,Lock Session'"
                 f" > {home}/.config/kglobalshortcutsrc"),
            ), rationale=(
                "Meta+L muscle memory aimed at the host OS locks the VM desktop"
                " instead, and autolock or lock-on-resume can freeze unattended test"
                " runs behind a password prompt. Autolock and lock-on-resume are off"
                " and the Lock Session shortcut is cleared; physical targets keep"
                " normal locking."
            )),
        ] if cfg.virt != "none" else []),
        *([
            Step("Enabling the SPICE agent daemon (kvm/qemu target)", (
                "systemctl add-wants sockets.target spice-vdagentd.socket",
            ), rationale=(
                "spice-vdagentd.socket has no [Install] section, so nothing enables"
                " or starts it: the session agent then skips itself (its"
                " ConditionPathExists waits for the daemon's socket) and the guest"
                " loses clipboard sharing and console-resize resolution following."
                " add-wants creates the symlink `systemctl enable` refuses to; the"
                " daemon itself activates on the first session-agent connection."
                " Needs the domain's com.redhat.spice.0 spicevmc channel, which the"
                " provisioning adds."
            )),
        ] if cfg.virt in ("kvm", "qemu") else []),
        Step(None, (
            f"chown -R {user}:{user} {home}/.config",
        ), spaced=False),
    ]


def post_boot_steps(username: str, hostname: str, timezone: str,
                    opencode: bool, opencode_password: str | None,
                    zcode: bool = False, zcode_token: str | None = None,
                    zcode_desktop: bool = False,
                    include_dns: bool = True) -> list[Step]:
    """Stage two: applied to the installed system over SSH after first boot.

    Steps run as the created user; `root` steps go through passwordless sudo.
    zcode_desktop mirrors --graphical: it builds/installs zcode-desktop and
    pulls in ruby/fpm for electron-builder's pacman target.
    include_dns=False drops the manual DNS-repair step (the cli probes and
    kicks the dispatcher hook itself at the right position).
    """
    steps = [
        Step("Pointing /etc/resolv.conf at systemd-resolved's stub", (
            "ln -sf ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf",
        ), context=POST_BOOT, root=True),
        *([
            Step("Restoring DNS resolution if it is broken", (
                (f"timeout 15 getent hosts archlinux.org >/dev/null ||"
                 f" sudo {DNS_FALLBACK_WORKER}"),
            ), rationale=(
                "The installed dispatcher hook does this automatically on every network"
                " event; this is the same kick, for when resolution is broken right now."
            ), context=POST_BOOT, root=False),
        ] if include_dns else []),
        Step(f"Setting the timezone to {timezone}", (
            f"timedatectl set-timezone {_sh(timezone)}",
        ), context=POST_BOOT, root=True),
        Step(f"Generating an SSH keypair for {username}", (
            ("test -f $HOME/.ssh/id_ed25519.pub || ssh-keygen -q -t ed25519 -N ''"
             f" -f $HOME/.ssh/id_ed25519 -C {_sh(f'{username}@{hostname}')}"),
        ), rationale=(
            "First keypair for the created user (ed25519, empty passphrase); the key"
            " passed to the installer was only for initial access."
        ), context=POST_BOOT),
    ]
    if opencode or zcode:
        steps.append(
            Step(f"Letting {username}'s services run without a login session", (
                f"loginctl enable-linger {_sh(username)}",
            ), rationale=(
                "The user manager — and with it the opencode/zcode units — runs"
                " from boot, without an active login session."
            ), context=POST_BOOT, root=True),
        )
    if opencode:
        assert opencode_password is not None
        steps.extend([
            Step("Installing the opencode user service", (
                "mkdir -p ~/.config/systemd/user",
                _heredoc(f"cat > {OPENCODE_UNIT_PATH} <<'UNIT'",
                         *opencode_unit(opencode_password).splitlines(), "UNIT"),
                f"chmod 644 $HOME/{OPENCODE_UNIT_PATH}",
                "systemctl --user daemon-reload",
                "systemctl --user enable opencode.service",
                "systemctl --user start --no-block opencode.service",
            ), rationale=(
                "opencode v2 protects the server with HTTP basic auth; without"
                " OPENCODE_SERVER_PASSWORD it would generate a random password into the"
                " journal on every start. The basic-auth username is hardcoded to"
                " 'opencode' (as of 2.0.18). The backend listens on loopback; the"
                " nginx TLS front exposes it on the LAN. The start is queued with"
                " --no-block because a blocking start can hold the SSH channel open;"
                " verify with `systemctl --user is-active opencode.service`."
            ), context=POST_BOOT, id="opencode-service"),
        ])
    if zcode:
        assert zcode_token is not None
        update_service, update_timer = zcode_update_units(zcode_desktop)
        desktop_pkgs = "zcode zcode-desktop" if zcode_desktop else "zcode"
        build_deps = ("base-devel git python"
                      + (" ruby ruby-rubygems libxcrypt-compat"
                         " ttf-opensans noto-fonts" if zcode_desktop else ""))
        steps.extend([
            Step("Unpacking the zcode-build scripts", (
                f"mkdir -p ~/{ZCODE_BUILD_HOME}",
                (f"base64 -d /home/{username}/zcode-build.tar.b64"
                 f" | tar -xzf - -C ~/{ZCODE_BUILD_HOME}"),
                f"rm /home/{username}/zcode-build.tar.b64",
            ), rationale=(
                "The build scripts travel as one tarball uploaded by archinstaller"
                " (the zcode_build package-data tree). When replaying this"
                " workbook manually, copy that directory from the archinstaller"
                " source to ~/zcode-build instead."
            ), context=POST_BOOT),
            Step("Preparing the zcode repository location and build dependencies", (
                # a stale [zcode] section (a resumed run after the repo was
                # registered but not yet populated) would break every
                # pacman -Sy below; it is re-registered after the first build
                "sed -i '/^\\[zcode\\]$/,+2d' /etc/pacman.conf",
                f"install -d -o {username} -g {username} {ZCODE_REPO_DIR}",
                # a valid EMPTY repo db keeps pacman -Sy working even while
                # the first build has not published anything yet (pacman's
                # download sandbox reads the repo as the 'alpm' user, hence
                # the world-readable location outside the 0700 home)
                ("[ -f %s/zcode.db.tar.gz ] ||"
                 " tar -czf %s/zcode.db.tar.gz -T /dev/null"
                 % (ZCODE_REPO_DIR, ZCODE_REPO_DIR)),
                f"chown {username}:{username} {ZCODE_REPO_DIR}/zcode.db.tar.gz",
                f"ln -sf zcode.db.tar.gz {ZCODE_REPO_DIR}/zcode.db",
                f"pacman -Sy --needed --noconfirm {build_deps}",
            ), rationale=(
                "The zcode packages are built on this machine from upstream"
                " (telemetry stripped): makepkg/base-devel for packaging, python"
                " for the strip script, and ruby with libxcrypt-compat for fpm"
                " (electron-builder's pacman target; its bundled fpm ruby needs"
                " libcrypt.so.1, which modern Arch only ships in -compat) on"
                " graphical installs. ttf-opensans and noto-fonts cover the"
                " desktop UI's font families locally, so it renders offline"
                " (remote font fetching is stripped). The packages are"
                " published into a world-readable local repository — pacman's"
                " download sandbox (DownloadUser=alpm) fetches file://"
                " repositories as the unprivileged alpm user and cannot read"
                " inside the 0700 home."
            ), context=POST_BOOT, root=True),
                    Step("Building zcode from upstream (long step, first run ~20 min)", (
                (f"cd ~/{ZCODE_BUILD_HOME} && ZCODE_OUT={ZCODE_REPO_DIR}"
                 f" ZCODE_DESKTOP={int(zcode_desktop)} ./build.sh"),
            ), rationale=(
                "Checks out the latest tagged release of zai-org/ZCode, strips"
                " the telemetry surface (assert-anchored; a drifted upstream"
                " fails the run instead of shipping telemetry), builds the"
                " packages and publishes them into the local pacman"
                " repository. The persistent cache/ next to the scripts keeps"
                " re-runs incremental, and the build early-exits while the"
                " latest tag, the strip scripts and the desktop flag are all"
                " already built."
            ), context=POST_BOOT, id="zcode-build",
                timeout=ZCODE_BUILD_TIMEOUT),
            Step("Registering the local zcode repository and installing zcode", (
                _heredoc("sh -c \"cat >> /etc/pacman.conf\" <<'ZCODE'\n"
                         "\n"
                         "[zcode]\n"
                         "SigLevel = Never\n"
                         f"Server = file://{ZCODE_REPO_DIR}",
                         "ZCODE"),
                f"pacman -Sy --needed --noconfirm {desktop_pkgs}",
            ), rationale=(
                "The repository the previous step published is local-only"
                " (file:// server), so no signature checking applies — the"
                " packages never leave this machine. From here on, plain"
                " `pacman -Syu` upgrades zcode like any other package."
            ), context=POST_BOOT, root=True),
            Step("Installing the nightly zcode rebuild timer", (
                "mkdir -p ~/.config/systemd/user",
                _heredoc("cat > ~/.config/systemd/user/zcode-update.service <<'UNIT'",
                         *update_service.splitlines(), "UNIT"),
                _heredoc("cat > ~/.config/systemd/user/zcode-update.timer <<'UNIT'",
                         *update_timer.splitlines(), "UNIT"),
                "systemctl --user daemon-reload",
                "systemctl --user enable --now zcode-update.timer",
            ), rationale=(
                "Rebuilds zcode nightly (03:17, catch-up after powered-off"
                " nights) into the same local repository, so upstream updates"
                " arrive through regular pacman -Syu runs. Logs: journalctl"
                " --user -u zcode-update.service."
            ), context=POST_BOOT, id="zcode-update"),
            Step("Installing the zcode-web user service", (
                "mkdir -p ~/.config/systemd/user ~/.zcode/v2",
                # headless: no Secret Service, so zcode's credential store
                # needs this file; never regenerate — it encrypts stored
                # credentials
                ("[ -f ~/.zcode/v2/credential-secret ] ||"
                 " { head -c 48 /dev/urandom | base64"
                 " > ~/.zcode/v2/credential-secret;"
                 " chmod 600 ~/.zcode/v2/credential-secret; }"),
                _heredoc(f"cat > {ZCODE_UNIT_PATH} <<'UNIT'",
                         *zcode_web_unit(zcode_token).splitlines(), "UNIT"),
                f"chmod 644 $HOME/{ZCODE_UNIT_PATH}",
                "systemctl --user daemon-reload",
                "systemctl --user enable zcode-web.service",
                "systemctl --user start --no-block zcode-web.service",
            ), rationale=(
                "zcode --web serves the browser workspace from the installed"
                " package; the backend listens on loopback and the nginx TLS"
                " front exposes it on the LAN. The token is still passed via"
                " --token and is equivalent to agent-level access, so the unit"
                " file is the secret here. Headless systems have no OS"
                " credential store, so the unit points zcode at a generated"
                " secret file (regenerating it would lose stored credentials)."
                " The start is queued with --no-block because a blocking start"
                " can hold the SSH channel open; verify with"
                " `systemctl --user is-active zcode-web.service`."
            ), context=POST_BOOT, id="zcode-service"),
        ])
    if opencode or zcode:
        tls_ports = ((ZCODE_TLS_PORT,) if zcode else ()) + \
                    ((OPENCODE_TLS_PORT,) if opencode else ())
        steps.extend([
            Step("Preparing the local TLS CA and nginx configuration", (
                "rm -rf $HOME/archinstaller-tls",
                "install -d -m 700 $HOME/archinstaller-tls",
                _heredoc("cat > $HOME/archinstaller-tls/ca.sh <<'TLS'",
                         *shell_lines("tls-ca.sh"), "TLS"),
                _heredoc("cat > $HOME/archinstaller-tls/nginx.conf <<'NGINX'",
                         *nginx_tls_conf(opencode, zcode).splitlines(), "NGINX"),
            ), rationale=(
                "The local CA and the nginx reverse-proxy configuration are"
                " generated for this host: the server certificate carries the"
                " hostname and every global IPv4 address as SANs, so the same"
                " URL works from the LAN and from localhost. The files are"
                " staged in the user's home and installed root-owned by the"
                " next step."
            ), context=POST_BOOT),
            Step("Creating the local TLS CA and enabling the nginx TLS front", (
                "bash $HOME/archinstaller-tls/ca.sh",
                f"install -Dm644 $HOME/archinstaller-tls/nginx.conf {TLS_NGINX_CONF}",
                "rm -rf $HOME/archinstaller-tls",
                # Arch's stock nginx.conf ships no conf.d include (only
                # modules.d at the main context); add one inside http
                # before the existing server block and assert it landed.
                # One sed, not `grep ... || sed ...`: the step runner
                # prefixes only the first command with sudo, so a shell
                # fallback after `||` would run unprivileged. Dropping the
                # line first (if present) keeps re-runs idempotent.
                ("sed -i"
                 " -e '/^[[:space:]]*include[[:space:]]*\\/etc\\/nginx\\/conf\\.d\\/\\*\\.conf;$/d'"
                 " -e '/^[[:space:]]*include[[:space:]]*mime\\.types;$/a\\"
                 "    include /etc/nginx/conf.d/*.conf;'"
                 " /etc/nginx/nginx.conf"),
                "grep -qF 'include /etc/nginx/conf.d/*.conf;' /etc/nginx/nginx.conf",
                "nginx -t",
                "nginx -T | grep -q archinstaller-tls.conf",
                "systemctl enable nginx.service",
                "systemctl restart nginx.service",
            ), rationale=(
                "Creates the CA (kept across step re-runs; the leaf is reissued"
                " with the current SANs), trusts the CA system-wide, installs the"
                " nginx server blocks for the enabled services and restarts"
                " nginx. WebSocket upgrades and long-lived SSE streams are"
                " forwarded to the loopback backends; TLS ends here, so the"
                " browsers get a secure context (crypto.subtle, clipboard,"
                " service workers)."
            ), context=POST_BOOT, root=True),
            Step("Opening the TLS ports in firewalld", tuple(
                [f"firewall-cmd --permanent --add-port={port}/tcp"
                 for port in tls_ports] + ["firewall-cmd --reload"]
            ), rationale=(
                "Only the nginx TLS ports are reachable from the LAN; the"
                " opencode/zcode backends listen on loopback."
            ), context=POST_BOOT, root=True),
        ])
    return steps


def _heredoc(start: str, *lines: str) -> str:
    return "\n".join((start, *lines))


def _mac_colons(mac: str) -> str:
    """080027AB4315 -> 08:00:27:AB:43:15 (NetworkManager's MAC spelling).

    Workbook renderings carry a {{HOSTONLY_MAC}} placeholder instead of a
    real MAC; anything that is not a bare 12-hex-digit address passes
    through untouched.
    """
    if re.fullmatch(r"[0-9A-Fa-f]{12}", mac) is None:
        return mac
    return ":".join(mac[index:index + 2] for index in range(0, len(mac), 2)).upper()


def _mirrorlist_line(cfg: InstallConfig) -> str:
    return f"Server = {cfg.local_mirror}/$repo/os/$arch"


def _extra_repo_servers(cfg: InstallConfig) -> tuple[str, str]:
    """Server lines for the [xlibre-stable] and [sonicde] pacman sections.

    With a local cache mirror both point at the mirror's own repo segments,
    which carry the upstream repo names (xlibre, sonicde) — pacman requests
    the database named after the section (xlibre-stable), so the sections
    cannot reuse the mirrorlist's $repo template here.
    """
    if cfg.local_mirror is None:
        return ("Server = https://packages.xlibre.net/arch/stable/$arch",
                "Server = https://sonicde-arch.github.io/$arch")
    return (f"Server = {cfg.local_mirror}/xlibre/os/$arch",
            f"Server = {cfg.local_mirror}/sonicde/os/$arch")


def _select_guest_utils(packages: str, cfg: InstallConfig) -> str:
    # Hypervisor guest agents: virtualbox-guest-utils and -nox conflict, so
    # exactly one variant must be requested on VirtualBox targets (the full
    # build with X11/Wayland integration for graphical installs, the headless
    # nox build otherwise); on any other target both are dead weight and are
    # dropped.
    if cfg.virt == "oracle":
        if cfg.graphical:
            return packages.replace("virtualbox-guest-utils-nox", "virtualbox-guest-utils")
        return packages
    return " ".join(t for t in packages.split()
                    if not t.startswith("virtualbox-guest-utils"))


def _select_graphical_packages(packages: str, cfg: InstallConfig) -> str:
    # open-vm-tools is VMware-specific; on any other target it is dead weight.
    if cfg.virt == "vmware":
        return packages
    return " ".join(t for t in packages.split() if t != "open-vm-tools")


def _user_groups(cfg: InstallConfig) -> str:
    return USER_GROUPS + (",docker" if cfg.devel else "")


def _swap_fstab_line(cfg: InstallConfig) -> str:
    # discard makes swapon trim unused swap blocks (a full trim at every
    # swapon plus frees as pages are released), passing them on to the
    # backing SSD or hypervisor drive image.
    options = "defaults,discard" if cfg.discard else "defaults"
    return f"/swapfile none swap {options} 0 0"


def _wrapped(packages: str) -> str:
    return " \\\n    ".join(packages.split())


def _sh(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _sed_regex(locale: str) -> str:
    return locale.replace("\\", r"\\").replace(".", r"\.")
