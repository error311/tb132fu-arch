#!/usr/bin/env python3
"""Exercise the producer on the complete installed ownership records."""
import copy
import json
from pathlib import Path
import unittest

from support_profiles import compact_sources


def expand(rows):
    result = []
    for i, row in enumerate(rows):
        if 'same_profile_as' in row:
            ref = row['same_profile_as']
            assert set(row) == {'image_build_id', 'same_profile_as'}
            assert type(ref) is int and 0 <= ref < i
            assert 'same_profile_as' not in rows[ref]
            row = dict(rows[ref], image_build_id=row['image_build_id'])
        result.append(row)
    return result


class Profiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).resolve().parents[1] / 'android/config/support-v1.json'
        cls.profiles = expand(json.loads(fixture.read_bytes())['sources'])

    def test_complete_profiles_preserve_indices_and_contents(self):
        before = copy.deepcopy(self.profiles)
        packed = compact_sources(self.profiles)
        self.assertEqual(expand(packed), before)
        self.assertEqual(compact_sources(expand(packed)), packed)
        self.assertEqual(self.profiles, before)

    def test_one_full_record_for_three_original_families(self):
        first = self.profiles[0]
        second = dict(first, image_build_id='preview-compact-b')
        third = dict(first, image_build_id='preview-compact-c')
        second['payloads'] = dict(reversed(list(first['payloads'].items())))
        packed = compact_sources([first, second, third])
        self.assertEqual([x['same_profile_as'] for x in packed[1:]], [0, 0])
        self.assertEqual(expand(packed), [first, second, third])
        with self.assertRaises(ValueError):
            compact_sources(packed)

    def test_distinct_contract_or_owned_file_cannot_share(self):
        first = self.profiles[0]
        for field in ['release_kernel_image_sha256', 'module_kernel_image_sha256',
                      'kernel_elf_build_id', 'kernel_btf_sha256', 'module_kernel_release']:
            with self.subTest(field=field):
                other = dict(first, **{field: 'changed'})
                self.assertEqual(compact_sources([first, other]), [first, other])
        for field in ['sha256', 'mode', 'bytes']:
            other = copy.deepcopy(first)
            other['image_build_id'] = 'preview-distinct-file'
            selected = next(iter(other['payloads']['platform']['files'].values()))
            selected[field] = 'different'
            self.assertEqual(compact_sources([first, other]), [first, other])
        other = copy.deepcopy(first)
        other['image_build_id'] = 'preview-distinct-link'
        other['payloads']['platform']['links']['usr/lib/fixture'] = 'new-target'
        self.assertEqual(compact_sources([first, other]), [first, other])

    def test_duplicate_install_identity_never_chooses_by_order(self):
        first = self.profiles[0]
        other = copy.deepcopy(first)
        other['payloads']['kernel']['files'].clear()
        for repeated in [first, other]:
            with self.assertRaises(ValueError):
                compact_sources([first, repeated])
        other = copy.deepcopy(first)
        other['package_versions']['platform'] = '0.1-test'
        self.assertEqual(compact_sources([first, other]), [first, other])


if __name__ == '__main__':
    unittest.main()
