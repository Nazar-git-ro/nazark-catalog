import json, os, sys, threading, webbrowser, hashlib, re, secrets, shutil, socket, subprocess, tempfile, zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
H=Path.home(); B=H/'.nazark'; C=B/'catalog.json'; I=B/'installed.json'; D=B/'downloads'; A=H/'Applications'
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
def validate(p):
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{1,63}',p.get('id','')): raise ValueError('Некоректний ID.')
    if not all(p.get(k) for k in ('name','version','url','sha256','type')): raise ValueError('Заповни всі обов’язкові поля.')
    u=urlparse(p['url'])
    if u.scheme!='https' or not u.netloc: raise ValueError('Потрібне HTTPS-посилання.')
    if not re.fullmatch(r'[0-9a-fA-F]{64}',p['sha256']): raise ValueError('SHA-256 має містити 64 hex-символи.')
    if p['type'] not in ('zip-app','dmg','pkg'): raise ValueError('Непідтримуваний тип.')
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
def report_progress(progress,stage,message):
    if progress:
        progress(stage,message)
def download(p,progress=None):
    validate(p); D.mkdir(parents=True,exist_ok=True); ext={'zip-app':'.zip','dmg':'.dmg','pkg':'.pkg'}[p['type']]; target=D/(p['id']+ext)
    fd,temp_name=tempfile.mkstemp(dir=D,prefix='.download-',suffix='.tmp')
    os.close(fd)
    temp=Path(temp_name)
    try:
        report_progress(progress,'download','Завантажую інсталятор…')
        actual=fetch_to_file(p['url'],temp)
    except subprocess.CalledProcessError as e:
        temp.unlink(missing_ok=True)
        raise ValueError('Не вдалося завантажити файл через curl.') from e
    except Exception:
        temp.unlink(missing_ok=True); raise
    if actual.lower()!=p['sha256'].lower():
        temp.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 не збігається; файл відхилено. Очікувалось: {p['sha256'].lower()}, отримано: {actual}. Перерахуй SHA-256 і перевір, що посилання веде на незмінний файл.")
    report_progress(progress,'verified','Файл перевірено. Готую встановлення…')
    temp.replace(target); return target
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

INSTALL_JOBS={}
INSTALL_JOBS_LOCK=threading.Lock()
def start_install_job(pid,location):
    pid=resolve_pid(pid)
    location=normalize_install_location(location or '~/Applications')
    job_id=secrets.token_urlsafe(18)
    job={'state':'running','stage':'starting','message':'Готую встановлення…'}
    with INSTALL_JOBS_LOCK:
        completed=[key for key,value in INSTALL_JOBS.items() if value['state']!='running']
        while len(INSTALL_JOBS)>=64 and completed:
            del INSTALL_JOBS[completed.pop(0)]
        if len(INSTALL_JOBS)>=64:
            raise ValueError('Забагато одночасних встановлень. Спробуй пізніше.')
        INSTALL_JOBS[job_id]=job
    def update(stage,message):
        with INSTALL_JOBS_LOCK:
            current=INSTALL_JOBS.get(job_id)
            if current: current.update(stage=stage,message=message)
    def run():
        try:
            result=install(pid,location,update)
            update('done',result['message'])
            with INSTALL_JOBS_LOCK: job['state']='success'
        except Exception as e:
            update('error',str(e))
            with INSTALL_JOBS_LOCK: job['state']='error'
    threading.Thread(target=run,daemon=True).start()
    return job_id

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

def update_catalog():
    source=os.environ.get(
        'NAZARK_CATALOG_URL',
        'https://raw.githubusercontent.com/Nazar-git-ro/nazark-catalog/main/catalog/catalog.json'
    ).strip()
    u=urlparse(source)
    if u.scheme!='https' or not u.netloc:
        raise ValueError('NAZARK_CATALOG_URL має бути HTTPS-посиланням.')
    result=subprocess.run(['curl','--fail','--location','--silent','--show-error','--connect-timeout','30','--max-time','60','--user-agent','NazarkPackageManager/1.0','--output','-',source],capture_output=True)
    if result.returncode!=0:
        raise ValueError('Не вдалося завантажити віддалений каталог.')
    packages=json.loads(result.stdout.decode('utf-8'))
    if not isinstance(packages,list):
        raise ValueError('Віддалений каталог має містити JSON-масив.')
    for p in packages:
        validate(p)
    write(C,packages)
    return {'message':f'Каталог оновлено: {len(packages)} пакетів.'}
class Handler(BaseHTTPRequestHandler):
    def out(self,o,status=200):
        b=json.dumps(o,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=self.path.split('?')[0]
        if path=='/api/catalog': return self.out(cat())
        if path=='/api/installed': return self.out(ins())
        if path=='/api/install-status':
            job_id=parse_qs(urlparse(self.path).query).get('id',[''])[0]
            with INSTALL_JOBS_LOCK:
                job=INSTALL_JOBS.get(job_id)
                if job: job=job.copy()
            return self.out(job or {'error':'Завдання встановлення не знайдено.'},200 if job else 404)
        if path in ('/','/index.html'):
            b=(H/'.nazark/web/index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b); return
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
                validate(d); a=[x for x in cat() if x['id']!=d['id']]; a.append(d); write(C,a); return self.out({'ok':True})
            if path=='/api/install':
                job_id=start_install_job(d.get('id',''),d.get('location'))
                return self.out({'job_id':job_id},202)
            if path=='/api/remove':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                return self.out(remove(d.get('id','')))
            if path=='/api/delete':
                if not is_admin(self): return self.out({'error':'Потрібна авторизація адміністратора.'},401)
                write(C,[x for x in cat() if x['id']!=d.get('id')]); return self.out({'ok':True})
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
        elif command=='install':
            if len(args)<2: raise ValueError('Вкажи ID пакета: nazark install <id>')
            for pid in args[1:]: print(install(pid,progress=install_progress)['message'])
        elif command in ('uninstall','remove'):
            if len(args)<2: raise ValueError('Вкажи ID пакета: nazark uninstall <id>')
            for pid in args[1:]: print(remove(pid)['message'])
        elif command=='upgrade':
            ids=args[1:] or [x['id'] for x in ins()]
            if not ids:
                print('Немає встановлених пакетів для оновлення.')
            else:
                for pid in ids: print(install(pid,progress=install_progress)['message'])
        elif command=='update':
            print(update_catalog()['message'])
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
    except (ValueError, json.JSONDecodeError, OSError) as e:
        print(f'Помилка: {e}',file=sys.stderr)
        return 1
    return 0
if __name__=='__main__': raise SystemExit(main())
