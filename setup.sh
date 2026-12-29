#!/usr/bin/env bash
# setup.sh — Install `portfolio` and `brief` from this checkout, without sudo.
# Most people should use pipx instead (see README). This suits working on the code:
# the commands run these files directly, so edits take effect at once.

set -e

REPO_DIR="$( cd "$(dirname "$0")" && pwd )"
BIN_DIR="$HOME/.local/bin"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "Error: Python 3.11 or newer is required (found: $(python3 --version 2>&1))."
  exit 1
fi

echo "==> Installing into $REPO_DIR/venv ..."
python3 -m venv "$REPO_DIR/venv"
"$REPO_DIR/venv/bin/python" -m pip install --quiet --upgrade pip
"$REPO_DIR/venv/bin/python" -m pip install --quiet -e "$REPO_DIR"

mkdir -p "$BIN_DIR"
for name in portfolio brief; do
  if [ -e "$BIN_DIR/$name" ] && [ ! -L "$BIN_DIR/$name" ]; then
    echo "Error: $BIN_DIR/$name already exists and was not created by this script."
    exit 1
  fi
  ln -sfn "$REPO_DIR/venv/bin/$name" "$BIN_DIR/$name"
done

echo "Done. Try: portfolio demo"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Add $BIN_DIR to your PATH first, for example in ~/.zshrc:"
     echo "  export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
