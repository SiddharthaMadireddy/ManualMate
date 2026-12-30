"""
Manual management: PDF loading, text extraction, and indexing.
Uses FTS5 for keyword search and sentence-transformers for semantic search.
"""

import sqlite3
import re
import os
import json
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
import numpy as np

# Try importing sentence_transformers (CPU, fast model)
try:
    from sentence_transformers import SentenceTransformer
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False

try:
    # PyMuPDF 2.3+
    import pymupdf
    fitz = pymupdf
except ImportError:
    # PyMuPDF < 2.3
    from pymupdf import fitz


@dataclass
class Section:
    """Represents a section of the manual with text and metadata."""
    content: str
    page_num: int
    location: str  # "start" or "end"


class ManualIndexer:
    """Index and search within a car owner manual."""

    def __init__(self, db_path: str = "managers.db"):
        """Initialize with database path."""
        self.db_path = db_path
        self.db_dir = Path(db_path).parent
        self.db_dir.mkdir(exist_ok=True)

        self._init_db()
        self.model = None

    def _init_db(self):
        """Initialize SQLite database with FTS5 search table."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Create the main document store
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                metadata TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)

        # Create FTS5 virtual table for keyword search
        cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS manual_fts USING fts5(
                content
            )
        """)

        # Create embeddings table for semantic search
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                embedding BLOB NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents(id)
            )
        """)

        conn.commit()
        conn.close()

    def _get_model(self, manual_id: int) -> SentenceTransformer:
        """Lazy-load sentence transformer model."""
        if self.model is not None:
            return self.model

        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError(
                "sentence-transformers not installed. "
                "Run: pip install sentence-transformers"
            )

        # Small, fast model that runs on CPU
        model_name = "all-MiniLM-L6-v2"
        self.model = SentenceTransformer(model_name)
        return self.model

    def index_manual_from_pdf(
        self,
        pdf_path: str,
        manual_id: int,
        metadata: Dict
    ) -> Tuple[List[Section], int]:
        """
        Load PDF, extract text, split into sections, and index.

        Returns:
            Tuple of (list of sections, total pages)
        """
        doc = fitz.open(pdf_path)

        # TODO: Get actual total pages for progress
        total_pages = doc.page_count

        # Extract sections (granular chunks for better search)
        sections: List[Section] = []
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        current_doc_id = manual_id

        for page_num in range(total_pages):
            page = doc[page_num]
            text = page.get_text()

            if not text.strip():
                continue

            # Split page into smaller chunks (sentences or partial paragraphs)
            chunks = self._split_text(text, page_num)

            for chunk_idx, chunk_text in enumerate(chunks):
                sections.append(Section(
                    content=chunk_text,
                    page_num=page_num + 1,
                    location=f"page_{page_num + 1}"
                ))

                # Insert keyword search entry (wrapped for FTS5)
                fts_content = f"[DOM] {chunk_text}"
                cursor.execute(
                    "INSERT INTO manual_fts (content) VALUES (?)",
                    (fts_content,)
                )

        # Insert document metadata
        metadata_json = json.dumps(metadata)
        created_at = time.time()
        doc_id = cursor.execute(
            "INSERT INTO documents (metadata, created_at) VALUES (?, ?)",
            (metadata_json, created_at)
        ).lastrowid

        # Create embeddings for each section
        try:
            model = self._get_model(doc_id)
            embeddings_blob = self._create_embeddings(
                cursor, model, doc_id, sections
            )
        except Exception as e:
            print(f"Warning: Could not create embeddings: {e}")

        db.commit()
        db.close()

        doc.close()

        return sections, total_pages

    def _split_text(self, text: str, page_num: int) -> List[str]:
        """Split text into smaller chunks (simple sentence-based)."""
        # Split into paragraphs first
        paragraphs = re.split(r'\n\n+', text)
        chunks = []

        # Merge short paragraphs into sentences
        current_chunk = ""
        for para in paragraphs:
            if len(para.strip()) < 50:
                current_chunk += " " + para
            else:
                if current_chunk.strip():
                    chunks.append(current_chunk.strip())
                current_chunk = para

        if current_chunk.strip():
            chunks.append(current_chunk.strip())

        # Further split too-long chunks into sentences
        final_chunks = []
        for chunk in chunks:
            if len(chunk) > 300:
                sentences = re.split(r'[.!?]+', chunk)
                for sentence in sentences:
                    sentence = sentence.strip()
                    if len(sentence) > 50:  # Minimum useful length
                        final_chunks.append(sentence)
            else:
                final_chunks.append(chunk)

        return final_chunks

    def _create_embeddings(
        self,
        cursor: sqlite3.Cursor,
        model: SentenceTransformer,
        doc_id: int,
        sections: List[Section]
    ) -> bytes:
        """Convert sections to embeddings and store in database."""
        texts = [s.content for s in sections]
        embeddings = model.encode(texts)

        # Convert to 2D numpy array (list of vectors)
        embeddings_2d = np.array(embeddings, dtype=np.float32)

        # Store as binary data
        import pickle
        embeddings_blob = pickle.dumps(embeddings_2d)

        cursor.execute(
            "INSERT INTO embeddings (document_id, embedding) VALUES (?, ?)",
            (doc_id, embeddings_blob)
        )

        return embeddings_blob

    def search_text(self, query: str, limit: int = 5) -> List[Tuple[str, str]]:
        """
        Keyword search using FTS5.

        Returns list of tuples: (content, content)
        """
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        # Get content (already wrapped with [DOM] from insert)
        cursor.execute(
            "SELECT content FROM manual_fts WHERE manual_fts MATCH ? LIMIT ?",
            (query, limit)
        )

        results = cursor.fetchall()
        db.close()

        return [(row[0], row[0]) for row in results]

    def search_semantic(
        self,
        query: str,
        doc_id: Optional[int] = None,
        limit: int = 5
    ) -> List[Tuple[int, str, int]]:
        """
        Semantic search using cosine similarity on embeddings.

        Returns list of tuples: (doc_id, content, page_num)
        """
        if not TRANSFORMERS_AVAILABLE:
            return []

        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        # Generate query embedding
        model = self._get_model(doc_id)
        query_embedding = model.encode([query])

        # Get relevant document embedding
        where_clause = f"WHERE document_id = {doc_id}" if doc_id else ""
        cursor.execute(
            f"SELECT embedding {where_clause} ORDER BY id DESC LIMIT 1"
        )
        row = cursor.fetchone()

        if not row:
            db.close()
            return []

        import pickle
        doc_embeddings = np.array(pickle.loads(row[0]))  # Shape: (n_sections, dim)

        # Compute cosine similarity
        similarities = np.dot(query_embedding, doc_embeddings.T)[0]
        top_indices = np.argsort(similarities)[-limit:][::-1]

        # Get corresponding sections and metadata
        results = []
        for idx in top_indices:
            cursor.execute(
                "SELECT content, page_num FROM manual_fts "
                "WHERE rowid = ? LIMIT 1",
                (idx + 1,)
            )
            row = cursor.fetchone()
            if row:
                results.append((row[1], row[0], int(idx) + 1))

        db.close()
        return results

    def answer_question(
        self,
        question: str,
        manual_id: Optional[int] = None
    ) -> Dict:
        """
        Answer a question by combining text and semantic search.

        Returns: Dict with 'answer', 'sources', 'confidence'
        """
        # Search both ways and combine
        text_results = self.search_text(question, limit=3)
        semantic_results = self.search_semantic(
            question,
            doc_id=manual_id,
            limit=3
        )

        # Combine and deduplicate by content
        seen = set()
        combined = []

        for snippet, _ in text_results:
            content_hash = hash(snippet[:50])  # Simple hash of snippet
            if content_hash not in seen:
                seen.add(content_hash)
                combined.append(snippet[:200])  # Short snippet

        for page_num, content, _ in semantic_results:
            content_hash = hash(content[:50])
            if content_hash not in seen:
                seen.add(content_hash)
                combined.append(content[:200])

        if not combined:
            return {
                "answer": f"I couldn't find specific information about '{question}' in the manual.",
                "sources": [],
                "confidence": 0
            }

        # Get additional context for each snippet (more text)
        additional_context = []
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        for snippet in combined[:2]:  # Use top 2 results for context
            cursor.execute(
                "SELECT content, page_num FROM manual_fts "
                "WHERE content LIKE ? LIMIT 1",
                (f"%{snippet[:30]}%",)
            )
            row = cursor.fetchone()
            if row:
                additional_context.append({
                    "content": row[0],
                    "page": row[1]
                })

        db.close()

        context = "\n\n".join([c["content"] for c in additional_context])

        return {
            "answer": f"Based on the manual, here's what I found:\n\n{context}",
            "sources": [
                {"page": c["page"], "text": c["content"][:150] + "..."}
                for c in additional_context
            ],
            "confidence": 1.0
        }

    def get_manual_summary(self, manual_id: Optional[int]) -> str:
        """Get a brief summary of what's indexed."""
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        cursor.execute(
            "SELECT id, metadata FROM documents ORDER BY id DESC LIMIT 1"
        )
        row = cursor.fetchone()

        if not row:
            db.close()
            return "No manuals indexed yet."

        doc_id = row[0]
        metadata = json.loads(row[1])

        cursor.execute(
            "SELECT COUNT(*) FROM manual_fts WHERE docid = ?",
            (doc_id,)
        )
        n_chunks = cursor.fetchone()[0]

        db.close()

        return f"Manual from {metadata.get('make', 'Unknown')} {metadata.get('model', 'Unknown')} ({metadata.get('year', '?')}) - {n_chunks} sections indexed."


import time
