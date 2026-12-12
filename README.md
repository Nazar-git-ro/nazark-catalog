# Nazark Package Manager

Personal custom software catalog for macOS. Uses only Python's standard library.

## Install
Unzip the archive, then in Terminal:

```bash
cd ~/Downloads/nazark-package-manager
chmod +x install.sh
./install.sh
```

## Встановлення однією командою на чистому Mac

```bash
curl -fsSL https://raw.githubusercontent.com/Nazar-git-ro/nazark-catalog/main/install.sh | bash -s -- <id>
```

Наприклад:

```bash
curl -fsSL https://raw.githubusercontent.com/Nazar-git-ro/nazark-catalog/main/install.sh | bash -s -- firefox
```

Ця команда автоматично завантажує менеджер, додає `~/bin`, завантажує каталог і встановлює пакет за ID.

If `nazark` is not found:

```bash
echo 'export PATH="$HOME/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

Run `nazark` to open http://127.0.0.1:8765. Stop it with Ctrl+C.

## Features
- Manage your own catalog in the browser.
- HTTPS downloads with required SHA-256 verification.
- ZIP and DMG files are SHA-256 verified; a matching `.app` bundle is installed automatically.
- PKG files are not run by Nazark; they are only downloaded and verified.
- CLI commands similar to a package manager: search, install, uninstall, upgrade, update, info, list and catalog.

## CLI

```bash
nazark firefox
nazark search firefox
nazark info firefox
nazark install firefox
nazark upgrade firefox
nazark uninstall firefox
nazark list
nazark catalog
nazark serve
nazark help
```

## Веб-доступ і адміністратор

Сервер за замовчуванням доступний усім пристроям у локальній мережі. Гість може переглядати каталог і встановлювати програми.
Додавати, змінювати, видаляти записи та видаляти встановлені програми може тільки адміністратор.

При першому запуску в терміналі з'являється секретний адмін-пароль. Його також можна змінити змінною:

```bash
NAZARK_ADMIN_PASSWORD="мій-секретний-пароль" nazark
```

У веб-каталозі показуються команда встановлення Nazark і команда `nazark <id>` для кожного пакета. Для встановлення без терміналу на картці пакета є кнопка «Встановити з сайту».
Місце встановлення можна вибрати перемикачем у каталозі: «Моя папка» (`~/Applications`) або «Для всіх» (`/Applications`). Вибір зберігається у браузері.
Вебінтерфейс показує етапи завантаження, перевірки, підготовки й встановлення. Наявна версія `.app` зберігається до успішної заміни; якщо заміна не вдається, Nazark намагається відновити її. CLI проходить ті самі етапи й показує їх у терміналі.

DMG-файли автоматично монтуються. Nazark ігнорує вкладені helper `.app`, а якщо в образі є кілька верхньорівневих програм — намагається вибрати ту, що відповідає назві пакета. Встановлювач відхиляє невідомі папки призначення та не замінює наявну програму, якою Nazark не керує.

`nazark update` refreshes the catalog from an HTTPS JSON catalog URL. Set it first:

```bash
export NAZARK_CATALOG_URL="https://example.com/nazark-catalog.json"
nazark update
```

Use official publisher URLs and checksums. A checksum confirms file integrity against the value you entered; it does not establish publisher trust. Nazark never disables Gatekeeper or runs PKG installers. The web server listens on the local network; do not expose it directly to the public internet.

Data: `~/.nazark/`. Uninstall with `rm -rf ~/.nazark ~/bin/nazark`.
