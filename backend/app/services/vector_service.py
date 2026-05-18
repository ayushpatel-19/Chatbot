# vector_service.py
# Manages the ChromaDB embeddings vector storage.
__import__("pysqlite3")
import sys
sys.modules["sqlite3"] = sys.modules.pop("pysqlite3")
import chromadb
from chromadb.config import Settings as ChromaSettings
from sentence_transformers import SentenceTransformer
from app.config import settings
from typing import List, Dict
import logging

logger = logging.getLogger(__name__)

class VectorService:
    def __init__(self):
        self.client = chromadb.PersistentClient(
            path=settings.CHROMA_PERSIST_DIR,
            settings=ChromaSettings(anonymized_telemetry=False)
        )
        # #84 — Use the shared SentenceTransformer singleton instead of loading
        # a second copy of all-MiniLM-L6-v2 (~80 MB) at startup.
        from app.services.shared_embedder import get_embedder
        self.embedding_model = get_embedder()

    def create_collection(self, name: str):
        """Create a new vector collection for a data source"""
        try:
            collection = self.client.get_or_create_collection(
                name=name,
                metadata={"hnsw:space": "cosine"}
            )
            return collection
        except Exception as e:
            logger.error(f"Collection creation error: {e}")
            return None

    def add_documents(
        self,
        collection_name: str,
        documents: List[str],
        metadatas: List[Dict],
        ids: List[str]
    ):
        """Add documents to vector store"""
        try:
            collection = self.client.get_collection(collection_name)

            # Generate embeddings
            embeddings = self.embedding_model.encode(
                documents,
                show_progress_bar=False,
                batch_size=512,       # was 64 → 8x larger batches, much faster ingestion
            ).tolist()

            # Add to collection means Insert into ChromaDB:
            collection.add(
                embeddings=embeddings, # list of 384-dim vectors
                documents=documents, # raw text kept for retrieval
                metadatas=metadatas, # full row data
                ids=ids
            )

            return True
        except Exception as e:
            logger.error(f"Add documents error: {e}")
            return False

    def search(
        self,
        collection_name: str,
        query: str,
        n_results: int = 10,
        filters: Dict = None
    ) -> List[Dict]:
        """Semantic search in vector store"""
        try:
            collection = self.client.get_collection(collection_name)

            # Generate query embedding
            query_embedding = self.embedding_model.encode([query])[0].tolist()

            # Search
            results = collection.query(
                query_embeddings=[query_embedding],
                n_results=n_results,
                where=filters
            )

            return results
        except Exception as e:
            logger.error(f"Search error: {e}")
            return []

    def search_with_scores(
        self,
        collection_name: str,
        query: str,
        n_results: int = 10,
        filters: Dict = None,
    ):
        """
        Semantic search returning tuples for hybrid retrieval.

        retrieval_service expects (doc_id, distance, document_text). Chroma
        returns nested result lists, so normalize that response here and keep
        vector_service.search() unchanged for callers that want raw Chroma data.
        """
        try:
            collection = self.client.get_collection(collection_name)
            query_embedding = self.embedding_model.encode([query])[0].tolist()
            results = collection.query(
                query_embeddings=[query_embedding],
                n_results=n_results,
                where=filters,
                include=["documents", "distances"],
            )

            ids = (results.get("ids") or [[]])[0]
            documents = (results.get("documents") or [[]])[0]
            distances = (results.get("distances") or [[]])[0]

            hits = []
            for idx, doc_id in enumerate(ids):
                doc_text = documents[idx] if idx < len(documents) else ""
                distance = distances[idx] if idx < len(distances) else 0.0
                hits.append((doc_id, distance, doc_text or ""))
            return hits
        except Exception as e:
            logger.error(f"Search-with-scores error for {collection_name}: {e}")
            return []

    def update_document(
        self,
        collection_name: str,
        doc_id: str,
        document: str,
        metadata: Dict
    ):
        """Update a single document"""
        try:
            collection = self.client.get_collection(collection_name)

            embedding = self.embedding_model.encode([document])[0].tolist()

            collection.update(
                ids=[doc_id],
                embeddings=[embedding],
                documents=[document],
                metadatas=[metadata]
            )

            return True
        except Exception as e:
            logger.error(f"Update error: {e}")
            return False

    # Add this method to the existing VectorService class

    def get_all_records(self, collection_name: str, limit: int = 10000) -> List[Dict]:
        """Get all records from a collection"""
        try:
            collection = self.client.get_collection(collection_name)
            count = collection.count()

            if count == 0:
                return []

            # Fetch all
            results = collection.get(
                limit=min(count, limit),
                include=['metadatas']
            )

            if results and 'metadatas' in results:
                return results['metadatas']

            return []

        except Exception as e:
            logger.error(f"get_all_records error for {collection_name}: {e}")
            return []

    def delete_collection(self, collection_name: str):
        """Delete a collection"""
        try:
            self.client.delete_collection(collection_name)
            logger.info(f"Deleted collection: {collection_name}")
        except Exception as e:
            logger.warning(f"Could not delete collection {collection_name}: {e}")



vector_service = VectorService()
