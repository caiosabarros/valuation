#!/usr/bin/env bash
# Portable bootstrap script: installs an isolated Python runtime AND virtual
# environment directly inside this repo (.tools/ and .venv/), without modifying
# your system's global Python installation.
#
# Both .tools/ and .venv/ are gitignored so they stay local while Vercel uses
# its own managed Python runtime from .python-version + requirements.txt.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS_DIR="$REPO_ROOT/.tools"
UV_BIN_DIR="$TOOLS_DIR/bin"
UV_PYTHON_DIR="$TOOLS_DIR/python"
VENV_DIR="$REPO_ROOT/.venv"
PYTHON_VERSION="$(tr -d '[:space:]' < "$REPO_ROOT/.python-version")"

mkdir -p "$UV_BIN_DIR" "$UV_PYTHON_DIR"
export UV_PYTHON_INSTALL_DIR="$UV_PYTHON_DIR"
export UV_PYTHON_PREFERENCE="only-managed"

install_local_uv() {
  if [[ -x "$UV_BIN_DIR/uv" ]]; then
    echo "-> Using repo-local uv: $UV_BIN_DIR/uv"
    return 0
  fi

  if command -v uv >/dev/null 2>&1; then
    echo "-> Using system uv: $(command -v uv)"
    return 0
  fi

  echo "-> Installing uv locally into $UV_BIN_DIR..."
  if command -v curl >/dev/null 2>&1; then
    UV_INSTALL_DIR="$UV_BIN_DIR" UV_NO_MODIFY_PATH=1 \
      curl -LsSf https://astral.sh/uv/install.sh | sh
    return 0
  fi
  return 1
}

find_uv() {
  if [[ -x "$UV_BIN_DIR/uv" ]]; then
    echo "$UV_BIN_DIR/uv"
  elif command -v uv >/dev/null 2>&1; then
    command -v uv
  fi
}

echo "=== Indicators Portable Environment Setup ==="
echo "Repo:           $REPO_ROOT"
echo "Target Python:  $PYTHON_VERSION"

if install_local_uv && [[ -n "$(find_uv)" ]]; then
  UV_CMD="$(find_uv)"
  echo "-> Downloading isolated Python $PYTHON_VERSION into $UV_PYTHON_DIR..."
  "$UV_CMD" python install "$PYTHON_VERSION"

  echo "-> Creating virtual environment at $VENV_DIR..."
  "$UV_CMD" venv --python "$PYTHON_VERSION" --clear "$VENV_DIR"

  if grep -Eq '^[[:space:]]*[^#[:space:]]' "$REPO_ROOT/requirements.txt"; then
    echo "-> Installing requirements into $VENV_DIR..."
    "$UV_CMD" pip install --python "$VENV_DIR/bin/python" -r "$REPO_ROOT/requirements.txt"
  else
    echo "-> No third-party runtime packages required (Python stdlib only)."
  fi
else
  echo "-> Could not install uv; falling back to system python3 venv."
  python3 -m venv "$VENV_DIR"
  if grep -Eq '^[[:space:]]*[^#[:space:]]' "$REPO_ROOT/requirements.txt"; then
    "$VENV_DIR/bin/pip" install -r "$REPO_ROOT/requirements.txt"
  fi
fi

echo ""
echo "Setup complete! Active interpreter:"
"$VENV_DIR/bin/python" --version
echo ""
echo "Run the app locally with:"
echo "  ./scripts/dev.sh"
