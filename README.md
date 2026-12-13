# Nazark Package Manager

Personal macOS app catalog with a CLI installer and public GitHub Pages catalog.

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
- SHA-256 verified DMG/ZIP installs, resumable downloads, transfer rate/ETA and Ctrl+C cancellation.
- Atomic app replacement with rollback; refuses to overwrite apps it does not manage.
- `nazark outdated` and `nazark upgrade` update all packages with a newer catalog version.
- `nazark sync` merges and publishes the local catalog; local admin saves and deletes sync automatically.
- `nazark open`, `nazark signature`, and `nazark cache` commands.
- Package categories, detail pages, publisher links, license, screenshots, size, and architecture metadata.
- A public Pages site with Home, Catalog, Categories, Updates, Download, and About tabs; installed apps remain local-only.
- Scheduled metadata refresh and a read-only public catalog on GitHub Pages.

## CLI

```bash
nazark firefox
nazark search firefox
nazark info firefox
nazark install firefox
nazark upgrade firefox
nazark outdated
nazark open firefox
nazark signature firefox
nazark cache
nazark cache clean
nazark uninstall firefox
nazark sync
nazark update
nazark list
nazark catalog
nazark serve
nazark help
```

## Веб-доступ і адміністратор

Сервер за замовчуванням доступний усім пристроям у локальній мережі. Гість може переглядати каталог і копіювати команду встановлення для Terminal; сайт не встановлює програми.
Додавати, змінювати, видаляти записи та видаляти встановлені програми може тільки адміністратор.

При першому запуску в терміналі з'являється секретний адмін-пароль. Його також можна змінити змінною:

```bash
NAZARK_ADMIN_PASSWORD="мій-секретний-пароль" nazark
```

У веб-каталозі показуються команда `nazark <id>` та детальна сторінка пакета. Публічний GitHub Pages каталог доступний лише для читання; адміністрування й розрахунок SHA-256 залишаються в локальному сайті.
На GitHub Pages є окрема вкладка «Завантажити» з командою встановлення Nazark, але немає лічильника чи списку встановлених програм. Встановлені програми показуються тільки в локальному сайті.
У терміналі можна вибрати `~/Applications` або `/Applications`. Наявна версія `.app` зберігається до успішної заміни; якщо заміна не вдається, Nazark відновлює попередню. Натисни `Ctrl+C`, щоб скасувати завантаження; повторна команда продовжить його.

DMG-файли автоматично монтуються. Nazark ігнорує вкладені helper `.app`, а якщо в образі є кілька верхньорівневих програм — намагається вибрати ту, що відповідає назві пакета. Встановлювач відхиляє невідомі папки призначення та не замінює наявну програму, якою Nazark не керує.

`nazark update` refreshes the catalog from the public repository by default. To use a different HTTPS JSON catalog:

```bash
export NAZARK_CATALOG_URL="https://example.com/nazark-catalog.json"
nazark update
```

`nazark update` merges remote packages into the local catalog instead of replacing it, so locally added packages are preserved. Run `nazark sync` to merge and publish the catalog to GitHub. Saving or deleting a package in the local admin site also synchronizes it automatically. GitHub CLI (`gh`) must be installed and authenticated with write access to the catalog repository:

```bash
gh auth login
nazark sync
```

By default, sync publishes to `Nazar-git-ro/nazark-catalog`. Set `NAZARK_GITHUB_REPOSITORY=owner/repository` to use another repository. If publishing fails, changes remain in `~/.nazark/catalog.json` and the error is shown so they can be synced again later.

### Automatic versions

Add either `version_url` or `github_release` plus `github_asset_pattern` to a package entry. `version_url` can return `version`, `productVersion`, or Mozilla's `LATEST_FIREFOX_VERSION`; checksums may be in `sha256` or `sha256hash`, and Google Chrome's Version History response is also supported. For downloads that do not publish a checksum, `sha256_from_download: true` calculates SHA-256 from the official HTTPS download only when the version or URL changes. A metadata API may be used to find the latest release, but package download URLs should remain on the publisher's site. The scheduled GitHub Actions workflow refreshes these entries every six hours, commits catalog changes, and deploys the updated Pages site.

Use `preserve_download_url: true` when a version metadata API lists a different asset than the official publisher download URL in the catalog. With `sha256_from_download: true`, Nazark refreshes the checksum from the preserved publisher URL when its version changes.

Enable Pages once for this repository:

```bash
gh api --method POST repos/Nazar-git-ro/nazark-catalog/pages -f build_type=workflow
```

The Pages catalog is read-only. Catalog editing and checksum calculation remain in the local Nazark admin site.

Apple signing and notarization checks use macOS `codesign` and Gatekeeper (`spctl`). An architecture marked as supported in catalog metadata is publisher-provided; `nazark info` also reports the installed app binary architecture when detectable.

Use official publisher URLs and checksums. A checksum confirms file integrity against the value you entered; it does not establish publisher trust. Nazark never disables Gatekeeper or runs PKG installers. The web server listens on the local network; do not expose it directly to the public internet.

Data: `~/.nazark/`. Uninstall with `rm -rf ~/.nazark ~/bin/nazark`.
