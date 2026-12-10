# SPDX-License-Identifier: GPL-3.0-or-later
"""Mount the immutable target layout before the remaining Calamares jobs run.

The installed system has no "/" partition: the read-only squashfs lives in a
GPT slot and becomes the overlay lower layer, while all writable state lives on
the /data partition.  This module replaces the stock partition "mount" module.
"""

import os
import runpy
import subprocess
import tempfile

import libcalamares

HELPER = "/usr/share/calamares/helpers/calamares-immutable-slots"


def _run(command):
    return subprocess.run(command, capture_output=True, text=True)


def _must(command):
    result = _run(command)
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise RuntimeError("命令失败：%s：%s" % (" ".join(command), message))
    return result


def _cleanup(paths):
    for path in reversed(paths):
        subprocess.run(["umount", "-R", "-l", path], capture_output=True)


def _mount_target(payload):
    helper = runpy.run_path(HELPER)
    partitions = libcalamares.globalstorage.value("partitions") or []
    efi_mountpoint = libcalamares.globalstorage.value("efiSystemPartition") or "/boot/efi"

    boot = helper["find_partition"](partitions, mountpoint="/boot")
    data = helper["find_partition"](partitions, label="data")
    efi = helper["find_partition"](partitions, mountpoint=efi_mountpoint)
    if boot is None or data is None:
        raise RuntimeError("安装布局缺少 /boot 或 data 分区")
    if efi is None:
        raise RuntimeError("UEFI 安装缺少 %s 分区" % efi_mountpoint)

    lower = tempfile.mkdtemp(prefix="lingmo-lower-")
    data_dir = tempfile.mkdtemp(prefix="lingmo-data-")
    overlay = tempfile.mkdtemp(prefix="lingmo-overlay-")
    target = tempfile.mkdtemp(prefix="calamares-root-")
    mounted = []

    try:
        _must([
            "mount", "-t", "squashfs", "-o", "loop,ro",
            os.path.join(str(payload), "rootfs.squashfs"), lower,
        ])
        mounted.append(lower)

        _must(["mount", "-t", data.get("fs") or "ext4", data["device"], data_dir])
        mounted.append(data_dir)

        # First installation: seed the persistent /var from the image skeleton.
        if not os.path.isdir(os.path.join(data_dir, "var", "lib", "dpkg")):
            os.makedirs(os.path.join(data_dir, "var"), exist_ok=True)
            _must([
                "cp", "-a",
                os.path.join(lower, "var") + "/.",
                os.path.join(data_dir, "var") + "/",
            ])
        for directory in ("overlay/upper", "overlay/work", "staging", "home", "var"):
            os.makedirs(os.path.join(data_dir, directory), exist_ok=True)

        upper = os.path.join(data_dir, "overlay", "upper")
        work = os.path.join(data_dir, "overlay", "work")
        _must([
            "mount", "-t", "overlay", "overlay",
            "-o", "lowerdir=%s,upperdir=%s,workdir=%s" % (lower, upper, work),
            overlay,
        ])
        _must(["mount", "--move", overlay, target])
        mounted.append(target)

        for directory in (
            "boot", "data", "var", "home", "proc", "sys", "dev", "dev/pts",
            "dev/shm", "run", "tmp", "etc", "root",
        ):
            os.makedirs(os.path.join(target, directory), exist_ok=True)

        _must(["mount", "-t", boot.get("fs") or "ext4", boot["device"],
               os.path.join(target, "boot")])
        efi_target = os.path.join(target, efi_mountpoint.lstrip("/"))
        os.makedirs(efi_target, exist_ok=True)
        _must(["mount", "-t", "vfat", efi["device"], efi_target])

        _must(["mount", "--bind", data_dir, os.path.join(target, "data")])
        _must(["mount", "--bind", os.path.join(data_dir, "var"),
               os.path.join(target, "var")])
        _must(["mount", "--bind", os.path.join(data_dir, "home"),
               os.path.join(target, "home")])

        _must(["mount", "-t", "proc", "proc", os.path.join(target, "proc")])
        _must(["mount", "--rbind", "/sys", os.path.join(target, "sys")])
        _must(["mount", "--make-rslave", os.path.join(target, "sys")])
        _must(["mount", "--rbind", "/dev", os.path.join(target, "dev")])
        _must(["mount", "--make-rslave", os.path.join(target, "dev")])
        _must(["mount", "-t", "tmpfs", "tmpfs", os.path.join(target, "run")])
        _must(["mount", "-t", "tmpfs", "tmpfs", os.path.join(target, "tmp")])

        efivars = os.path.join(target, "sys", "firmware", "efi", "efivars")
        if os.path.isdir(efivars):
            _must(["mount", "--bind", "/sys/firmware/efi/efivars", efivars])
    except Exception:
        _cleanup(mounted)
        raise

    libcalamares.globalstorage.insert("rootMountPoint", target)
    libcalamares.globalstorage.insert("mountOptionsList", [
        {"mountpoint": "/boot", "option_string": "defaults,noatime"},
        {"mountpoint": efi_mountpoint, "option_string": "defaults,noatime"},
        {"mountpoint": "/data", "option_string": "defaults,noatime"},
    ])
    return target


def run():
    helper = runpy.run_path(HELPER)
    if libcalamares.globalstorage.value("firmwareType") != "efi":
        return (
            "仅支持 UEFI 安装",
            "不可变系统的 A/B 槽布局依赖 UEFI 固件与 ESP，请以 UEFI 模式启动安装器。",
        )
    try:
        payload = helper["payload_directory"]()
        _mount_target(payload)
    except Exception as error:
        return ("无法挂载不可变目标系统", str(error))
    return None
