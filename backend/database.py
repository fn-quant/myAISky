"""SQLite 날씨 로그 저장소.

DB 파일(backend/weather_logs.db)은 서버 시작 시 자동으로 생성된다.
모든 값은 파라미터 바인딩(?)으로 전달해 SQL 인젝션을 막는다.
"""
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import List

DB_PATH = Path(__file__).resolve().parent / "weather_logs.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    temperature REAL NOT NULL,
    condition   TEXT NOT NULL,
    timestamp   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_weather_logs_timestamp ON weather_logs (timestamp);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """테이블이 없으면 생성한다. 이미 있으면 아무 일도 하지 않는다."""
    with closing(_connect()) as conn:
        conn.executescript(SCHEMA)


def insert_log(temperature: float, condition: str, timestamp: str) -> int:
    """날씨 기록 한 건을 저장하고 새 id를 반환한다."""
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            "INSERT INTO weather_logs (temperature, condition, timestamp) VALUES (?, ?, ?)",
            (temperature, condition, timestamp),
        )
        return cur.lastrowid


def fetch_logs(limit: int = 50) -> List[dict]:
    """최근 기록을 최신순으로 조회한다."""
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp "
            "FROM weather_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
