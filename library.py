"""本地收藏库。"""
import datetime as dt
import hashlib
import json
import sqlite3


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


def wechat_deletion_target(row):
    if not row['deleted'] or row['wechat_deleted'] or not row['title'].strip():
        return None
    source = json.loads(row['raw'])
    identifier = source.get('id', '')
    if not isinstance(identifier, str):
        return None
    if ((identifier.startswith(('wechat-ui:', 'wechat-db:')) and source.get('account'))
            or (identifier.startswith('manual:') and source.get('title'))):
        return {**source, 'title': row['title']}
    return None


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
            if "wechat_deleted" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN wechat_deleted INTEGER NOT NULL DEFAULT 0")
            if "database_missing" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN database_missing INTEGER NOT NULL DEFAULT 0")
            if "opened" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN opened INTEGER NOT NULL DEFAULT 0")
            if "read_status" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN read_status TEXT NOT NULL DEFAULT '待看'")
            self.db.execute("CREATE TABLE IF NOT EXISTS reading_revision (id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
            self.db.execute("INSERT OR IGNORE INTO reading_revision VALUES (1, 0)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS sort_preferences (
                id INTEGER PRIMARY KEY, sort_column TEXT NOT NULL,
                ascending INTEGER NOT NULL, type_ascending INTEGER NOT NULL)""")
            self.db.execute("INSERT OR IGNORE INTO sort_preferences VALUES (1, 'date', 0, 1)")
            if "wechat_tags" not in columns:
                self.db.execute("ALTER TABLE favorites ADD COLUMN wechat_tags TEXT NOT NULL DEFAULT ''")
                for row in self.db.execute("SELECT id,raw FROM favorites").fetchall():
                    source = json.loads(row["raw"])
                    names = source.get("wechat_tags")
                    if isinstance(names, list):
                        self.db.execute("UPDATE favorites SET wechat_tags=? WHERE id=?",
                                        (", ".join(name for name in names if isinstance(name, str)), row["id"]))
            # Archive views were removed. Restore legacy archived records to
            # the main collection, keeping all other fields and trash state.
            if "archived" in columns:
                self.db.execute("UPDATE favorites SET archived=0 WHERE archived<>0")
            self.db.execute("DROP TABLE IF EXISTS cleared_favorites")

    def get_sort_preferences(self):
        row = self.db.execute("SELECT * FROM sort_preferences WHERE id=1").fetchone()
        return {"column": row["sort_column"], "ascending": bool(row["ascending"]),
                "type_ascending": bool(row["type_ascending"])}

    def save_sort_preferences(self, column, ascending, type_ascending):
        if column not in ("date", "type") or type(ascending) is not bool or type(type_ascending) is not bool:
            raise ValueError("无效的排序方式。")
        with self.db:
            self.db.execute("UPDATE sort_preferences SET sort_column=?, ascending=?, type_ascending=? WHERE id=1",
                            (column, int(ascending), int(type_ascending)))

    def ingest(self, rows):
        records = {record[0]: record for record in map(normalize, rows)}
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return self._ingest_records(records)

    def ingest_database(self, rows, account):
        # A successful full snapshot is authoritative only for this account's
        # database-source records, including an empty favorites database.
        if not account:
            raise ValueError("无法识别微信收藏数据库账号。")
        records = {}
        for row in rows:
            if row.get("account") != account or not str(row.get("id", "")).startswith("wechat-db:"):
                raise ValueError("微信数据库收藏记录的来源账号不一致。")
            record = normalize(row)
            records[record[0]] = record
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            added, updated, total = self._ingest_records(records)
            missing = []
            moved = 0
            for row in self.db.execute("SELECT id,raw,deleted,wechat_deleted FROM favorites"):
                if row["id"] in records or (row["deleted"] and row["wechat_deleted"]):
                    continue
                source = json.loads(row["raw"])
                if source.get("account") == account and str(source.get("id", "")).startswith("wechat-db:"):
                    missing.append((row["id"],))
                    moved += not row["deleted"]
            self.db.executemany("""UPDATE favorites SET
                database_missing=CASE WHEN deleted=0 THEN 1 ELSE database_missing END,
                deleted=1, wechat_deleted=1 WHERE id=?""", missing)
            return added, updated, total, moved

    def _ingest_records(self, records):
        added = updated = 0
        for record in records.values():
            existing = self.db.execute(
                "SELECT raw,database_missing FROM favorites WHERE id=?", (record[0],)).fetchone()
            source = json.loads(record[-1])
            if existing and "wechat_tags" not in source:
                previous = json.loads(existing["raw"])
                if isinstance(previous.get("wechat_tags"), list):
                    source["wechat_tags"] = previous["wechat_tags"]
                    record = (*record[:-1], json.dumps(source, ensure_ascii=False, sort_keys=True))
            if existing is None:
                added += 1
            elif existing["raw"] != record[-1] or existing["database_missing"]:
                updated += 1
            self.db.execute("""INSERT INTO favorites(id,title,body,url,saved,kind,raw)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, body=excluded.body,
                opened=CASE WHEN excluded.url<>'' AND excluded.url<>favorites.url THEN 0 ELSE favorites.opened END,
                url=COALESCE(NULLIF(excluded.url,''),favorites.url),
                saved=excluded.saved, kind=excluded.kind, raw=excluded.raw, wechat_deleted=0,
                deleted=CASE WHEN favorites.database_missing=1 THEN 0 ELSE favorites.deleted END,
                database_missing=0""", record)
            if "wechat_tags" in source:
                self.db.execute("UPDATE favorites SET wechat_tags=? WHERE id=?",
                                (", ".join(source["wechat_tags"]), record[0]))
        return added, updated, len(records)

    def known_article_urls(self):
        urls = {}
        for row in self.db.execute("SELECT url,raw FROM favorites WHERE url<>''"):
            source = json.loads(row["raw"])
            source_id = source.get("id", "")
            if isinstance(source_id, str) and source_id.startswith("wechat-ui:"):
                urls[(source.get("account", ""), source_id)] = row["url"]
        return urls

    def query(self, keyword="", kind="", start="", end="", ascending=False, deleted=False,
              wechat_deleted_only=False, read_status=""):
        conditions, args = ["deleted=?"], [int(deleted)]
        if deleted and wechat_deleted_only:
            conditions.append("wechat_deleted=1")
        if keyword:
            conditions.append("(instr(lower(title || ' ' || body || ' ' || tags || ' ' || wechat_tags || ' ' || note || ' ' || url), lower(?)) > 0)")
            args.append(keyword)
        if kind:
            conditions.append("kind=?")
            args.append(kind)
        if read_status:
            statuses = [read_status] if isinstance(read_status, str) else read_status
            if not isinstance(statuses, (list, tuple)) or any(status not in ("已看", "待看", "非链接") for status in statuses):
                raise ValueError("无效的阅读状态。")
            choices = []
            if "非链接" in statuses:
                choices.append("COALESCE(url, '')=''")
            linked = [status for status in statuses if status != "非链接"]
            if linked:
                choices.append("url<>'' AND read_status IN (" + ",".join("?" for _ in linked) + ")")
                args.extend(linked)
            conditions.append("(" + " OR ".join(choices) + ")")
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

    def mark_opened(self, key, url):
        with self.db:
            result = self.db.execute(
                "UPDATE favorites SET opened=1 WHERE id=? AND url=? AND opened=0", (key, url))
            if result.rowcount:
                self.db.execute("UPDATE reading_revision SET revision=revision+1 WHERE id=1")

    def get_read_status(self, key):
        row = self.db.execute("SELECT read_status FROM favorites WHERE id=? AND url<>''", (key,)).fetchone()
        return row["read_status"] if row else None

    def set_read_status(self, key, status):
        if status not in ("已看", "待看"):
            raise ValueError("无效的阅读状态。")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            current = self.get_read_status(key)
            if current is None:
                raise ValueError("本地收藏不存在或没有原文链接。")
            if current != status:
                self.db.execute("UPDATE favorites SET read_status=? WHERE id=?", (status, key))
                self.db.execute("UPDATE reading_revision SET revision=revision+1 WHERE id=1")

    def set_deleted(self, keys, deleted):
        with self.db:
            self.db.executemany("UPDATE favorites SET deleted=?, database_missing=0 WHERE id=?",
                                [(int(deleted), key) for key in keys])

    def trash_count(self):
        return self.db.execute("SELECT count(*) FROM favorites WHERE deleted=1").fetchone()[0]

    def mark_wechat_deleted(self, keys):
        with self.db:
            self.db.executemany("UPDATE favorites SET wechat_deleted=1 WHERE id=? AND deleted=1",
                                [(key,) for key in keys])

    def purge_trash(self, keys):
        with self.db:
            return self.db.executemany(
                "DELETE FROM favorites WHERE deleted=1 AND id=?",
                [(key,) for key in keys]).rowcount


