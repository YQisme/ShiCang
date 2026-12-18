"""本地收藏库及微信只读同步适配器。"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess


def value(row, *keys):
    for key in keys:
        if row.get(key) is not None and row[key] != "":
            return row[key]
    return ""


def as_text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def date_string(raw):
    if raw == "":
        return ""
    try:
        if isinstance(raw, (int, float)) or str(raw).isdigit():
            stamp = float(raw)
            if stamp >= 100000000000:
                stamp /= 1000
            return dt.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S")
        moment = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if moment.tzinfo:
            moment = moment.astimezone()
        return moment.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return ""


def extract_rows(payload):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        raise ValueError("无法识别收藏数据格式。")
    if payload.get("ok") is False:
        error = payload.get("error", {})
        raise ValueError(as_text(error))
    for key in ("favorites", "records", "items", "data"):
        if key in payload:
            return extract_rows(payload[key])
    raise ValueError("JSON 中没有收藏列表。")


TYPES = {"1": "文字", "2": "图片", "3": "语音", "4": "视频",
         "5": "链接", "6": "位置", "7": "音乐", "8": "文件",
         "14": "聊天记录", "18": "笔记", "text": "文字",
         "image": "图片", "video": "视频", "link": "链接",
         "file": "文件", "note": "笔记", "voice": "语音",
         "chat": "聊天记录", "location": "位置", "article": "文章",
         "record": "聊天记录", "music": "音乐"}


def normalize(row):
    if not isinstance(row, dict):
        raise ValueError("收藏列表包含无效条目。")
    title = as_text(value(row, "title", "name", "subject"))
    body = as_text(value(row, "text", "content", "description", "desc", "summary", "items"))
    url = as_text(value(row, "url", "link", "source_url"))
    date = date_string(value(row, "favorite_time", "favorited_at", "saved_at",
                             "time_iso", "create_time", "createTime", "timestamp",
                             "time", "date", "update_time", "updateTime"))
    kind = as_text(value(row, "kind", "type_name", "type", "fav_type"))
    kind = TYPES.get(kind.lower(), kind or "其他")
    raw = json.dumps(row, ensure_ascii=False, sort_keys=True)
    source_id = value(row, "fav_id", "favorite_id", "local_id", "id")
    # Account-scoped identity when provided; fall back to stable content hash.
    account = as_text(value(row, "account_id", "account", "wxid"))
    identity = as_text(source_id) if source_id != "" else hashlib.sha256(raw.encode()).hexdigest()
    key = hashlib.sha256((account + "|" + identity).encode()).hexdigest()
    return key, title or body[:80] or url or kind, body, url, date, kind, raw


class Library:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("""CREATE TABLE IF NOT EXISTS favorites (
                id TEXT PRIMARY KEY, title TEXT, body TEXT, url TEXT, saved TEXT,
                kind TEXT, raw TEXT, tags TEXT DEFAULT '', note TEXT DEFAULT '',
                archived INTEGER DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0)""")
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(favorites)")}
            if "deleted" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
            self.db.execute("DROP TABLE IF EXISTS cleared_favorites")

    def ingest(self, rows):
        records = {record[0]: record for record in map(normalize, rows)}
        added = updated = 0
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for record in records.values():
                existing = self.db.execute(
                    "SELECT raw FROM favorites WHERE id=?", (record[0],)).fetchone()
                if existing is None:
                    added += 1
                elif existing["raw"] != record[-1]:
                    updated += 1
                self.db.execute("""INSERT INTO favorites(id,title,body,url,saved,kind,raw)
                    VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title, body=excluded.body,
                    url=COALESCE(NULLIF(excluded.url,''),favorites.url),
                    saved=excluded.saved, kind=excluded.kind, raw=excluded.raw""", record)
        return added, updated, len(records)

    def known_article_urls(self):
        urls = {}
        for row in self.db.execute("SELECT url,raw FROM favorites WHERE url<>''"):
            source = json.loads(row["raw"])
            source_id = source.get("id", "")
            if isinstance(source_id, str) and source_id.startswith("wechat-ui:"):
                urls[(source.get("account", ""), source_id)] = row["url"]
        return urls

    def query(self, keyword="", kind="", start="", end="", ascending=False, archived=False,
              deleted=False):
        conditions, args = ["deleted=?"], [int(deleted)]
        if not deleted:
            conditions.append("archived=?")
            args.append(int(archived))
        if keyword:
            conditions.append("(instr(lower(title || ' ' || body || ' ' || tags || ' ' || note || ' ' || url), lower(?)) > 0)")
            args.append(keyword)
        if kind:
            conditions.append("kind=?")
            args.append(kind)
        if start:
            conditions.append("saved>=?")
            args.append(start)
        if end:
            conditions.append("saved<=?")
            args.append(end + " 23:59:59")
        order = "ASC" if ascending else "DESC"
        return self.db.execute("SELECT * FROM favorites WHERE " + " AND ".join(conditions)
                               + f" ORDER BY saved='' ASC, saved {order}, id", args).fetchall()

    def kinds(self):
        return [r[0] for r in self.db.execute("SELECT DISTINCT kind FROM favorites ORDER BY kind")]

    def edit(self, key, tags, note):
        with self.db:
            self.db.execute("UPDATE favorites SET tags=?,note=? WHERE id=?", (tags, note, key))

    def archive(self, keys, archived):
        with self.db:
            self.db.executemany("UPDATE favorites SET archived=? WHERE id=?",
                                [(int(archived), key) for key in keys])

    def set_deleted(self, keys, deleted):
        with self.db:
            self.db.executemany("UPDATE favorites SET deleted=? WHERE id=?",
                                [(int(deleted), key) for key in keys])

    def trash_count(self):
        return self.db.execute("SELECT count(*) FROM favorites WHERE deleted=1").fetchone()[0]

    def empty_trash(self):
        with self.db:
            return self.db.execute("DELETE FROM favorites WHERE deleted=1").rowcount


def find_wechat_cli():
    executable = shutil.which("wechat-cli")
    if not executable:
        for candidate in (
            Path(__file__).resolve().parent / "wechat-cli" / "wechat-cli.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "wechat-cli" / "wechat-cli.exe",
        ):
            if candidate.is_file():
                executable = str(candidate)
                break
    return executable


def read_wechat(executable=None):
    executable = executable or find_wechat_cli()
    if not executable:
        raise ValueError("未找到 Windows 版 wechat-cli。当前发布页仅提供 macOS 软件包；可通过连接设置选择已有 Windows 组件，或导入收藏 JSON。")
    rows, seen = [], set()
    offset, limit = 0, 100
    while True:
        result = subprocess.run([executable, "favorites", "--limit", str(limit),
                                 "--offset", str(offset)], capture_output=True,
                                encoding="utf-8", errors="replace", timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip() or "微信读取失败。")
        payload = json.loads(result.stdout)
        page = extract_rows(payload)
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        query = data.get("query", {}) if isinstance(data, dict) else {}
        fingerprint = json.dumps(page, sort_keys=True, ensure_ascii=False)
        if fingerprint in seen:
            raise ValueError("同步分页返回重复内容，请检查同步组件版本。")
        seen.add(fingerprint)
        rows.extend(page)
        if not page or not query.get("has_more", len(page) >= limit):
            return rows
        offset += len(page)
