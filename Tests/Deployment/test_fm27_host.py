# SPDX-License-Identifier: GPL-3.0-only
"""The Info.plist in the template cannot establish the actual launcher's SDK."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Tools/Build"))
import fm27_host


def executable(sdk, platform=2):
    header = struct.pack("<8I", 0xfeedfacf, 0x0100000c, 0, 2, 2, 32, 0, 0)
    return header + struct.pack("<8I", 0x1b, 8, 0x32, 24, platform, 18 << 16, sdk << 16, 0)


class LauncherTests(unittest.TestCase):
    def test_check_linked_iphone_sdk(self):
        fm27_host.check_duo_host(executable(27))
        for host in (executable(26), executable(27, platform=7), executable(27)[:-1]):
            with self.assertRaises(ValueError):
                fm27_host.check_duo_host(host)
