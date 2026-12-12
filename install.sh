#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
if [ ! -f "$ROOT/nazark/main.py" ]; then
  TMP_ROOT="$(mktemp -d)"
  trap 'rm -rf "$TMP_ROOT"' EXIT
  git clone --depth 1 https://github.com/Nazar-git-ro/nazark-catalog.git "$TMP_ROOT/nazark-package-manager" >/dev/null 2>&1
  ROOT="$TMP_ROOT/nazark-package-manager"
fi
mkdir -p "$HOME/.nazark" "$HOME/.nazark/downloads" "$HOME/bin"
[ -f "$HOME/.nazark/catalog.json" ] || cp "$ROOT/catalog/catalog.json" "$HOME/.nazark/catalog.json"
[ -f "$HOME/.nazark/installed.json" ] || echo '[]' > "$HOME/.nazark/installed.json"
python3 -m venv "$HOME/.nazark/venv"
cp -R "$ROOT/nazark/." "$HOME/.nazark/nazark/"
cp -R "$ROOT/web/." "$HOME/.nazark/web/"
cat > "$HOME/bin/nazark" <<'LAUNCHER'
#!/bin/bash
exec "$HOME/.nazark/venv/bin/python" "$HOME/.nazark/nazark/main.py" "$@"
LAUNCHER
chmod +x "$HOME/bin/nazark"
echo "Installed. If needed, add ~/bin to PATH: echo 'export PATH=\"\$HOME/bin:\$PATH\"' >> ~/.zshrc && source ~/.zshrc"
echo "Run: nazark"
if [ "$#" -gt 0 ]; then
  export PATH="$HOME/bin:$PATH"
  exec "$HOME/bin/nazark" "$@"
fi
