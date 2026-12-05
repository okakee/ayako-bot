"""SQLite persistence for memory, recruitments, polls, and reminders."""

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TypeVar

from bot.clock import dump_dt, load_dt
from bot.context import HistoryTurn
from bot.memory import MemoryFact, MemoryPlan
from bot.logic.errors import ActionError
from bot.logic.poll import CONFIRMED, OPEN as POLL_OPEN, Poll, Slot, Vote
from bot.logic.recruit import Recruitment, Participant

T = TypeVar("T")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    author_name TEXT,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_lookup
    ON conversation_turns(channel_id, user_id, id);

CREATE TABLE IF NOT EXISTS recruitments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    host_id INTEGER NOT NULL,
    game TEXT NOT NULL,
    needed INTEGER NOT NULL,
    start_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    reminded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recruit_due ON recruitments(reminded, start_at);

CREATE TABLE IF NOT EXISTS recruitment_participants (
    recruit_id INTEGER NOT NULL REFERENCES recruitments(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    joined_at TEXT NOT NULL,
    PRIMARY KEY (recruit_id, user_id)
);

CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    host_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    confirmed_slot INTEGER,
    create_event INTEGER NOT NULL DEFAULT 1,
    reminded INTEGER NOT NULL DEFAULT 0,
    event_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_poll_channel ON polls(status, channel_id, id);

CREATE TABLE IF NOT EXISTS poll_slots (
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL,
    label TEXT NOT NULL,
    start_at TEXT NOT NULL,
    PRIMARY KEY (poll_id, slot_index)
);

CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    slot_index INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    PRIMARY KEY (poll_id, slot_index, user_id)
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    fact TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(guild_id, user_id, updated_at);
"""

KEEP_TURNS = 50


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.isolation_level = None
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def add_exchange(
        self,
        channel_id: int,
        user_id: int,
        author_name: str,
        user_text: str,
        assistant_text: str,
    ) -> None:
        stamp = dump_dt(datetime.now(timezone.utc))
        with self._lock, self._txn():
            self._insert_turn(channel_id, user_id, "user", author_name, user_text, stamp)
            self._insert_turn(channel_id, user_id, "assistant", None, assistant_text, stamp)
            self._prune(channel_id, user_id, KEEP_TURNS)

    def get_turns(self, channel_id: int, user_id: int, limit: int) -> list[HistoryTurn]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, author_name, content FROM conversation_turns
                WHERE channel_id = ? AND user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (channel_id, user_id, limit),
            ).fetchall()
        return [
            HistoryTurn(role=row["role"], content=row["content"], author_name=row["author_name"])
            for row in reversed(rows)
        ]

    def clear_user(self, channel_id: int, user_id: int) -> int:
        with self._lock, self._txn():
            cursor = self._conn.execute(
                "DELETE FROM conversation_turns WHERE channel_id = ? AND user_id = ?",
                (channel_id, user_id),
            )
            return int(cursor.rowcount)

    def clear_channel(self, channel_id: int) -> int:
        with self._lock, self._txn():
            cursor = self._conn.execute(
                "DELETE FROM conversation_turns WHERE channel_id = ?",
                (channel_id,),
            )
            return int(cursor.rowcount)

    def create_recruitment(self, rec: Recruitment) -> Recruitment:
        created = rec.created_at or datetime.now(timezone.utc)
        with self._lock, self._txn():
            cursor = self._conn.execute(
                """
                INSERT INTO recruitments (
                    guild_id, channel_id, message_id, host_id, game, needed,
                    start_at, notes, status, reminded, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.guild_id,
                    rec.channel_id,
                    rec.message_id,
                    rec.host_id,
                    rec.game,
                    rec.needed,
                    dump_dt(rec.start_at),
                    rec.notes,
                    rec.status,
                    int(rec.reminded),
                    dump_dt(created),
                ),
            )
            rec.id = int(cursor.lastrowid)
            rec.created_at = created
            self._replace_participants(rec)
        return rec

    def get_recruitment(self, recruit_id: int) -> Recruitment | None:
        with self._lock:
            return self._load_recruitment(recruit_id)

    def set_recruitment_message(self, recruit_id: int, channel_id: int, message_id: int) -> None:
        with self._lock, self._txn():
            self._conn.execute(
                "UPDATE recruitments SET channel_id = ?, message_id = ? WHERE id = ?",
                (channel_id, message_id, recruit_id),
            )

    def mark_recruitment_reminded(self, recruit_id: int) -> None:
        with self._lock, self._txn():
            self._conn.execute("UPDATE recruitments SET reminded = 1 WHERE id = ?", (recruit_id,))

    def list_open_recruitments(self) -> list[Recruitment]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM recruitments WHERE status = 'open' ORDER BY id"
            ).fetchall()
            return [self._load_recruitment(int(row["id"])) for row in rows if row]

    def list_due_recruitments(self, now: datetime, lead: timedelta, grace: timedelta) -> list[Recruitment]:
        due_before = dump_dt(now + lead)
        due_after = dump_dt(now - grace)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id FROM recruitments
                WHERE reminded = 0 AND start_at <= ? AND start_at >= ?
                ORDER BY start_at
                """,
                (due_before, due_after),
            ).fetchall()
            return [loaded for row in rows if (loaded := self._load_recruitment(int(row["id"])))]

    def mutate_recruitment(self, recruit_id: int, mutator: Callable[[Recruitment], T]) -> tuple[Recruitment, T]:
        with self._lock, self._txn():
            rec = self._load_recruitment(recruit_id)
            if rec is None:
                raise ActionError("募集が見つかりません。", "not_found")
            result = mutator(rec)
            self._save_recruitment(rec)
            return rec, result

    def create_poll(self, poll: Poll) -> Poll:
        created = poll.created_at or datetime.now(timezone.utc)
        with self._lock, self._txn():
            cursor = self._conn.execute(
                """
                INSERT INTO polls (
                    guild_id, channel_id, message_id, host_id, title, status,
                    confirmed_slot, create_event, reminded, event_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    poll.guild_id,
                    poll.channel_id,
                    poll.message_id,
                    poll.host_id,
                    poll.title,
                    poll.status,
                    poll.confirmed_slot,
                    int(poll.create_event),
                    int(poll.reminded),
                    poll.event_id,
                    dump_dt(created),
                ),
            )
            poll.id = int(cursor.lastrowid)
            poll.created_at = created
            self._replace_slots(poll)
            self._replace_votes(poll)
        return poll

    def get_poll(self, poll_id: int) -> Poll | None:
        with self._lock:
            return self._load_poll(poll_id)

    def set_poll_message(self, poll_id: int, channel_id: int, message_id: int) -> None:
        with self._lock, self._txn():
            self._conn.execute(
                "UPDATE polls SET channel_id = ?, message_id = ? WHERE id = ?",
                (channel_id, message_id, poll_id),
            )

    def set_poll_event(self, poll_id: int, event_id: int) -> None:
        with self._lock, self._txn():
            self._conn.execute("UPDATE polls SET event_id = ? WHERE id = ?", (event_id, poll_id))

    def mark_poll_reminded(self, poll_id: int) -> None:
        with self._lock, self._txn():
            self._conn.execute("UPDATE polls SET reminded = 1 WHERE id = ?", (poll_id,))

    def list_open_polls(self) -> list[Poll]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM polls WHERE status = ? ORDER BY id",
                (POLL_OPEN,),
            ).fetchall()
            return [loaded for row in rows if (loaded := self._load_poll(int(row["id"])))]

    def latest_open_poll(self, guild_id: int, channel_id: int) -> Poll | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id FROM polls
                WHERE guild_id = ? AND channel_id = ? AND status = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (guild_id, channel_id, POLL_OPEN),
            ).fetchone()
            if row is None:
                return None
            return self._load_poll(int(row["id"]))

    def list_due_polls(self, now: datetime, lead: timedelta, grace: timedelta) -> list[Poll]:
        due_before = dump_dt(now + lead)
        due_after = dump_dt(now - grace)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT p.id FROM polls p
                JOIN poll_slots s ON s.poll_id = p.id AND s.slot_index = p.confirmed_slot
                WHERE p.status = ? AND p.reminded = 0
                  AND s.start_at <= ? AND s.start_at >= ?
                ORDER BY s.start_at
                """,
                (CONFIRMED, due_before, due_after),
            ).fetchall()
            return [loaded for row in rows if (loaded := self._load_poll(int(row["id"])))]

    def list_memories(self, guild_id: int, user_id: int) -> list[MemoryFact]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, guild_id, user_id, fact FROM memories
                WHERE guild_id = ? AND user_id = ?
                ORDER BY updated_at DESC, id DESC
                """,
                (guild_id, user_id),
            ).fetchall()
        return [
            MemoryFact(id=row["id"], guild_id=row["guild_id"], user_id=row["user_id"], fact=row["fact"])
            for row in rows
        ]

    def apply_memory_plan(
        self,
        guild_id: int,
        user_id: int,
        plan: MemoryPlan,
        *,
        max_facts: int,
    ) -> tuple[int, int]:
        now = dump_dt(datetime.now(timezone.utc))
        added = 0
        removed = 0
        with self._lock, self._txn():
            for memory_id in plan.remove:
                cursor = self._conn.execute(
                    "DELETE FROM memories WHERE id = ? AND guild_id = ? AND user_id = ?",
                    (memory_id, guild_id, user_id),
                )
                removed += int(cursor.rowcount)
            for memory_id, fact in plan.update:
                self._conn.execute(
                    """
                    UPDATE memories SET fact = ?, updated_at = ?
                    WHERE id = ? AND guild_id = ? AND user_id = ?
                    """,
                    (fact, now, memory_id, guild_id, user_id),
                )
            for fact in plan.add:
                existing = self._conn.execute(
                    "SELECT id FROM memories WHERE guild_id = ? AND user_id = ? AND fact = ?",
                    (guild_id, user_id, fact),
                ).fetchone()
                if existing is not None:
                    continue
                self._conn.execute(
                    """
                    INSERT INTO memories (guild_id, user_id, fact, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (guild_id, user_id, fact, now, now),
                )
                added += 1
            rows = self._conn.execute(
                """
                SELECT id FROM memories
                WHERE guild_id = ? AND user_id = ?
                ORDER BY updated_at DESC, id DESC
                """,
                (guild_id, user_id),
            ).fetchall()
            extra = [row["id"] for row in rows[max_facts:]]
            if extra:
                marks = ",".join("?" * len(extra))
                cursor = self._conn.execute(
                    f"DELETE FROM memories WHERE guild_id = ? AND user_id = ? AND id IN ({marks})",
                    (guild_id, user_id, *extra),
                )
                removed += int(cursor.rowcount)
        return added, removed

    def delete_memories(self, guild_id: int, user_id: int, memory_ids: list[int]) -> int:
        if not memory_ids:
            return 0
        marks = ",".join("?" * len(memory_ids))
        with self._lock, self._txn():
            cursor = self._conn.execute(
                f"DELETE FROM memories WHERE guild_id = ? AND user_id = ? AND id IN ({marks})",
                (guild_id, user_id, *memory_ids),
            )
            return int(cursor.rowcount)

    def delete_all_memories(self, guild_id: int, user_id: int) -> int:
        with self._lock, self._txn():
            cursor = self._conn.execute(
                "DELETE FROM memories WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            return int(cursor.rowcount)

    def mutate_poll(self, poll_id: int, mutator: Callable[[Poll], T]) -> tuple[Poll, T]:
        with self._lock, self._txn():
            poll = self._load_poll(poll_id)
            if poll is None:
                raise ActionError("投票が見つかりません。", "not_found")
            result = mutator(poll)
            self._save_poll(poll)
            return poll, result

    def _txn(self):
        return _Transaction(self._conn)

    def _insert_turn(
        self,
        channel_id: int,
        user_id: int,
        role: str,
        author_name: str | None,
        content: str,
        created_at: str,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO conversation_turns (channel_id, user_id, role, author_name, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (channel_id, user_id, role, author_name, content, created_at),
        )

    def _prune(self, channel_id: int, user_id: int, keep: int) -> None:
        self._conn.execute(
            """
            DELETE FROM conversation_turns
            WHERE channel_id = ? AND user_id = ?
              AND id NOT IN (
                SELECT id FROM conversation_turns
                WHERE channel_id = ? AND user_id = ?
                ORDER BY id DESC
                LIMIT ?
              )
            """,
            (channel_id, user_id, channel_id, user_id, keep),
        )

    def _load_recruitment(self, recruit_id: int) -> Recruitment | None:
        row = self._conn.execute("SELECT * FROM recruitments WHERE id = ?", (recruit_id,)).fetchone()
        if row is None:
            return None
        people = self._conn.execute(
            """
            SELECT user_id, display_name, joined_at
            FROM recruitment_participants
            WHERE recruit_id = ?
            ORDER BY position
            """,
            (recruit_id,),
        ).fetchall()
        return Recruitment(
            id=int(row["id"]),
            guild_id=int(row["guild_id"]),
            channel_id=int(row["channel_id"]),
            message_id=None if row["message_id"] is None else int(row["message_id"]),
            host_id=int(row["host_id"]),
            game=row["game"],
            needed=int(row["needed"]),
            start_at=load_dt(row["start_at"]),
            notes=row["notes"],
            status=row["status"],
            reminded=bool(row["reminded"]),
            created_at=load_dt(row["created_at"]),
            participants=[
                Participant(int(person["user_id"]), person["display_name"], person["joined_at"])
                for person in people
            ],
        )

    def _save_recruitment(self, rec: Recruitment) -> None:
        self._conn.execute(
            """
            UPDATE recruitments
            SET status = ?, reminded = ?, notes = ?, needed = ?
            WHERE id = ?
            """,
            (rec.status, int(rec.reminded), rec.notes, rec.needed, rec.id),
        )
        self._replace_participants(rec)

    def _replace_participants(self, rec: Recruitment) -> None:
        self._conn.execute("DELETE FROM recruitment_participants WHERE recruit_id = ?", (rec.id,))
        self._conn.executemany(
            """
            INSERT INTO recruitment_participants (recruit_id, position, user_id, display_name, joined_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (rec.id, index, person.user_id, person.display_name, person.joined_at)
                for index, person in enumerate(rec.participants)
            ],
        )

    def _load_poll(self, poll_id: int) -> Poll | None:
        row = self._conn.execute("SELECT * FROM polls WHERE id = ?", (poll_id,)).fetchone()
        if row is None:
            return None
        slot_rows = self._conn.execute(
            "SELECT slot_index, label, start_at FROM poll_slots WHERE poll_id = ? ORDER BY slot_index",
            (poll_id,),
        ).fetchall()
        vote_rows = self._conn.execute(
            """
            SELECT slot_index, user_id, display_name FROM poll_votes
            WHERE poll_id = ?
            ORDER BY rowid
            """,
            (poll_id,),
        ).fetchall()
        return Poll(
            id=int(row["id"]),
            guild_id=int(row["guild_id"]),
            channel_id=int(row["channel_id"]),
            message_id=None if row["message_id"] is None else int(row["message_id"]),
            host_id=int(row["host_id"]),
            title=row["title"],
            status=row["status"],
            confirmed_slot=None if row["confirmed_slot"] is None else int(row["confirmed_slot"]),
            create_event=bool(row["create_event"]),
            reminded=bool(row["reminded"]),
            event_id=None if row["event_id"] is None else int(row["event_id"]),
            created_at=load_dt(row["created_at"]),
            slots=[
                Slot(index=int(slot["slot_index"]), label=slot["label"], start_at=load_dt(slot["start_at"]))
                for slot in slot_rows
            ],
            votes=[
                Vote(int(vote["slot_index"]), int(vote["user_id"]), vote["display_name"]) for vote in vote_rows
            ],
        )

    def _save_poll(self, poll: Poll) -> None:
        self._conn.execute(
            """
            UPDATE polls
            SET status = ?, confirmed_slot = ?, reminded = ?, create_event = ?, event_id = ?
            WHERE id = ?
            """,
            (
                poll.status,
                poll.confirmed_slot,
                int(poll.reminded),
                int(poll.create_event),
                poll.event_id,
                poll.id,
            ),
        )
        self._replace_votes(poll)

    def _replace_slots(self, poll: Poll) -> None:
        self._conn.execute("DELETE FROM poll_slots WHERE poll_id = ?", (poll.id,))
        self._conn.executemany(
            "INSERT INTO poll_slots (poll_id, slot_index, label, start_at) VALUES (?, ?, ?, ?)",
            [(poll.id, slot.index, slot.label, dump_dt(slot.start_at)) for slot in poll.slots],
        )

    def _replace_votes(self, poll: Poll) -> None:
        self._conn.execute("DELETE FROM poll_votes WHERE poll_id = ?", (poll.id,))
        self._conn.executemany(
            """
            INSERT INTO poll_votes (poll_id, slot_index, user_id, display_name)
            VALUES (?, ?, ?, ?)
            """,
            [(poll.id, vote.slot_index, vote.user_id, vote.display_name) for vote in poll.votes],
        )


class AsyncDatabase:
    """Run SQLite off the Discord event loop.

    A blocking query or a lock wait on the loop thread stalls gateway
    heartbeats. discord.py then cannot finish reconnecting.
    """

    def __init__(self, database: Database):
        self._database = database

    def __getattr__(self, name: str):
        attr = getattr(self._database, name)
        if name.startswith("_") or not callable(attr):
            return attr

        async def run(*args, **kwargs):
            return await asyncio.to_thread(attr, *args, **kwargs)

        return run


class _Transaction:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self._conn.execute("BEGIN IMMEDIATE")
        return self._conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self._conn.execute("COMMIT")
        else:
            self._conn.execute("ROLLBACK")
        return False
