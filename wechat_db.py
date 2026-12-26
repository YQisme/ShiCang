"""Read the selected WeChat 4.x favorites database through SQLCipher."""
import ctypes
import datetime as dt
import os
from pathlib import Path
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from library import TYPES


SYNC_GUIDE_FLAG = ".hide-database-sync-guide"


def database_candidates():
    roots = [Path.home() / 'Documents' / 'xwechat_files']
    roots.extend(Path(f'{letter}:/xwechat_files') for letter in 'CDEFGHIJKLMNOPQRSTUVWXYZ')
    databases = []
    for root in roots:
        try:
            databases.extend(path for path in root.glob('*/db_storage/favorite/favorite.db')
                             if path.is_file())
        except OSError:
            return []
    return databases


def locate_database(previous):
    candidates = database_candidates()
    if len(candidates) == 1 and (not previous or not previous.is_file() or previous == candidates[0]):
        return candidates[0], None
    initial = previous if previous and previous.is_file() else next(iter(candidates), None)
    return None, initial


def cipher_candidates():
    roots = [Path(os.environ.get('ProgramFiles', 'C:/Program Files')),
             Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)'))]
    roots.extend(Path(f'{letter}:/') for letter in 'CDEFGHIJKLMNOPQRSTUVWXYZ')
    return [root / 'DB Browser for SQLite' / 'sqlcipher.dll' for root in roots
            if (root / 'DB Browser for SQLite' / 'sqlcipher.dll').is_file()]


def snapshot(database, directory):
    """Copy a stable encrypted DB/WAL pair; SQLite may rebuild its own SHM in temp."""
    target = directory / 'favorite.db'
    sources = [database, database.with_name(database.name + '-wal')]

    def signature():
        result = []
        for path in sources:
            try:
                info = path.stat()
                result.append((info.st_size, info.st_mtime_ns))
            except FileNotFoundError:
                result.append(None)
        return result

    for _ in range(5):
        before = signature()
        try:
            for path, info in zip(sources, before):
                dest = directory / path.name
                if info is None:
                    dest.unlink(missing_ok=True)
                else:
                    shutil.copyfile(path, dest)
            if before == signature():
                return target
        except FileNotFoundError:
            pass
        time.sleep(0.2)
    raise ValueError('微信正在更新收藏数据库，无法取得一致的快照，请稍后重试。')


def parse_favorite(local_id, kind, stamp, content, account):
    kind_name = TYPES.get(str(kind), '其他')
    text = content or ''
    title = description = url = ''
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        root = None
    if root is not None:
        def first(*paths):
            for path in paths:
                node = root.find(path)
                if node is not None and node.text and node.text.strip():
                    return node.text.strip()
            return ''
        title = first('./title', './weburlitem/title', './weburlitem/weburltitle',
                      './dataitem/datatitle', './/datatitle', './/title')
        description = first('./desc', './weburlitem/desc', './weburlitem/weburldesc',
                            './description', './/datadesc', './/desc')
        if kind_name == '文字':
            description = first('./desc', './text', './/desc', './/text') or description
        for candidate in (first('./weburlitem/link', './weburlitem/url', './weburlitem/weburl', './url'),
                          first('.//link', './/url', './/weburl', './/dataurl')):
            try:
                if urlsplit(candidate).scheme in ('https', 'http') and urlsplit(candidate).netloc:
                    url = candidate
                    break
            except ValueError:
                pass
        text = description or title or ' '.join(part.strip() for part in root.itertext() if part.strip())
    title = title or (text.splitlines()[0][:100] if text else kind_name)
    try:
        stamp = float(stamp or 0)
        date = dt.datetime.fromtimestamp(stamp / 1000 if stamp > 100000000000 else stamp).isoformat() if stamp else ''
    except (ValueError, OSError, OverflowError):
        date = ''
    return {'id': f'wechat-db:{local_id}', 'account': account, 'type': kind_name,
            'title': title, 'text': text, 'date': date, 'url': url}


def read_snapshot(database, dll_path, key, salt, account, progress=None):
    with os.add_dll_directory(str(dll_path.parent)):
        dll = ctypes.CDLL(str(dll_path))
    db = ctypes.c_void_p()
    dll.sqlite3_open_v2.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_char_p]
    dll.sqlite3_exec.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    dll.sqlite3_close.argtypes = [ctypes.c_void_p]
    rows = []
    tags_by_favorite = {}
    callback_error = []
    callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
                                    ctypes.POINTER(ctypes.c_char_p), ctypes.POINTER(ctypes.c_char_p))

    @callback_type
    def collect(_, count, values, columns):
        try:
            local_id, kind, stamp, content = [values[index].decode('utf-8', 'replace') if values[index] else ''
                                               for index in range(count)]
            rows.append(parse_favorite(local_id, kind, stamp, content, account))
            if progress and len(rows) % 100 == 0:
                progress(len(rows))
            return 0
        except Exception as exc:
            callback_error.append(exc)
            return 1

    @callback_type
    def collect_tag(_, count, values, columns):
        local_id = values[0].decode('utf-8', 'replace') if values[0] else ''
        name = values[1].decode('utf-8', 'replace').strip() if values[1] else ''
        if local_id and name:
            names = tags_by_favorite.setdefault(local_id, [])
            if name not in names:
                names.append(name)
        return 0

    # The target is an encrypted temporary snapshot, including its WAL.
    code = dll.sqlite3_open_v2(str(database).encode('utf-8'), ctypes.byref(db), 2, None)
    try:
        if code:
            raise ValueError('SQLCipher 无法打开收藏数据库快照。')
        for statement in (f'PRAGMA key = "x\'{key}{salt}\'";', 'PRAGMA cipher_compatibility=4;'):
            if dll.sqlite3_exec(db, statement.encode(), None, None, None):
                raise ValueError('SQLCipher 初始化失败。')
        sql = b'SELECT local_id,type,update_time,CAST(content AS TEXT) FROM fav_db_item'
        code = dll.sqlite3_exec(db, sql, collect, None, None)
        if callback_error:
            raise callback_error[0]
        if code:
            raise ValueError('收藏数据库读取失败，可能是版本不兼容或快照已损坏。')
        tag_sql = b'''SELECT f.local_id,t.name FROM fav_bind_tag_db_item b
            JOIN fav_db_item f ON f.local_id=b.fav_local_id
            JOIN fav_tag_db_item t ON t.local_id=b.tag_local_id
            WHERE b.op_code=1 ORDER BY f.local_id,t.seq,t.name'''
        if dll.sqlite3_exec(db, tag_sql, collect_tag, None, None) == 0:
            for row in rows:
                local_id = row['id'].removeprefix('wechat-db:')
                row['wechat_tags'] = tags_by_favorite.get(local_id, [])
        return rows
    finally:
        if db:
            dll.sqlite3_close(db)


def database_account(database):
    return Path(database).parent.parent.parent.name


def capture_database(database, dll_path, progress=None):
    from wechat_db_key import favorite_key
    database, dll_path = Path(database), Path(dll_path)
    if database.name.lower() != 'favorite.db' or not database.is_file():
        raise ValueError('请选择微信的 favorite.db 收藏数据库。')
    if dll_path.name.lower() != 'sqlcipher.dll' or not dll_path.is_file():
        raise ValueError('请选择 DB Browser for SQLCipher 自带的 sqlcipher.dll。')
    key, salt = favorite_key(database)
    account = database_account(database)
    with tempfile.TemporaryDirectory(prefix='shicang-favorites-') as temp:
        copy = snapshot(database, Path(temp))
        return read_snapshot(copy, dll_path, key, salt, account, progress)
