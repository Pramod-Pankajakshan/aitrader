"""
threshold_filter.py — Similarity Threshold + Confidence Scorer
==============================================================
Filters low-quality RAG chunks and assigns a confidence level
based on average similarity of retrieved results.

Usage:
    from llm.tuning.threshold_filter import ThresholdFilter

    tf = ThresholdFilter(min_similarity=0.72)
    chunks, confidence, avg_sim = tf.filter(raw_chunks)
"""


class ThresholdFilter:
    """
    Filters RAG chunks below a similarity threshold and scores confidence.

    Args:
        min_similarity: Drop chunks below this score (0.0–1.0). Default 0.72.
        high_threshold:  avg_sim >= this → HIGH confidence. Default 0.80.
        medium_threshold: avg_sim >= this → MEDIUM confidence. Default 0.70.
    """

    def __init__(
        self,
        min_similarity: float = 0.72,
        high_threshold: float = 0.80,
        medium_threshold: float = 0.70,
    ):
        self.min_similarity   = min_similarity
        self.high_threshold   = high_threshold
        self.medium_threshold = medium_threshold

    def filter(self, chunks: list[dict]) -> tuple[list[dict], str, float]:
        """
        Filter chunks and return confidence rating.

        Args:
            chunks: List of {text, meta, similarity} dicts from _query_rag()

        Returns:
            (filtered_chunks, confidence, avg_similarity)
            confidence: "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT"
        """
        if not chunks:
            return [], "INSUFFICIENT", 0.0

        # Drop chunks below threshold
        filtered = [c for c in chunks if c.get("similarity", 0) >= self.min_similarity]

        if not filtered:
            return [], "INSUFFICIENT", 0.0

        avg_sim = sum(c["similarity"] for c in filtered) / len(filtered)

        if avg_sim >= self.high_threshold:
            confidence = "HIGH"
        elif avg_sim >= self.medium_threshold:
            confidence = "MEDIUM"
        else:
            confidence = "LOW"

        return filtered, confidence, round(avg_sim, 4)

    def is_sufficient(self, chunks: list[dict]) -> bool:
        """Quick check: are there enough quality chunks to answer?"""
        filtered, confidence, _ = self.filter(chunks)
        return confidence != "INSUFFICIENT"
