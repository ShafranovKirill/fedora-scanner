# Fedora Scanner · FPC A921

[Русская инструкция](README.ru.md) · [Downloads](https://github.com/ShafranovKirill/fedora-scanner/releases) · [Builds](https://github.com/ShafranovKirill/fedora-scanner/actions)

Experimental Fedora 45 x86_64 packaging for the **FPC 10a5:a921** USB fingerprint reader. It uses [vasilews/libfprint at 35af2e2](https://github.com/vasilews/libfprint/tree/35af2e2e5db1c86e2d6b2a06b36046b5e0ddfcad), a fork of [libfprint](https://gitlab.freedesktop.org/libfprint/libfprint). This project supplies the Fedora RPM, an enumeration probe, service configuration and rollback tools. It is independent of Fedora, HONOR and FPC.

[Fedora Scanner Lab](lab/README.md) provides an optional system service and GTK client for a single Fedora enrollment. Version 0.4.0 adds guided calibration, a resettable test counter and an optional GNOME Shell 51 extension. New enrollments use 30 samples. Existing enrollments are preserved. See the [service sources](service/) for the incremental patches, private bus tests and trial activation. The 0.2.0 RPM described below remains the fallback.

## Hardware status

| Device | Environment | Verified |
|---|---|---|
| HONOR BRI-XX, FPC 10a5:a921 | Fedora 45, x86_64, SELinux enforcing, fprintd 1.94.5 | USB detection, private library loading, system fprintd enumeration, enrollment and verification |

**v0.2.0 collects 20 accepted samples per enrollment.** Re-enroll to replace an older template. Lift your finger completely and vary the position slightly each time. The daemon may report an extra stage for duplicate checking. The patch changes only the sample count. A best-of-more comparison can also increase false matches, so test an unregistered finger.

In v0.1.0 enrollment completed in 10 stages. In the first four attempts the registered finger matched twice. This small test does not establish accuracy. Login-screen behavior and false acceptance rates remain unverified.

Check the USB ID with `lsusb -d 10a5:a921`. Other FPC models are outside the scope of this build. The private library includes only the A921 driver. Other readers may disappear from fprintd while it is active.

**Keep password access available.** The third-party driver runs inside the privileged fingerprint service. Its accuracy and resistance to false matches have not been independently evaluated. Enrollment stores a biometric template on your computer. An existing fingerprint-enabled PAM policy may start using it right away. This project leaves PAM, SELinux, USB permissions and the system libfprint files unchanged.

## Try it

1. Download the matching source checkout, x86_64 RPM and SHA256SUMS from the same [release](https://github.com/ShafranovKirill/fedora-scanner/releases). Place the RPM and SHA256SUMS in `dist/` under the checkout. Alternatively build both locally with `./scripts/build-container` using Podman. Release packages are unsigned. The checksums detect corruption but do not authenticate the publisher.
2. Run as your desktop user. The scripts call sudo only for system changes and checks.

```bash
./scripts/install
./scripts/driver try
```

The installer uses Fedora and updates for dependencies. The probe enumerates devices without enrolling fingers. The trial puts a drop-in under `/run/systemd/system/fprintd.service.d/` until reboot. Only fprintd uses the library in `/usr/lib64/fedora-scanner/`.

3. If you choose to enroll, keep a terminal open and use a finger you have not enrolled before. Lift it between touches.

```bash
fprintd-enroll -f right-index-finger
fprintd-verify -f right-index-finger
```

For a guided check run `./scripts/check` with the registered finger five times, then switch to an unregistered finger for three attempts.

Look for `enroll-completed` then `verify-match`. Repeat verification with a different, unregistered finger and expect `verify-no-match`. Stop and disable the trial on any unexpected match. Test again after suspend. Do not rely on fingerprint login based on a single successful scan.

4. Only after successful tests, opt into persistence with `./scripts/driver enable`. This installs the drop-in under `/etc/systemd/system/fprintd.service.d/`. After reboot check `fprintd-list "$USER"` and verify again. If the library or daemon changes after an update, repeat the checks.

## Roll back

Before disabling, remove any unwanted enrollment using GNOME Settings → System → Users → Fingerprint Login. Disabling the service override does not delete templates.

```bash
./scripts/driver disable
sudo dnf remove fedora-scanner
```

Review the removal list. If the package was removed first, remove only the two project files named `50-fedora-scanner.conf` under the directories above, then run `sudo systemctl daemon-reload` and `sudo systemctl restart fprintd`.

## Build and audit

```bash
./scripts/build-container                    # rootless Podman
# or ENGINE=docker ./scripts/build-container
```

The build copies only packaging, tests and scripts into a Fedora 45 container. It fetches a pinned Git commit, checks the source tree ID, builds binary and source RPMs and tests package contents and linkage. No host USB access is required for CI. Find the results in `dist/`. The source RPM includes the driver sources and COPYING. [Packaging license](LICENSE) is LGPL-2.1-or-later. Original copyright notices and licenses apply to the bundled upstream files.

If reporting a problem, include the USB ID, Fedora version, package versions and the short error message. Never upload fingerprints, templates, raw USB captures or full authentication logs.
