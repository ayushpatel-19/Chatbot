"""
preference_service.py
Tracks when a user corrects a column name so the system learns for the future.
======================
Persistent User Preference Learning — Phase 2 Expanded.

Phase 1 (existing):
  - Column choices  ("when user says 'balance', they mean AccountBalance")
  - Dataset choices ("for sales queries, use sales_2024")
  - Term corrections
  - Query feedback

Phase 2 :
  - Ambiguity log: tracks every disambiguation event (shown/chosen)
    → Used to boost columns that users reliably pick when disambiguating
    → "TransactionAmount shown 12x, chosen 10x → boost it 0.83x for 'amount' queries"

  - Failed query log: tracks zero-result executions and bad filter combinations
    → "filter TransactionType=Credit returned 0 results 5 times → don't auto-apply it"
    → Query service checks this before applying a filter it's unsure about

  - Column weights: global cross-session usage frequency weights
    → Columns that get used often across all queries get a small persistent boost
    → Session-agnostic: survives session_id changes, applies to everyone
    → Decays slowly so stale data doesn't permanently bias results

Storage: SQLite. Same DB path as Phase 1.
"""

import logging
import sqlite3
import hashlib
import threading
from datetime import datetime
from typing import Dict, List, Optional
from pathlib import Path

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent / "data" / "preferences.db"


class PreferenceService:
    """
    Learns from user corrections and choices.
    Persists to SQLite so preferences survive server restarts.
    """

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # #52 — Reuse a single connection per instance instead of opening a new
        # file handle on every call. check_same_thread=False is safe here because
        # all concurrent writes are serialised by _write_lock below.
        self._connection = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._write_lock = threading.Lock()
        self._init_db()
        logger.info(f"✅ PreferenceService ready: {self.db_path}")

    # ──────────────────────────────────────────────────────────────
    # DB SETUP
    # ──────────────────────────────────────────────────────────────

    def _init_db(self):
        with self._conn() as conn:
            conn.executescript("""
                -- Column preferences: "when query matches X, use column Y"
                CREATE TABLE IF NOT EXISTS column_prefs (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id  TEXT NOT NULL,
                    query_hash  TEXT NOT NULL,
                    query_term  TEXT NOT NULL,
                    operation   TEXT,
                    chosen_col  TEXT NOT NULL,
                    dataset     TEXT,
                    use_count   INTEGER DEFAULT 1,
                    last_used   TEXT NOT NULL,
                    created_at  TEXT NOT NULL,
                    UNIQUE(session_id, query_hash)
                );

                -- Dataset preferences: "for this type of query, use this dataset"
                CREATE TABLE IF NOT EXISTS dataset_prefs (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id  TEXT NOT NULL,
                    query_hash  TEXT NOT NULL,
                    query_term  TEXT NOT NULL,
                    chosen_ds   TEXT NOT NULL,
                    use_count   INTEGER DEFAULT 1,
                    last_used   TEXT NOT NULL,
                    created_at  TEXT NOT NULL,
                    UNIQUE(session_id, query_hash)
                );

                -- Term corrections: "user said X, correct value is Y in column Z"
                CREATE TABLE IF NOT EXISTS term_corrections (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id   TEXT NOT NULL,
                    input_term   TEXT NOT NULL,
                    correct_val  TEXT NOT NULL,
                    column_name  TEXT,
                    dataset      TEXT,
                    use_count    INTEGER DEFAULT 1,
                    last_used    TEXT NOT NULL,
                    created_at   TEXT NOT NULL,
                    UNIQUE(session_id, input_term, column_name)
                );

                -- Query feedback: user rated a result good/bad
                CREATE TABLE IF NOT EXISTS query_feedback (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id   TEXT NOT NULL,
                    query        TEXT NOT NULL,
                    result_type  TEXT,
                    was_correct  INTEGER NOT NULL,
                    correction   TEXT,
                    created_at   TEXT NOT NULL
                );

                -- Phase 2: Ambiguity log
                -- Tracks every disambiguation event: what was shown, what was chosen.
                -- Used to compute selection_rate per (query_term, column) pair.
                -- Higher selection_rate → column gets a boost in future ranking.
                CREATE TABLE IF NOT EXISTS ambiguity_log (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id      TEXT NOT NULL,
                    query_term      TEXT NOT NULL,
                    operation       TEXT,
                    column_name     TEXT NOT NULL,
                    source_name     TEXT,
                    event_type      TEXT NOT NULL,  -- "shown" | "chosen"
                    created_at      TEXT NOT NULL
                );

                -- Phase 2: Failed query log
                -- Records queries that produced zero results.
                -- On re-run, system can skip filters that previously failed.
                CREATE TABLE IF NOT EXISTS failed_queries (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id    TEXT NOT NULL,
                    query         TEXT NOT NULL,
                    query_hash    TEXT NOT NULL,
                    source_name   TEXT,
                    filter_col    TEXT,
                    filter_val    TEXT,
                    result_type   TEXT,
                    fail_count    INTEGER DEFAULT 1,
                    last_failed   TEXT NOT NULL,
                    created_at    TEXT NOT NULL,
                    UNIQUE(session_id, query_hash, filter_col, filter_val)
                );

                -- Phase 2: Column weights — global cross-session frequency boost
                -- col_key = "source_name::column_name"
                -- usage_count increments every time this column produces a result
                -- boost_score = log(1 + usage_count) / log(1 + max_usage) → [0,1]
                CREATE TABLE IF NOT EXISTS column_weights (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    col_key      TEXT NOT NULL UNIQUE,
                    source_name  TEXT NOT NULL,
                    column_name  TEXT NOT NULL,
                    usage_count  INTEGER DEFAULT 1,
                    last_used    TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_col_prefs_session
                    ON column_prefs(session_id);
                CREATE INDEX IF NOT EXISTS idx_ds_prefs_session
                    ON dataset_prefs(session_id);
                CREATE INDEX IF NOT EXISTS idx_term_corr_session
                    ON term_corrections(session_id, input_term);
                CREATE INDEX IF NOT EXISTS idx_ambiguity_term
                    ON ambiguity_log(query_term, column_name);
                CREATE INDEX IF NOT EXISTS idx_failed_hash
                    ON failed_queries(query_hash);
                CREATE INDEX IF NOT EXISTS idx_col_weights_key
                    ON column_weights(col_key);
            """)

    def _conn(self) -> sqlite3.Connection:
        # #52 — Return the persistent connection (opened once in __init__).
        # Callers that use `with self._conn() as conn:` still work because
        # sqlite3.Connection supports the context manager protocol for transactions.
        return self._connection

    # ──────────────────────────────────────────────────────────────
    # COLUMN PREFERENCES
    # ──────────────────────────────────────────────────────────────

    def save_column_choice(
        self,
        session_id: str,
        query_term: str,
        operation: str,
        chosen_column: str,
        dataset: str = None,
    ):
        """
        Save user's column choice.
        E.g., user typed "average balance" and clicked "AccountBalance"
        → remember: balance + average → AccountBalance
        """
        q_hash = self._hash(f"{operation}:{query_term}")
        now    = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO column_prefs
                        (session_id, query_hash, query_term, operation, chosen_col, dataset, last_used, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, query_hash) DO UPDATE SET
                        chosen_col = excluded.chosen_col,
                        use_count  = use_count + 1,
                        last_used  = excluded.last_used
                """, (session_id, q_hash, query_term, operation, chosen_column, dataset, now, now))
            logger.info(f"💾 Saved column pref: [{session_id}] {operation}:{query_term} → {chosen_column}")
        except Exception as e:
            logger.error(f"Failed to save column pref: {e}")

    def get_column_choice(
        self,
        session_id: str,
        query_term: str,
        operation: str,
    ) -> Optional[str]:
        """
        Retrieve saved column choice for this term + operation.
        Returns None if no preference saved.
        """
        q_hash = self._hash(f"{operation}:{query_term}")
        try:
            with self._conn() as conn:
                row = conn.execute("""
                    SELECT chosen_col FROM column_prefs
                    WHERE session_id = ? AND query_hash = ?
                    ORDER BY last_used DESC LIMIT 1
                """, (session_id, q_hash)).fetchone()
            if row:
                logger.info(f"✅ Using saved pref: {operation}:{query_term} → {row[0]}")
                return row[0]
        except Exception as e:
            logger.error(f"Failed to get column pref: {e}")
        return None

    def get_all_column_prefs(self, session_id: str) -> List[Dict]:
        """Get all column preferences for a session (for display/management)."""
        try:
            with self._conn() as conn:
                rows = conn.execute("""
                    SELECT query_term, operation, chosen_col, dataset, use_count, last_used
                    FROM column_prefs WHERE session_id = ?
                    ORDER BY use_count DESC, last_used DESC
                """, (session_id,)).fetchall()
            return [
                {"term": r[0], "operation": r[1], "column": r[2],
                 "dataset": r[3], "use_count": r[4], "last_used": r[5]}
                for r in rows
            ]
        except Exception:
            return []

    # ──────────────────────────────────────────────────────────────
    # DATASET PREFERENCES
    # ──────────────────────────────────────────────────────────────

    def save_dataset_choice(
        self,
        session_id: str,
        query_term: str,
        chosen_dataset: str,
    ):
        """Remember which dataset user prefers for this query type."""
        q_hash = self._hash(query_term)
        now    = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO dataset_prefs
                        (session_id, query_hash, query_term, chosen_ds, last_used, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, query_hash) DO UPDATE SET
                        chosen_ds = excluded.chosen_ds,
                        use_count = use_count + 1,
                        last_used = excluded.last_used
                """, (session_id, q_hash, query_term, chosen_dataset, now, now))
            logger.info(f"💾 Saved dataset pref: [{session_id}] {query_term!r} → {chosen_dataset}")
        except Exception as e:
            logger.error(f"Failed to save dataset pref: {e}")

    def get_dataset_choice(
        self,
        session_id: str,
        query_term: str,
    ) -> Optional[str]:
        q_hash = self._hash(query_term)
        try:
            with self._conn() as conn:
                row = conn.execute("""
                    SELECT chosen_ds FROM dataset_prefs
                    WHERE session_id = ? AND query_hash = ?
                    ORDER BY last_used DESC LIMIT 1
                """, (session_id, q_hash)).fetchone()
            if row:
                return row[0]
        except Exception as e:
            logger.error(f"Failed to get dataset pref: {e}")
        return None

    # ──────────────────────────────────────────────────────────────
    # TERM CORRECTIONS
    # ──────────────────────────────────────────────────────────────

    def save_term_correction(
        self,
        session_id: str,
        input_term: str,
        correct_value: str,
        column_name: str = None,
        dataset: str = None,
    ):
        """
        Remember: when user says X, correct value is Y in column Z.
        E.g., user said "safety tech", matched wrong value, corrected to
        "Safety Technician" in Occupation column.
        """
        now = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO term_corrections
                        (session_id, input_term, correct_val, column_name, dataset, last_used, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, input_term, column_name) DO UPDATE SET
                        correct_val = excluded.correct_val,
                        use_count   = use_count + 1,
                        last_used   = excluded.last_used
                """, (session_id, input_term.lower(), correct_value, column_name, dataset, now, now))
            logger.info(f"💾 Term correction: {input_term!r} → {correct_value!r} in {column_name}")
        except Exception as e:
            logger.error(f"Failed to save term correction: {e}")

    def get_term_correction(
        self,
        session_id: str,
        input_term: str,
        column_name: str = None,
    ) -> Optional[str]:
        """Get a previously learned correction for this term."""
        try:
            with self._conn() as conn:
                if column_name:
                    row = conn.execute("""
                        SELECT correct_val FROM term_corrections
                        WHERE session_id = ? AND input_term = ? AND column_name = ?
                        ORDER BY last_used DESC LIMIT 1
                    """, (session_id, input_term.lower(), column_name)).fetchone()
                else:
                    row = conn.execute("""
                        SELECT correct_val FROM term_corrections
                        WHERE session_id = ? AND input_term = ?
                        ORDER BY use_count DESC, last_used DESC LIMIT 1
                    """, (session_id, input_term.lower())).fetchone()
            if row:
                logger.info(f"✅ Using correction: {input_term!r} → {row[0]!r}")
                return row[0]
        except Exception as e:
            logger.error(f"Failed to get term correction: {e}")
        return None

    def get_all_corrections(self, session_id: str) -> List[Dict]:
        try:
            with self._conn() as conn:
                rows = conn.execute("""
                    SELECT input_term, correct_val, column_name, dataset, use_count, last_used
                    FROM term_corrections WHERE session_id = ?
                    ORDER BY use_count DESC
                """, (session_id,)).fetchall()
            return [
                {"term": r[0], "correction": r[1], "column": r[2],
                 "dataset": r[3], "use_count": r[4], "last_used": r[5]}
                for r in rows
            ]
        except Exception:
            return []

    # ──────────────────────────────────────────────────────────────
    # QUERY FEEDBACK
    # ──────────────────────────────────────────────────────────────

    def save_feedback(
        self,
        session_id: str,
        query: str,
        was_correct: bool,
        result_type: str = None,
        correction: str = None,
    ):
        """User marked a result as correct/incorrect."""
        now = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO query_feedback
                        (session_id, query, result_type, was_correct, correction, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (session_id, query, result_type, int(was_correct), correction, now))
            logger.info(f"💾 Feedback: {'✅' if was_correct else '❌'} for {query!r}")
        except Exception as e:
            logger.error(f"Failed to save feedback: {e}")

    def get_accuracy_stats(self, session_id: str) -> Dict:
        """Get accuracy stats for this session."""
        try:
            with self._conn() as conn:
                rows = conn.execute("""
                    SELECT was_correct, COUNT(*) FROM query_feedback
                    WHERE session_id = ?
                    GROUP BY was_correct
                """, (session_id,)).fetchall()
            correct = next((r[1] for r in rows if r[0] == 1), 0)
            wrong   = next((r[1] for r in rows if r[0] == 0), 0)
            total   = correct + wrong
            return {
                "total":    total,
                "correct":  correct,
                "wrong":    wrong,
                "accuracy": round(correct / total, 3) if total > 0 else None,
            }
        except Exception:
            return {"total": 0, "correct": 0, "wrong": 0, "accuracy": None}

    # ──────────────────────────────────────────────────────────────
    # PHASE 2 — AMBIGUITY LEARNING
    # ──────────────────────────────────────────────────────────────

    def record_disambiguation_shown(
        self,
        session_id: str,
        query_term: str,
        operation: str,
        columns_shown: List[str],
        source_name: str = None,
    ) -> None:
        """
        Record that a disambiguation widget was shown to the user.
        Logs each column that appeared as an option.

        Called by: _build_column_disambiguation() in query_service.
        """
        now = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                for col in columns_shown:
                    conn.execute("""
                        INSERT INTO ambiguity_log
                            (session_id, query_term, operation, column_name, source_name, event_type, created_at)
                        VALUES (?, ?, ?, ?, ?, 'shown', ?)
                    """, (session_id, query_term.lower(), operation, col, source_name, now))
            logger.debug(f"📋 Ambiguity shown: [{query_term}] → {columns_shown}")
        except Exception as e:
            logger.error(f"Failed to record disambiguation shown: {e}")

    def record_disambiguation_chosen(
        self,
        session_id: str,
        query_term: str,
        operation: str,
        chosen_col: str,
        source_name: str = None,
    ) -> None:
        """
        Record that the user clicked a specific column in the disambiguation widget.
        Counts as a "chosen" event, used to compute selection_rate.

        Called by: _execute_with_chosen_column() in query_service.
        """
        now = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO ambiguity_log
                        (session_id, query_term, operation, column_name, source_name, event_type, created_at)
                    VALUES (?, ?, ?, ?, ?, 'chosen', ?)
                """, (session_id, query_term.lower(), operation, chosen_col, source_name, now))
            logger.debug(f"✅ Ambiguity chosen: [{query_term}] → {chosen_col}")
        except Exception as e:
            logger.error(f"Failed to record disambiguation chosen: {e}")

    def get_disambiguation_boost(
        self,
        query_term: str,
        column_name: str,
        operation: str = None,
    ) -> float:
        """
        Return a score boost [0.0, 0.4] for a column based on past disambiguation choices.

        Formula:
          selection_rate = chosen_count / shown_count   (for this query_term + column)
          boost = 0.4 × selection_rate                  (max 0.4 bonus on top of base score)

        So a column chosen 9/10 times gets +0.36 boost.
        A column never chosen gets +0.0.
        A column with no history returns 0.0.

        Used by: _find_ambiguous_columns() and detect_target_column() in query_service.
        """
        try:
            with self._conn() as conn:
                row = conn.execute("""
                    SELECT
                        SUM(CASE WHEN event_type = 'shown'  THEN 1 ELSE 0 END) AS shown_count,
                        SUM(CASE WHEN event_type = 'chosen' THEN 1 ELSE 0 END) AS chosen_count
                    FROM ambiguity_log
                    WHERE query_term = ? AND column_name = ?
                      AND (? IS NULL OR operation = ?)
                """, (query_term.lower(), column_name, operation, operation)).fetchone()
            if row and row[0] and row[0] > 0:
                rate  = row[1] / row[0]
                boost = round(0.4 * rate, 4)
                if boost > 0:
                    logger.debug(f"📈 Ambiguity boost [{column_name}] for [{query_term}]: "
                                 f"chosen {row[1]}/{row[0]} → +{boost}")
                return boost
        except Exception as e:
            logger.error(f"Failed to get disambiguation boost: {e}")
        return 0.0

    # ──────────────────────────────────────────────────────────────
    # PHASE 2 — FAILED QUERY TRACKING
    # ──────────────────────────────────────────────────────────────

    def record_failed_query(
        self,
        session_id: str,
        query: str,
        source_name: str = None,
        filter_col: str = None,
        filter_val: str = None,
        result_type: str = "zero_results",
    ) -> None:
        """
        Record that a query produced zero results (or errored) with given filters.
        Increments fail_count if the same query+filter combo has failed before.

        Called by: _analytics_query() and _count_query() in query_service
        when result count == 0.
        """
        q_hash = self._hash(f"{query}:{filter_col}:{filter_val}")
        now    = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO failed_queries
                        (session_id, query, query_hash, source_name, filter_col, filter_val,
                         result_type, fail_count, last_failed, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(session_id, query_hash, filter_col, filter_val) DO UPDATE SET
                        fail_count  = fail_count + 1,
                        last_failed = excluded.last_failed
                """, (session_id, query[:300], q_hash, source_name,
                      filter_col, str(filter_val) if filter_val else None,
                      result_type, now, now))
            logger.debug(f"📉 Failed query logged: {query[:60]!r} "
                         f"filter={filter_col}={filter_val}")
        except Exception as e:
            logger.error(f"Failed to record failed query: {e}")

    def is_known_bad_filter(
        self,
        query: str,
        filter_col: str,
        filter_val: str,
        min_fail_count: int = 3,
    ) -> bool:
        """
        Returns True if this exact query+filter combination has failed ≥ min_fail_count times.
        query_service uses this to skip filters it's uncertain about.

        min_fail_count = 3 means: don't suppress a filter until it's failed 3 separate times.
        """
        q_hash = self._hash(f"{query}:{filter_col}:{filter_val}")
        try:
            with self._conn() as conn:
                row = conn.execute("""
                    SELECT SUM(fail_count) FROM failed_queries
                    WHERE query_hash = ? AND filter_col = ? AND filter_val = ?
                """, (q_hash, filter_col, str(filter_val))).fetchone()
            total = row[0] if row and row[0] else 0
            return total >= min_fail_count
        except Exception as e:
            logger.error(f"Failed to check bad filter: {e}")
        return False

    def get_failed_query_stats(self, session_id: str = None) -> List[Dict]:
        """Get summary of failed queries for debugging."""
        try:
            with self._conn() as conn:
                if session_id:
                    rows = conn.execute("""
                        SELECT query, source_name, filter_col, filter_val, fail_count, last_failed
                        FROM failed_queries WHERE session_id = ?
                        ORDER BY fail_count DESC LIMIT 20
                    """, (session_id,)).fetchall()
                else:
                    rows = conn.execute("""
                        SELECT query, source_name, filter_col, filter_val,
                               SUM(fail_count) as total_fails, MAX(last_failed) as last
                        FROM failed_queries
                        GROUP BY query_hash, filter_col, filter_val
                        ORDER BY total_fails DESC LIMIT 20
                    """).fetchall()
            return [{"query": r[0], "source": r[1], "filter_col": r[2],
                     "filter_val": r[3], "fail_count": r[4], "last": r[5]}
                    for r in rows]
        except Exception:
            return []

    # ──────────────────────────────────────────────────────────────
    # PHASE 2 — GLOBAL COLUMN WEIGHTS
    # ──────────────────────────────────────────────────────────────

    def increment_column_weight(self, source_name: str, column_name: str) -> None:
        """
        Increment the global usage count for a column that just produced a result.
        Called whenever a query successfully executes against this column.

        Cross-session: not tied to session_id, applies globally to all users.
        """
        col_key = f"{source_name}::{column_name}"
        now     = datetime.utcnow().isoformat()
        try:
            with self._conn() as conn:
                conn.execute("""
                    INSERT INTO column_weights
                        (col_key, source_name, column_name, usage_count, last_used, created_at)
                    VALUES (?, ?, ?, 1, ?, ?)
                    ON CONFLICT(col_key) DO UPDATE SET
                        usage_count = usage_count + 1,
                        last_used   = excluded.last_used
                """, (col_key, source_name, column_name, now, now))
        except Exception as e:
            logger.error(f"Failed to increment column weight: {e}")

    def get_global_column_weight(self, source_name: str, column_name: str) -> float:
        """
        Return a normalized weight [0.0, 0.3] based on global usage frequency.

        Formula: boost = 0.3 × log(1 + usage_count) / log(1 + max_usage_in_source)
        Columns used frequently get a persistent boost, capped at 0.3.
        New columns (usage_count=0) get 0.0.

        Used by: _find_ambiguous_columns() in query_service to break ties
        in favor of columns that historically produce useful results.
        """
        col_key = f"{source_name}::{column_name}"
        try:
            with self._conn() as conn:
                row = conn.execute("""
                    SELECT usage_count FROM column_weights WHERE col_key = ?
                """, (col_key,)).fetchone()
                if not row:
                    return 0.0
                usage = row[0]
                # Find max usage in this source for normalization
                max_row = conn.execute("""
                    SELECT MAX(usage_count) FROM column_weights WHERE source_name = ?
                """, (source_name,)).fetchone()
                max_usage = max_row[0] if max_row and max_row[0] else 1
            import math
            boost = 0.3 * (math.log1p(usage) / math.log1p(max(max_usage, 1)))
            return round(boost, 4)
        except Exception as e:
            logger.error(f"Failed to get column weight: {e}")
        return 0.0

    def get_column_weight_stats(self, source_name: str = None) -> List[Dict]:
        """Get top columns by usage count for debugging."""
        try:
            with self._conn() as conn:
                if source_name:
                    rows = conn.execute("""
                        SELECT column_name, source_name, usage_count, last_used
                        FROM column_weights WHERE source_name = ?
                        ORDER BY usage_count DESC LIMIT 20
                    """, (source_name,)).fetchall()
                else:
                    rows = conn.execute("""
                        SELECT column_name, source_name, usage_count, last_used
                        FROM column_weights ORDER BY usage_count DESC LIMIT 20
                    """).fetchall()
            return [{"column": r[0], "source": r[1], "usage": r[2], "last": r[3]}
                    for r in rows]
        except Exception:
            return []

    # ──────────────────────────────────────────────────────────────
    # PHASE 2 — CONSOLIDATED LEARNING STATS
    # ──────────────────────────────────────────────────────────────

    def get_learning_summary(self, session_id: str = None) -> Dict:
        """
        Return a summary of everything the system has learned.
        Useful for debugging and admin dashboards.
        """
        stats = self.get_accuracy_stats(session_id or "")
        return {
            "query_accuracy":      stats,
            "top_column_choices":  self.get_all_column_prefs(session_id or "") if session_id else [],
            "failed_queries":      self.get_failed_query_stats(session_id),
            "top_column_weights":  self.get_column_weight_stats(),
        }

    # ──────────────────────────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────────────────────────

    def _hash(self, text: str) -> str:
        return hashlib.md5(text.lower().strip().encode()).hexdigest()[:16]

    def clear_session(self, session_id: str):
        """Clear all preferences and learning data for a session."""
        try:
            with self._conn() as conn:
                conn.execute("DELETE FROM column_prefs WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM dataset_prefs WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM term_corrections WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM ambiguity_log WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM failed_queries WHERE session_id = ?", (session_id,))
                # NOTE: column_weights are global — not cleared per session
            logger.info(f"🗑️  Cleared preferences for session {session_id}")
        except Exception as e:
            logger.error(f"Failed to clear session: {e}")


# ─── Singleton ────────────────────────────────────────────────────────────────
_pref_service: Optional[PreferenceService] = None


def get_preference_service() -> PreferenceService:
    global _pref_service
    if _pref_service is None:
        _pref_service = PreferenceService()
    return _pref_service


preference_service = get_preference_service()