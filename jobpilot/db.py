"""SQLite storage: companies you watch, jobs found, saved answers and an activity log."""
from __future__ import annotations

import sqlite3
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config
from .textutil import normalize

# Pipeline stages, in the order a job usually moves through them.
STATUSES = {
    "new": "New",
    "shortlisted": "Shortlisted",
    "ready": "Ready to apply",
    "needs_you": "Needs you",
    "applied": "Applied",
    "interviewing": "Interviewing",
    "offer": "Offer",
    "rejected": "Rejected",
    "skipped": "Skipped",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    ats TEXT NOT NULL,
    board TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    job_count INTEGER NOT NULL DEFAULT 0,
    last_synced_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (ats, board)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    company_name TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    posted_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',
    fit_score INTEGER,
    fit TEXT,
    resume_md TEXT,
    resume_notes TEXT,
    cover_letter TEXT,
    needs TEXT,
    applied_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (source, external_id)
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company_id);

CREATE TABLE IF NOT EXISTS answers (
    key TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    job_id INTEGER,
    kind TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_job ON activity(job_id);
"""

_JOB_FIELDS = {
    "company_name", "title", "location", "url", "apply_url", "description", "posted_at", "closed",
    "status", "fit_score", "fit", "resume_md", "resume_notes", "cover_letter", "needs",
    "applied_at", "notes",
}
_COMPANY_FIELDS = {"name", "enabled", "job_count", "last_synced_at", "last_error"}

_ORDERS = {
    "score": "fit_score IS NULL, fit_score DESC, first_seen_at DESC",
    "new": "first_seen_at DESC, id DESC",
    "posted": "posted_at IS NULL, posted_at DESC",
    "applied": "applied_at IS NULL, applied_at DESC",
}


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or config.db_path()), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------- companies

def add_company(conn: sqlite3.Connection, name: str, ats: str, board: str) -> int:
    conn.execute(
        "INSERT OR IGNORE INTO companies (name, ats, board, created_at) VALUES (?, ?, ?, ?)",
        (name, ats, board, now()),
    )
    conn.commit()
    return conn.execute("SELECT id FROM companies WHERE ats = ? AND board = ?", (ats, board)).fetchone()["id"]


def list_companies(conn: sqlite3.Connection, enabled_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM companies"
    if enabled_only:
        sql += " WHERE enabled = 1"
    return conn.execute(sql + " ORDER BY name COLLATE NOCASE").fetchall()


def get_company(conn: sqlite3.Connection, company_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()


def update_company(conn: sqlite3.Connection, company_id: int, **fields: Any) -> None:
    _update(conn, "companies", _COMPANY_FIELDS, company_id, fields)


def delete_company(conn: sqlite3.Connection, company_id: int) -> None:
    conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
    conn.commit()


# ---------------------------------------------------------------- jobs

def upsert_job(conn: sqlite3.Connection, posting: Any, company_id: int | None = None) -> tuple[int, bool]:
    """Insert a posting or refresh an existing one. Returns (job id, is_new). Never touches your edits."""
    ts = now()
    row = conn.execute(
        "SELECT id FROM jobs WHERE source = ? AND external_id = ?", (posting.source, posting.external_id)
    ).fetchone()
    if row:
        conn.execute(
            """UPDATE jobs SET company_name = ?, title = ?, location = ?, url = ?, apply_url = ?,
                   description = CASE WHEN ? != '' THEN ? ELSE description END,
                   posted_at = COALESCE(?, posted_at), last_seen_at = ?, closed = 0,
                   company_id = COALESCE(?, company_id)
               WHERE id = ?""",
            (
                posting.company_name, posting.title, posting.location, posting.url, posting.apply_url,
                posting.description, posting.description, posting.posted_at, ts, company_id, row["id"],
            ),
        )
        return row["id"], False
    cur = conn.execute(
        """INSERT INTO jobs (company_id, source, external_id, company_name, title, location, url,
               apply_url, description, posted_at, first_seen_at, last_seen_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            company_id, posting.source, posting.external_id, posting.company_name, posting.title,
            posting.location, posting.url, posting.apply_url, posting.description, posting.posted_at, ts, ts,
        ),
    )
    return int(cur.lastrowid), True


def mark_closed(conn: sqlite3.Connection, company_id: int, seen_ids: set[int]) -> int:
    """Jobs from this company that weren't in the latest listing are closed."""
    rows = conn.execute("SELECT id FROM jobs WHERE company_id = ? AND closed = 0", (company_id,)).fetchall()
    gone = [(r["id"],) for r in rows if r["id"] not in seen_ids]
    conn.executemany("UPDATE jobs SET closed = 1 WHERE id = ?", gone)
    return len(gone)


def get_job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def update_job(conn: sqlite3.Connection, job_id: int, **fields: Any) -> None:
    _update(conn, "jobs", _JOB_FIELDS, job_id, fields)


def list_jobs(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    statuses: Iterable[str] | None = None,
    q: str | None = None,
    include_closed: bool = True,
    min_score: int | None = None,
    order: str = "score",
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql, args = "SELECT * FROM jobs WHERE 1 = 1", []
    if status:
        sql += " AND status = ?"
        args.append(status)
    if statuses:
        statuses = list(statuses)
        sql += f" AND status IN ({', '.join('?' * len(statuses))})"
        args += statuses
    if not include_closed:
        sql += " AND closed = 0"
    if q:
        like = f"%{q.strip()}%"
        sql += " AND (title LIKE ? OR company_name LIKE ? OR location LIKE ?)"
        args += [like, like, like]
    if min_score is not None:
        sql += " AND fit_score >= ?"
        args.append(min_score)
    sql += " ORDER BY " + _ORDERS.get(order, _ORDERS["score"])
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    return conn.execute(sql, args).fetchall()


def status_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {s: 0 for s in STATUSES}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM jobs WHERE closed = 0 OR status != 'new' GROUP BY status"):
        counts[row["status"]] = row["n"]
    return counts


def applied_today(conn: sqlite3.Connection) -> int:
    """Applications submitted since local midnight."""
    midnight = datetime.combine(datetime.now().date(), dtime.min).astimezone(timezone.utc)
    rows = conn.execute("SELECT applied_at FROM jobs WHERE applied_at IS NOT NULL").fetchall()
    return sum(1 for r in rows if datetime.fromisoformat(r["applied_at"]) >= midnight)


# ---------------------------------------------------------------- saved answers

def answer_key(question: str, options: Iterable[str] | None = None) -> str:
    key = normalize(question)
    opts = sorted(normalize(o) for o in (options or []) if o)
    return f"{key} || {' | '.join(opts)}" if opts else key


def get_answer(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM answers WHERE key = ?", (key,)).fetchone()


def save_answer(conn: sqlite3.Connection, key: str, question: str, answer: str, source: str) -> None:
    """source is 'you' or 'ai'. An answer you wrote is never overwritten by the AI."""
    existing = get_answer(conn, key)
    if existing and existing["source"] == "you" and source != "you":
        return
    conn.execute(
        """INSERT INTO answers (key, question, answer, source, updated_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET question = excluded.question, answer = excluded.answer,
               source = excluded.source, updated_at = excluded.updated_at""",
        (key, question, answer, source, now()),
    )
    conn.commit()


def list_answers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM answers ORDER BY source DESC, question COLLATE NOCASE").fetchall()


def delete_answer(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM answers WHERE key = ?", (key,))
    conn.commit()


# ---------------------------------------------------------------- activity log

def log(conn: sqlite3.Connection, kind: str, message: str, job_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO activity (at, job_id, kind, message) VALUES (?, ?, ?, ?)", (now(), job_id, kind, message)
    )
    conn.commit()


def activity(conn: sqlite3.Connection, limit: int = 40, job_id: int | None = None) -> list[sqlite3.Row]:
    if job_id is not None:
        return conn.execute(
            "SELECT * FROM activity WHERE job_id = ? ORDER BY id DESC LIMIT ?", (job_id, limit)
        ).fetchall()
    return conn.execute(
        """SELECT a.*, j.title AS job_title, j.company_name AS job_company
           FROM activity a LEFT JOIN jobs j ON j.id = a.job_id ORDER BY a.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()


# ---------------------------------------------------------------- internal

def _update(conn: sqlite3.Connection, table: str, allowed: set[str], row_id: int, fields: dict) -> None:
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Unknown {table} fields: {sorted(unknown)}")
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", [*fields.values(), row_id])
    conn.commit()
