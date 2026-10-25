#!/usr/bin/env bash
# ==============================================================================
# AGX — Universal Installer for Linux & macOS
# Installs AGX dependencies and registers global 'agx' and 'agy-free' CLI binaries.
# ==============================================================================

set -e

# ANSI Colors
BOLD="\033[1m"
GREEN="\033[0;32m"
CYAN="\033[0;36m"
YELLOW="\033[1;33m"
RED="\033[0;31m"
RESET="\033[0m"

echo -e "${BOLD}${CYAN}⚡ AGX (Antigravity-X) — Installer${RESET}\n"

# 1. Resolve Script & AGX Directory
SOURCE="${BASH_SOURCE[0]}"
while [ -h "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ $SOURCE != /* ]] && SOURCE="$DIR/$SOURCE"
done
AGX_DIR="$(cd -P "$(dirname "$SOURCE")" >/dev/null 2>&1 && pwd)"

# 2. Detect Python 3.10+
PY_BIN=""
for candidate in python3 python python3.14 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1; then
        VER_OK=$("$candidate" -c 'import sys; print(1 if sys.version_info >= (3, 10) else 0)' 2>/dev/null || echo 0)
        if [ "$VER_OK" = "1" ]; then
            PY_BIN="$(command -v "$candidate")"
            break
        fi
    fi
done

if [ -z "$PY_BIN" ]; then
    echo -e "${RED}❌ Error: Python 3.10 or higher is required but not found.${RESET}"
    echo "Please install Python 3.10+ and re-run this script."
    exit 1
fi

PY_VERSION=$("$PY_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')
echo -e "${GREEN}✔ Found Python:${RESET} $PY_BIN (v$PY_VERSION)"

# 3. Ensure pip is available
HAS_PIP=$("$PY_BIN" -m pip --version >/dev/null 2>&1 && echo 1 || echo 0)
if [ "$HAS_PIP" != "1" ]; then
    echo -e "${YELLOW}⚡ pip not detected for $PY_BIN. Attempting bootstrap...${RESET}"
    if "$PY_BIN" -m ensurepip --user >/dev/null 2>&1; then
        echo -e "${GREEN}✔ ensurepip succeeded.${RESET}"
    else
        TMP_DIR=$(mktemp -d)
        trap 'rm -rf "$TMP_DIR"' EXIT
        echo -e "${CYAN}● Downloading standalone get-pip.py...${RESET}"
        if command -v curl >/dev/null 2>&1; then
            curl -sSL https://bootstrap.pypa.io/get-pip.py -o "$TMP_DIR/get-pip.py"
        elif command -v wget >/dev/null 2>&1; then
            wget -q https://bootstrap.pypa.io/get-pip.py -O "$TMP_DIR/get-pip.py"
        fi

        if [ -f "$TMP_DIR/get-pip.py" ]; then
            "$PY_BIN" "$TMP_DIR/get-pip.py" --user --break-system-packages >/dev/null 2>&1 || \
            "$PY_BIN" "$TMP_DIR/get-pip.py" --user >/dev/null 2>&1
            echo -e "${GREEN}✔ pip successfully bootstrapped.${RESET}"
        else
            echo -e "${RED}❌ Error: Failed to acquire pip. Please install python3-pip or pip manually.${RESET}"
            exit 1
        fi
    fi
fi

# 4. Install Dependencies
echo -e "${CYAN}● Installing AGX dependencies (openai, prompt_toolkit, rich)...${RESET}"
PIP_FLAGS="--user"
if "$PY_BIN" -m pip install --help 2>&1 | grep -q -- "--break-system-packages"; then
    PIP_FLAGS="--user --break-system-packages"
fi

"$PY_BIN" -m pip install -r "$AGX_DIR/requirements.txt" $PIP_FLAGS >/dev/null 2>&1 || \
"$PY_BIN" -m pip install -r "$AGX_DIR/requirements.txt" --user >/dev/null 2>&1 || \
"$PY_BIN" -m pip install -r "$AGX_DIR/requirements.txt"

echo -e "${GREEN}✔ Core dependencies verified.${RESET}"

# 5. Register Global CLI Commands (~/.local/bin)
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"

LAUNCHER="$BIN_DIR/agx"
cat << EOF > "$LAUNCHER"
#!/usr/bin/env bash
exec "$PY_BIN" "$AGX_DIR/cli.py" "\$@"
EOF
chmod +x "$LAUNCHER"

ln -sf "$LAUNCHER" "$BIN_DIR/agy-free"

echo -e "${GREEN}✔ Registered executable binaries:${RESET}"
echo -e "   • $LAUNCHER"
echo -e "   • $BIN_DIR/agy-free"

# 6. Check PATH Environment
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo -e "\n${YELLOW}⚠️  Notice: $BIN_DIR is not in your current PATH.${RESET}"
    SHELL_NAME="$(basename "$SHELL")"
    RC_FILE=""
    if [ "$SHELL_NAME" = "zsh" ]; then
        RC_FILE="$HOME/.zshrc"
    elif [ "$SHELL_NAME" = "bash" ]; then
        RC_FILE="$HOME/.bashrc"
    fi

    if [ -n "$RC_FILE" ] && [ -f "$RC_FILE" ]; then
        if ! grep -q 'export PATH=.*\.local/bin' "$RC_FILE"; then
            echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$RC_FILE"
            echo -e "${GREEN}✔ Added $BIN_DIR to $RC_FILE.${RESET}"
            echo -e "Run ${BOLD}source $RC_FILE${RESET} or restart your shell to apply."
        fi
    fi
fi

echo -e "\n${BOLD}${GREEN}🎉 AGX installation complete!${RESET}"
echo -e "You can now run AGX from any directory using:\n"
echo -e "  ${BOLD}${CYAN}agx${RESET}         # Interactive pair-programming terminal"
echo -e "  ${BOLD}${CYAN}agy-free${RESET}    # Antigravity-Free alias"
echo -e "  ${BOLD}${CYAN}agx -h${RESET}      # View all available CLI flags\n"
