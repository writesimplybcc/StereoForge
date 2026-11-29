#!/usr/bin/env bash
# StereoForge Unix Launcher (Linux & macOS)
# Imagined by writesimply.bcc • Coded by Gemini

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==================================================="
echo "  StereoForge: Stereoscopic 3D MVC Suite"
echo "  Imagined by writesimply.bcc • Coded by Gemini"
echo "==================================================="
echo ""

# 1. Locate Python 3
PYTHON=""
for candidate in python3 python py; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
            PYTHON="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "[ERROR] Python 3.10+ was not found in your PATH."
    echo "  macOS: brew install python"
    echo "  Ubuntu/Debian: sudo apt install python3 python3-pip"
    echo "  Arch: sudo pacman -S python python-pip"
    echo ""
    read -rp "Press Enter to exit..." || true
    exit 1
fi

# 2. Add local tools and Homebrew paths
for tool_dir in "/opt/homebrew/bin" "/usr/local/bin" "$SCRIPT_DIR/tools" "$SCRIPT_DIR/bin"; do
    if [ -d "$tool_dir" ]; then
        export PATH="$tool_dir:$PATH"
    fi
done

# 3. Check for FFmpeg & MKVToolNix
if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "[WARNING] FFmpeg was not detected in PATH."
    echo "  macOS: brew install ffmpeg"
    echo "  Ubuntu/Debian: sudo apt install ffmpeg"
    echo "  Fedora: sudo dnf install ffmpeg"
    echo ""
fi

if ! command -v mkvmerge >/dev/null 2>&1; then
    echo "[NOTE] MKVToolNix (mkvmerge) was not detected. Needed for 3D MKVs."
    echo "  macOS: brew install mkvtoolnix"
    echo "  Ubuntu/Debian: sudo apt install mkvtoolnix"
    echo "  Fedora: sudo dnf install mkvtoolnix"
    echo ""
fi

# 4. Check & install Python dependencies
echo "Checking Python dependencies..."
if ! "$PYTHON" -c "import PySide6, numpy" >/dev/null 2>&1; then
    echo "Installing missing dependencies from requirements.txt..."
    if ! "$PYTHON" -m pip install -r requirements.txt 2>/dev/null; then
        "$PYTHON" -m pip install --break-system-packages -r requirements.txt 2>/dev/null || {
            echo "[WARNING] Automatic pip install failed (externally managed environment)."
            echo "  Please install via system package manager or create a virtualenv:"
            echo "    Ubuntu/Debian: sudo apt install python3-pyside6 python3-numpy python3-opencv"
            echo "    macOS: pip3 install -r requirements.txt"
        }
    fi
fi

# 5. Check and compile native stereoforge-core (True MVC Engine) if missing
if [ ! -f "$SCRIPT_DIR/stereoforge_core/bin/libstereoforge_mvc.so" ] && [ ! -f "$SCRIPT_DIR/stereoforge_core/bin/libstereoforge_mvc.dylib" ]; then
    CC=""
    for c in clang gcc cc; do
        if command -v "$c" >/dev/null 2>&1; then
            CC="$c"
            break
        fi
    done
    if [ -n "$CC" ]; then
        mkdir -p "$SCRIPT_DIR/stereoforge_core/bin"
        if [ "$(uname)" = "Darwin" ]; then
            echo "⚡ Compiling native stereoforge-core for macOS ($CC)..."
            "$CC" -shared -fPIC -O3 -I "$SCRIPT_DIR/stereoforge_core/include" "$SCRIPT_DIR/stereoforge_core/src/"*.c -o "$SCRIPT_DIR/stereoforge_core/bin/libstereoforge_mvc.dylib" 2>/dev/null || true
        else
            echo "⚡ Compiling native stereoforge-core for Linux ($CC)..."
            "$CC" -shared -fPIC -O3 -mavx2 -I "$SCRIPT_DIR/stereoforge_core/include" "$SCRIPT_DIR/stereoforge_core/src/"*.c -o "$SCRIPT_DIR/stereoforge_core/bin/libstereoforge_mvc.so" 2>/dev/null || true
        fi
    fi
fi

# 6. Launch StereoForge GUI
echo "Launching StereoForge GUI..."
export PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH:-}"
"$PYTHON" -m stereoforge.ui.app "$@"
EXIT_CODE=$?

if [ $EXIT_CODE -ne 0 ]; then
    echo ""
    echo "[ERROR] StereoForge exited with error code $EXIT_CODE."
    read -rp "Press Enter to exit..." || true
fi
