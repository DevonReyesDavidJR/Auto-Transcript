"""Durable catalogue and the order approved series are exported in."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from sqlite3 import IntegrityError

from backend.db import Database

if os.name == "nt":
    import msvcrt
else:
    import fcntl

LOCAL = "local"  # Exports stay on this computer; the channel column predates that.


def _try_lock(handle) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):  # msvcrt reports a held lock as EACCES
        return False
    return True


class SeriesStore:
    def __init__(self, db: Database):
        self.db = db
        with db._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS mixes (
                    mix_id TEXT PRIMARY KEY, author_id TEXT NOT NULL,
                    author TEXT NOT NULL, title TEXT NOT NULL, total INTEGER NOT NULL,
                    issue TEXT DEFAULT '', synced TEXT
                );
                CREATE TABLE IF NOT EXISTS episodes (
                    mix_id TEXT REFERENCES mixes, number INTEGER CHECK(number > 0),
                    douyin_id TEXT NOT NULL, title TEXT NOT NULL,
                    PRIMARY KEY(mix_id,number), UNIQUE(mix_id,douyin_id)
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    channel TEXT, mix_id TEXT REFERENCES mixes, approved INTEGER,
                    PRIMARY KEY(channel,mix_id)
                );
                CREATE TABLE IF NOT EXISTS published (
                    channel TEXT, mix_id TEXT, number INTEGER, day TEXT, youtube_id TEXT,  -- now the output file name
                    published_at TEXT, PRIMARY KEY(channel,mix_id,number)
                );
                CREATE TABLE IF NOT EXISTS studio_state (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
            """)

    @contextmanager
    def lock(self, name: str):
        with self.db.db_path.with_name(name + ".lock").open("a") as handle:
            acquired = _try_lock(handle)
            try:
                yield acquired
            finally:
                # Windows does not promise prompt release when the handle closes.
                if acquired and os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def adopt_local(self):
        """Keep approvals and progress made while series were posted to a YouTube channel."""
        old = self.state().get("channel", "")
        if not old or old == LOCAL:
            return
        with self.db._connect() as conn:
            for table in ("approvals", "published"):
                conn.execute(f"UPDATE OR IGNORE {table} SET channel=? WHERE channel=?", (LOCAL, old))
            conn.execute("DELETE FROM studio_state WHERE key IN ('channel','channel_title','privacy')")

    def set(self, **values):
        with self.db._connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO studio_state VALUES (?,?)", values.items())

    def state(self):
        with self.db._connect() as conn:
            return dict(conn.execute("SELECT key,value FROM studio_state"))

    def register(self, item: dict):
        with self.db._connect() as conn:
            cursor = conn.execute("""
                INSERT INTO mixes(mix_id,author_id,author,title,total)
                VALUES (:mix_id,:author_id,:author,:title,:total)
                ON CONFLICT(mix_id) DO UPDATE SET title=excluded.title,
                author=excluded.author,total=max(mixes.total,excluded.total)
                WHERE mixes.author_id=excluded.author_id
            """, item)
            if not cursor.rowcount:
                raise ValueError("Tác giả khác với dữ liệu đã lưu. Cần kiểm tra series.")

    def sync(self, mix: str, items: list[dict]):
        try:
            with self.db._connect() as conn:
                for item in items:
                    result = conn.execute("""
                        INSERT INTO episodes VALUES (?,?,?,?)
                        ON CONFLICT(mix_id,number) DO UPDATE SET title=excluded.title
                        WHERE episodes.douyin_id=excluded.douyin_id
                    """, (mix, item["number"], item["douyin_id"], item["title"]))
                    if not result.rowcount:
                        raise ValueError("Số tập đã được dùng cho video khác.")
                conn.execute("""UPDATE mixes SET total=max(total,?), issue='', synced=datetime('now')
                                WHERE mix_id=?""", (max((x["number"] for x in items), default=0), mix))
        except (IntegrityError, ValueError) as exc:
            with self.db._connect() as conn:
                conn.execute("UPDATE mixes SET issue='Thứ tự tập mâu thuẫn' WHERE mix_id=?", (mix,))
            raise ValueError("Thứ tự tập mâu thuẫn. Hãy kiểm tra bộ gốc.") from exc

    def approve(self, channel, mix, value):
        with self.db._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO approvals VALUES (?,?,?)", (channel, mix, int(value)))

    def approved(self, channel, mix):
        with self.db._connect() as conn:
            return bool(conn.execute(
                "SELECT 1 FROM approvals WHERE channel=? AND mix_id=? AND approved=1",
                (channel, mix)).fetchone())

    def catalogue(self, channel):
        with self.db._connect() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT m.*, coalesce(a.approved,0) AS approved,
                  (SELECT count(*) FROM episodes e WHERE e.mix_id=m.mix_id) AS known,
                  (SELECT count(*) FROM published p WHERE p.channel=? AND p.mix_id=m.mix_id) AS done
                FROM mixes m LEFT JOIN approvals a ON a.mix_id=m.mix_id AND a.channel=?
                ORDER BY approved DESC, known DESC, m.mix_id
            """, (channel, channel))]

    def episodes(self, mix):
        with self.db._connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM episodes WHERE mix_id=? ORDER BY number", (mix,))]

    def count(self, channel, day):
        with self.db._connect() as conn:
            return conn.execute("SELECT count(*) FROM published WHERE channel=? AND day=?",
                                (channel, day)).fetchone()[0]

    def next_episode(self, channel: str, day: str):
        if self.count(channel, day) >= 10:
            return None
        with self.db._connect() as conn:
            # A partial final day belongs to that series even if another is ready.
            today = conn.execute("SELECT mix_id FROM published WHERE channel=? AND day=? LIMIT 1",
                                 (channel, day)).fetchone()
            active = conn.execute("""SELECT mix_id FROM published WHERE channel=?
                                     ORDER BY rowid DESC LIMIT 1""", (channel,)).fetchone()
            choices = [m for m in self.catalogue(channel) if m["approved"] and m["done"] < m["total"]]
            if today:
                choices = [m for m in choices if m["mix_id"] == today[0]]
            if active:
                choices.sort(key=lambda m: m["mix_id"] != active[0])
            if not choices:
                return None
            mix = choices[0]
            number = mix["done"] + 1
            row = conn.execute("SELECT douyin_id,title FROM episodes WHERE mix_id=? AND number=?",
                               (mix["mix_id"], number)).fetchone()
            return {**mix, "number": number, "douyin_id": row[0] if row else None,
                    "caption": row[1] if row else ""}

    def complete(self, channel, entry, day, output_name):
        with self.db._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO published VALUES (?,?,?,?,?,?)",
                         (channel, entry["mix_id"], entry["number"], day, output_name,
                          datetime.now(timezone.utc).isoformat()))
