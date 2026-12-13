import base64, json, os, sys, threading, webbrowser, hashlib, platform, re, secrets, shutil, socket, subprocess, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
H=Path.home(); B=H/'.nazark'; C=B/'catalog.json'; I=B/'installed.json'; D=B/'downloads'; A=H/'Applications'
CATALOG_REPO=os.environ.get('NAZARK_GITHUB_REPOSITORY','Nazar-git-ro/nazark-catalog')
CATALOG_BRANCH=os.environ.get('NAZARK_GITHUB_BRANCH','main')
def read(p, default):
    try: return json.loads(p.read_text())
    except Exception: return default
def write(p, obj):
    p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix('.tmp'); t.write_text(json.dumps(obj,indent=2,ensure_ascii=False)); t.replace(p)
def cat(): return read(C,[])
def ins(): return read(I,[])
ADMIN_PASSWORD=Path(os.environ.get('NAZARK_ADMIN_PASSWORD','')) if os.environ.get('NAZARK_ADMIN_PASSWORD') else B/'.admin-password'
def admin_password():
    if os.environ.get('NAZARK_ADMIN_PASSWORD'):
        return os.environ['NAZARK_ADMIN_PASSWORD']
    B.mkdir(parents=True,exist_ok=True)
    if not ADMIN_PASSWORD.exists():
        password=secrets.token_urlsafe(18)
        ADMIN_PASSWORD.write_text(password)
        ADMIN_PASSWORD.chmod(0o600)
    return ADMIN_PASSWORD.read_text().strip()
def is_admin(handler):
    token=handler.headers.get('X-Nazark-Admin','')
    if not token:
        cookie=handler.headers.get('Cookie','')
        match=re.search(r'(?:^|;\s*)nazark_admin=([^;]+)',cookie)
        token=match.group(1) if match else ''
    return secrets.compare_digest(token,admin_password())
def resolve_pid(value):
    value=value.strip().lower()
    for p in cat():
        if p.get('id','').lower()==value:
            return p['id']
    matches=[p for p in cat() if p.get('name','').strip().lower()==value]
    if len(matches)==1:
        return matches[0]['id']
    if len(matches)>1:
        raise ValueError('Знайдено кілька пакетів з такою назвою. Вкажи ID.')
    raise ValueError('Пакет не знайдено.')

def version_key(value):
    parts=re.findall(r'\d+|[a-zA-Z]+',str(value).strip().lower())
    base=[]
    prerelease=[]
    for part in parts:
        if part.isdigit() and not prerelease:
            base.append(int(part))
        else:
            prerelease.append((0,int(part)) if part.isdigit() else (1,part))
    if not base:
        return None
    while len(base)>1 and base[-1]==0:
        base.pop()
    return tuple(base),not prerelease,tuple(prerelease)

def is_outdated(installed,package):
    latest=version_key(package.get('version'))
    current=version_key(installed.get('version')) if installed else None
    return latest is not None and current is not None and latest>current

def outdated_packages():
    packages={p.get('id'):p for p in cat()}
    return [
        {**entry,'latest_version':packages[entry.get('id')]['version']}
        for entry in ins()
        if entry.get('id') in packages and is_outdated(entry,packages[entry['id']])
    ]

def merge_catalogs(local,remote,prefer_remote_versions=False):
    local_by_id={p['id']:p for p in local}
    merged=[]
    remote_ids=set()
    for package in remote:
        pid=package['id']
        remote_ids.add(pid)
        local_package=local_by_id.get(pid)
        if not local_package:
            merged.append(package)
            continue
        combined={**package,**local_package}
        remote_version=version_key(package.get('version'))
        local_version=version_key(local_package.get('version'))
        take_remote_versions=prefer_remote_versions or (
            remote_version is not None and local_version is not None and remote_version>local_version
        )
        if take_remote_versions:
            for key in ('version','url','sha256','size_mb'):
                if key in package:
                    combined[key]=package[key]
        merged.append(combined)
    merged.extend(package for package in local if package['id'] not in remote_ids)
    return merged

def fetch_catalog(source):
    u=urlparse(source)
    if u.scheme!='https' or not u.netloc:
        raise ValueError('Посилання на каталог має використовувати HTTPS.')
    result=subprocess.run([
        'curl','--fail','--location','--silent','--show-error','--connect-timeout','30',
        '--max-time','60','--user-agent','NazarkPackageManager/1.0','--output','-',source
    ],capture_output=True)
    if result.returncode:
        raise ValueError('Не вдалося завантажити віддалений каталог.')
    packages=json.loads(result.stdout.decode('utf-8'))
    if not isinstance(packages,list):
        raise ValueError('Віддалений каталог має містити JSON-масив.')
    for package in packages:
        validate(package)
    return packages

def publish_catalog(packages):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',CATALOG_REPO):
        raise ValueError('NAZARK_GITHUB_REPOSITORY має бути у форматі owner/repository.')
    if not re.fullmatch(r'[A-Za-z0-9._/-]+',CATALOG_BRANCH):
        raise ValueError('NAZARK_GITHUB_BRANCH містить неприпустимі символи.')
    path=f'repos/{CATALOG_REPO}/contents/catalog/catalog.json'
    try:
        current=subprocess.run(
            ['gh','api',path],capture_output=True,text=True,check=True
        )
        sha=json.loads(current.stdout)['sha']
    except FileNotFoundError as e:
        raise ValueError('Для синхронізації встановіть GitHub CLI (gh) і виконайте gh auth login.') from e
    except subprocess.CalledProcessError as e:
        detail=e.stderr.strip() or e.stdout.strip() or 'немає доступу до репозиторію'
        raise ValueError(f'Не вдалося прочитати GitHub каталог: {detail}') from e
    content=base64.b64encode(
        (json.dumps(packages,indent=2,ensure_ascii=False)+'\n').encode()
    ).decode()
    body=json.dumps({
        'message':'Sync Nazark catalog',
        'content':content,
        'sha':sha,
        'branch':CATALOG_BRANCH,
    }).encode()
    try:
        subprocess.run(
            ['gh','api','--method','PUT',path,'--input','-'],
            input=body,capture_output=True,check=True
        )
    except subprocess.CalledProcessError as e:
        detail=e.stderr.decode(errors='replace').strip() or e.stdout.decode(errors='replace').strip()
        raise ValueError(f'Не вдалося опублікувати каталог у GitHub: {detail or "перевірте gh auth status"}') from e
def validate(p):
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{1,63}',p.get('id','')): raise ValueError('Некоректний ID.')
    if not all(p.get(k) for k in ('name','version','url','sha256','type')): raise ValueError('Заповни всі обов’язкові поля.')
    u=urlparse(p['url'])
    if u.scheme!='https' or not u.netloc: raise ValueError('Потрібне HTTPS-посилання.')
    if not re.fullmatch(r'[0-9a-fA-F]{64}',p['sha256']): raise ValueError('SHA-256 має містити 64 hex-символи.')
    if p['type'] not in ('zip-app','dmg','pkg'): raise ValueError('Непідтримуваний тип.')
    for key in ('website','version_url'):
        if p.get(key) and (urlparse(p[key]).scheme!='https' or not urlparse(p[key]).netloc):
            raise ValueError(f'{key} має бути HTTPS-посиланням.')
    for key in ('screenshots',):
        if p.get(key) and not isinstance(p[key],list):
            raise ValueError(f'{key} має бути списком HTTPS-посилань.')
        for image in p.get(key,[]):
            if urlparse(image).scheme!='https' or not urlparse(image).netloc:
                raise ValueError('Знімки екрана мають бути HTTPS-посиланнями.')
    if p.get('github_release') and not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',p['github_release']):
        raise ValueError('github_release має бути у форматі owner/repository.')
    if p.get('supported_arches') and (not isinstance(p['supported_arches'],list) or any(x not in ('arm64','x86_64') for x in p['supported_arches'])):
        raise ValueError('supported_arches має містити arm64 та/або x86_64.')
def fetch_to_file(url,temp):
    subprocess.run([
        'curl','--fail','--location','--connect-timeout','30','--max-time','3600',
        '--user-agent','NazarkPackageManager/1.0','--output',str(temp),url
    ],check=True)
    if temp.stat().st_size>2*1024*1024*1024:
        raise ValueError('Перевищено ліміт 2 ГБ.')
    h=hashlib.sha256()
    with temp.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()

class DownloadCancelled(Exception):
    pass

def hash_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()

def format_bytes(size):
    value=float(size)
    for unit in ('B','KB','MB','GB'):
        if value<1024 or unit=='GB': return f'{value:.1f} {unit}'
        value/=1024

def download_resumable(url,partial,headers,progress,initial_size):
    process=subprocess.Popen([
        'curl','--fail','--location','--silent','--show-error','--connect-timeout','30',
        '--max-time','3600','--user-agent','NazarkPackageManager/1.0',
        '--continue-at','-','--dump-header',str(headers),'--output',str(partial),url
    ],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    started=time.monotonic()
    last_emit=0.0
    try:
        while process.poll() is None:
            current=partial.stat().st_size if partial.exists() else initial_size
            elapsed=max(time.monotonic()-started,.001)
            speed=max(0,current-initial_size)/elapsed
            header_text=headers.read_text(errors='replace') if headers.exists() else ''
            ranges=re.findall(r'(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)',header_text)
            lengths=re.findall(r'(?im)^content-length:\s*(\d+)',header_text)
            total=int(ranges[-1]) if ranges else initial_size+int(lengths[-1]) if lengths and initial_size else int(lengths[-1]) if lengths else 0
            if time.monotonic()-last_emit>=.5:
                percent=min(100,int(current*100/total)) if total else None
                rate=f'{format_bytes(int(speed))}/с' if speed else 'очікую дані'
                eta=f' · ~{int((total-current)/speed)} с' if total and speed>0 else ''
                amount=f'{percent}%' if percent is not None else format_bytes(current)
                report_progress(progress,'download',f'Завантаження: {amount} · {rate}{eta}')
                last_emit=time.monotonic()
            time.sleep(.2)
    except KeyboardInterrupt as e:
        process.terminate()
        process.wait()
        raise DownloadCancelled('Завантаження скасовано. Повтори команду, щоб продовжити.') from e
    stderr=process.communicate()[1].decode(errors='replace').strip()
    if process.returncode:
        raise ValueError(f'Помилка завантаження (curl {process.returncode}): {stderr or "невідома помилка"}. Частковий файл збережено.')
    if partial.stat().st_size>2*1024*1024*1024:
        raise ValueError('Перевищено ліміт 2 ГБ.')

def report_progress(progress,stage,message):
    if progress:
        progress(stage,message)
def download(p,progress=None):
    validate(p)
    D.mkdir(parents=True,exist_ok=True)
    ext={'zip-app':'.zip','dmg':'.dmg','pkg':'.pkg'}[p['type']]
    target=D/(p['id']+ext)
    partial=target.with_name(target.name+'.part')
    metadata=target.with_name(target.name+'.part.json')
    headers=D/f'.{p["id"]}-{secrets.token_hex(5)}.headers'
    expected={'url':p['url'],'sha256':p['sha256'].lower()}
    try:
        previous=json.loads(metadata.read_text()) if metadata.exists() else None
    except (OSError,json.JSONDecodeError):
        previous=None
    if previous!=expected:
        partial.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
    metadata.write_text(json.dumps(expected))
    partial.touch(exist_ok=True)
    try:
        if partial.stat().st_size and hash_file(partial).lower()==expected['sha256']:
            partial.replace(target)
            metadata.unlink(missing_ok=True)
            report_progress(progress,'verified','Знайдено завершене завантаження; SHA-256 перевірено.')
            return target
        initial_size=partial.stat().st_size
        download_resumable(p['url'],partial,headers,progress,initial_size)
        report_progress(progress,'verify','Перевіряю SHA-256…')
        actual=hash_file(partial)
    finally:
        headers.unlink(missing_ok=True)
    if actual.lower()!=p['sha256'].lower():
        partial.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 не збігається; файл відхилено. Очікувалось: {p['sha256'].lower()}, отримано: {actual}. Перерахуй SHA-256 і перевір, що посилання веде на незмінний файл.")
    report_progress(progress,'verified','Файл перевірено. Готую встановлення…')
    partial.replace(target)
    metadata.unlink(missing_ok=True)
    return target
def choose_app_location():
    print('Куди встановлювати програму?')
    print('  1. ~/Applications')
    print('  2. /Applications')
    choice=input('Вибір [1]: ').strip() or '1'
    if choice=='2': return Path('/Applications')
    if choice!='1': raise ValueError('Невірний вибір папки.')
    return Path.home()/'Applications'

def find_app_bundles(roots, package):
    candidates={app for root in roots for app in root.rglob('*.app') if app.is_dir()}
    top_level=[
        app for app in candidates
        if not any(parent in candidates for parent in app.parents if parent!=app)
    ]
    if len(top_level)<=1:
        return top_level
    terms=[package.get('id',''),package.get('name','')]
    normalized=lambda value: re.sub(r'[^a-z0-9]','',value.lower())
    matches=[
        app for app in top_level
        if any(normalized(term) and normalized(term) in normalized(app.stem) for term in terms)
    ]
    return matches if len(matches)==1 else top_level

def normalize_install_location(location):
    allowed=(Path.home()/'Applications',Path('/Applications'))
    if location is None:
        location=choose_app_location()
    if isinstance(location,str):
        if location=='~/Applications':
            location=allowed[0]
        else:
            location=Path(location).expanduser()
    if not isinstance(location,Path):
        raise ValueError('Некоректна папка встановлення.')
    target=location.expanduser().resolve()
    if target not in {p.resolve() for p in allowed}:
        raise ValueError('Можна встановлювати лише в ~/Applications або /Applications.')
    return target

def install_bundle(source,destination):
    destination.parent.mkdir(parents=True,exist_ok=True)
    work=Path(tempfile.mkdtemp(prefix='.nazark-install-',dir=destination.parent))
    staged=work/source.name
    backup=work/'previous-install'
    moved_old=False
    try:
        shutil.copytree(source,staged,symlinks=True)
        if destination.exists() or destination.is_symlink():
            os.replace(destination,backup)
            moved_old=True
        os.replace(staged,destination)
    except Exception as original_error:
        if moved_old and backup.exists() and not destination.exists():
            try:
                os.replace(backup,destination)
            except OSError as restore_error:
                raise RuntimeError(
                    f'{original_error}; попередню програму збережено в {backup}, '
                    f'але не вдалося повернути її на місце: {restore_error}'
                ) from original_error
        try:
            shutil.rmtree(work)
        except OSError as cleanup_error:
            raise RuntimeError(
                f'{original_error}; не вдалося очистити тимчасові файли: {cleanup_error}'
            ) from original_error
        raise
    return work,backup if moved_old else None

def remove_path(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)

INSTALL_LOCKS={}
INSTALL_LOCKS_LOCK=threading.Lock()
INSTALL_STATE_LOCK=threading.Lock()
def install_lock(destination):
    key=str(destination.resolve())
    with INSTALL_LOCKS_LOCK:
        return INSTALL_LOCKS.setdefault(key,threading.Lock())

def install(pid, location=None, progress=None):
    pid=resolve_pid(pid)
    p=next((x for x in cat() if x['id']==pid),None)
    if not p: raise ValueError('Пакет не знайдено.')
    if location is None:
        existing=next((x for x in ins() if x.get('id')==pid),None)
        location=Path(existing['path']).parent if existing and existing.get('path') else None
    target_location=normalize_install_location(location)
    f=download(p,progress)
    target_location.mkdir(parents=True,exist_ok=True)
    mount_points=[]
    temp_dir=None
    try:
        if p['type']=='zip-app':
            report_progress(progress,'prepare','Розпаковую ZIP…')
            with zipfile.ZipFile(f) as z:
                names=z.namelist()
                if any(Path(n).is_absolute() or '..' in Path(n).parts for n in names): raise ValueError('Небезпечні шляхи в архіві.')
                roots=sorted({n.split('/')[0] for n in names if '.app/' in n and n.split('/')[0].endswith('.app')})
                if len(roots)!=1: raise ValueError('ZIP має містити рівно один .app bundle.')
                temp_dir=tempfile.TemporaryDirectory(dir=B)
                z.extractall(temp_dir.name)
                source=Path(temp_dir.name)/roots[0]
        elif p['type']=='dmg':
            report_progress(progress,'prepare','Відкриваю образ DMG…')
            result=subprocess.run(['hdiutil','attach','-nobrowse','-readonly','-plist',str(f)],capture_output=True,text=True,check=True)
            import plistlib
            mounted=plistlib.loads(result.stdout.encode())
            mount_points=[Path(x['mount-point']) for x in mounted.get('system-entities',[]) if x.get('mount-point')]
            apps=sorted(find_app_bundles(mount_points,p),key=str)
            if len(apps)!=1:
                names=', '.join(app.name for app in apps)
                raise ValueError(f'Не вдалося однозначно вибрати .app у DMG: знайдено {len(apps)} ({names or "жодної"}).')
            source=apps[0]
        else:
            return {'message':f'Завантажено й перевірено: {f}. Відкрий вручну у Finder.'}
        destination=target_location/source.name
        report_progress(progress,'install','Встановлюю програму…')
        with install_lock(destination):
            existing=next((x for x in ins() if x.get('id')==pid),None)
            tracked_path=Path(existing['path']).resolve() if existing and existing.get('path') else None
            if (destination.exists() or destination.is_symlink()) and tracked_path!=destination.resolve():
                raise ValueError(
                    f'{source.name} вже існує в {target_location}, але не зареєстрована як ця програма. '
                    'Nazark не замінить її автоматично.'
                )
            work,backup=install_bundle(source,destination)
            try:
                with INSTALL_STATE_LOCK:
                    write(I,[x for x in ins() if x['id']!=pid]+[{'id':pid,'name':p['name'],'version':p['version'],'path':str(destination)}])
            except Exception as write_error:
                try:
                    remove_path(destination)
                    if backup and backup.exists(): os.replace(backup,destination)
                    shutil.rmtree(work)
                except Exception as rollback_error:
                    raise RuntimeError(
                        f'{write_error}; відкат не завершився ({rollback_error}). '
                        f'Резервна копія: {backup if backup else "відсутня"}'
                    ) from write_error
                raise
            warning=None
            try:
                if backup and backup.exists(): remove_path(backup)
                shutil.rmtree(work)
            except OSError as cleanup_error:
                warning=f'Попередню версію або тимчасові файли не вдалося прибрати: {cleanup_error}'
    finally:
        for mount in mount_points:
            subprocess.run(['hdiutil','detach',str(mount),'-quiet'],capture_output=True)
        if temp_dir is not None: temp_dir.cleanup()
    report_progress(progress,'done','Встановлення завершено.')
    message=f'Встановлено: {source.name}'
    if warning: message+=f' {warning}'
    return {'message':message}

def install_progress(stage,message):
    print(f'[{stage}] {message}',flush=True)

def remove(pid):
    pid=resolve_pid(pid)
    x=next((v for v in ins() if v['id']==pid),None)
    if not x: raise ValueError('Не знайдено серед встановлених Nazark.')
    p=Path(x['path']).resolve()
    if not any(root.resolve() in p.parents for root in (A,Path('/Applications'))) or p.suffix!='.app':
        raise ValueError('Шлях поза дозволеною папкою.')
    if p.exists(): shutil.rmtree(p)
    write(I,[v for v in ins() if v['id']!=pid]); return {'message':'Програму видалено.'}

def search(query=''):
    query=query.strip().lower()
    return [p for p in cat() if not query or any(query in str(p.get(k,'')).lower()
            for k in ('id','name','description','type'))]

def package_info(pid):
    pid=resolve_pid(pid)
    p=next((x for x in cat() if x['id']==pid),None)
    if not p: raise ValueError('Пакет не знайдено.')
    installed=next((x for x in ins() if x['id']==pid),None)
    return {**p,'installed':bool(installed),'installed_version':installed.get('version') if installed else None}

def app_security(path):
    if sys.platform!='darwin':
        return {'signed':None,'notarized':None,'message':'Перевірка підпису доступна лише на macOS.'}
    signature=subprocess.run(['codesign','--verify','--deep','--strict',str(path)],capture_output=True,text=True)
    assessment=subprocess.run(['spctl','--assess','--type','execute','--verbose=2',str(path)],capture_output=True,text=True)
    details=(assessment.stderr or assessment.stdout).strip()
    return {
        'signed':signature.returncode==0,
        'notarized':assessment.returncode==0 and 'Notarized Developer ID' in details,
        'gatekeeper':assessment.returncode==0,
        'message':details or (signature.stderr or signature.stdout).strip()
    }

def app_architectures(path):
    if sys.platform!='darwin':
        return []
    try:
        import plistlib
        info=plistlib.loads((path/'Contents/Info.plist').read_bytes())
        executable=info.get('CFBundleExecutable')
        binary=path/'Contents'/'MacOS'/executable if executable else None
        if not binary or not binary.is_file(): return []
        result=subprocess.run(['lipo','-archs',str(binary)],capture_output=True,text=True,check=True)
        return result.stdout.split()
    except (OSError,ValueError,TypeError,subprocess.CalledProcessError):
        return []

def launch_package(pid):
    pid=resolve_pid(pid)
    entry=next((x for x in ins() if x.get('id')==pid),None)
    if not entry: raise ValueError('Програму ще не встановлено через Nazark.')
    path=Path(entry['path']).resolve()
    if not path.is_dir() or path.suffix!='.app':
        raise ValueError('Зареєстрований шлях до програми більше не існує.')
    if sys.platform!='darwin':
        raise ValueError('Запуск програм підтримується лише на macOS.')
    subprocess.run(['open',str(path)],check=True)
    return {'message':f'Запускаю {entry["name"]}.'}

def cache_entries():
    if not D.exists(): return []
    items=[]
    for path in D.iterdir():
        if path.is_file() and not path.name.endswith('.headers'):
            items.append({'name':path.name,'path':str(path),'bytes':path.stat().st_size})
    return items

def cleanup_cache():
    items=cache_entries()
    removed=0
    for item in items:
        Path(item['path']).unlink(missing_ok=True)
        removed+=item['bytes']
    return {'files':len(items),'bytes':removed}

def check_signature(pid):
    pid=resolve_pid(pid)
    entry=next((x for x in ins() if x.get('id')==pid),None)
    if not entry: raise ValueError('Програму ще не встановлено через Nazark.')
    path=Path(entry['path']).resolve()
    if not path.is_dir() or path.suffix!='.app': raise ValueError('Встановлений .app не знайдено.')
    return app_security(path)

def update_catalog():
    source=os.environ.get(
        'NAZARK_CATALOG_URL',
        'https://raw.githubusercontent.com/Nazar-git-ro/nazark-catalog/main/catalog/catalog.json'
    ).strip()
    remote=fetch_catalog(source)
    local=cat()
    if not isinstance(local,list):
        raise ValueError('Локальний каталог має містити JSON-масив.')
    for package in local:
        validate(package)
    packages=merge_catalogs(local,remote,prefer_remote_versions=True)
    write(C,packages)
    return {'message':f'Каталог оновлено: {len(packages)} пакетів; локальні записи збережено.'}

def sync_catalog(exclude_ids=()):
    local=cat()
    if not isinstance(local,list):
        raise ValueError('Локальний каталог має містити JSON-масив.')
    for package in local:
        validate(package)
    source=os.environ.get(
        'NAZARK_CATALOG_URL',
        'https://raw.githubusercontent.com/Nazar-git-ro/nazark-catalog/main/catalog/catalog.json'
    ).strip()
    remote=fetch_catalog(source)
    packages=merge_catalogs(local,remote)
    excluded=set(exclude_ids)
    if excluded:
        packages=[package for package in packages if package['id'] not in excluded]
    write(C,packages)
    publish_catalog(packages)
    return {'message':f'Синхронізовано з GitHub: {len(packages)} пакетів.'}

class Handler(BaseHTTPRequestHandler):
    def out(self,o,status=200):
        b=json.dumps(o,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=self.path.split('?')[0]
        if path=='/api/catalog': return self.out(cat())
        if path=='/api/installed':
            if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
            packages={p.get('id'):p for p in cat()}
            entries=[]
            for entry in ins():
                package=packages.get(entry.get('id'))
                path=Path(entry['path']) if entry.get('path') else None
                entries.append({**entry,'latest_version':package.get('version') if package else None,
                                'outdated':is_outdated(entry,package) if package else False,
                                'architectures':app_architectures(path) if path and path.is_dir() else []})
            return self.out(entries)
        if path=='/api/package':
            query=parse_qs(urlparse(self.path).query)
            try: return self.out(package_info(query.get('id',[''])[0]))
            except ValueError as e: return self.out({'error':str(e)},404)
        if path=='/api/cache':
            if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
            return self.out(cache_entries())
        if path in ('/','/index.html'):
            web_file=H/'.nazark/web/index.html'
            if not web_file.exists(): return self.send_error(404)
            b=web_file.read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b); return
        self.send_error(404)
    def do_POST(self):
        try:
            n=int(self.headers.get('Content-Length','0'))
            if n>100000: return self.out({'error':'Запит завеликий.'},413)
            d=json.loads(self.rfile.read(n) or b'{}'); path=self.path
            if path=='/api/login':
                if secrets.compare_digest(str(d.get('password','')),admin_password()):
                    self.send_response(200)
                    self.send_header('Content-Type','application/json; charset=utf-8')
                    self.send_header('Set-Cookie',f'nazark_admin={admin_password()}; HttpOnly; SameSite=Strict; Path=/')
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')
                    return
                return self.out({'error':'Невірний пароль адміністратора.'},401)
            if path=='/api/logout':
                self.send_response(200)
                self.send_header('Set-Cookie','nazark_admin=; HttpOnly; Max-Age=0; Path=/')
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                return
            if path=='/api/catalog':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                validate(d)
                previous=next((x for x in cat() if x.get('id')==d['id']),None)
                if previous and previous.get('version')!=d.get('version'):
                    d['version_updated_at']=datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
                elif previous and previous.get('version_updated_at'):
                    d['version_updated_at']=previous['version_updated_at']
                packages=[x for x in cat() if x['id']!=d['id']]
                packages.append(d)
                write(C,packages)
                try:
                    return self.out({'ok':True,**sync_catalog()})
                except (ValueError,OSError,subprocess.CalledProcessError) as e:
                    return self.out({'error':f'Збережено локально, але синхронізація з GitHub не вдалася: {e}',
                                     'saved_locally':True},502)
            if path=='/api/remove':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(remove(d.get('id','')))
            if path=='/api/open':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(launch_package(d.get('id','')))
            if path=='/api/signature':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(check_signature(d.get('id','')))
            if path=='/api/cache/clean':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(cleanup_cache())
            if path=='/api/delete':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                pid=d.get('id')
                write(C,[x for x in cat() if x['id']!=pid])
                try:
                    return self.out({'ok':True,**sync_catalog(exclude_ids=(pid,))})
                except (ValueError,OSError,subprocess.CalledProcessError) as e:
                    return self.out({'error':f'Видалено локально, але GitHub не синхронізовано: {e}',
                                     'saved_locally':True},502)
            if path=='/api/checksum':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                u=urlparse(d.get('url',''))
                if u.scheme!='https' or not u.netloc: return self.out({'error':'Потрібне HTTPS-посилання.'},400)
                B.mkdir(parents=True,exist_ok=True)
                fd,temp_name=tempfile.mkstemp(dir=B,prefix='.checksum-',suffix='.tmp')
                os.close(fd)
                temp=Path(temp_name)
                try:
                    digest=fetch_to_file(d['url'],temp)
                    return self.out({'sha256':digest,'bytes':temp.stat().st_size})
                except Exception as e:
                    return self.out({'error':f'Не вдалося завантажити файл: {e}'},400)
                finally:
                    temp.unlink(missing_ok=True)
            if path=='/api/update':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(update_catalog())
            if path=='/api/sync':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(sync_catalog())
            return self.out({'error':'Невідомий маршрут.'},404)
        except Exception as e: return self.out({'error':str(e)},400)
    def log_message(self,*a): pass
def serve(openit=True):
    try:
        probe=socket.create_connection(('127.0.0.1',8765),timeout=.25)
        probe.close()
        print('Nazark уже запущено: http://127.0.0.1:8765')
        if openit: webbrowser.open('http://127.0.0.1:8765')
        return
    except OSError:
        pass
    bind=os.environ.get('NAZARK_BIND','0.0.0.0')
    s=ThreadingHTTPServer((bind,8765),Handler)
    s.daemon_threads=True
    password=admin_password()
    print(f'Адмін-пароль: {password}')
    print('Nazark: http://127.0.0.1:8765 — Ctrl+C для зупинки')
    if bind!='127.0.0.1':
        try:
            ip=subprocess.run(['ipconfig','getifaddr','en0'],capture_output=True,text=True).stdout.strip()
            if ip: print(f'Локальна мережа: http://{ip}:8765')
        except Exception: pass
    if openit: threading.Timer(.7,lambda:webbrowser.open('http://127.0.0.1:8765')).start()
    try: s.serve_forever()
    except KeyboardInterrupt: pass
    finally: s.server_close()
def main():
    args=sys.argv[1:] or ['web']
    command=args[0].lower()
    try:
        if command=='help':
            print('Команди:')
            print('  nazark | nazark serve       Відкрити веб-інтерфейс')
            print('  nazark <назва|id>           Встановити пакет однією командою')
            print('  nazark search <запит>       Пошук у каталозі')
            print('  nazark info <назва|id>      Інформація про пакет')
            print('  nazark install <назва|id>   Встановити пакет')
            print('  nazark uninstall <назва|id> Видалити пакет')
            print('  nazark upgrade [назва|id]   Оновити пакет або всі встановлені')
            print('  nazark update               Оновити каталог')
            print('  nazark outdated             Показати доступні оновлення')
            print('  nazark open <назва|id>      Запустити встановлену програму')
            print('  nazark signature <назва|id> Перевірити підпис і notarization')
            print('  nazark cache [clean]        Показати або очистити кеш')
            print('  nazark sync                 Синхронізувати каталог із GitHub')
            print('  nazark list                 Показати встановлене')
            print('  nazark catalog              Показати весь каталог')
        elif command in ('web','serve'):
            serve(command=='web')
        elif command=='list':
            print('\n'.join(f"{x['name']} {x['version']} — {x['path']}" for x in ins()) or 'Ще нічого не встановлено.')
        elif command=='catalog':
            print('\n'.join(f"{x['id']}: {x['name']} {x['version']}" for x in cat()) or 'Каталог порожній.')
        elif command=='search':
            results=search(' '.join(args[1:]))
            print('\n'.join(f"{x['id']}: {x['name']} {x['version']} [{x['type']}]" for x in results) or 'Нічого не знайдено.')
        elif command=='info':
            if len(args)<2: raise ValueError('Вкажи ID пакета: nazark info <id>')
            p=package_info(args[1])
            print(f"{p['id']}: {p['name']} {p['version']}")
            print(f"Тип: {p['type']}")
            if p.get('description'): print(p['description'])
            print(f"Встановлено: {'так' if p['installed'] else 'ні'}")
            for key,label in (('publisher','Видавець'),('website','Сайт'),('license','Ліцензія'),('category','Категорія'),('size_mb','Розмір')):
                if p.get(key): print(f'{label}: {p[key]}')
            print(f"Архітектури: {', '.join(p.get('supported_arches',[])) or 'не вказано'}")
            supported=p.get('supported_arches',[])
            if supported:
                machine='arm64' if platform.machine() in ('arm64','aarch64') else 'x86_64' if platform.machine() in ('x86_64','AMD64') else platform.machine()
                print(f"Цей Mac ({machine}): {'сумісний' if machine in supported else 'несумісний'}")
            if p.get('screenshots'): print(f"Знімки екрана: {', '.join(p['screenshots'])}")
            if p.get('website'): print(f"Сайт видавця: {p['website']}")
            if p.get('github_release'): print(f"Джерело версій: GitHub {p['github_release']}")
            if p.get('version_url'): print(f"Джерело версій: {p['version_url']}")
            installed=next((x for x in ins() if x['id']==p['id']),None)
            if installed:
                arches=app_architectures(Path(installed['path']))
                if arches: print(f"Архітектура встановленого застосунку: {', '.join(arches)}")
        elif command=='install':
            if len(args)<2: raise ValueError('Вкажи ID пакета: nazark install <id>')
            for pid in args[1:]: print(install(pid,progress=install_progress)['message'])
        elif command in ('uninstall','remove'):
            if len(args)<2: raise ValueError('Вкажи ID пакета: nazark uninstall <id>')
            for pid in args[1:]: print(remove(pid)['message'])
        elif command=='upgrade':
            print(update_catalog()['message'])
            if args[1:]:
                ids=[resolve_pid(x) for x in args[1:]]
            else:
                available=outdated_packages()
                ids=[x['id'] for x in available]
                if available:
                    for x in available:
                        print(f"{x['name']}: {x['version']} → {x['latest_version']}")
            if not ids:
                print('Усі встановлені програми актуальні.')
            else:
                for pid in ids: print(install(pid,progress=install_progress)['message'])
        elif command=='outdated':
            print(update_catalog()['message'])
            available=outdated_packages()
            print('\n'.join(f"{x['id']}: {x['version']} → {x['latest_version']}" for x in available) or 'Усі встановлені програми актуальні.')
        elif command=='open':
            if len(args)<2: raise ValueError('Вкажи програму: nazark open <id>')
            print(launch_package(args[1])['message'])
        elif command=='signature':
            if len(args)<2: raise ValueError('Вкажи програму: nazark signature <id>')
            status=check_signature(args[1])
            print(f"Підпис дійсний: {'так' if status['signed'] else 'ні'}")
            print(f"Gatekeeper: {'прийнято' if status['gatekeeper'] else 'відхилено'}")
            print(f"Notarization: {'так' if status['notarized'] else 'не підтверджено'}")
            if status.get('message'): print(status['message'])
        elif command=='cache':
            if len(args)>1 and args[1]=='clean':
                result=cleanup_cache()
                print(f"Видалено {result['files']} файлів, звільнено {format_bytes(result['bytes'])}.")
            else:
                items=cache_entries()
                print('\n'.join(f"{x['name']} — {format_bytes(x['bytes'])}" for x in items) or 'Кеш порожній.')
                print(f"Разом: {format_bytes(sum(x['bytes'] for x in items))}")
        elif command=='update':
            print(update_catalog()['message'])
        elif command=='sync':
            print(sync_catalog()['message'])
        else:
            if len(args)==1 and re.fullmatch(r'[a-z0-9][a-z0-9._-]{1,63}',command):
                print(install(command,progress=install_progress)['message'])
                return 0
            print('Команди:')
            print('  nazark | nazark serve       Відкрити веб-інтерфейс')
            print('  nazark <id>                 Встановити пакет однією командою')
            print('  nazark search <запит>       Пошук у каталозі')
            print('  nazark info <id>            Інформація про пакет')
            print('  nazark install <id> [...]   Встановити один або кілька пакетів')
            print('  nazark uninstall <id> [...] Видалити пакети')
            print('  nazark upgrade [id]         Оновити пакет або всі встановлені')
            print('  nazark update               Оновити віддалений каталог')
            print('  nazark list                 Показати встановлене')
            print('  nazark catalog              Показати весь каталог')
    except (DownloadCancelled,ValueError, json.JSONDecodeError, OSError,subprocess.CalledProcessError) as e:
        print(f'Помилка: {e}',file=sys.stderr)
        return 1
    return 0
if __name__=='__main__': raise SystemExit(main())
