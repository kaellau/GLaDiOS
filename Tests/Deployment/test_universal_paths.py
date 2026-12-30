# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 GeekerwanLab
# Additional permission under GPL-3.0 section 7: see legal/LICENSE-EXCEPTION.md.
"""Exercise the staging copy only. No Xcode, signing or real executable."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Tools/Build'))
import universal
from device_check import Problem


def image(*sections):
    # One LC_SEGMENT_64 and one section per payload. Only debug_strings reads it.
    data = bytearray(32 + 152 * len(sections))
    struct.pack_into('<8I', data, 0, 0xfeedfacf, 0x0100000c, 0, 6, len(sections), len(data), 0, 0)
    for i, (segment, name, payload) in enumerate(sections):
        pos = 32 + 152 * i
        struct.pack_into('<II16s4Q4I', data, pos, 25, 152, segment, 0, len(payload),
                         len(data), len(payload), 1, 1, 1, 0)
        struct.pack_into('<16s16sQQI', data, pos + 72, name, segment, 0, len(payload), len(data))
        data.extend(payload)
    return bytes(data)


def text(payload):
    return image((b'__TEXT', b'__cstring', payload))


@unittest.skipUnless(os.name == 'posix', 'Apple build paths use POSIX separators')
class UniversalPathTests(unittest.TestCase):
    def test_only_runner_strings_from_the_same_verified_file_and_offset(self):
        member = 'Payload/Madeira.app/arm64ec-windows/faultrep.dll'
        known = b'head\0/Users/runner/work/llvm-mingw/source.c\0'
        with zipfile.ZipFile(self.binary, 'w') as stock:
            stock.writestr(member, known + b'old signature')
        with zipfile.ZipFile(self.binary) as stock:
            check = universal.inherited_runner_paths
            self.assertTrue(check(stock, member, known + b'new signature'))
            self.assertFalse(check(None, member, known))
            self.assertFalse(check(stock, 'other.dll', known))
            self.assertFalse(check(stock, member, b'x' + known))
            self.assertFalse(check(stock, member, known + b'/Users/runner/work/new.c\0'))
            self.assertFalse(check(stock, member, known.replace(b'source', b'secret')))
            self.assertFalse(check(stock, member, known[:-1]))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.binary = Path(temp.name) / 'sample'
        self.home = Path('/home/test-account')
        self.aliases = {Path('/var'): Path('/private/var'), Path('/tmp'): Path('/private/tmp')}

    def trim(self, workspace, data, *, error=None):
        def resolve(path):
            for alias, real in self.aliases.items():
                if path.is_relative_to(alias):
                    return real / path.relative_to(alias)
            return path

        def strip(*args):
            self.assertEqual(args, ('xcrun', 'strip', '-S', '-o', self.binary.with_suffix('.stripped'), self.binary))
            args[-2].write_bytes(data)

        self.binary.write_bytes(b'unmodified input')
        with patch.object(universal, 'call', strip), patch.object(Path, 'resolve', resolve), \
                patch.object(Path, 'home', return_value=self.home):
            if error:
                with self.assertRaisesRegex(Problem, error):
                    universal.trim_our_build(self.binary, Path(workspace))
                self.assertEqual(self.binary.read_bytes(), b'unmodified input')
                return
            universal.trim_our_build(self.binary, Path(workspace))
        self.assertEqual(self.binary.stat().st_mode & 0o777, 0o755)
        result = self.binary.read_bytes()
        self.assertEqual(len(result), len(data))
        return result

    def test_both_spellings_in_one_section_keep_exact_lengths_and_suffixes(self):
        for directory in ('var', 'tmp'):
            short = os.fsencode('/' + directory + '/构建 "目录" O\'Neil')
            full = b'/private' + short
            # The short prefix is a suffix of the full one. Replacing it first
            # would incorrectly leave "/private/build/..." in the output.
            payload = (full + b'/app/File.swift\0' + short + b'/File.c\0'
                       + full + b'-old/File.swift\0' + short + b'2/File.c\0')
            expected = (b'/build/ideck/' + b'_' * (len(full) - 13) + b'/app/File.swift\0'
                        + b'/build/ideck/' + b'_' * (len(short) - 13) + b'/File.c\0'
                        + full + b'-old/File.swift\0' + short + b'2/File.c\0')
            for workspace in (short, full):
                with self.subTest(workspace=workspace):
                    self.assertEqual(self.trim(os.fsdecode(workspace), text(payload)), text(expected))

    def test_allowed_sections_and_length_prefixed_strings(self):
        path = b'/tmp/sample-build-root/assert.rs'
        payload = struct.pack('<I', len(path)) + path
        expected = struct.pack('<I', len(path)) + b'/build/ideck/_________/assert.rs'
        for seg, name in ((b'__TEXT', b'__const'), (b'__DATA', b'__data')):
            with self.subTest(section=name):
                self.assertEqual(self.trim('/private/tmp/sample-build-root', image((seg, name, payload))),
                                 image((seg, name, expected)))

    def test_other_directories_keep_their_short_paths(self):
        for directory in ('variant', 'tmp-other', 'opt'):
            short = '/' + directory + '/sample-build-root'
            with self.subTest(directory=directory):
                payload = text(os.fsencode(short + '/app/File.swift'))
                self.assertEqual(self.trim('/private' + short, payload), payload)

    def test_alias_requires_matching_system_directory(self):
        data = text(b'/var/sample-build-root/File.swift')
        for target in (Path('/var'), Path('/somewhere/var')):
            with self.subTest(target=target):
                self.aliases[Path('/var')] = target
                self.assertEqual(self.trim('/private/var/sample-build-root', data), data)

    def test_unavailable_alias_does_not_claim_an_unrelated_path(self):
        data = text(b'/var/sample-build-root/File.swift')
        with patch.object(Path, 'is_dir', return_value=False):
            self.assertEqual(self.trim('/private/var/sample-build-root', data), data)

    def test_short_alias_is_never_replaced_or_silently_left_behind(self):
        full = '/private/tmp/123456789'
        self.assertEqual(self.trim(full, text(os.fsencode(full + '/a'))), text(b'/build/ideck/_________/a'))
        self.trim(full, text(b'/tmp/123456789/a'), error='Expected a project build directory')
        # This short spelling is only ten characters, but eighteen bytes.
        data = text(os.fsencode('/tmp/构建目录/a'))
        self.assertEqual(self.trim('/tmp/构建目录', data), text(b'/build/ideck/____/a'))

    def test_original_workspace_guards_apply_to_both_spellings(self):
        self.trim('/tmp', text(b'unrelated'), error='Expected a project build directory')
        self.trim(self.home, text(b'unrelated'), error='Expected a project build directory')
        self.home = Path('/tmp/sample-home-root')
        self.trim('/private/tmp/sample-home-root', text(b'unrelated'), error='Expected a project build directory')

    def test_non_text_residue_blocks_replacement(self):
        for prefix in (b'/var/sample-build-root/', b'/private/var/sample-build-root/'):
            data = image((b'__TEXT', b'__cstring', b'/var/sample-build-root/app/File.swift'),
                         (b'__TEXT', b'__text', prefix + b'File.c'))
            with self.subTest(prefix=prefix):
                self.trim('/private/var/sample-build-root', data, error='Non-text path')

    def test_ambiguous_alias_inside_another_path_is_not_rewritten(self):
        for directory in ('tmp', 'var'):
            workspace = '/' + directory + '/sample-build-root'
            path = os.fsencode(workspace + '/File.swift')
            with self.subTest(directory=directory):
                self.trim(workspace, text(path + b'\0/Volumes/backup' + path), error='Non-text path')

    def test_canonical_library_path_keeps_existing_non_null_prefix_support(self):
        payload = b'archive:/private/tmp/sample-build-root/assert.rs'
        expected = b'archive:/build/ideck/_________________/assert.rs'
        self.assertEqual(self.trim('/tmp/sample-build-root', text(payload)), text(expected))

    def test_alias_does_not_hide_full_path_across_section_boundary(self):
        data = image((b'__TEXT', b'__text', b'/private'),
                     (b'__TEXT', b'__const', b'/tmp/sample-build-root/File.c'))
        self.trim('/tmp/sample-build-root', data, error='Non-text path')

    def test_unmatched_paths_still_validate_the_executable(self):
        self.trim('/tmp/sample-build-root', bytes(64), error='Expected an arm64 build')
