#!/usr/bin/bash
set -euo pipefail
rpmfiles=(dist/fedora-scanner-[0-9]*.x86_64.rpm)
[[ ${#rpmfiles[@]} = 1 && -s "${rpmfiles[0]}" ]]
pkg=${rpmfiles[0]}
# Local RPMs are unsigned. Check both embedded digests before installation.
report=$(LC_ALL=C rpm -Kv "$pkg" 2>&1 || true)
grep -F 'Header SHA256 digest: OK' <<<"$report"
grep -F 'Payload SHA256 digest: OK' <<<"$report"
files=$(rpm -qlp "$pkg")
grep -Fx /usr/lib64/fedora-scanner/libfprint-2.so.2 <<<"$files"
grep -Fx /usr/bin/fedora-scanner-probe <<<"$files"
grep -Fx /usr/share/fedora-scanner/50-fedora-scanner.conf <<<"$files"
if grep -Ev '^(/usr/lib64/fedora-scanner(/|$)|/usr/bin/fedora-scanner-probe$|/usr/share/(licenses/)?fedora-scanner(/|$)|/usr/lib/\.build-id(/|$))' <<<"$files"; then
    echo "Unexpected package path" >&2
    exit 1
fi
provides=$(rpm -qp --provides "$pkg")
if grep -q '^libfprint' <<<"$provides"; then
    echo "Private library must not satisfy system dependencies" >&2
    exit 1
fi
[[ -z $(rpm -qp --scripts "$pkg") ]]
echo 'RPM isolation checks passed'
