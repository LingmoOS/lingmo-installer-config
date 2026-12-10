# SPDX-License-Identifier: GPL-3.0-or-later
"""Install GRUB for the immutable layout and generate the A/B boot menu.

grub-mkconfig probes "/" to build the default menu, which cannot work on an
overlay root.  The menu is therefore generated directly from the payload's
/etc/grub.d/10_lingmo_slots script, which only needs slots.env and grubenv.
"""

import os
import runpy
import shutil
import subprocess

import libcalamares

HELPER = "/usr/share/calamares/helpers/calamares-immutable-slots"


def _chroot(target, command):
    return subprocess.run(["chroot", target] + command, capture_output=True, text=True)


def _tail(result):
    return ((result.stderr or "") + (result.stdout or "")).strip()[-1200:]


def _install_grub(target, efi_mountpoint):
    command = [
        "grub-install",
        "--target=x86_64-efi",
        "--efi-directory=" + efi_mountpoint,
        "--bootloader-id=lingmo",
        "--force",
    ]
    result = _chroot(target, command)
    if result.returncode == 0:
        return None
    # NVRAM access is not always writable inside the live environment; the
    # BOOTX64.EFI fallback below still makes the disk bootable.
    result = _chroot(target, command + ["--no-nvram"])
    if result.returncode != 0:
        return _tail(result)
    return None


def _install_fallback(target, efi_mountpoint):
    try:
        with open("/sys/firmware/efi/fw_platform_size", "r", encoding="utf-8") as stream:
            bits = stream.read().strip()
    except OSError:
        bits = "64"
    if bits == "32":
        source_name, fallback_name = "grubia32.efi", "BOOTIA32.EFI"
    else:
        source_name, fallback_name = "grubx64.efi", "BOOTX64.EFI"

    efi_root = os.path.join(target, efi_mountpoint.lstrip("/"))
    source = os.path.join(efi_root, "EFI", "lingmo", source_name)
    if not os.path.isfile(source):
        return
    destination = os.path.join(efi_root, "EFI", "BOOT")
    os.makedirs(destination, exist_ok=True)
    shutil.copy2(source, os.path.join(destination, fallback_name))


def run():
    helper = runpy.run_path(HELPER)
    target = libcalamares.globalstorage.value("rootMountPoint")
    if not target:
        return ("目标系统未挂载", "rootMountPoint 为空")
    if libcalamares.globalstorage.value("firmwareType") != "efi":
        return ("仅支持 UEFI 安装", "不可变系统的引导条目需要 UEFI 固件。")

    efi_mountpoint = libcalamares.globalstorage.value("efiSystemPartition") or "/boot/efi"

    error = _install_grub(target, efi_mountpoint)
    if error:
        return ("GRUB 安装失败", error)

    _install_fallback(target, efi_mountpoint)

    os.makedirs(os.path.join(target, "boot", "grub"), exist_ok=True)
    result = _chroot(target, ["sh", "-c",
                              "/etc/grub.d/10_lingmo_slots > /boot/grub/grub.cfg"])
    if result.returncode != 0:
        return ("生成 GRUB 菜单失败", _tail(result))

    try:
        with open(os.path.join(target, "boot", "grub", "grub.cfg"),
                  "r", encoding="utf-8") as stream:
            menu = stream.read()
        with open(os.path.join(target, "boot", "lingmo", "slots.env"),
                  "r", encoding="utf-8") as stream:
            environment = stream.read()
        helper["validate_grub_cfg"](menu, "LINGMO_B_KERNEL=" in environment)
    except Exception as error:
        return ("GRUB 菜单校验失败", str(error))
    return None
