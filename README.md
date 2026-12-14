# Arch Linux preview for Lenovo TB132FU

This **experimental preview** focuses on native boot, Android/Arch dual boot,
and basic hardware support. The Boot Arch app starts Arch from a microSD card
using the shared Pure Pixel 17.2 R13/K7 kernel. A normal restart from Arch returns
to Pure Pixel.

The preview runs from microSD. App launches and updates depend on card speed.
Feedback on installation, boot and return to Android is welcome. Arch feature
requests are closed for this preview.

## Preview images and support updates

Install the matching image from the [SourceForge Arch preview](https://sourceforge.net/projects/purepixel17-tb132fu/files/arch/preview/).
After upgrading Pure Pixel to R13, open Boot Arch and choose
**Update Arch support** for an existing managed installation. On return to
Android, reopen Boot Arch and select **Continue support update** to finish.
This path preserves the Arch account, installed apps, and home files.
K7 adds preserving upgrades from K6 and keeps the earlier supported
installation profiles. Back up important files before updating. Installing
the clean image again replaces the existing Arch installation.

See the [Linux 6.12.119 K7 source](https://github.com/error311/tb132fu-kernel/tree/purepixel17-r13-k7) for the shared kernel.

## Source layout

The Android app and Binder service are maintained in the
[R13 Android device tree](https://github.com/error311/android_device_lenovo_tb132fu/tree/purepixel17-r13-k7).
The code here covers early userspace boot selection, support verification,
first-user desktop integration, and platform package inputs.

`root-overlay/` and `public-overlay/` contain the platform package files.
`initramfs/` contains the native boot and support-update scripts. The shared
support verifier sources under `android/native/` use the same contracts as
the Android service. `recipes/` and the package lock files record the
selected desktop and graphics inputs.

## Build the platform package

Use a Python version with Zstandard support in `tarfile`. Run the build from this source checkout.

```sh
work=$(mktemp -d)
python3 tools/build-clean-platform-package.py \
  --work-root "$work" \
  --output "$work/purepixel-tb132fu-platform-0.1-35-aarch64.pkg.tar.zst" \
  --record "$work/platform-package" --package-release 35
```

The full preview image and support archive require the matching kernel module
package, Mesa integration, pinned desktop packages, an authenticated Arch Linux
ARM root, and independently supplied device firmware and calibration. Build
outputs and personal installations belong in separate working directories.

`recipes/gnome-sources.tsv` pins the upstream GNOME release archives and the
three matching TB132FU source patches. Apply the component patch from the root
of its verified upstream source tree. The Mesa source base and patch are
recorded by `native-graphics-runtime-lock.json` and `recipes/patches/`.
Component changes retain the applicable upstream license notices.

## License

Project-owned Arch integration code is available under
[GPL-3.0-or-later](LICENSE). See [license scope](LICENSING.md) for shared
Android sources and upstream components.
