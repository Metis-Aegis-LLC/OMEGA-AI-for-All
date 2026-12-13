#!/bin/sh
# Omega Lab installer for Linux and macOS. No admin rights, nothing outside your home folder, nothing that
# starts by itself: open Omega Lab from your app menu (or run `omega-lab`) when you want it.
#
#   curl -fsSL https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.sh | sh
#
# It downloads the latest release from GitHub, checks it against the release's SHA256SUMS.txt, and installs:
#   Linux (x86-64)        the AppImage, unpacked once into ~/.local/opt/omega-lab (so no FUSE is needed),
#                         `omega-lab` in ~/.local/bin, and an app-menu entry
#   macOS (Apple Silicon) Omega Lab.app into ~/Applications (or /Applications if you may write there)
# Other machines (Linux on ARM, Intel Macs): it says how to run from source instead.
#
# Options (environment variables):
#   OMEGA_LAB_VERSION=v0.4.0   a specific release instead of the latest
#   OMEGA_LAB_FILE=path        install this downloaded package (AppImage or .dmg) instead of downloading
#   OMEGA_LAB_UNINSTALL=1      remove what this script installed (your data and settings stay)
#   OMEGA_LAB_BASE_URL=url     download from a mirror holding the same files (used by the project's tests)
set -eu

REPO="Metis-Aegis-LLC/OMEGA-AI-for-All"
VERSION="${OMEGA_LAB_VERSION:-latest}"
FILE="${OMEGA_LAB_FILE:-}"

say() { printf '%s\n' "$*"; }
die() { printf 'Omega Lab install: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || die "run this as yourself, not as root: it installs into your own home folder."

OS=$(uname -s)
ARCH=$(uname -m)
case "$OS" in
  Linux)
    [ "$ARCH" = x86_64 ] || die "the app is built for x86-64 Linux; on $ARCH run it from source: https://github.com/$REPO#run-it-from-source"
    ASSET="Omega_Lab-x86_64.AppImage" ;;
  Darwin)
    [ "$ARCH" = arm64 ] || die "the app is built for Apple Silicon Macs; on an Intel Mac run it from source: https://github.com/$REPO#run-it-from-source"
    ASSET="Omega-Lab.dmg" ;;
  *) die "this script is for Linux and macOS. On Windows, in PowerShell: irm https://raw.githubusercontent.com/$REPO/main/install.ps1 | iex" ;;
esac

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$HOME/.local/opt/omega-lab"   # the program; the app keeps your data in $DATA/omega-lab
BIN="$HOME/.local/bin"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor/512x512/apps"

if [ "${OMEGA_LAB_UNINSTALL:-}" = 1 ]; then
  if [ "$OS" = Linux ]; then
    rm -rf "$DEST" "$BIN/omega-lab" "$APPS/org.metisaegis.OmegaLab.desktop" "$ICONS/org.metisaegis.OmegaLab.png"
    KEPT="$DATA/omega-lab and ${XDG_CONFIG_HOME:-$HOME/.config}/omega-lab"
  else
    rm -rf "$HOME/Applications/Omega Lab.app"
    if [ -w "/Applications/Omega Lab.app" ]; then rm -rf "/Applications/Omega Lab.app"; fi
    KEPT="$HOME/Library/Application Support/Omega Lab"
  fi
  say "Omega Lab is removed. Your chats, settings and trained models are still in $KEPT."
  exit 0
fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM

sha256() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

if [ -n "$FILE" ]; then
  [ -f "$FILE" ] || die "no such file: $FILE"
  cp "$FILE" "$TMP/$ASSET"
  say "Installing $FILE"
else
  command -v curl >/dev/null 2>&1 || die "curl is needed (install it with your package manager)."
  if [ -n "${OMEGA_LAB_BASE_URL:-}" ]; then BASE="$OMEGA_LAB_BASE_URL"
  elif [ "$VERSION" = latest ]; then BASE="https://github.com/$REPO/releases/latest/download"
  else BASE="https://github.com/$REPO/releases/download/$VERSION"; fi
  say "Downloading $ASSET ($VERSION) from github.com/$REPO"
  curl -fL --progress-bar -o "$TMP/$ASSET" "$BASE/$ASSET" || die "couldn't download $BASE/$ASSET"
  curl -fsSL -o "$TMP/SHA256SUMS.txt" "$BASE/SHA256SUMS.txt" || die "couldn't download the release's SHA256SUMS.txt"
  want=$(awk -v f="$ASSET" '$2 == f || $2 == "*"f { print $1 }' "$TMP/SHA256SUMS.txt")
  got=$(sha256 "$TMP/$ASSET")
  [ -n "$want" ] || die "$ASSET isn't listed in SHA256SUMS.txt"
  [ "$want" = "$got" ] || die "the download doesn't match its published SHA-256 (got $got); nothing was installed."
  say "Checked: sha256 $got"
fi

if [ "$OS" = Linux ]; then
  chmod +x "$TMP/$ASSET"
  (cd "$TMP" && "./$ASSET" --appimage-extract >/dev/null) || die "couldn't unpack the AppImage."
  mkdir -p "$DEST" "$BIN" "$APPS" "$ICONS"
  rm -rf "$DEST/app"
  mv "$TMP/squashfs-root" "$DEST/app"
  cat > "$BIN/omega-lab" <<EOF
#!/bin/sh
# Starts Omega Lab (installed by install.sh). Closing it stops everything it started.
exec "$DEST/app/AppRun" "\$@"
EOF
  chmod +x "$BIN/omega-lab"
  cp "$DEST/app/org.metisaegis.OmegaLab.png" "$ICONS/org.metisaegis.OmegaLab.png" 2>/dev/null || true
  sed "s|^Exec=.*|Exec=$BIN/omega-lab|" "$DEST/app/org.metisaegis.OmegaLab.desktop" > "$APPS/org.metisaegis.OmegaLab.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true
  say ""
  say "Omega Lab is installed. Open it from your app menu, or run: omega-lab"
  case ":$PATH:" in *":$BIN:"*) ;; *) say "(Add $BIN to your PATH to run omega-lab from a terminal.)" ;; esac
else
  hdiutil attach -nobrowse -readonly -mountpoint "$TMP/mnt" "$TMP/$ASSET" >/dev/null || die "couldn't open the disk image."
  TARGET="$HOME/Applications"
  [ -w /Applications ] && TARGET=/Applications
  mkdir -p "$TARGET"
  rm -rf "$TARGET/Omega Lab.app"
  cp -R "$TMP/mnt/Omega Lab.app" "$TARGET/" || { hdiutil detach "$TMP/mnt" >/dev/null; die "couldn't copy the app."; }
  hdiutil detach "$TMP/mnt" >/dev/null || true
  # Downloaded by curl, the app carries no quarantine flag; clear it anyway in case the file came from a browser.
  xattr -dr com.apple.quarantine "$TARGET/Omega Lab.app" 2>/dev/null || true
  say ""
  say "Omega Lab is installed in $TARGET. Open it from Launchpad or Finder, or run: open -a \"Omega Lab\""
fi
say "The first time, it opens a short setup in your browser."
