import re

from archinstaller.script import InstallConfig, build_install_script

KEY = ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDU0ZDDGMlGKUYbFQtKyODXXUequNtcQz+2UVe5Vr9A0"
       " nameless@example")


def make_cfg(**overrides):
    defaults = {
        "disk": "/dev/vda",
        "hostname": "arch-host-2026-09-06",
        "locale": "en_US.UTF-8",
        "swap_size": "16G",
        "username": "nameless",
        "root_password": "rootpw",
        "user_password": "userpw",
        "public_key": KEY,
        "graphical": False,
        "virt": "oracle",
        "discard": False,
    }
    defaults.update(overrides)
    return InstallConfig(**defaults)


def test_script_contains_configured_values():
    script = build_install_script(make_cfg())
    assert "sfdisk '/dev/vda'" in script
    assert "mkfs.fat -F 32 '/dev/vda1'" in script
    assert "mount --mkdir '/dev/vda2' /mnt/new-root" in script
    assert "printf '%s\\n' 'arch-host-2026-09-06' > /etc/hostname" in script
    assert "mkswap -U clear --size 16G --file /swapfile" in script


def test_script_partitions_nvme_disks_with_p_names():
    script = build_install_script(make_cfg(disk="/dev/nvme0n1"))
    assert "sfdisk '/dev/nvme0n1'" in script
    assert "mkfs.fat -F 32 '/dev/nvme0n1p1'" in script
    assert "mount --mkdir '/dev/nvme0n1p2' /mnt/new-root" in script
    assert "mount --mkdir '/dev/nvme0n1p1' /mnt/new-root/boot" in script


def test_grub_install_registers_entry_and_removable_fallback():
    script = build_install_script(make_cfg())
    entry = "grub-install --target=x86_64-efi --efi-directory=/boot --bootloader-id=GRUB"
    assert entry + "\n" + entry + " --removable" in script
    assert "useradd -m --groups video,scanner,optical,kvm,sys,wheel,uucp,games 'nameless'" in script
    assert f"printf '%s\\n' '{KEY}' > /home/nameless/.ssh/authorized_keys" in script


def test_docker_group_added_only_with_devel():
    # the docker group is created by the docker package, which the devel
    # list installs explicitly; useradd exits 6 on a missing group
    plain = build_install_script(make_cfg())
    assert "games,docker 'nameless'" not in plain
    devel = build_install_script(make_cfg(devel=True))
    assert ("useradd -m --groups video,scanner,optical,kvm,sys,wheel,uucp,games,"
            "docker 'nameless'") in devel


def test_docker_service_enabled_only_with_devel():
    # the docker package ships no preset and pacstrap never evaluates
    # presets, so without this enable the daemon never starts at boot
    plain = build_install_script(make_cfg())
    assert "systemctl enable docker.service" not in plain
    assert "systemctl enable docker.service" in build_install_script(make_cfg(devel=True))


def test_timesyncd_enabled_except_on_virtualbox_targets():
    # pacstrap never evaluates presets, so nothing else would sync the
    # clock; VirtualBox targets keep the VBoxService host sync as the
    # single clock authority
    for virt in ("none", "kvm", "qemu", "vmware", "microsoft"):
        script = build_install_script(make_cfg(virt=virt))
        assert "systemctl enable systemd-timesyncd.service" in script
        assert "0.arch.pool.ntp.org" in script
    for virt in ("oracle",):
        script = build_install_script(make_cfg(virt=virt))
        assert "systemctl enable systemd-timesyncd.service" not in script
        assert "timesyncd.conf" not in script


def test_script_shells_out_passwords():
    script = build_install_script(make_cfg(root_password="ro'ot", user_password="us;er"))
    assert "printf 'root:%s\\n' 'ro'\\''ot' | chpasswd" in script
    assert "printf '%s:%s\\n' 'nameless' 'us;er' | chpasswd" in script


def test_graphical_seeds_power_button_shutdown():
    script = build_install_script(make_cfg(graphical=True))
    assert ("printf '%s\\n' '[AC][HandleButtonLid]' 'powerButtonAction=8'"
            " '[Battery][HandleButtonLid]' 'powerButtonAction=8'"
            " '[LowBattery][HandleButtonLid]' 'powerButtonAction=8'"
            " > /home/nameless/.config/powerdevilrc") in script
    # the seed must land before the .config chown so the user owns it
    assert script.index("powerButtonAction=8") < script.index("chown -R 'nameless':'nameless' /home/nameless/.config")
    # the write needs the directory: nothing creates ~/.config before this
    # step (useradd -m ships an empty skel)
    assert script.index("mkdir -p /home/nameless/.config\n") < script.index("powerButtonAction=8")


def test_graphical_vm_targets_mask_powerdevil_for_logind_buttons():
    script = build_install_script(make_cfg(graphical=True))
    assert "ln -s /dev/null /home/nameless/.config/systemd/user/plasma-powerdevil.service" in script
    assert "chown -R 'nameless':'nameless' /home/nameless/.config" in script


def test_graphical_physical_targets_keep_powerdevil():
    script = build_install_script(make_cfg(graphical=True, virt="none"))
    assert "plasma-powerdevil.service" not in script
    assert "powerButtonAction=8" in script  # seed kept for Wayland delivery
    assert "mkdir -p /home/nameless/.config" in script  # no VM mkdir step exists


def test_graphical_targets_disable_baloo_indexing():
    for virt in ("oracle", "none"):
        script = build_install_script(make_cfg(graphical=True, virt=virt))
        assert ("printf '%s\\n' '[Basic Settings]' 'Indexing-Enabled=false'"
                " > /home/nameless/.config/baloofilerc") in script, virt
        assert ("ln -s /dev/null"
                " /home/nameless/.config/systemd/user/kde-baloo.service") in script, virt
        # the mask symlink needs the unit dir: on physical targets the VM-only
        # powerdevil step (its mkdir) does not run
        assert "mkdir -p /home/nameless/.config/systemd/user" in script, virt
        # the seeds must land before the .config chown so the user owns them
        assert script.index("baloofilerc") < script.index(
            "chown -R 'nameless':'nameless' /home/nameless/.config"), virt


def test_console_installs_keep_baloo_alone():
    script = build_install_script(make_cfg())
    assert "baloofilerc" not in script
    assert "kde-baloo" not in script


def test_graphical_vm_targets_disable_screen_locking():
    script = build_install_script(make_cfg(graphical=True))
    assert ("printf '%s\\n' '[Daemon]' 'Autolock=false' 'LockOnResume=false'"
            " > /home/nameless/.config/kscreenlockerrc") in script
    assert ("printf '%s\\n' '[ksmserver]' 'Lock Session=none,none,Lock Session'"
            " > /home/nameless/.config/kglobalshortcutsrc") in script
    # the seed must land before the .config chown so the user owns it
    assert script.index("kscreenlockerrc") < script.index(
        "chown -R 'nameless':'nameless' /home/nameless/.config")


def test_graphical_physical_targets_keep_screen_locking():
    script = build_install_script(make_cfg(graphical=True, virt="none"))
    assert "kscreenlockerrc" not in script
    assert "Lock Session" not in script


def test_graphical_kvm_targets_enable_the_spice_agentd_socket():
    script = build_install_script(make_cfg(graphical=True, virt="kvm"))
    assert "systemctl add-wants sockets.target spice-vdagentd.socket" in script


def test_graphical_kvm_targets_reserve_drm_card0_for_the_gpu():
    script = build_install_script(make_cfg(graphical=True, virt="qemu"))
    assert ("sed -i 's/^GRUB_CMDLINE_LINUX=.*/"
            "GRUB_CMDLINE_LINUX=\"initcall_blacklist=sysfb_init\"/'"
            " /etc/default/grub") in script
    # the cmdline must land before the grub.cfg generation that reads it
    assert script.index("initcall_blacklist=sysfb_init") < script.index(
        "grub-mkconfig -o /boot/grub/grub.cfg")


def test_spice_agentd_socket_only_enabled_on_spice_graphics():
    for virt in ("none", "oracle", "vmware", "microsoft"):
        script = build_install_script(make_cfg(graphical=True, virt=virt))
        assert "spice-vdagentd.socket" not in script, virt
        # the card0 reservation matters to the spice agent only
        assert "initcall_blacklist=sysfb_init" not in script, virt
    # console installs install no spice-vdagent at all
    script = build_install_script(make_cfg(graphical=False, virt="kvm"))
    assert "spice-vdagentd.socket" not in script
    assert "initcall_blacklist=sysfb_init" not in script


def test_dns_fallback_dispatcher_installed_in_base_system():
    script = build_install_script(make_cfg())
    assert ("cat > /etc/NetworkManager/dispatcher.d/90-archinstaller-dns-fallback"
            " <<'DNS_HOOK'") in script
    assert 'setsid "$0" "$iface" "$event" --worker' in script
    assert 'drill archlinux.org @"$s"' in script
    assert 'nmcli con modify "$conn" ipv4.ignore-auto-dns "$mode"' in script
    assert "chmod 755 /etc/NetworkManager/dispatcher.d/90-archinstaller-dns-fallback" in script
    # the hook body must be inside the chroot heredoc
    assert script.index("90-archinstaller-dns-fallback <<'DNS_HOOK'") < script.index("chmod 755") < script.rindex("CHROOT")


def test_console_only_seeds_no_power_button_profile():
    script = build_install_script(make_cfg())
    assert "powerButtonAction" not in script
    assert "plasma-powerdevil" not in script


def test_console_only_by_default():
    script = build_install_script(make_cfg())
    assert "systemctl enable soniclogin" not in script
    assert "pacman -Sy --needed --noconfirm" in script


def test_graphical_flag_installs_desktop():
    script = build_install_script(make_cfg(graphical=True))
    assert "systemctl enable soniclogin" in script
    assert "pacman -S --needed --noconfirm" in script
    assert "virtualbox-guest-utils" in script.split()
    assert "[Autologin]" in script
    assert "'User=nameless' \"Session=$session_name\"" in script


def test_soniclogin_autologin_session_is_detected_from_installed_sessions():
    script = build_install_script(make_cfg(graphical=True))
    assert "find /usr/share/xsessions /usr/share/wayland-sessions" in script
    assert 'session_name=$(basename "$session")' in script


def test_graphical_uses_full_virtualbox_guest_utils():
    script = build_install_script(make_cfg(graphical=True))
    tokens = script.split()
    assert "virtualbox-guest-utils" in tokens
    assert "virtualbox-guest-utils-nox" not in tokens


def test_console_only_uses_nox_virtualbox_guest_utils():
    script = build_install_script(make_cfg())
    tokens = script.split()
    assert "virtualbox-guest-utils-nox" in tokens
    assert "virtualbox-guest-utils" not in tokens


def test_non_virtualbox_targets_drop_virtualbox_guest_utils():
    for virt in ("none", "kvm", "qemu", "vmware", "microsoft", "parallels"):
        tokens = build_install_script(make_cfg(virt=virt, graphical=True)).split()
        assert not any(t.startswith("virtualbox-guest-utils") for t in tokens), virt


def test_qemu_guest_agent_enabled_only_for_kvm_targets():
    for virt in ("kvm", "qemu"):
        assert "systemctl enable qemu-guest-agent" in build_install_script(make_cfg(virt=virt))
    for virt in ("oracle", "none", "vmware", "microsoft"):
        assert "systemctl enable qemu-guest-agent" not in build_install_script(make_cfg(virt=virt))


def test_vboxservice_enabled_only_for_virtualbox_targets():
    assert "systemctl enable vboxservice" in build_install_script(make_cfg(virt="oracle"))
    for virt in ("none", "kvm", "qemu", "vmware", "microsoft", "parallels"):
        assert "systemctl enable vboxservice" not in build_install_script(make_cfg(virt=virt))


def test_discard_enables_fstrim_and_swap_discard():
    script = build_install_script(make_cfg(discard=True))
    assert "printf '%s\\n' '/swapfile none swap defaults,discard 0 0' >> /etc/fstab" in script
    assert "systemctl enable fstrim.timer" in script


def test_no_discard_keeps_plain_swap_line_and_skips_fstrim():
    script = build_install_script(make_cfg(discard=False))
    assert "printf '%s\\n' '/swapfile none swap defaults 0 0' >> /etc/fstab" in script
    assert "fstrim" not in script


def test_discard_mounts_root_continuously_only_on_vm_targets():
    for virt in ("none", "kvm", "qemu", "oracle", "vmware", "microsoft", "parallels"):
        script = build_install_script(make_cfg(discard=True, virt=virt))
        assert ("-o discard" in script) == (virt != "none"), virt
        if virt != "none":
            assert "mount --mkdir -o discard '/dev/vda2' /mnt/new-root" in script


def test_discard_off_keeps_plain_root_mount():
    script = build_install_script(make_cfg(discard=True, virt="none"))
    assert "mount --mkdir '/dev/vda2' /mnt/new-root" in script


def test_virtualbox_hda_position_fix_pinned_only_on_virtualbox_targets():
    script = build_install_script(make_cfg(virt="oracle"))
    assert "options snd-hda-intel position_fix=1" in script
    assert "> /etc/modprobe.d/90-archinstaller-vbox-audio.conf" in script
    for virt in ("none", "kvm", "qemu", "vmware", "microsoft", "parallels"):
        script = build_install_script(make_cfg(virt=virt))
        assert "position_fix" not in script, virt


def test_open_vm_tools_only_for_vmware_targets():
    assert "open-vm-tools" in build_install_script(make_cfg(virt="vmware", graphical=True)).split()
    for virt in ("oracle", "none", "kvm", "qemu", "microsoft"):
        tokens = build_install_script(make_cfg(virt=virt, graphical=True)).split()
        assert "open-vm-tools" not in tokens, virt


def test_graphical_installs_sonicde_stack_before_graphical_packages():
    # install order matters: xlibre-xserver Provides xorg-server and the sonic
    # packages conflict with the stock KDE/Plasma ones, so each stack must be
    # present before the next step's pacman run resolves against it
    script = build_install_script(make_cfg(graphical=True))
    assert script.index("Installing Xlibre X server") < script.index("Installing Sonic DE base")
    assert script.index("Installing Sonic DE base") < script.index("Installing graphical packages")


def test_devel_flag_selects_the_development_lists():
    plain = build_install_script(make_cfg())
    assert "Installing console development packages" not in plain
    assert "Installing graphical packages" not in plain

    devel = build_install_script(make_cfg(devel=True))
    assert "Installing console development packages" in devel
    assert "Installing graphical packages" not in devel
    assert "Installing graphical development packages" not in devel

    graphical = build_install_script(make_cfg(graphical=True))
    assert "Installing graphical packages" in graphical
    assert "Installing console development packages" not in graphical
    assert "Installing graphical development packages" not in graphical

    both = build_install_script(make_cfg(graphical=True, devel=True))
    for step in ("Installing console packages", "Installing console development packages",
                 "Installing graphical packages", "Installing graphical development packages"):
        assert step in both, step
    assert both.index("Installing console packages") < both.index(
        "Installing console development packages")
    assert both.index("Installing graphical packages") < both.index(
        "Installing graphical development packages")
    assert both.index("Installing graphical development packages") < both.index(
        "Enabling sonic-login-manager display manager")


def test_opencode_flag_installs_the_binary_without_devel():
    # opencode the package lives in the devel list; --opencode alone used to
    # create only the stage-two user unit, whose ExecStart then died with
    # status 203/EXEC (no /usr/bin/opencode on the system)
    plain = build_install_script(make_cfg(opencode=True, opencode_password="pw"))
    assert "Installing opencode" in plain
    assert "noconfirm opencode\n" in plain
    assert "Installing nginx for the TLS front" in plain
    assert "noconfirm nginx openssl ca-certificates-utils" in plain

    devel = build_install_script(make_cfg(devel=True, opencode=True,
                                          opencode_password="pw"))
    assert "Installing opencode" not in devel  # ships with the devel list
    assert "opencode" in devel  # CONSOLE_DEVEL_PACKAGES carries the binary
    assert "Installing nginx for the TLS front" in devel


def test_tls_front_packages_only_with_a_web_service():
    assert "Installing nginx for the TLS front" not in build_install_script(make_cfg())
    zcode = build_install_script(make_cfg(zcode=True, zcode_token="tok"))
    assert "Installing nginx for the TLS front" in zcode


def test_tls_ca_script_syntax_and_anchors():
    import subprocess
    from pathlib import Path

    script = Path(__file__).parents[1] / "archinstaller" / "shell" / "tls-ca.sh"
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    text = script.read_text(encoding="utf-8")
    assert "subjectAltName=%s" in text
    assert "/etc/ca-certificates/trust-source/anchors" in text
    assert "update-ca-trust" in text


def test_zcode_build_stages_stay_out_of_chroot():
    """zcode is built on the target post-boot; the chroot stays repo-free."""
    script = build_install_script(make_cfg(zcode=True, zcode_token="tok"))
    assert "[zcode]" not in script
    assert "zcode-repo.asc" not in script
    assert "pacman -Sy" in script  # the base install itself is untouched


def test_zcode_repo_absent_without_flag():
    script = build_install_script(make_cfg())
    assert "[zcode]" not in script
    assert "zcode-repo.asc" not in script


def test_install_script_releases_target_mounts_before_exit():
    # the script must exit with /mnt/new-root unmounted so the host-side
    # poweroff (clean or forced) never races a pending write
    script = build_install_script(make_cfg())
    cleanup = script.index("Releasing the target mounts and swap")
    assert "swapoff -a 2>/dev/null || true" in script[cleanup:]
    umount_at = script.index("umount -R /mnt/new-root 2>/dev/null || true",
                             cleanup)
    # the chroot heredoc closed before the cleanup step starts
    assert script.rindex("CHROOT\n", 0, umount_at) < cleanup


def test_no_soniclogin_autologin_without_graphical():
    script = build_install_script(make_cfg())
    assert "soniclogin.conf.d" not in script


def test_pacman_tuning_and_repos_present():
    script = build_install_script(make_cfg())
    assert "IgnorePkg = " in script
    assert "ParallelDownloads = 10" in script
    assert "sed -i 's/^#\\[multilib\\]/[multilib]/' /etc/pacman.conf" in script
    assert "sed -i '/^\\[multilib\\]$/,/^$/ s/^#Include/Include/' /etc/pacman.conf" in script
    assert "'s/^#Include/Include/'" not in script
    assert "[xlibre-stable]" in script
    assert "[sonicde]" in script
    assert "Server = https://packages.xlibre.net/arch/stable/$arch" in script
    assert "Server = https://sonicde-arch.github.io/$arch" in script
    assert "pacman-key --lsign-key B97F7C613F359424" in script
    assert "recv-keys" not in script
    assert "3B87898C73F11DF5" in script
    assert "retry pacman -Sy --needed --noconfirm" in script
    assert "retry curl -O https://xlibre-arch.github.io/xlibre-archlinux.asc" in script


def test_package_cache_prune_hook_active_before_first_package_install():
    script = build_install_script(make_cfg())
    write = ("cat > /etc/pacman.d/hooks/90-archinstaller-prune-cache.hook"
             " <<'PRUNE'")
    assert write in script
    assert ("Exec = /usr/bin/sh -c 'rm -rf -- /var/cache/pacman/pkg/download-*"
            " /var/cache/pacman/pkg/*.pkg.tar.*'") in script
    # active inside the chroot before the first package transaction, so the
    # install's own downloads are pruned as each step finishes
    assert script.index("mkdir -p /etc/pacman.d/hooks") < script.index(
        "retry pacman -Sy --needed --noconfirm")
    assert script.index(write) < script.rindex("CHROOT")


def test_no_mirrorlist_writes_without_local_mirror():
    script = build_install_script(make_cfg())
    assert "> /etc/pacman.d/mirrorlist" not in script


def test_local_mirror_is_the_sole_pacman_source():
    script = build_install_script(make_cfg(local_mirror="http://192.168.1.10:8282"))
    write = ("printf '%s\\n' 'Server = http://192.168.1.10:8282/$repo/os/$arch'"
             " > /etc/pacman.d/mirrorlist")
    assert script.count(write) == 2  # live environment + installed system
    # the live write lands before pacstrap, the chroot write after it
    assert script.index(write) < script.index("pacstrap")
    assert script.rindex(write) > script.index("pacstrap")
    assert "Server = https://packages.xlibre.net/arch/stable/$arch" not in script
    assert "Server = https://sonicde-arch.github.io/$arch" not in script
    # extra repos point at the mirror's own repo segments (upstream repo
    # names; the pacman section [xlibre-stable] cannot use the $repo template)
    assert "Server = http://192.168.1.10:8282/xlibre/os/$arch" in script
    assert "Server = http://192.168.1.10:8282/sonicde/os/$arch" in script


def test_locale_line_is_escaped_for_sed():
    script = build_install_script(make_cfg(locale="de_DE.UTF-8"))
    assert "s/^#de_DE\\.UTF-8 UTF-8$/de_DE.UTF-8 UTF-8/" in script
    assert "printf 'LANG=%s\\n' 'de_DE.UTF-8' > /etc/locale.conf" in script


def test_sudoers_and_services():
    script = build_install_script(make_cfg())
    assert "%wheel ALL=(ALL:ALL) ALL" in script
    assert "nameless ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/20-archinstaller" in script
    assert "systemctl enable systemd-resolved" in script
    assert "systemctl enable NetworkManager" in script
    assert "systemctl disable systemd-networkd" in script
    assert "systemctl enable sshd" in script


def test_ssh_password_auth_disabled_after_user_creation():
    script = build_install_script(make_cfg())
    assert "PasswordAuthentication no" in script
    assert "KbdInteractiveAuthentication no" in script
    assert script.index("authorized_keys") < script.index("PasswordAuthentication no")


def test_firewalld_installed_and_enabled_by_default():
    script = build_install_script(make_cfg())
    assert "retry pacman -S --needed --noconfirm firewalld" in script
    assert "systemctl enable firewalld" in script
    assert script.index("pacman -S --needed --noconfirm firewalld") < script.rindex("CHROOT")


def test_package_lists_hold_only_clean_package_tokens():
    # package_list joins raw .txt lines into the generated bash script, so a
    # stray shell character in any list silently breaks the whole install
    # (hit 2026-11-11: a trailing backtick after 'vint' aborted the devel
    # install with "unexpected EOF while looking for matching `'`")
    from archinstaller.steps import _PACKAGES_DIR
    for path in sorted(_PACKAGES_DIR.glob("*.txt")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            token = line.strip()
            if not token or token.startswith("#"):
                continue
            assert re.fullmatch(r"[A-Za-z0-9@][A-Za-z0-9@._+-]*", token), (
                f"{path.name}:{lineno}: not a clean package token: {line!r}")
