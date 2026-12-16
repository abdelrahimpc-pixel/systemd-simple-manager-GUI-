#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# build-packages.sh
# Builds .deb (Debian/Ubuntu/Mint), .rpm (Fedora/RHEL/openSUSE), and
# .pkg.tar.zst (Arch) packages for systemd-gui.
# Usage: ./build-packages.sh [--all | --deb | --rpm | --arch]
# ==============================================================================

APP_NAME="systemd-gui"
APP_VERSION="${APP_VERSION:-1.0.0}"
APP_RELEASE="${APP_RELEASE:-1}"
MAINTAINER="${MAINTAINER:-abdelrahimpc-pixel <abdelrahimpc-pixel@users.noreply.github.com>}"
DESCRIPTION="Simple GUI manager for systemd services and timers"
HOMEPAGE="${HOMEPAGE:-https://github.com/abdelrahimpc-pixel/systemd-simple-manager-GUI-}"

TARGET="${1:---all}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="${SRC_DIR:-$SCRIPT_DIR}"
OUT_DIR="${OUT_DIR:-$SCRIPT_DIR/dist}"
BUILD_ROOT="$(mktemp -d)"

cleanup() {
    rm -rf "$BUILD_ROOT"
}
trap cleanup EXIT

if [[ ! -f "$SRC_DIR/main.py" ]]; then
    echo "Error: main.py not found in SRC_DIR ($SRC_DIR)." >&2
    echo "Run this script from inside the project directory or set SRC_DIR=/path/to/project." >&2
    exit 1
fi

mkdir -p "$OUT_DIR"

# ------------------------------------------------------------------------------
# 1. Stage common application layout
# ------------------------------------------------------------------------------
STAGE_DIR="$BUILD_ROOT/stage"
mkdir -p \
    "$STAGE_DIR/opt/$APP_NAME" \
    "$STAGE_DIR/usr/bin" \
    "$STAGE_DIR/usr/share/applications"

for item in main.py core gui utils LICENSE; do
    if [[ -e "$SRC_DIR/$item" ]]; then
        cp -r "$SRC_DIR/$item" "$STAGE_DIR/opt/$APP_NAME/"
    fi
done
find "$STAGE_DIR/opt/$APP_NAME" -name "__pycache__" -type d -exec rm -rf {} +

cat > "$STAGE_DIR/usr/bin/$APP_NAME" <<EOF
#!/usr/bin/env bash
# Ensure XWayland / X11 display backend works cleanly for Tkinter under Wayland
if [[ -n "\${WAYLAND_DISPLAY:-}" && -z "\${DISPLAY:-}" ]]; then
    export DISPLAY=":0"
fi
exec python3 "/opt/$APP_NAME/main.py" "\$@"
EOF
chmod 0755 "$STAGE_DIR/usr/bin/$APP_NAME"

cat > "$STAGE_DIR/usr/share/applications/$APP_NAME.desktop" <<EOF
[Desktop Entry]
Name=Systemd Simple Manager
Comment=Manage systemd services and timers
Exec=/usr/bin/$APP_NAME
Icon=utilities-system-monitor
Terminal=false
Type=Application
Categories=System;Settings;
Keywords=systemd;service;timer;daemon;
EOF
chmod 0644 "$STAGE_DIR/usr/share/applications/$APP_NAME.desktop"

# ------------------------------------------------------------------------------
# 2. Build .deb (Debian / Ubuntu / Mint / Pop!_OS)
# ------------------------------------------------------------------------------
build_deb() {
    if command -v dpkg-deb >/dev/null 2>&1; then
        local deb_root="$BUILD_ROOT/deb"
        mkdir -p "$deb_root/DEBIAN"
        chmod 0755 "$deb_root/DEBIAN"
        cp -a "$STAGE_DIR/." "$deb_root/"

        local installed_size
        installed_size="$(du -ks "$STAGE_DIR" | awk '{print $1}')"

        cat > "$deb_root/DEBIAN/control" <<EOF
Package: $APP_NAME
Version: $APP_VERSION-$APP_RELEASE
Section: utils
Priority: optional
Architecture: all
Installed-Size: $installed_size
Maintainer: $MAINTAINER
Homepage: $HOMEPAGE
Depends: python3, python3-tk, pkexec | policykit-1, systemd, libx11-6, xwayland | xserver-xorg-core
Description: $DESCRIPTION
 A Tkinter desktop GUI for creating, editing, inspecting, and managing
 systemd .service and .timer units with PolicyKit privilege elevation.
EOF
        chmod 0644 "$deb_root/DEBIAN/control"

        local out_deb="$OUT_DIR/${APP_NAME}_${APP_VERSION}-${APP_RELEASE}_all.deb"
        dpkg-deb --root-owner-group --build "$deb_root" "$out_deb"
        echo "[OK] Built DEB: $out_deb"
        return 0
    fi

    if command -v nfpm >/dev/null 2>&1; then
        local nfpm_cfg="$BUILD_ROOT/nfpm-deb.yaml"
        cat > "$nfpm_cfg" <<EOF
name: "$APP_NAME"
arch: "all"
platform: "linux"
version: "$APP_VERSION"
release: "$APP_RELEASE"
maintainer: "$MAINTAINER"
description: "$DESCRIPTION"
homepage: "$HOMEPAGE"
license: "MIT"
depends:
  - python3
  - python3-tk
  - pkexec | policykit-1
  - systemd
  - libx11-6
  - xwayland | xserver-xorg-core
contents:
  - src: "$STAGE_DIR/opt/$APP_NAME"
    dst: "/opt/$APP_NAME"
  - src: "$STAGE_DIR/usr/bin/$APP_NAME"
    dst: "/usr/bin/$APP_NAME"
  - src: "$STAGE_DIR/usr/share/applications/$APP_NAME.desktop"
    dst: "/usr/share/applications/$APP_NAME.desktop"
EOF
        nfpm package --packager deb --config "$nfpm_cfg" --target "$OUT_DIR/"
        echo "[OK] Built DEB via nfpm in: $OUT_DIR"
        return 0
    fi

    echo "[SKIP] .deb: requires 'dpkg-deb' or 'nfpm'." >&2
    return 1
}

# ------------------------------------------------------------------------------
# 3. Build .rpm (Fedora / RHEL / Rocky / Alma / openSUSE)
# ------------------------------------------------------------------------------
build_rpm() {
    if command -v rpmbuild >/dev/null 2>&1; then
        local rpm_top="$BUILD_ROOT/rpmbuild"
        mkdir -p "$rpm_top"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}

        local tarball="$rpm_top/SOURCES/${APP_NAME}-${APP_VERSION}.tar.gz"
        tar -czf "$tarball" -C "$STAGE_DIR" .

        local spec_date
        spec_date="$(LC_ALL=C date "+%a %b %d %Y")"

        local spec_file="$rpm_top/SPECS/${APP_NAME}.spec"
        cat > "$spec_file" <<EOF
Name:           $APP_NAME
Version:        $APP_VERSION
Release:        $APP_RELEASE%{?dist}
Summary:        $DESCRIPTION
License:        MIT
URL:            $HOMEPAGE
BuildArch:      noarch
Source0:        %{name}-%{version}.tar.gz

Requires:       python3
Requires:       (python3-tkinter or python3-tk)
Requires:       polkit
Requires:       systemd
Requires:       (libX11 or libX11-6)
Requires:       (xorg-x11-server-Xwayland or xwayland or xorg-x11-server-Xorg or xorg-x11-server)

%description
A Tkinter desktop GUI for creating, editing, inspecting, and managing
systemd .service and .timer units with PolicyKit privilege elevation.

%prep
%setup -c -T
tar -xzf %{SOURCE0} -C .

%install
mkdir -p %{buildroot}
cp -a opt usr %{buildroot}/

%files
%attr(0755, root, root) /usr/bin/$APP_NAME
%attr(0644, root, root) /usr/share/applications/$APP_NAME.desktop
/opt/$APP_NAME

%changelog
* $spec_date $MAINTAINER - $APP_VERSION-$APP_RELEASE
- Initial package build
EOF

        rpmbuild --define "_topdir $rpm_top" -bb "$spec_file"
        find "$rpm_top/RPMS" -name "*.rpm" -exec cp -f {} "$OUT_DIR/" \;
        echo "[OK] Built RPM in: $OUT_DIR"
        return 0
    fi

    if command -v nfpm >/dev/null 2>&1; then
        local nfpm_cfg="$BUILD_ROOT/nfpm-rpm.yaml"
        cat > "$nfpm_cfg" <<EOF
name: "$APP_NAME"
arch: "all"
platform: "linux"
version: "$APP_VERSION"
release: "$APP_RELEASE"
maintainer: "$MAINTAINER"
description: "$DESCRIPTION"
homepage: "$HOMEPAGE"
license: "MIT"
depends:
  - python3
  - (python3-tkinter or python3-tk)
  - polkit
  - systemd
  - (libX11 or libX11-6)
  - (xorg-x11-server-Xwayland or xwayland or xorg-x11-server-Xorg or xorg-x11-server)
contents:
  - src: "$STAGE_DIR/opt/$APP_NAME"
    dst: "/opt/$APP_NAME"
  - src: "$STAGE_DIR/usr/bin/$APP_NAME"
    dst: "/usr/bin/$APP_NAME"
  - src: "$STAGE_DIR/usr/share/applications/$APP_NAME.desktop"
    dst: "/usr/share/applications/$APP_NAME.desktop"
EOF
        nfpm package --packager rpm --config "$nfpm_cfg" --target "$OUT_DIR/"
        echo "[OK] Built RPM via nfpm in: $OUT_DIR"
        return 0
    fi

    echo "[SKIP] .rpm: requires 'rpmbuild' or 'nfpm'." >&2
    return 1
}

# ------------------------------------------------------------------------------
# 4. Build Arch Linux (.pkg.tar.zst)
# ------------------------------------------------------------------------------
build_arch() {
    if command -v makepkg >/dev/null 2>&1 && [[ "$(id -u)" -ne 0 ]]; then
        local arch_dir="$BUILD_ROOT/arch"
        mkdir -p "$arch_dir"
        tar -czf "$arch_dir/src.tar.gz" -C "$STAGE_DIR" .

        cat > "$arch_dir/PKGBUILD" <<EOF
pkgname=$APP_NAME
pkgver=$APP_VERSION
pkgrel=$APP_RELEASE
pkgdesc="$DESCRIPTION"
arch=('any')
url="$HOMEPAGE"
license=('MIT')
depends=('python' 'tk' 'polkit' 'systemd')
optdepends=('xorg-xwayland: X11 compatibility for Wayland sessions')
source=('src.tar.gz')
sha256sums=('SKIP')

package() {
    cp -a "\$srcdir/opt" "\$pkgdir/"
    cp -a "\$srcdir/usr" "\$pkgdir/"
}
EOF
        (cd "$arch_dir" && PKGDEST="$OUT_DIR" makepkg -f -d --noconfirm)
        echo "[OK] Built Arch package in: $OUT_DIR"
        return 0
    fi

    if command -v nfpm >/dev/null 2>&1; then
        local nfpm_cfg="$BUILD_ROOT/nfpm-arch.yaml"
        cat > "$nfpm_cfg" <<EOF
name: "$APP_NAME"
arch: "all"
platform: "linux"
version: "$APP_VERSION"
release: "$APP_RELEASE"
maintainer: "$MAINTAINER"
description: "$DESCRIPTION"
homepage: "$HOMEPAGE"
license: "MIT"
depends:
  - python
  - tk
  - polkit
  - systemd
contents:
  - src: "$STAGE_DIR/opt/$APP_NAME"
    dst: "/opt/$APP_NAME"
  - src: "$STAGE_DIR/usr/bin/$APP_NAME"
    dst: "/usr/bin/$APP_NAME"
  - src: "$STAGE_DIR/usr/share/applications/$APP_NAME.desktop"
    dst: "/usr/share/applications/$APP_NAME.desktop"
EOF
        nfpm package --packager archlinux --config "$nfpm_cfg" --target "$OUT_DIR/"
        echo "[OK] Built Arch package via nfpm in: $OUT_DIR"
        return 0
    fi

    echo "[SKIP] Arch: requires 'makepkg' (non-root) or 'nfpm'." >&2
    return 1
}

# ------------------------------------------------------------------------------
# 5. Execute requested build(s)
# ------------------------------------------------------------------------------
echo "Building packages for $APP_NAME v$APP_VERSION-$APP_RELEASE ($TARGET)..."

case "$TARGET" in
    --deb)
        build_deb
        ;;
    --rpm)
        build_rpm
        ;;
    --arch)
        build_arch
        ;;
    --all)
        built=0
        skipped=0
        if build_deb; then built=$((built + 1)); else skipped=$((skipped + 1)); fi
        if build_rpm; then built=$((built + 1)); else skipped=$((skipped + 1)); fi
        if build_arch; then built=$((built + 1)); else skipped=$((skipped + 1)); fi

        if [[ "$built" -eq 0 ]]; then
            echo "Error: No packages were built." >&2
            exit 1
        fi
        if [[ "$skipped" -ne 0 ]]; then
            echo ""
            echo "Note: Some formats were skipped because their native build tools are not installed on this host."
            echo "To build all 3 formats on any single machine, install 'nfpm' (or run inside Docker/CI)."
        fi
        ;;
    *)
        echo "Usage: $0 [--all | --deb | --rpm | --arch]" >&2
        exit 1
        ;;
esac

echo ""
echo "Output directory: $OUT_DIR"
ls -lh "$OUT_DIR"