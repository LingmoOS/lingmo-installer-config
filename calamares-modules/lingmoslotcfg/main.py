# SPDX-License-Identifier: GPL-3.0-or-later
"""Persist slot metadata and the GRUB environment for the installed system."""

import json
import os
import runpy

import libcalamares

HELPER = "/usr/share/calamares/helpers/calamares-immutable-slots"


def run():
    helper = runpy.run_path(HELPER)
    target = libcalamares.globalstorage.value("rootMountPoint")
    if not target:
        return ("目标系统未挂载", "rootMountPoint 为空")

    state = libcalamares.globalstorage.value("lingmoSlots")
    data = libcalamares.globalstorage.value("lingmoData")
    if not state or not data:
        return ("缺少槽信息", "lingmoslot 未写入 lingmoSlots/lingmoData")

    try:
        helper["ensure_fstab_binds"](target)
        boot_dir = os.path.join(target, "boot", "lingmo")
        os.makedirs(boot_dir, exist_ok=True)
        with open(os.path.join(boot_dir, "slots.json"), "w", encoding="utf-8") as stream:
            json.dump(state, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        helper["write_text"](
            os.path.join(boot_dir, "slots.env"),
            helper["render_slots_env"](state, data["partuuid"]),
        )
        helper["write_grubenv"](
            os.path.join(target, "boot", "grub", "grubenv"),
            {"lingmo_active": state.get("active", "a")},
        )
    except Exception as error:
        return ("无法写入槽配置", str(error))
    return None
