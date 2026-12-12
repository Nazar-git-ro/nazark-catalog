#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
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
