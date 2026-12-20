# Arch Linux ARM for Lenovo TB132FU

Boot Arch starts a native GNOME desktop from a portable exFAT microSD
card on the Lenovo Tab P11 Pro Gen 2. Android and Arch use the same
[Linux 6.12.119 K8 kernel](https://github.com/error311/tb132fu-kernel/tree/purepixel17-r14-k8-rev4).
A normal restart returns to Android.

## Installation and updates

For a new installation on Pure Pixel R14, download the matching image
in Boot Arch or import it from [Arch releases](https://sourceforge.net/projects/purepixel17-tb132fu/files/arch/releases/).
R14 revision 4 uses `release-20261220.1` and `support-20261220.1`.
An installation already on these support packages needs no further Arch update for this Android revision.

For an existing managed preview, upgrade Android first. Choose **Update
Arch support** in Boot Arch. The app shows how much free space the update
needs. Eligible installations use changed blocks with recovery data on
internal storage. A separate SD copy is available when needed. Keep the
card inserted through the restart. On return to Android, tap **Finish
update** or **Finish verification** in the app or its notification.
This path preserves user accounts, installed apps and files. Back up
important data before updating. A clean reinstall replaces Arch data.

Arch uses a signed local repository for four desktop packages. Run
`sudo pacman -Syu` for full distribution upgrades. If you maintain your
own pacman configuration, review the repository order before updating.
The common kernel, Mesa and tablet platform support come from Boot Arch.

Performance depends on the microSD card. Cameras are unavailable in Arch
and high-resolution video in a browser can stutter.

## Source layout

The Android app and Binder service are maintained in the
[R14 Android device tree](https://github.com/error311/android_device_lenovo_tb132fu/tree/purepixel17-r14-k8-rev4).
The code here covers early userspace boot selection, support verification,
first-user desktop integration, and platform package inputs.

`root-overlay/` and `public-overlay/` contain the platform package files.
`initramfs/` contains the native boot and support-update scripts. The shared
support verifier sources under `android/native/` use the same contracts as
the Android service. `recipes/` and the package lock files record the
selected desktop and graphics inputs.

To run `tools/test-support-profiles.py`, use the signed
`arch/config/support-v1.json` from the matching Android device tree as
`android/config/support-v1.json` in a test checkout. The test expands and
rebuilds the supported installation profiles.

## Build the platform package

Use Python with Zstandard support in `tarfile`. Run from this checkout.
For a package with the desktop repository, supply a locally signed
repository, its independently verified lock and the expected lock digest.

```sh
work=$(mktemp -d)
python3 tools/build-clean-platform-package.py \
  --work-root "$work" \
  --output "$work/purepixel-tb132fu-platform-0.1-52-aarch64.pkg.tar.zst" \
  --record "$work/platform-package" --package-release 52 \
  --desktop-repository "$DESKTOP_REPOSITORY" \
  --desktop-lock "$DESKTOP_LOCK" --desktop-lock-sha256 "$DESKTOP_LOCK_SHA256"
```

`recipes/gnome-sources.tsv` lists the upstream archives and the matching
GNOME Control Center, Settings Daemon, Shell and Mutter patches. Apply each
patch from the root of the corresponding verified source archive. The Mesa
source base and patch are recorded in `native-graphics-runtime-lock.json`
and `recipes/patches/`.

Creating the full image also requires a matching kernel module package,
Mesa integration, an authenticated Arch Linux ARM root and independently
supplied firmware and calibration. Keep builds and personal installations
in separate working directories.

## License

Project-owned Arch integration code is available under
[GPL-3.0-or-later](LICENSE). See [license scope](LICENSING.md) for shared
Android sources and upstream components.
