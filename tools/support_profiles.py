"""Share identical predecessor records within a signed support manifest."""
import json


def compact_sources(sources):
    """Keep the original signed row order and never emit a reference chain."""
    result = []
    first = {}
    identities = set()
    for index, entry in enumerate(sources):
        image = entry['image_build_id']
        if 'same_profile_as' in entry:
            raise ValueError('Expected complete predecessor input')
        identity = (image, entry['release_kernel_image_sha256'],
                    entry['module_kernel_image_sha256'], entry['kernel_elf_build_id'],
                    entry['kernel_btf_sha256'], entry['module_kernel_release'],
                    tuple(sorted(entry['package_versions'].items())))
        if identity in identities:
            raise ValueError('Repeated installed support identity')
        identities.add(identity)
        # Hashes, ownership paths, modes and links must all match. Two
        # different contracts for the same original image stay distinct.
        rest = {k: v for k, v in entry.items() if k != 'image_build_id'}
        key = json.dumps(rest, sort_keys=True, separators=(',', ':'), allow_nan=False)
        ref = first.setdefault(key, index)
        result.append(entry if ref == index else
                      {'image_build_id': image, 'same_profile_as': ref})
    return result
