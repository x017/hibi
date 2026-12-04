#!/usr/bin/env bash
# System-wide or per-user installer for Hibi (日々).
# Creates an isolated virtualenv, installs the `hibi` launcher binary,
# desktop entry, and vector icon without touching the OS Python environment.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

MODE="system"       # system (/usr/local) | user (~/.local) | custom (--prefix)
PREFIX=""
WITH_TRAY=0
UNINSTALL=0
SKIP_DEPS=0
PYTHON_BIN=""

usage() {
    cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --system            Install system-wide under /usr/local (default; uses sudo if needed)
  --user              Install for the current user under ~/.local (no sudo required)
  --prefix <dir>      Install under a custom prefix (<dir>/bin/hibi, <dir>/lib/hibi)
  --python <path>     Python 3.10+ interpreter to build the runtime venv with
  --with-tray         Install optional tray & global hotkey packages (pystray, Pillow, pynput)
  --skip-deps         Copy sources and reuse system/site packages without running pip
  --uninstall         Remove installed Hibi runtime, launcher, and desktop files
  -h, --help          Show this help message

User data (~/.local/share/hibi/hibi.db) is never modified or removed by this script.
EOF
}

ORIG_ARGS=("$@")
while [[ $# -gt 0 ]]; do
    case "$1" in
        --system)
            MODE="system"
            shift
            ;;
        --user)
            MODE="user"
            shift
            ;;
        --prefix)
            [[ $# -ge 2 ]] || { echo "error: --prefix requires a directory argument" >&2; exit 1; }
            MODE="custom"
            PREFIX="$2"
            shift 2
            ;;
        --prefix=*)
            MODE="custom"
            PREFIX="${1#*=}"
            shift
            ;;
        --python)
            [[ $# -ge 2 ]] || { echo "error: --python requires a path argument" >&2; exit 1; }
            PYTHON_BIN="$2"
            shift 2
            ;;
        --python=*)
            PYTHON_BIN="${1#*=}"
            shift
            ;;
        --with-tray)
            WITH_TRAY=1
            shift
            ;;
        --skip-deps)
            SKIP_DEPS=1
            shift
            ;;
        --uninstall|uninstall)
            UNINSTALL=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "error: unknown option '$1' (see ./install.sh --help)" >&2
            exit 1
            ;;
    esac
done

if [[ "$MODE" == "system" ]]; then
    PREFIX="/usr/local"
    if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
        if command -v sudo >/dev/null 2>&1; then
            echo "==> Elevating privileges with sudo to install under ${PREFIX} (pass --user for ~/.local)..."
            exec sudo "${BASH_SOURCE[0]}" ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}
        else
            echo "error: root privileges are required for ${PREFIX}. Run as root or pass --user." >&2
            exit 1
        fi
    fi
elif [[ "$MODE" == "user" ]]; then
    PREFIX="${HOME}/.local"
fi

mkdir -p "$PREFIX"
PREFIX="$(cd "$PREFIX" && pwd)"

BIN_DIR="${PREFIX}/bin"
RUNTIME_DIR="${PREFIX}/lib/hibi"
VENV_DIR="${RUNTIME_DIR}/venv"
APP_SRC_DIR="${RUNTIME_DIR}/src"
LAUNCHER="${BIN_DIR}/hibi"
SHARE_DIR="${PREFIX}/share"
DESKTOP_FILE="${SHARE_DIR}/applications/hibi.desktop"
ICON_FILE="${SHARE_DIR}/icons/hicolor/scalable/apps/hibi.svg"

OS_NAME="$(uname -s)"
if [[ "$OS_NAME" == "Darwin" ]]; then
    if [[ "$MODE" == "system" ]]; then
        MACOS_APP="/Applications/Hibi.app"
    elif [[ "$MODE" == "user" ]]; then
        MACOS_APP="${HOME}/Applications/Hibi.app"
    else
        MACOS_APP="${PREFIX}/Applications/Hibi.app"
    fi
else
    MACOS_APP=""
fi

refresh_desktop_caches() {
    if [[ "$OS_NAME" == "Linux" ]]; then
        if command -v update-desktop-database >/dev/null 2>&1 && [[ -d "${SHARE_DIR}/applications" ]]; then
            update-desktop-database -q "${SHARE_DIR}/applications" 2>/dev/null || true
        fi
        if command -v gtk-update-icon-cache >/dev/null 2>&1 && [[ -d "${SHARE_DIR}/icons/hicolor" ]]; then
            gtk-update-icon-cache -f -t -q "${SHARE_DIR}/icons/hicolor" 2>/dev/null || true
        fi
    fi
}

if [[ "$UNINSTALL" -eq 1 ]]; then
    echo "==> Removing Hibi installation from ${PREFIX}..."
    rm -f "$LAUNCHER" "$DESKTOP_FILE" "$ICON_FILE"
    rm -rf "$RUNTIME_DIR"
    if [[ -n "$MACOS_APP" && -d "$MACOS_APP" ]]; then
        rm -rf "$MACOS_APP"
    fi
    refresh_desktop_caches
    echo "==> Uninstalled Hibi binaries and desktop files."
    echo "    Database preserved at ~/.local/share/hibi/hibi.db"
    exit 0
fi

find_python() {
    if [[ -n "$PYTHON_BIN" ]]; then
        echo "$PYTHON_BIN"
        return 0
    fi
    for cand in python3.13 python3.12 python3.11 python3.10 python3; do
        if command -v "$cand" >/dev/null 2>&1; then
            if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                command -v "$cand"
                return 0
            fi
        fi
    done
    return 1
}

PY="$(find_python || true)"
if [[ -z "$PY" ]]; then
    echo "error: Python 3.10 or newer is required on PATH (or specify --python /path/to/python3)." >&2
    exit 1
fi

if [[ ! -d "${SCRIPT_DIR}/src/hibi" || ! -f "${SCRIPT_DIR}/pyproject.toml" ]]; then
    echo "error: install.sh must be run from a checkout of the hibi repository." >&2
    exit 1
fi

echo "==> Installing Hibi under ${PREFIX} (using ${PY})..."
mkdir -p "$BIN_DIR" "$RUNTIME_DIR"

# Copy clean source tree so moving or deleting the git clone later won't break `hibi`.
rm -rf "$APP_SRC_DIR"
mkdir -p "$APP_SRC_DIR"
cp "${SCRIPT_DIR}/pyproject.toml" "${RUNTIME_DIR}/pyproject.toml"
[[ -f "${SCRIPT_DIR}/README.md" ]] && cp "${SCRIPT_DIR}/README.md" "${RUNTIME_DIR}/README.md"
cp -R "${SCRIPT_DIR}/src/hibi" "${APP_SRC_DIR}/hibi"
find "$APP_SRC_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$APP_SRC_DIR" -name '*.py[co]' -delete

rm -rf "$VENV_DIR"
if [[ "$SKIP_DEPS" -eq 1 ]]; then
    "$PY" -m venv --system-site-packages "$VENV_DIR"
else
    "$PY" -m venv "$VENV_DIR"
fi

SITE_PKG="$("${VENV_DIR}/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
printf '%s\n' "$APP_SRC_DIR" > "${SITE_PKG}/hibi.pth"

if [[ "$SKIP_DEPS" -eq 0 ]]; then
    echo "==> Installing runtime dependencies into ${VENV_DIR}..."
    PKGS=("nexa-ui")
    if [[ "$WITH_TRAY" -eq 1 ]]; then
        PKGS+=("pystray" "Pillow" "pynput")
    fi
    "${VENV_DIR}/bin/pip" install --upgrade --disable-pip-version-check -q "${PKGS[@]}"
fi

cat > "$LAUNCHER" <<EOF
#!/usr/bin/env sh
set -eu
exec "${VENV_DIR}/bin/python" -m hibi "\$@"
EOF
chmod 0755 "$LAUNCHER"

if [[ "$OS_NAME" == "Linux" ]]; then
    mkdir -p "$(dirname "$DESKTOP_FILE")" "$(dirname "$ICON_FILE")"
    cp "${APP_SRC_DIR}/hibi/assets/hibi.svg" "$ICON_FILE"
    cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Hibi
GenericName=Project, Notes & Focus Workspace
Comment=Local-first tasks, milestones, Markdown notes, Pomodoro timer, and Git workbench
Exec=${LAUNCHER}
TryExec=${LAUNCHER}
Icon=hibi
Terminal=false
Categories=Utility;Office;ProjectManagement;Development;
Keywords=todo;tasks;milestone;pomodoro;markdown;notes;git;hibi;
StartupWMClass=Hibi
Actions=Capture;Journal;

[Desktop Action Capture]
Name=Quick Capture Task
Exec=${LAUNCHER} capture

[Desktop Action Journal]
Name=Generate Today's Journal
Exec=${LAUNCHER} journal
EOF
    chmod 0644 "$DESKTOP_FILE" "$ICON_FILE"
    refresh_desktop_caches
elif [[ "$OS_NAME" == "Darwin" && -n "$MACOS_APP" ]]; then
    mkdir -p "${MACOS_APP}/Contents/MacOS"
    cat > "${MACOS_APP}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>Hibi</string>
    <key>CFBundleDisplayName</key>
    <string>Hibi</string>
    <key>CFBundleIdentifier</key>
    <string>dev.hibi.app</string>
    <key>CFBundleVersion</key>
    <string>0.1.0</string>
    <key>CFBundleShortVersionString</key>
    <string>0.1.0</string>
    <key>CFBundleExecutable</key>
    <string>Hibi</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
EOF
    cat > "${MACOS_APP}/Contents/MacOS/Hibi" <<EOF
#!/usr/bin/env sh
exec "${LAUNCHER}" "\$@"
EOF
    chmod 0755 "${MACOS_APP}/Contents/MacOS/Hibi"
fi

echo "==> Installed Hibi to ${LAUNCHER}"
case ":${PATH}:" in
    *":${BIN_DIR}:"*) ;;
    *)
        echo "    Note: ${BIN_DIR} is not currently in your PATH."
        echo "    Add to your shell config: export PATH=\"${BIN_DIR}:\$PATH\""
        ;;
esac
echo "    Run 'hibi' for the desktop app, 'hibi --help' for CLI commands, or './install.sh --uninstall' to remove."
