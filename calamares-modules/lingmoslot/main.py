# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the immutable squashfs payload into the inactive A slot.

The slot partition is intentionally unformatted: the squashfs image is written
byte for byte, so no filesystem sits between the partition and the payload.
"""

import hashlib
import os
import runpy
import shutil
import subprocess

import libcalamares

HELPER = "/usr/share/calamares/helpers/calamares-immutable-slots"
CHUNK = 4 * 1024 * 1024


def _write_image(source, device, expected_size):
    digest = hashlib.sha256()
    written = 0
    descriptor = os.open(device, os.O_WRONLY)
    try:
        with os.fdopen(descriptor, "wb", buffering=0) as output, open(source, "rb") as stream:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                written += len(chunk)
                libcalamares.job.setprogress(
                    min(0.75, 0.05 + 0.7 * written / max(expected_size, 1))
                )
            os.fsync(output.fileno())
    finally:
        try:
            os.close(descriptor)
        except OSError:
            pass
    return written, digest.hexdigest()


def run():
    helper = runpy.run_path(HELPER)
    target = libcalamares.globalstorage.value("rootMountPoint")
    if not target:
        return ("目标系统未挂载", "rootMountPoint 为空")

    try:
        payload = helper["payload_directory"]()
        manifest = helper["load_manifest"](payload)
        partitions = libcalamares.globalstorage.value("partitions") or []
        slot = helper["find_partition"](partitions, label="slotA")
        data = helper["find_partition"](partitions, label="data")
        if slot is None or data is None:
            raise RuntimeError("安装布局缺少 slotA 或 data 分区")

        image = manifest["image"]
        image_path = os.path.join(str(payload), image["file"])
        if not os.path.isfile(image_path):
            raise RuntimeError("找不到镜像文件 %s" % image_path)
        expected_size = int(image["size"])
        if os.path.getsize(image_path) != expected_size:
            raise RuntimeError("镜像大小与清单不一致")

        subprocess.run(["udevadm", "settle"], capture_output=True)
        if expected_size > helper["device_size"](slot["device"]):
            raise RuntimeError("镜像大于 slotA 分区，无法写入")

        written, digest = _write_image(image_path, slot["device"], expected_size)
        if written != expected_size:
            raise RuntimeError("写入字节数 %d 与清单 %d 不一致" % (written, expected_size))
        if digest != image["sha256"]:
            raise RuntimeError("写入后的 SHA-256 校验失败")

        boot_dir = os.path.join(target, "boot")
        os.makedirs(boot_dir, exist_ok=True)
        shutil.copyfile(os.path.join(str(payload), "vmlinuz"),
                        os.path.join(boot_dir, "vmlinuz-a"))
        shutil.copyfile(os.path.join(str(payload), "initrd.img"),
                        os.path.join(boot_dir, "initrd.img-a"))

        slot_partuuid = helper["blkid_value"](slot["device"], "PARTUUID")
        data_partuuid = helper["blkid_value"](data["device"], "PARTUUID")
    except Exception as error:
        return ("无法写入系统槽", str(error))

    libcalamares.globalstorage.insert("lingmoSlots", {
        "active": "a",
        "previous": "",
        "slots": {
            "a": {
                "version": manifest.get("version", ""),
                "build": manifest.get("build", ""),
                "image_sha256": digest,
                "image_size": expected_size,
                "kernel": "vmlinuz-a",
                "initrd": "initrd.img-a",
                "partuuid": slot_partuuid,
            },
            "b": {},
        },
    })
    libcalamares.globalstorage.insert("lingmoData", {
        "device": data["device"],
        "partuuid": data_partuuid,
    })
    libcalamares.job.setprogress(1.0)
    return None
