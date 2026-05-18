# """
# conversation_service.py — Conversational Intelligence
# ======================================================
# Maintains conversation context and handles follow-up queries.

# FEATURES:
# ✅ Remembers previous queries
# ✅ Handles "what about his salary?" follow-ups
# ✅ Multi-turn conversations
# ✅ Session management
# ✅ Context-aware responses
# """

# import logging
# from typing import Dict, List, Optional
# from datetime import datetime
# import re

# logger = logging.getLogger(__name__)


# class ConversationContext:
#     """
#     Maintains context for a single conversation session.
#     """

#     def __init__(self, session_id: str):
#         self.session_id = session_id
#         self.history: List[Dict] = []
#         self.current_context = {
#             "last_query": None,
#             "last_intent": None,
#             "last_result": None,
#             "last_entity": None,  # Person/record from last query
#             "last_filters": [],   # Filters from last query
#             "last_source": None,  # Data source used
#             "last_columns": []    # Columns referenced
#         }
#         self.created_at = datetime.now()
#         self.last_activity = datetime.now()

#     def add_turn(self, user_message: str, assistant_response: Dict):
#         """Add a conversation turn"""
#         self.history.append({
#             "timestamp": datetime.now(),
#             "user": user_message,
#             "assistant": assistant_response,
#         })
#         self.last_activity = datetime.now()

#     def update_context(self, **kwargs):
#         """Update current context"""
#         self.current_context.update(kwargs)
#         self.last_activity = datetime.now()

#     def get_context(self) -> Dict:
#         """Get current context"""
#         return self.current_context.copy()

#     def is_expired(self, timeout_minutes: int = 30) -> bool:
#         """Check if session has expired"""
#         elapsed = (datetime.now() - self.last_activity).total_seconds() / 60
#         return elapsed > timeout_minutes


# class ConversationService:
#     """
#     Manages all conversation sessions and provides conversational intelligence.
#     """

#     def __init__(self):
#         self.sessions: Dict[str, ConversationContext] = {}
#         self.default_session = "default"

#     def get_or_create_session(self, session_id: Optional[str] = None) -> ConversationContext:
#         """
#         Get existing session or create new one.

#         Args:
#             session_id: Session identifier (None = use default)

#         Returns:
#             ConversationContext for this session
#         """
#         if session_id is None:
#             session_id = self.default_session

#         # Clean up expired sessions
#         self._cleanup_expired_sessions()

#         if session_id not in self.sessions:
#             self.sessions[session_id] = ConversationContext(session_id)
#             logger.info(f"📝 Created new conversation session: {session_id}")

#         return self.sessions[session_id]

#     def _cleanup_expired_sessions(self, timeout_minutes: int = 30):
#         """Remove expired sessions"""
#         expired = [
#             sid for sid, ctx in self.sessions.items()
#             if ctx.is_expired(timeout_minutes)
#         ]
#         for sid in expired:
#             del self.sessions[sid]
#             logger.info(f"🗑️ Cleaned up expired session: {sid}")

#     def is_followup(self, query: str, session_id: Optional[str] = None) -> bool:
#         """
#         Detect if this is a follow-up question.

#         Args:
#             query: User query
#             session_id: Session identifier

#         Returns:
#             True if this appears to be a follow-up

#         Examples:
#             "his salary" → True (pronoun)
#             "what about women?" → True (context reference)
#             "same client" → True (explicit reference)
#             "how many clients?" → False (new query)
#         """
#         session = self.get_or_create_session(session_id)

#         # No history = can't be follow-up
#         if not session.history:
#             return False

#         query_lower = query.lower()

#         # Pattern 1: Pronouns
#         pronouns = ["his", "her", "their", "he", "she", "they", "it"]
#         if any(f"\\b{p}\\b" in query_lower for p in pronouns):
#             return True

#         # Pattern 2: Demonstratives
#         demonstratives = [
#             "this person", "that person", "this client", "that client",
#             "this employee", "that employee", "this record", "that record",
#             "same person", "same client", "same employee"
#         ]
#         if any(d in query_lower for d in demonstratives):
#             return True

#         # Pattern 3: Context modifiers
#         modifiers = ["what about", "how about", "and", "also", "too"]
#         if any(query_lower.startswith(m) for m in modifiers):
#             return True

#         # Pattern 4: Very short query (likely continuing context)
#         words = query.split()
#         if len(words) <= 3 and session.current_context.get("last_entity"):
#             return True

#         return False

#     def resolve_followup(
#         self,
#         query: str,
#         session_id: Optional[str] = None
#     ) -> Optional[Dict]:
#         """
#         Resolve a follow-up query using conversation context.

#         Args:
#             query: Follow-up query
#             session_id: Session identifier

#         Returns:
#             Dict with resolved context or None if can't resolve

#         Examples:
#             Context: Last found "John Smith" (record)
#             Query: "his salary" → Extract "salary" field from John's record

#             Context: Last query "women above 40"
#             Query: "what about men?" → Change filter from Female to Male
#         """
#         session = self.get_or_create_session(session_id)
#         context = session.get_context()

#         if not context.get("last_result"):
#             return None

#         query_lower = query.lower()

#         # Type 1: Field extraction from previous entity
#         if context.get("last_entity"):
#             # Extract field name from query
#             field_terms = self._extract_field_terms(query)

#             if field_terms:
#                 return {
#                     "type": "field_extraction",
#                     "entity": context["last_entity"],
#                     "field_query": " ".join(field_terms),
#                     "source_columns": context.get("last_columns", [])
#                 }

#         # Type 2: Filter modification
#         if "what about" in query_lower or "how about" in query_lower:
#             # Extract new filter value
#             new_term = query_lower.split("what about")[-1].strip()
#             new_term = query_lower.split("how about")[-1].strip() if "how about" in query_lower else new_term
#             new_term = new_term.rstrip("?").strip()

#             return {
#                 "type": "filter_modification",
#                 "previous_filters": context.get("last_filters", []),
#                 "previous_intent": context.get("last_intent"),
#                 "new_term": new_term,
#                 "previous_query": context.get("last_query")
#             }

#         # Type 3: Same query, different operation
#         if any(w in query_lower for w in ["average", "total", "sum", "max", "min"]):
#             return {
#                 "type": "operation_change",
#                 "previous_filters": context.get("last_filters", []),
#                 "new_operation": self._extract_operation(query),
#                 "previous_source": context.get("last_source")
#             }

#         return None

#     def _extract_field_terms(self, query: str) -> List[str]:
#         """
#         Extract field name terms from query.

#         Examples:
#             "his salary" → ["salary"]
#             "what's her email address?" → ["email", "address"]
#             "show their department" → ["department"]
#         """
#         query_lower = query.lower()

#         # Remove pronouns and stopwords
#         stopwords = {
#             "what", "is", "the", "of", "for", "a", "an", "their",
#             "his", "her", "he", "she", "they", "this", "that",
#             "tell", "me", "show", "get", "find", "give", "please",
#             "what's", "whats"
#         }

#         words = re.sub(r'[^a-z0-9 ]', ' ', query_lower).split()
#         field_terms = [w for w in words if w not in stopwords and len(w) > 1]

#         return field_terms

#     def _extract_operation(self, query: str) -> str:
#         """Extract operation type from query"""
#         query_lower = query.lower()

#         if "average" in query_lower or "avg" in query_lower:
#             return "average"
#         elif "total" in query_lower or "sum" in query_lower:
#             return "sum"
#         elif "maximum" in query_lower or "max" in query_lower:
#             return "max"
#         elif "minimum" in query_lower or "min" in query_lower:
#             return "min"
#         elif "count" in query_lower or "how many" in query_lower:
#             return "count"

#         return "sum"  # default

#     def clear_session(self, session_id: Optional[str] = None):
#         """Clear a conversation session"""
#         if session_id is None:
#             session_id = self.default_session

#         if session_id in self.sessions:
#             del self.sessions[session_id]
#             logger.info(f"🗑️ Cleared session: {session_id}")

#     def get_session_history(
#         self,
#         session_id: Optional[str] = None,
#         limit: int = 10
#     ) -> List[Dict]:
#         """
#         Get conversation history for a session.

#         Args:
#             session_id: Session identifier
#             limit: Maximum number of turns to return

#         Returns:
#             List of conversation turns (most recent first)
#         """
#         session = self.get_or_create_session(session_id)
#         return list(reversed(session.history[-limit:]))

#     def get_active_sessions(self) -> List[str]:
#         """Get list of active session IDs"""
#         return list(self.sessions.keys())


# # Global singleton
# _conversation_service = None

# def get_conversation_service() -> ConversationService:
#     """Get or create global conversation service instance"""
#     global _conversation_service
#     if _conversation_service is None:
#         _conversation_service = ConversationService()
#     return _conversation_service


# # Convenience alias
# conversation = get_conversation_service()
