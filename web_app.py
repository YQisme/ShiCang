"""Local WebView desktop bridge for the existing favorites services."""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import sys
import threading
import time
from urllib.request import urlopen
import uuid
import webbrowser

from article_reader import article_url, reader_command, webview2_available, WEBVIEW2_DOWNLOAD
from window_geometry import remember_window
from library import Library, normalize, wechat_deletion_target
from wechat_db import SYNC_GUIDE_FLAG, capture_database, database_account, database_candidates, cipher_candidates
from wechat_ui import activate_weixin, capture_favorites, delete_wechat_favorites, current_wechat_account


class DesktopAPI:
    def __init__(self, database):
        self._database = Path(database)
        self._window = None
        self._updates = None
        if getattr(sys, 'frozen', False):
            from updates import Updates
            self._updates = Updates(self._database.parent)
        self._lock = threading.Lock()
        self._job = {"running": False, "message": "本地收藏库已就绪", "revision": 0}
        self._watch_source = None
        self._watch_stamp = None
        self._watch_since = 0
        self._auto_sync = False
        self._database_path = None
        self._cipher_path = None
        with self._library():
            pass

    @contextmanager
    def _library(self):
        library = Library(self._database)
        try:
            yield library
        finally:
            library.db.close()

    @staticmethod
    def _tags(row):
        source = json.loads(row['raw'])
        imported = source.get('wechat_tags')
        if not isinstance(imported, list):
            imported = (row['wechat_tags'] or '').split(', ')
        custom = (row['tags'] or '').replace('，', ',').split(',')
        return list(dict.fromkeys(tag.strip() for tag in (*imported, *custom) if isinstance(tag, str) and tag.strip()))

    @staticmethod
    def _delete_target(row):
        return wechat_deletion_target(row)

    def get_sort_preferences(self):
        with self._library() as library:
            return library.get_sort_preferences()

    def save_sort_preferences(self, column, ascending, type_ascending):
        with self._library() as library:
            library.save_sort_preferences(column, ascending, type_ascending)

    def statistics(self):
        months, kinds, tags = Counter(), Counter(), Counter()
        links = read = tagged = 0
        with self._library() as library:
            for row in library.db.execute("SELECT * FROM favorites WHERE deleted=0"):
                kinds[row['kind'] or '其他'] += 1
                if row['saved']:
                    months[row['saved'][:7]] += 1
                if row['url']:
                    links += 1
                    read += row['read_status'] == '已看'
                labels = self._tags(row)
                tags.update(labels)
                tagged += bool(labels)
        return dict(total=sum(kinds.values()), links=links, read=read, tagged=tagged,
                    months=months, kinds=kinds.most_common(), tags=tags.most_common(10))

    def list_items(self, scope='全部收藏', keyword='', kind='', start='', end='', ascending=True,
                   wechat_deleted_only=False, read_status='', opened_only=False, exclude=False):
        for value in (start, end):
            if value and date.fromisoformat(value).isoformat() != value:
                raise ValueError('请输入有效日期。')
        if start and end and start > end:
            raise ValueError('开始日期不能晚于结束日期。')
        deleted = scope == '回收站'
        with self._library() as library:
            rows = library.query(keyword, '' if kind == '全部类型' else kind, start, end, ascending, deleted, wechat_deleted_only, read_status)
            candidates = library.query(keyword, '' if kind == '全部类型' else kind, start, end,
                                       ascending, deleted) if read_status or wechat_deleted_only or opened_only else rows
            if exclude:
                excluded = {row['id'] for row in rows} if read_status or wechat_deleted_only else set()
                rows = [row for row in candidates if row['id'] not in excluded
                        and not (opened_only and row['opened'] and row['url'])]
            elif opened_only and not deleted:
                rows = [row for row in rows if row['opened'] and row['url']]
            scope_rows = rows
            if keyword or kind not in ('', '全部类型') or start or end or read_status or opened_only:
                scope_rows = library.query(deleted=deleted, wechat_deleted_only=wechat_deleted_only and not exclude)
            labels = sorted({tag for row in scope_rows for tag in self._tags(row)}, key=str.casefold)
            items = []
            for row in rows:
                target = self._delete_target(row)
                items.append({**{key: row[key] for key in ('id', 'title', 'saved', 'kind', 'url', 'wechat_deleted', 'read_status', 'opened')},
                              'labels': self._tags(row), 'can_delete_wechat': bool(target),
                              'delete_account': target['account'] if target and target['id'].startswith('wechat-db:') else ''})
            counts = {name: library.db.execute('SELECT count(*) FROM favorites WHERE ' + condition).fetchone()[0]
                      for name, condition in [('全部收藏', 'deleted=0'), ('回收站', 'deleted=1')]}
            filter_counts = {
                'opened': sum(bool(row['url']) and row['opened'] for row in candidates),
                'noLink': sum(not row['url'] for row in candidates),
                'read': sum(bool(row['url']) and row['read_status'] == '已看' for row in candidates),
                'unread': sum(bool(row['url']) and row['read_status'] == '待看' for row in candidates),
                'wechatDeleted': sum(row['wechat_deleted'] == 1 for row in candidates),
            }
            return {'filter_counts': filter_counts, 'items': items, 'kinds': library.kinds(), 'labels': labels, 'counts': counts}

    def get_item(self, key):
        with self._library() as library:
            row = library.db.execute('SELECT * FROM favorites WHERE id=?', (key,)).fetchone()
            if row is None:
                return None
            item = {name: row[name] for name in ('id', 'title', 'body', 'url', 'saved', 'kind', 'tags', 'note', 'wechat_tags', 'read_status')}
            return item

    def save(self, key, tags, note):
        with self._library() as library:
            library.edit(key, tags, note)

    def add_manual(self, title, url, kind, saved, body):
        title, url, body = title.strip(), url.strip(), body.strip()
        if not (title or url or body):
            raise ValueError('请至少填写标题、链接或内容。')
        if url:
            article_url(url)
        if date.fromisoformat(saved).isoformat() != saved:
            raise ValueError('日期格式应为 YYYY-MM-DD。')
        row = {'id': f'manual:{uuid.uuid4()}', 'title': title, 'url': url, 'type': kind, 'date': saved, 'text': body}
        with self._library() as library:
            library.ingest([row])
        return normalize(row)[0]

    def set_deleted(self, keys, deleted):
        with self._library() as library:
            library.set_deleted(list(dict.fromkeys(keys)), deleted)

    def purge(self, keys):
        with self._library() as library:
            return library.purge_trash(list(dict.fromkeys(keys)))

    def open_article(self, url, external=False, key=None):
        url = article_url(url)
        if external:
            webbrowser.open(url)
            return
        with tempfile.TemporaryDirectory(prefix='shicang-reader-') as directory:
            ready_file = Path(directory) / 'shown'
            command = reader_command(url, self._database, key, ready_file)
            process = subprocess.Popen(command, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if ready_file.is_file():
                    if key:
                        with self._library() as library:
                            library.mark_opened(key, url)
                    return
                if process.poll() is not None:
                    raise RuntimeError('内置阅读器未能启动，请重试。')
                time.sleep(.05)
            raise RuntimeError('内置阅读窗口启动超时，请检查是否已打开。')

    def copy_link(self, url):
        import win32clipboard
        import win32con
        url = article_url(url)
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(url, win32con.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()

    @staticmethod
    def _file_stamp(database):
        stamps = []
        for path in (database, database.with_name(database.name + '-wal')):
            try:
                info = path.stat()
                stamps.append((info.st_mtime_ns, info.st_size, info.st_ino))
            except OSError:
                stamps.append(None)
        return tuple(stamps)

    def set_auto_sync(self, enabled):
        with self._lock:
            if enabled and not self._watch_source:
                raise ValueError('请先成功执行一次数据库同步。')
            self._auto_sync = bool(enabled)
            self._watch_since = None
            if enabled and self._file_stamp(self._watch_source[0]) != self._watch_stamp:
                self._watch_since = time.monotonic()
        return self._auto_sync

    def _check_database(self):
        with self._lock:
            if not self._auto_sync or self._job['running']:
                return
            database, cipher = self._watch_source
            stamp = self._file_stamp(database)
            now = time.monotonic()
            if stamp != self._watch_stamp:
                self._watch_stamp = stamp
                self._watch_since = now
            if stamp[0] is None or self._watch_since is None or now - self._watch_since < 3:
                return
        self._sync_source(database, cipher, automatic=True)

    def toggle_updates(self, enabled):
        if self._updates:
            self._updates.set_enabled(enabled)

    def check_updates(self):
        if self._updates:
            if self._updates.installed and not self._updates.message.endswith("点击手动下载"):
                self._updates.check()
            else:
                from updates import RELEASES
                webbrowser.open(RELEASES)

    def job_status(self):
        self._check_database()
        with self._lock:
            status = dict(self._job, auto_sync=self._auto_sync, can_watch=bool(self._watch_source))
        status['updates'] = self._updates.status() if self._updates else None
        with closing(sqlite3.connect(self._database)) as database:
            status['reading_revision'] = database.execute('SELECT revision FROM reading_revision WHERE id=1').fetchone()[0]
        return status

    def _message(self, message):
        with self._lock:
            self._job['message'] = message

    def _start(self, operation, foreground=False, message='正在同步…', automatic=False):
        with self._lock:
            if automatic:
                if self._job['running'] or not self._auto_sync or self._watch_since is None:
                    return False
                self._watch_since = None
            if self._job['running']:
                raise ValueError('已有同步任务正在运行。')
            self._job.update(running=True, message=message)

        def worker():
            try:
                if foreground:
                    self._window.minimize()
                    activate_weixin()
                    time.sleep(.35)
                message = operation()
            except Exception as exc:
                message = f'同步失败：{exc}'
            finally:
                if foreground:
                    try:
                        self._window.restore()
                    except Exception:
                        pass
                with self._lock:
                    self._job.update(running=False, message=message, revision=self._job['revision'] + 1)
        threading.Thread(target=worker, daemon=True).start()
        return True

    def show_sync_guide(self):
        return not (self._database.parent / SYNC_GUIDE_FLAG).is_file()

    def sync_database(self, hide_guide=False):
        if hide_guide:
            (self._database.parent / SYNC_GUIDE_FLAG).touch()
        import webview
        if self.job_status()['running']:
            return False
        candidates = database_candidates() if not self._database_path else []
        initial = self._database_path or (candidates[0] if candidates else None)
        selected = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=str(initial.parent if initial else Path.home()),
                                                   file_types=('微信收藏数据库 (*.db)',))
        if not selected:
            return False
        self._database_path = Path(selected[0])
        if not self._cipher_path or not self._cipher_path.is_file():
            candidates = cipher_candidates()
            if candidates:
                self._cipher_path = candidates[0]
            else:
                selected = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=('SQLCipher (*.dll)',))
                if not selected:
                    raise ValueError('请选择 DB Browser for SQLCipher 的 sqlcipher.dll。')
                self._cipher_path = Path(selected[0])
        return self._sync_source(self._database_path, self._cipher_path)

    def _sync_source(self, database, cipher, automatic=False):
        def operation():
            stamp = self._file_stamp(database)
            rows = capture_database(database, cipher, lambda n: self._message(f'后台读取数据库，已获取 {n} 条收藏…'))
            with self._library() as library:
                added, updated, total, moved = library.ingest_database(rows, database_account(database))
            with self._lock:
                self._watch_source = (database, cipher)
                self._watch_stamp = stamp
                self._watch_since = None
            links = sum(bool(row.get('url')) for row in rows)
            tagged = sum(bool(row.get('wechat_tags')) for row in rows)
            tags = f'，含微信标签 {tagged} 条' if all('wechat_tags' in row for row in rows) else '，当前标签表不可读取'
            return f'数据库同步完成：读取 {total} 条，新增 {added} 条，更新 {updated} 条，移入回收站 {moved} 条，原文链接 {links} 条{tags}。'
        return self._start(operation, automatic=automatic, message='正在自动同步微信收藏…' if automatic else '正在后台验证微信数据库…')

    def sync_window(self, automatic=True, links=True):
        def operation():
            with self._library() as library:
                known = library.known_article_urls() if links else {}
            rows, full = capture_favorites(lambda n: self._message(f'微信窗口读取中，已获取 {n} 条…'), automatic=automatic, links=links, known_urls=known)
            with self._library() as library:
                added, updated, total = library.ingest(rows)
            suffix = '；尚未确认列表末尾' if automatic and not full else ''
            return f'窗口同步完成：读取 {total} 条，新增 {added} 条，更新 {updated} 条{suffix}。'
        return self._start(operation, foreground=automatic or links)

    def current_wechat_account(self):
        return current_wechat_account()

    def sync_delete(self, keys, confirmed_account=None):
        with self._library() as library:
            records = {row['id']: row for row in library.query(deleted=True)}
            targets = {key: target for key in dict.fromkeys(keys) if key in records and (target := self._delete_target(records[key]))}
        if not targets:
            raise ValueError('没有可以同步删除的微信收藏。')

        def operation():
            removed, reason = delete_wechat_favorites(targets, lambda n: self._message(f'已确认删除微信收藏 {n} 条…'),
                                                      confirmed_account=confirmed_account)
            with self._library() as library:
                library.mark_wechat_deleted(removed)
            return f'已确认删除微信收藏 {len(removed)}/{len(targets)} 条。' + (reason or '')
        return self._start(operation, foreground=True, message='正在微信中查找选中的收藏…')


@contextmanager
def frontend_url(root, frozen):
    if frozen or '--dev' not in sys.argv:
        ui = root / ('web-ui' if frozen else 'build/web-ui') / 'index.html'
        if not ui.is_file():
            raise RuntimeError('前端尚未构建，请执行 npm install --prefix frontend 及 npm run build --prefix frontend。')
        yield ui
        return

    url = 'http://127.0.0.1:5173/'
    server = None
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urlopen(url, timeout=2) as response:
                    if b'/@vite/client' not in response.read():
                        raise RuntimeError('端口 5173 上的服务不是 Vite 开发服务器。')
                break
            except OSError as exc:
                if '--start-vite' not in sys.argv:
                    raise RuntimeError('请先执行 npm run dev --prefix frontend 启动开发服务器。') from exc
                if server is None:
                    server = subprocess.Popen(['node', 'node_modules/vite/bin/vite.js'], cwd=root / 'frontend')
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Vite 启动失败，请检查 Node.js、前端依赖和端口 5173。') from exc
                time.sleep(0.25)
        yield url
    finally:
        if server is not None:
            server.terminate()
            server.wait()


def launch(database):
    root = Path(__file__).resolve().parent
    local_dependencies = root / 'build' / 'reader-deps'
    if not getattr(sys, 'frozen', False) and local_dependencies.is_dir():
        sys.path.insert(0, str(local_dependencies))
    import webview
    if not webview2_available():
        webbrowser.open(WEBVIEW2_DOWNLOAD)
        raise RuntimeError('缺少 Microsoft Edge WebView2 Runtime，请安装后重试。')
    frozen = getattr(sys, 'frozen', False)
    with frontend_url(root, frozen) as ui:
        api = DesktopAPI(database)
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = True
        api._window = webview.create_window('拾藏 · 微信收藏管理', str(ui), js_api=api,
                                            width=1440, height=900, min_size=(1000, 650), text_select=True)
        remember_window(api._window, 'main')
        if api._updates:
            api._updates.check()
        webview.start(gui='edgechromium', private_mode=True, icon=str(root / 'assets' / 'logo.ico'))
        if api._updates and not api._job['running']:
            api._updates.install_on_exit()
