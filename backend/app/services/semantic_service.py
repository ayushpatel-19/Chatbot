"""
semantic_service.py — Semantic Understanding Layer
===================================================
Free, local semantic matching using sentence-transformers.
Solves: "women" → "Female", "men" → "Male", "savings account" vs "superannuation savings"

Installation: pip install sentence-transformers scikit-learn
Cost: $0.00 (runs locally)
"""

from sentence_transformers import SentenceTransformer
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
import logging
from typing import List, Tuple, Optional, Dict
import re

logger = logging.getLogger(__name__)


class SemanticService:
    """
    Provides semantic understanding capabilities using free local embeddings.

    Features:
    - Converts text to semantic vectors (384 dimensions)
    - Computes semantic similarity between texts
    - Finds best semantic matches from candidates
    - Cached for performance
    """

    def __init__(self, model_name: str = 'all-mpnet-base-v2'):
        """
        Initialize semantic service with free local model.

        Args:
            model_name: Sentence transformer model (default: all-MiniLM-L6-v2)
                       - Fast, accurate, runs on CPU
                       - 384-dim embeddings
                       - ~80MB model size
        """
        logger.info(f"Loading semantic model: {model_name}")
        # #84 — Use the shared SentenceTransformer singleton.
        # semantic_service previously loaded all-mpnet-base-v2 (~420 MB) as its own
        # instance. The shared embedder uses all-MiniLM-L6-v2 (~80 MB) which is
        # sufficient for similarity scoring and avoids loading a second heavy model.
        from app.services.shared_embedder import get_embedder
        self.model = get_embedder()
        # #70 — Bounded LRU cache: plain dict grows forever (each 384-dim float32
        # vector is ~1.5 KB; 10k unique queries = ~15 MB unbounded).
        # OrderedDict gives O(1) LRU eviction without adding dependencies.
        from collections import OrderedDict
        self._cache: OrderedDict = OrderedDict()
        self._cache_maxsize = 2000
        logger.info("Semantic service initialized")

    def embed(self, text: str) -> np.ndarray:
        """
        Convert text to semantic vector.

        Args:
            text: Input text to embed

        Returns:
            384-dimensional numpy array representing semantic meaning
        """
        # Normalize text
        normalized = text.lower().strip()

        # Check cache
        if normalized in self._cache:
            # Move to end (most recently used)
            self._cache.move_to_end(normalized)
            return self._cache[normalized]

        # Generate embedding
        vector = self.model.encode(normalized, convert_to_numpy=True)

        # Cache with LRU eviction — evict least recently used when full
        self._cache[normalized] = vector
        self._cache.move_to_end(normalized)
        if len(self._cache) > self._cache_maxsize:
            self._cache.popitem(last=False)  # remove oldest entry

        return vector


    def similarity(self, text1: str, text2: str) -> float:
        """
        Compute semantic similarity between two texts.
        Includes fast guards for exact/substring matches to improve
        short-text reliability and performance.
        """

        if not text1 or not text2:
            return 0.0

        a = text1.lower().strip()
        b = text2.lower().strip()

        import re

        def normalize(text: str):
            text = text.lower()
            text = re.sub(r"[_\-]+", " ", text)
            text = re.sub(r"[^a-z0-9\s]", "", text)
            return set(text.split())

        a_words = normalize(a)
        b_words = normalize(b)

        # ✅ Exact normalized word match
        if a_words == b_words:
            return 1.0

        # ✅ If one is strict subset of the other (safer than substring)
        if a_words.issubset(b_words) or b_words.issubset(a_words):
            return 0.92

        # ✅ Fallback to embeddings
        v1 = self.embed(a)
        v2 = self.embed(b)
        return float(cosine_similarity([v1], [v2])[0][0])

    def best_match(
        self,
        query: str,
        candidates: List[str],
        threshold: float = 0.0
    ) -> Tuple[Optional[str], float]:
        """
        Find the best semantic match from a list of candidates.

        Args:
            query: Text to match
            candidates: List of candidate texts
            threshold: Minimum similarity score to accept (default: 0.0)

        Returns:
            Tuple of (best_match, score) or (None, 0.0) if no match above threshold

        Examples:
            best_match("women", ["Male", "Female"]) → ("Female", 0.82)
            best_match("salary", ["Age", "Income", "Balance"]) → ("Income", 0.71)
        """
        if not candidates:
            return None, 0.0

        query_vec = self.embed(query)
        candidate_vecs = [self.embed(c) for c in candidates]

        similarities = cosine_similarity([query_vec], candidate_vecs)[0]

        best_idx = int(np.argmax(similarities))
        best_score = float(similarities[best_idx])

        if best_score < threshold:
            return None, 0.0

        return candidates[best_idx], best_score

    def match_value_to_column(
        self,
        query_term: str,
        categorical_schema: Dict[str, List[str]],
        threshold: float = 0.65
    ) -> Optional[Tuple[str, str, float]]:
        """
        Match a query term to a column value in categorical schema.

        Args:
            query_term: Term from user query (e.g., "women", "male", "private")
            categorical_schema: Dict of {column: [values]}
            threshold: Minimum similarity to accept match

        Returns:
            Tuple of (column, value, score) or None if no match

        Examples:
            query_term="women", schema={"Sex": ["Male", "Female"]}
            → ("Sex", "Female", 0.82)
        """
        best_match = None
        best_score = 0.0
        best_column = None

        for column, values in categorical_schema.items():
            for value in values:
                score = self.similarity(query_term, value)

                if score > best_score and score >= threshold:
                    best_score = score
                    best_match = value
                    best_column = column

        if best_match:
            logger.debug(f"Semantic match: '{query_term}' → '{best_match}' "
                        f"in column '{best_column}' (score: {best_score:.3f})")
            return best_column, best_match, best_score

        return None

    def match_column_for_query(
        self,
        query: str,
        columns: List[str],
        threshold: float = 0.4
    ) -> Tuple[Optional[str], float]:
        """
        Find which column a query is asking about.

        Args:
            query: User query
            columns: List of column names
            threshold: Minimum similarity

        Returns:
            Tuple of (column_name, score)

        Examples:
            query="average balance", columns=["Age", "Balance", "Income"]
            → ("Balance", 0.78)

            query="salary of John", columns=["Name", "Salary", "Department"]
            → ("Salary", 0.82)
        """
        # Extract key terms from query (remove stopwords)
        stopwords = {"what", "is", "the", "of", "for", "a", "an", "in", "on",
                     "show", "get", "find", "tell", "me", "average", "total",
                     "sum", "count", "how", "many"}

        query_terms = [w for w in re.sub(r'[^a-z0-9 ]', ' ', query.lower()).split()
                      if w not in stopwords and len(w) > 2]

        if not query_terms:
            return self.best_match(query, columns, threshold)

        # Try full query first
        best_col, best_score = self.best_match(query, columns, threshold)

        # Also try individual query terms
        for term in query_terms:
            col, score = self.best_match(term, columns, 0.0)
            if score > best_score:
                best_score = score
                best_col = col

        # Boost score if column name appears in query exactly
        if best_col:
            col_normalized = best_col.lower().replace("_", " ").replace("-", " ")
            if col_normalized in query.lower():
                best_score = min(best_score + 0.2, 1.0)

        return best_col, best_score

    def rank_columns_by_relevance(
        self,
        query: str,
        columns: List[str],
        top_k: int = 3
    ) -> List[Tuple[str, float]]:
        """
        Rank all columns by relevance to query.

        Args:
            query: User query
            columns: List of column names
            top_k: Number of top results to return

        Returns:
            List of (column, score) tuples, sorted by score descending
        """
        if not columns:
            return []

        query_vec = self.embed(query)
        col_vecs = [self.embed(col) for col in columns]

        similarities = cosine_similarity([query_vec], col_vecs)[0]

        # Create list of (column, score) and sort
        ranked = [(columns[i], float(similarities[i]))
                  for i in range(len(columns))]
        ranked.sort(key=lambda x: x[1], reverse=True)

        return ranked[:top_k]

    def clear_cache(self):
        """Clear embedding cache to free memory"""
        self._cache.clear()
        logger.info("Semantic cache cleared")

    def cache_size(self) -> int:
        """Get number of cached embeddings"""
        return len(self._cache)


# Global singleton instance
_semantic_service = None

def get_semantic_service() -> SemanticService:
    """
    Get or create global semantic service instance.

    Returns:
        SemanticService singleton
    """
    global _semantic_service
    if _semantic_service is None:
        _semantic_service = SemanticService()
    return _semantic_service


# Convenience alias
semantic = get_semantic_service()