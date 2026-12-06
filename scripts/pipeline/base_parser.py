from __future__ import annotations

from abc import ABC, abstractmethod
import json
from pathlib import Path
import re
from typing import Any, Iterator

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    clean_raw_markup,
    compute_matn_hash,
    normalize_ar,
)
from scripts.pipeline.common_models import (
    RAW_DIR,
    GradeTier,
    NarrationType,
    RawExtractedItem,
    get_book_manifest_entry,
)

FOOTNOTE_SEP_RE = re.compile(r"\n?\s*_{5,}\s*\n?")
DOTS_ONLY_BODY_RE = re.compile(r"^[\s.…ـ\-]+$")
ARABIC_DIGITS_RE = re.compile(r"[0-9٠-٩]+")


def parse_arabic_int(text: str | None) -> int | None:
    """Parse first Eastern/Western Arabic integer from text."""
    if not text:
        return None
    m = ARABIC_DIGITS_RE.search(text)
    if not m:
        return None
    normalized = m.group(0).translate(ARABIC_CHAR_MAP)
    try:
        return int(normalized)
    except ValueError:
        return None


def split_page_footnote(page_text: str) -> tuple[str, str]:
    """Split a turath.io page into (body_text, footnote_text) across '_________'."""
    if not page_text:
        return "", ""
    parts = FOOTNOTE_SEP_RE.split(page_text, maxsplit=1)
    body = parts[0].strip()
    footnote = parts[1].strip() if len(parts) > 1 else ""
    # Some Risalah pages contain only '. . . . .' above the footnote separator when a long
    # footnote spills onto the next page.
    if body and DOTS_ONLY_BODY_RE.match(body):
        body = ""
    return body, footnote


class HeadingTracker:
    """Tracks hierarchical 'كتاب > باب' paths across 1-based turath.io page indices."""

    def __init__(self, headings: list[dict[str, Any]] | None = None) -> None:
        self._by_page: dict[int, list[tuple[int, str]]] = {}
        for h in headings or []:
            page_idx = h.get("page")
            if page_idx is None:
                continue
            try:
                p = int(page_idx)
            except (TypeError, ValueError):
                continue
            level = int(h.get("level") or 1)
            title = clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False)
            if not title:
                continue
            self._by_page.setdefault(p, []).append((level, title))

        # Precompute page -> active path using a level stack
        self._sorted_pages = sorted(self._by_page.keys())
        self._path_at_page: dict[int, str] = {}
        stack: list[tuple[int, str]] = []
        for p in self._sorted_pages:
            for level, title in self._by_page[p]:
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
            self._path_at_page[p] = " > ".join(t for _, t in stack)

    def path_for_page(self, page_idx_1based: int) -> str:
        """Return the active hierarchical chapter path at or immediately before page_idx_1based."""
        if not self._sorted_pages:
            return ""
        # Binary search for rightmost heading page <= page_idx_1based
        lo, hi = 0, len(self._sorted_pages) - 1
        ans = -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if self._sorted_pages[mid] <= page_idx_1based:
                ans = self._sorted_pages[mid]
                lo = mid + 1
            else:
                hi = mid - 1
        return self._path_at_page.get(ans, "") if ans != -1 else ""

    def headings_on_page(self, page_idx_1based: int) -> list[tuple[int, str]]:
        return self._by_page.get(page_idx_1based, [])


class BaseBookParser(ABC):
    """Unified base class for all 14 isolated per-book parsers (Stage A)."""

    book_id: int  # Must be set by concrete subclass

    def __init__(
        self,
        *,
        book_entry: dict[str, Any] | None = None,
        raw_dir: Path = RAW_DIR,
    ) -> None:
        self.entry = book_entry or get_book_manifest_entry(self.book_id)
        self.book_id = int(self.entry["turath_id"])
        self.rank = int(self.entry["rank"])
        self.slug = str(self.entry["slug"])
        self.book_name = str(self.entry["name_ar"])
        self.tier = int(self.entry["tier"])
        self.authority_weight = int(self.entry["authority_weight"])
        self.grading_policy = str(self.entry.get("grading_policy", ""))
        self.raw_dir = raw_dir

        self._raw_data: dict[str, Any] | None = None
        self._meta_data: dict[str, Any] | None = None
        self._heading_tracker: HeadingTracker | None = None

    @property
    def raw_path(self) -> Path:
        return self.raw_dir / f"{self.book_id}.json"

    @property
    def meta_path(self) -> Path:
        return self.raw_dir / f"{self.book_id}.meta.json"

    @property
    def raw_data(self) -> dict[str, Any]:
        if self._raw_data is None:
            self._raw_data = json.loads(self.raw_path.read_text(encoding="utf-8"))
        return self._raw_data

    @property
    def meta_data(self) -> dict[str, Any]:
        if self._meta_data is None:
            self._meta_data = json.loads(self.meta_path.read_text(encoding="utf-8"))
        return self._meta_data

    @property
    def pages(self) -> list[dict[str, Any]]:
        data = self.raw_data
        return data["pages"] if isinstance(data, dict) and "pages" in data else data

    @property
    def indexes(self) -> dict[str, Any]:
        return self.meta_data.get("indexes", {})

    @property
    def non_author_pages(self) -> set[int]:
        return {int(p) for p in self.indexes.get("non_author", [])}

    @property
    def author_page_start(self) -> int:
        val = self.meta_data.get("meta", {}).get("author_page_start")
        return int(val) if val is not None else 1

    @property
    def expected_hadith_count(self) -> int | None:
        val = self.indexes.get("number_max")
        return int(val) if val is not None else None

    @property
    def heading_tracker(self) -> HeadingTracker:
        if self._heading_tracker is None:
            self._heading_tracker = HeadingTracker(self.indexes.get("headings", []))
        return self._heading_tracker

    def iter_author_pages(
        self, *, skip_non_author: bool = True
    ) -> Iterator[tuple[int, str | None, int | None, str, str]]:
        """Yield (page_idx_1based, vol, page_num, raw_text, chapter_ar) across author pages."""
        non_author = self.non_author_pages if skip_non_author else set()
        tracker = self.heading_tracker
        for idx0, pg in enumerate(self.pages):
            idx1 = idx0 + 1
            if idx1 in non_author:
                continue
            vol_val = pg.get("vol")
            vol = str(vol_val) if vol_val is not None else None
            page_raw = pg.get("page")
            page_num = parse_arabic_int(str(page_raw)) if page_raw is not None else None
            text = str(pg.get("text") or "")
            chapter_ar = tracker.path_for_page(idx1)
            yield idx1, vol, page_num, text, chapter_ar

    def make_item(
        self,
        *,
        hadith_num: str | None,
        vol: str | None,
        page_num: int | None,
        chapter_ar: str,
        sahabi_name: str,
        matn_original: str,
        grade_tier: GradeTier,
        grade_authenticated_by: str = "",
        grade_weakened_list: list[str] | None = None,
        grade_note_ar: str = "",
        narration_type: NarrationType = "marfu",
        is_ahmad_only_in_majma: bool = False,
        drop_reason: str = "",
        raw_footnote: str = "",
    ) -> RawExtractedItem:
        """Build a clean, normalized RawExtractedItem with automatic hash and word counts."""
        cleaned_matn_orig = clean_raw_markup(matn_original, preserve_newlines=True)
        matn_clean = normalize_ar(cleaned_matn_orig)
        words = matn_clean.split()
        return RawExtractedItem(
            book_id=self.book_id,
            book_name=self.book_name,
            tier=self.tier,
            authority_weight=self.authority_weight,
            hadith_num=hadith_num,
            hadith_num_int=parse_arabic_int(hadith_num),
            vol=vol,
            page_num=page_num,
            chapter_ar=clean_raw_markup(chapter_ar, preserve_newlines=False),
            sahabi_name=clean_raw_markup(sahabi_name, preserve_newlines=False),
            matn_original=cleaned_matn_orig,
            matn_clean=matn_clean,
            matn_word_count=len(words),
            matn_hash=compute_matn_hash(matn_clean),
            grade_tier=grade_tier,
            grade_authenticated_by=grade_authenticated_by,
            grade_weakened_list=list(grade_weakened_list or []),
            grade_note_ar=grade_note_ar,
            narration_type=narration_type,
            is_ahmad_only_in_majma=is_ahmad_only_in_majma,
            drop_reason=drop_reason,
            raw_footnote=clean_raw_markup(raw_footnote, preserve_newlines=False)[:600],
        )

    @abstractmethod
    def parse(self) -> list[RawExtractedItem]:
        """Parse all author pages of this book into RawExtractedItem records."""
