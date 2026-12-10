# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the immutable A/B slot installer modules (Phase 2)."""

import runpy
from pathlib import Path
import tempfile
import unittest

import yaml

SOURCE = Path(__file__).resolve().parents[1]
helper = runpy.run_path(str(SOURCE / "helpers/calamares-immutable-slots"))


class PayloadDiscovery(unittest.TestCase):
    def test_scans_mount_table_for_install_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            medium = Path(tmp) / "medium"
            (medium / "install").mkdir(parents=True)
            (medium / "install/rootfs.squashfs").write_text("x")
            mounts = Path(tmp) / "mounts"
            mounts.write_text("none %s iso9660 ro 0 0\n" % medium)
            self.assertEqual(
                helper["payload_directory"](mounts_file=str(mounts)),
                medium / "install",
            )

    def test_reports_missing_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            mounts = Path(tmp) / "mounts"
            mounts.write_text("")
            with self.assertRaises(Exception):
                helper["payload_directory"](mounts_file=str(mounts))

    def test_load_manifest_requires_image_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text('{"version": "5.1.1", "image": {}}')
            with self.assertRaises(Exception):
                helper["load_manifest"](tmp)


class PartitionSelection(unittest.TestCase):
    partitions = [
        {"partlabel": "boot", "mountPoint": "/boot", "device": "/dev/vda2"},
        {"partlabel": "slotA", "mountPoint": "", "device": "/dev/vda3"},
        {"partlabel": "slotB", "mountPoint": "", "device": "/dev/vda4"},
        {"partlabel": "data", "mountPoint": "/data", "device": "/dev/vda5"},
    ]

    def test_find_by_label(self):
        found = helper["find_partition"](self.partitions, label="slotA")
        self.assertEqual(found["device"], "/dev/vda3")

    def test_find_by_mountpoint(self):
        found = helper["find_partition"](self.partitions, mountpoint="/data")
        self.assertEqual(found["partlabel"], "data")

    def test_missing_returns_none(self):
        self.assertIsNone(helper["find_partition"](self.partitions, label="slotC"))

    def test_blkid_and_size_helpers(self):
        class Result:
            def __init__(self, stdout="", returncode=0):
                self.stdout = stdout
                self.stderr = ""
                self.returncode = returncode

        def run(command, **kwargs):
            if command[0] == "blkid":
                return Result("abcd-1234\n")
            return Result("14680064000\n")

        self.assertEqual(helper["blkid_value"]("/dev/vda3", "PARTUUID", run=run), "abcd-1234")
        self.assertEqual(helper["device_size"]("/dev/vda3", run=run), 14680064000)


class SlotEnvironment(unittest.TestCase):
    def test_render_only_active_slot(self):
        state = {
            "active": "a",
            "slots": {
                "a": {
                    "version": "5.1.1",
                    "kernel": "vmlinuz-a",
                    "initrd": "initrd.img-a",
                    "partuuid": "aaaa",
                },
                "b": None,
            },
        }
        text = helper["render_slots_env"](state, "dddd")
        self.assertIn("LINGMO_ACTIVE=a\n", text)
        self.assertIn("LINGMO_DATA_PARTUUID=dddd\n", text)
        self.assertIn("LINGMO_A_KERNEL=vmlinuz-a\n", text)
        self.assertNotIn("LINGMO_B_KERNEL", text)

    def test_render_both_slots(self):
        state = {
            "active": "b",
            "slots": {
                "a": {"version": "1", "kernel": "vmlinuz-a", "initrd": "", "partuuid": "a"},
                "b": {"version": "2", "kernel": "vmlinuz-b", "initrd": "", "partuuid": "b"},
            },
        }
        text = helper["render_slots_env"](state, "dddd")
        self.assertIn("LINGMO_ACTIVE=b\n", text)
        self.assertIn("LINGMO_B_PARTUUID=b\n", text)

    def test_grubenv_block_is_padded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grub/grubenv"
            helper["write_grubenv"](path, {"lingmo_active": "a"})
            block = path.read_bytes()
            self.assertEqual(len(block), 1024)
            self.assertTrue(block.startswith(b"# GRUB Environment Block\n"))
            self.assertIn(b"lingmo_active=a\n", block)
            self.assertTrue(block.endswith(b"#"))

    def test_validate_menu(self):
        menu = 'menuentry "A" --id lingmo-a {\n}\nmenuentry "R" --id lingmo-recovery {\n}\n'
        helper["validate_grub_cfg"](menu)
        with self.assertRaises(Exception):
            helper["validate_grub_cfg"](menu, expect_slot_b=True)
        helper["validate_grub_cfg"](menu + 'menuentry "B" --id lingmo-b {\n}\n',
                                    expect_slot_b=True)


class FstabBinds(unittest.TestCase):
    def test_appends_once_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "etc").mkdir()
            fstab = root / "etc/fstab"
            fstab.write_text("UUID=root / ext4 defaults 0 1\n")
            self.assertTrue(helper["ensure_fstab_binds"](root))
            self.assertFalse(helper["ensure_fstab_binds"](root))
            text = fstab.read_text()
            self.assertEqual(text.count("/data/var /var none bind,nofail 0 0"), 1)
            self.assertEqual(text.count("/data/home /home none bind,nofail 0 0"), 1)


class CalamaresConfiguration(unittest.TestCase):
    def test_exec_sequence_replaces_stock_mount_and_bootloader(self):
        settings = yaml.safe_load((SOURCE / "calamares/settings.conf").read_text())
        steps = next(item["exec"] for item in settings["sequence"] if "exec" in item)
        for forbidden in ("mount", "unpackfs", "bootloader", "grubcfg", "packages",
                          "initramfs", "initramfscfg", "luksbootkeyfile"):
            self.assertNotIn(forbidden, steps)
        order = [
            "lingmotargetmount", "lingmoslot", "fstab", "lingmoslotcfg",
            "lingmoslotgrub", "umount",
        ]
        positions = [steps.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))

    def test_partition_layout_matches_immutable_design(self):
        conf = yaml.safe_load((SOURCE / "calamares/modules/partition.conf").read_text())
        self.assertEqual(conf["requiredStorage"], 40)
        self.assertEqual(conf["defaultPartitionTableType"], "gpt")
        self.assertFalse(conf["enableLuksAutomatedPartitioning"])
        layout = {entry["name"]: entry for entry in conf["partitionLayout"]}
        self.assertEqual(layout["slotA"]["filesystem"], "unformatted")
        self.assertEqual(layout["slotB"]["filesystem"], "unformatted")
        self.assertNotIn("mountPoint", layout["slotA"])
        self.assertNotIn("mountPoint", layout["data"])
        self.assertEqual(layout["data"]["size"], "100%")
        self.assertEqual(layout["boot"]["mountPoint"], "/boot")
        self.assertEqual(conf["efi"]["mountPoint"], "/boot/efi")

    def test_welcome_requires_forty_gib(self):
        conf = yaml.safe_load((SOURCE / "calamares/modules/welcome.conf").read_text())
        self.assertEqual(conf["requirements"]["requiredStorage"], 40)

    def test_new_modules_are_python_jobs(self):
        for name in ("lingmotargetmount", "lingmoslot", "lingmoslotcfg", "lingmoslotgrub"):
            desc = yaml.safe_load(
                (SOURCE / "calamares-modules" / name / "module.desc").read_text()
            )
            self.assertEqual(desc["type"], "job")
            self.assertEqual(desc["interface"], "python")
            self.assertEqual(desc["script"], "main.py")
            self.assertTrue((SOURCE / "calamares-modules" / name / "main.py").is_file())


if __name__ == "__main__":
    unittest.main()
