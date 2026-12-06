from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import sqlite3
from typing import Any, Literal

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = WORKSPACE_ROOT / "docs"
CONTEXT_DIR = DOCS_DIR  # backwards-compatible alias
MANIFEST_PATH = DOCS_DIR / "corpus_manifest.json"
BOOK_REPORTS_DIR = DOCS_DIR / "reports"

DATA_DIR = WORKSPACE_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
STAGED_DIR = DATA_DIR / "staged"
STAGE_B_DIR = DATA_DIR / "stage_b"
DEFAULT_DB_PATH = DATA_DIR / "sunnah.db"
SKILLS_DIR = WORKSPACE_ROOT / ".agents" / "skills"
ENCYCLOPEDIA_RESOURCES_DIR = SKILLS_DIR / "hadith-encyclopedia" / "resources"
TEMPLATES_DIR = ENCYCLOPEDIA_RESOURCES_DIR  # backwards-compatible alias
RESEARCHES_DIR = WORKSPACE_ROOT / "researches"

GradeTier = Literal["sahih", "hasan", "mukhtalaf", "daif_consensus", "unknown"]
StoredGradeTier = Literal["sahih", "hasan", "mukhtalaf", "unknown"]
NarrationType = Literal["marfu", "qudsi", "muallaq", "mawquf", "maqtu"]

# Final Unified SQLite DDL (synchronized 1-to-1 with docs/04_ARCHITECTURE_AND_SCHEMA.md)
SUNNAH_DB_SCHEMA_DDL: str = """
CREATE TABLE books (
    book_id          INTEGER PRIMARY KEY,
    slug             TEXT NOT NULL UNIQUE,
    tier             INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    authority_weight INTEGER NOT NULL,
    name_ar          TEXT NOT NULL,
    edition_ar       TEXT NOT NULL,
    hadith_count     INTEGER DEFAULT 0,
    citation_count   INTEGER DEFAULT 0,
    downloaded_at    TEXT
);

CREATE TABLE hadiths (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id                 INTEGER NOT NULL REFERENCES books(book_id),
    hadith_num              TEXT,
    hadith_num_int          INTEGER,
    vol                     TEXT,
    page_num                INTEGER,
    chapter_ar              TEXT,
    chapter_clean           TEXT,

    sahabi_name             TEXT,
    sahabi_clean            TEXT,
    matn_original           TEXT NOT NULL,
    matn_clean              TEXT NOT NULL,
    matn_word_count         INTEGER NOT NULL DEFAULT 0,
    matn_hash               TEXT NOT NULL,

    grade_tier              TEXT NOT NULL CHECK (grade_tier IN ('sahih', 'hasan', 'mukhtalaf', 'unknown')),
    grade_authenticated_by  TEXT NOT NULL DEFAULT '',
    grade_weakened_by       TEXT NOT NULL DEFAULT '',
    grade_note_ar           TEXT NOT NULL DEFAULT '',

    narration_type          TEXT NOT NULL DEFAULT 'marfu' CHECK (narration_type IN (
                                'marfu', 'qudsi', 'muallaq', 'mawquf', 'maqtu'
                            )),

    takhrij_other_sources   TEXT NOT NULL DEFAULT '[]',
    ziyadat_json            TEXT NOT NULL DEFAULT '[]',
    cluster_id              TEXT
);

CREATE VIRTUAL TABLE hadiths_fts USING fts5(
    matn_clean,
    sahabi_clean,
    chapter_clean,
    content='hadiths',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE dropped_hadiths (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id                 INTEGER NOT NULL REFERENCES books(book_id),
    hadith_num              TEXT,
    hadith_num_int          INTEGER,
    vol                     TEXT,
    page_num                INTEGER,
    chapter_ar              TEXT,
    sahabi_name             TEXT,
    matn_original           TEXT NOT NULL,
    matn_clean              TEXT NOT NULL,
    matn_hash               TEXT NOT NULL,
    narration_type          TEXT NOT NULL DEFAULT 'marfu',
    drop_reason             TEXT NOT NULL DEFAULT '',
    grade_note_ar           TEXT NOT NULL DEFAULT '',
    raw_footnote            TEXT NOT NULL DEFAULT '',
    rescue_checked          INTEGER NOT NULL DEFAULT 1,
    rescued_into_hadith_id  INTEGER
);

CREATE TABLE dorar_cache (
    matn_hash       TEXT PRIMARY KEY,
    query_snippet   TEXT NOT NULL,
    dorar_grade     TEXT,
    dorar_raw_json  TEXT,
    fetched_at      TEXT NOT NULL
);

CREATE TABLE build_metadata (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

CREATE INDEX idx_hadiths_filter   ON hadiths(narration_type, grade_tier, book_id);
CREATE INDEX idx_hadiths_book_num ON hadiths(book_id, hadith_num_int);
CREATE INDEX idx_hadiths_hash     ON hadiths(matn_hash);
CREATE INDEX idx_hadiths_cluster  ON hadiths(cluster_id) WHERE cluster_id IS NOT NULL;
CREATE INDEX idx_dropped_book     ON dropped_hadiths(book_id, drop_reason);
CREATE INDEX idx_dropped_hash     ON dropped_hadiths(matn_hash);
"""


def init_sunnah_db_schema(conn: sqlite3.Connection) -> None:
    """Apply the Final Unified DDL to a fresh SQLite connection."""
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SUNNAH_DB_SCHEMA_DDL)


@dataclass(slots=True)
class RawExtractedItem:
    """Intermediate record after per-book parsing & cleaning (stored in data/staged/*.jsonl)."""

    book_id: int
    book_name: str
    tier: int
    authority_weight: int
    hadith_num: str | None
    hadith_num_int: int | None
    vol: str | None
    page_num: int | None
    chapter_ar: str
    sahabi_name: str
    matn_original: str
    matn_clean: str
    matn_word_count: int
    matn_hash: str
    grade_tier: GradeTier
    grade_authenticated_by: str = ""
    grade_weakened_list: list[str] = field(default_factory=list)
    grade_note_ar: str = ""
    narration_type: NarrationType = "marfu"
    is_ahmad_only_in_majma: bool = False
    # Per-book staging & audit fields (Step 0 / Stage A)
    internal_takhrij: list[dict[str, Any]] = field(default_factory=list)
    local_cluster_id: str | None = None
    drop_reason: str = ""
    raw_footnote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawExtractedItem:
        return cls(**data)


@dataclass(slots=True)
class OtherSourceCitation:
    book_name: str
    book_id: int
    vol: str | None
    page_num: int | None
    hadith_num: str | None
    grade_short: str
    relation: str = "مطابق"


@dataclass(slots=True)
class ZiyadahItem:
    book_name: str
    book_id: int
    vol: str | None
    page_num: int | None
    hadith_num: str | None
    grade_short: str
    extra_snippet_ar: str


@dataclass(slots=True)
class FinalHadithRow:
    """Single clean deduplicated row inserted into data/sunnah.db -> hadiths (Stage B3 -> B4)."""

    book_id: int
    hadith_num: str | None
    hadith_num_int: int | None
    vol: str | None
    page_num: int | None
    chapter_ar: str
    chapter_clean: str
    sahabi_name: str
    sahabi_clean: str
    matn_original: str
    matn_clean: str
    matn_word_count: int
    matn_hash: str
    grade_tier: StoredGradeTier
    grade_authenticated_by: str = ""
    grade_weakened_by: str = ""
    grade_note_ar: str = ""
    narration_type: NarrationType = "marfu"
    takhrij_other_sources: list[dict[str, Any]] = field(default_factory=list)
    ziyadat: list[dict[str, Any]] = field(default_factory=list)
    cluster_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FinalHadithRow:
        return cls(**data)


@dataclass(slots=True)
class DroppedHadithRow:
    """Quarantined consensus-weak / fabricated row stored in data/sunnah.db -> dropped_hadiths (unindexed)."""

    book_id: int
    hadith_num: str | None
    hadith_num_int: int | None
    vol: str | None
    page_num: int | None
    chapter_ar: str
    sahabi_name: str
    matn_original: str
    matn_clean: str
    matn_hash: str
    narration_type: NarrationType = "marfu"
    drop_reason: str = ""
    grade_note_ar: str = ""
    raw_footnote: str = ""
    rescue_checked: int = 1
    rescued_into_hadith_id: int | None = None
    # Checkpoint-only helper (used between B2 -> B4 to resolve rescued_into_hadith_id at DB insert time)
    rescued_by_matn_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DroppedHadithRow:
        return cls(**data)


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    """Load the locked 14-book corpus manifest JSON."""
    return json.loads(path.read_text(encoding="utf-8"))


def get_book_manifest_entry(book_id: int, path: Path = MANIFEST_PATH) -> dict[str, Any]:
    """Look up a single book entry from the locked manifest by its turath_id."""
    manifest = load_manifest(path)
    for entry in manifest["books"]:
        if int(entry["turath_id"]) == int(book_id):
            return entry
    raise KeyError(f"Book ID {book_id} not found in {path}")
