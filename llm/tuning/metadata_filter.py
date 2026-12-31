"""
metadata_filter.py — Metadata Pre-Filter for RAG Chunks
========================================================
Filters retrieved chunks by metadata fields (date range, source type)
BEFORE sending to the LLM. Stops old or irrelevant chunks polluting answers.

Usage:
    from llm.tuning.metadata_filter import MetadataFilter
    from datetime import datetime, timedelta

    mf = MetadataFilter(
        max_age_hours=48,
        allowed_sources=["trades_log", "market_signals"],
    )
    fresh_chunks = mf.filter(chunks)
"""

from datetime import datetime, timedelta, timezone


class MetadataFilter:
    """
    Filters RAG chunks by date and/or source before sending to LLM.

    Args:
        max_age_hours:    Drop chunks older than N hours. None = no date filter.
        allowed_sources:  Keep only chunks from these sources. None = allow all.
        date_field:       Metadata key holding the date string. Default "date".
        source_field:     Metadata key holding the source name. Default "source".
        date_formats:     List of strptime formats to try when parsing dates.
    """

    DEFAULT_DATE_FORMATS = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%SZ",
    ]

    def __init__(
        self,
        max_age_hours: int | None = 48,
        allowed_sources: list[str] | None = None,
        date_field: str = "date",
        source_field: str = "source",
        date_formats: list[str] | None = None,
    ):
        self.max_age_hours   = max_age_hours
        self.allowed_sources = allowed_sources
        self.date_field      = date_field
        self.source_field    = source_field
        self.date_formats    = date_formats or self.DEFAULT_DATE_FORMATS

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _parse_date(self, date_str: str) -> datetime | None:
        """Try multiple formats to parse a date string."""
        if not date_str:
            return None
        for fmt in self.date_formats:
            try:
                dt = datetime.strptime(date_str.strip(), fmt)
                # Treat naive datetimes as UTC
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except ValueError:
                continue
        return None

    def _is_fresh(self, chunk: dict) -> bool:
        """Return True if chunk is within max_age_hours."""
        if self.max_age_hours is None:
            return True
        date_str = chunk.get("meta", {}).get(self.date_field, "")
        dt = self._parse_date(date_str)
        if dt is None:
            # Can't parse date — keep chunk (fail open)
            return True
        cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=self.max_age_hours)
        return dt >= cutoff

    def _is_allowed_source(self, chunk: dict) -> bool:
        """Return True if chunk source is in allowed_sources."""
        if self.allowed_sources is None:
            return True
        source = chunk.get("meta", {}).get(self.source_field, "")
        return source in self.allowed_sources

    # ── Public ────────────────────────────────────────────────────────────────

    def filter(self, chunks: list[dict]) -> list[dict]:
        """
        Filter chunks by date and source.

        Args:
            chunks: List of {text, meta, similarity} dicts from _query_rag().

        Returns:
            Filtered list. May be empty if nothing passes.
        """
        return [
            c for c in chunks
            if self._is_fresh(c) and self._is_allowed_source(c)
        ]

    def filter_with_stats(self, chunks: list[dict]) -> dict:
        """
        Filter and return stats — useful for logging/debugging.

        Returns:
            {
              "filtered": [...],
              "total_in": int,
              "total_out": int,
              "dropped_age": int,
              "dropped_source": int,
            }
        """
        dropped_age    = 0
        dropped_source = 0
        kept           = []

        for c in chunks:
            fresh   = self._is_fresh(c)
            allowed = self._is_allowed_source(c)
            if not fresh:
                dropped_age += 1
            elif not allowed:
                dropped_source += 1
            else:
                kept.append(c)

        return {
            "filtered":       kept,
            "total_in":       len(chunks),
            "total_out":      len(kept),
            "dropped_age":    dropped_age,
            "dropped_source": dropped_source,
        }
