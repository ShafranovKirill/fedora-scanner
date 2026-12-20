%global commit 35af2e2e5db1c86e2d6b2a06b36046b5e0ddfcad
%global private_dir %{_libdir}/fedora-scanner
# Keep the loader's system libfprint provider unchanged.
%global __provides_exclude_from ^%{private_dir}/.*$
Name:           fedora-scanner
Version:        0.2.0
Release:        1%{?dist}
Summary:        Private experimental FPC A921 driver for Fedora fprintd
License:        LGPL-2.1-or-later
URL:            https://github.com/ShafranovKirill/fedora-scanner
Source0:        libfprint-35af2e2.tar.gz
Source1:        probe.py
Source2:        50-fedora-scanner.conf
Patch0:         0001-a921-twenty-stages.patch
ExclusiveArch:  x86_64
BuildRequires:  gcc gcc-c++ meson ninja-build glib2-devel libgusb-devel
BuildRequires:  openssl-devel opencv-devel python3 pkgconf-pkg-config
BuildRequires:  binutils fprintd
BuildRequires:  pixman-devel libgudev-devel systemd-devel
Requires:       fprintd python3

%description
Build of vasilews/libfprint at %{commit} for USB 10a5:a921.
The library is private. Installing this package does not enable it for login.

%prep
%autosetup -p1 -n libfprint-35af2e2

%build
%meson -Ddrivers=fpc_a921 -Ddoc=false -Dintrospection=false \
  -Dinstalled-tests=false -Dudev_rules=disabled -Dudev_hwdb=disabled \
  -Dgtk-examples=false
%meson_build fprint-2

%install
install -Dm755 %{_vpath_builddir}/libfprint/libfprint-2.so.2.0.0 \
  %{buildroot}%{private_dir}/libfprint-2.so.2
install -Dm755 %{SOURCE1} %{buildroot}%{_bindir}/fedora-scanner-probe
install -Dm644 %{SOURCE2} %{buildroot}%{_datadir}/fedora-scanner/50-fedora-scanner.conf

%check
export LD_LIBRARY_PATH=%{buildroot}%{private_dir}
ldd -r /usr/libexec/fprintd > linkage.txt 2>&1
grep -F "%{buildroot}%{private_dir}/libfprint-2.so.2" linkage.txt
if grep -E 'not found|undefined symbol' linkage.txt; then exit 1; fi
strings %{buildroot}%{private_dir}/libfprint-2.so.2 | grep -Fx FpiDeviceFpcA921
python3 %{SOURCE1} --self-test

%files
%license COPYING
%{private_dir}/
%{_bindir}/fedora-scanner-probe
%{_datadir}/fedora-scanner/

%changelog
* Sun Dec 20 2026 ShafranovKirill <ShafranovKirill@users.noreply.github.com> - 0.2.0-1
- Collect twenty accepted samples per enrollment

* Sun Dec 20 2026 ShafranovKirill <ShafranovKirill@users.noreply.github.com> - 0.1.0-1
- Initial Fedora 45 experimental package for FPC A921
