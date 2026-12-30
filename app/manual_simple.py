"""
Manual management: PDF loading, text extraction, heading-based indexing,
and hybrid keyword + semantic search (no LLM).
"""

import re
import os
import json
import sqlite3
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime

try:
    import pymupdf as fitz
except ImportError:
    from pymupdf import fitz

# Optional sentence-transformers for semantic search (CPU, small model)
try:
    from sentence_transformers import SentenceTransformer
    import numpy as np
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class Section:
    """Represents one section of the manual (split by heading)."""
    heading: str
    content: str
    page_num: int
    db_id: Optional[int] = None
    warnings: str = ""
    sentences: List[str] = field(default_factory=list)


@dataclass
class SearchResult:
    """A single search hit."""
    section: Section
    score: float
    matched_terms: List[str] = field(default_factory=list)
    is_heading_match: bool = False


# ---------------------------------------------------------------------------
# Synonym / typo helpers
# ---------------------------------------------------------------------------

SYNONYMS_PATH = Path(__file__).with_name("synonyms.json")

# Filler / greeting words that carry no search meaning.
FILLER_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "do", "does", "did", "have", "has", "had", "can", "could", "would",
    "should", "may", "might", "must", "shall", "will", "to", "of", "in",
    "for", "on", "at", "by", "from", "with", "about", "into", "through",
    "during", "before", "after", "above", "below", "between", "under",
    "again", "further", "then", "once", "here", "there", "when", "where",
    "why", "how", "all", "each", "few", "more", "most", "other", "some",
    "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too",
    "very", "just", "i", "me", "my", "myself", "we", "our", "ours",
    "ourselves", "you", "your", "yours", "yourself", "yourselves", "he",
    "him", "his", "himself", "she", "her", "hers", "herself", "it", "its",
    "itself", "they", "them", "their", "theirs", "themselves", "what",
    "which", "who", "whom", "this", "that", "these", "those", "am",
    "please", "can you", "tell me", "show me", "give me"
}

GREETING_WORDS = {
    "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
    "greetings", "thanks", "thank you", "thankyou", "cheers", "bye",
    "goodbye", "good night", "morning", "afternoon", "evening"
}


def load_synonyms() -> Dict[str, List[str]]:
    """Load the editable synonym map."""
    if SYNONYMS_PATH.exists():
        try:
            with open(SYNONYMS_PATH, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


SYNONYMS = load_synonyms()


def _word_tokens(text: str) -> List[str]:
    """Lowercase and split into word tokens, dropping punctuation."""
    return re.findall(r"[a-zA-Z][a-zA-Z'-]*", text.lower())


def normalize_query(query: str) -> str:
    """Lowercase, collapse whitespace, strip filler words."""
    q = query.lower().strip()
    q = re.sub(r"\s+", " ", q)
    tokens = _word_tokens(q)
    tokens = [t for t in tokens if t not in FILLER_WORDS]
    return " ".join(tokens)


def expand_with_synonyms(query: str) -> List[str]:
    """Return a list of query variants including synonym expansions."""
    variants = [query]
    tokens = _word_tokens(query)
    # Single-token synonyms
    expanded_tokens = []
    for t in tokens:
        expanded_tokens.append(t)
        if t in SYNONYMS:
            expanded_tokens.extend(SYNONYMS[t])
    if expanded_tokens != tokens:
        variants.append(" ".join(expanded_tokens))
    # Multi-word synonym phrases
    for phrase, replacements in SYNONYMS.items():
        phrase_tokens = _word_tokens(phrase)
        if len(phrase_tokens) > 1 and phrase in query:
            for repl in replacements:
                variants.append(query.replace(phrase, repl))
    return variants


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein distance between two strings."""
    if len(a) < len(b):
        return _edit_distance(b, a)
    if len(b) == 0:
        return len(a)
    previous_row = range(len(b) + 1)
    for i, ca in enumerate(a, 1):
        current_row = [i]
        for j, cb in enumerate(b, 1):
            insertions = previous_row[j] + 1
            deletions = current_row[j - 1] + 1
            substitutions = previous_row[j - 1] + (ca != cb)
            current_row.append(min(insertions, deletions, substitutions))
        previous_row = current_row
    return previous_row[-1]


def correct_typos(query: str, vocab: List[str]) -> str:
    """Replace out-of-vocab words with the closest in-vocab word (edit distance)."""
    if not vocab:
        return query
    tokens = _word_tokens(query)
    vocab_set = set(vocab)
    corrected = []
    for t in tokens:
        if t in vocab_set or len(t) <= 2:
            corrected.append(t)
            continue
        best = None
        best_dist = 3  # only correct within edit distance 2
        for v in vocab_set:
            d = _edit_distance(t, v)
            if d < best_dist:
                best_dist = d
                best = v
        corrected.append(best if best else t)
    return " ".join(corrected)


def build_vocab(sections: List[Section]) -> List[str]:
    """Build a vocabulary of words found in the manual (for typo correction)."""
    vocab = set()
    for s in sections:
        for t in _word_tokens(s.heading + " " + s.content):
            if len(t) > 2:
                vocab.add(t)
    return sorted(vocab)


# ---------------------------------------------------------------------------
# Page noise stripping (headers, footers, page codes)
# ---------------------------------------------------------------------------

# Patterns that appear ONLY in page headers/footers and never in body text.
PAGE_CODE_RE = re.compile(r"^\d{2}[A-Z]-\d{2,3}[A-Z]?$")   # 79F-74E, 60G-03-001E
SECTION_NUM_RE = re.compile(r"^\d+-\d+$")                   # 3-1, 9-19
PAGE_NUM_RE = re.compile(r"^\d{1,3}$")                      # 10, 11
WARNING_MARKER_RE = re.compile(r"^w\s+(WARNING|CAUTION)\s*$")
DOT_LEADER_RE = re.compile(r"\.{5,}")                       # table-of-content dot leaders

# Section headers that repeat at the top of every page in a chapter.
CHAPTER_HEADERS = {
    "BEFORE DRIVING", "OPERATING YOUR VEHICLE",
    "INSPECTION AND MAINTENANCE", "EMERGENCY SERVICE",
    "DRIVING TIPS AND SAFE DRIVING", "OTHER CONTROLS AND EQUIPMENT",
    "INSTRUMENT PANEL", "VEHICLE CLEANING", "CORROSION PREVENTION",
}


def _is_noise_line(line: str) -> bool:
    """True if a line is a page header/footer artifact, not body content."""
    s = line.strip()
    if not s:
        return True
    if PAGE_CODE_RE.match(s):
        return True
    if SECTION_NUM_RE.match(s):
        return True
    if PAGE_NUM_RE.match(s):
        return True
    if WARNING_MARKER_RE.match(s):
        return True
    if s.upper() in CHAPTER_HEADERS:
        return True
    if DOT_LEADER_RE.search(s) and len(s) < 70:
        return True
    return False


def strip_page_noise(text: str) -> str:
    """Remove page header/footer lines and page codes from extracted page text."""
    lines = text.split("\n")
    # Strip leading noise lines
    start = 0
    while start < len(lines) and _is_noise_line(lines[start]):
        start += 1
    # Keep a little buffer: sometimes the real section title is uppercase too,
    # so don't over-strip. Stop at the first non-noise line.
    # Strip trailing noise lines
    end = len(lines)
    while end > start and _is_noise_line(lines[end - 1]):
        end -= 1
    cleaned = "\n".join(lines[start:end])
    # Remove inline page-code remnants and warning markers anywhere
    cleaned = re.sub(r"\b\d{2}[A-Z]-\d{2,3}[A-Z]?\b", " ", cleaned)
    cleaned = re.sub(r"\bw\s+(WARNING|CAUTION)\b", " ", cleaned, flags=re.IGNORECASE)
    # Collapse whitespace
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n+", "\n", cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Heading-based section splitting (never cut words mid-word)
# ---------------------------------------------------------------------------

HEADING_RE = re.compile(r"^[A-Z][A-Z0-9 &'()/.,\-]{3,}$")


def _is_heading_line(line: str) -> bool:
    s = line.strip()
    if len(s) < 4 or len(s) > 60:
        return False
    if not HEADING_RE.match(s):
        return False
    # Reject if it looks like a sentence (ends with period and has lowercase body)
    if re.search(r"[a-z].*[.!?]$", s):
        return False
    # Reject table-of-contents dot-leader lines
    if DOT_LEADER_RE.search(s):
        return False
    # Reject bare section numbers like "6-2", "9-19"
    if SECTION_NUM_RE.match(s):
        return False
    # Reject pure numbers
    if PAGE_NUM_RE.match(s):
        return False
    # Reject common running headers that repeat on every page
    if s.upper() in CHAPTER_HEADERS:
        return False
    # Reject lines that are mostly digits/punctuation
    alpha = sum(c.isalpha() for c in s)
    if alpha < 4:
        return False
    return True


def split_into_sections(text: str, page_num: int) -> List[Section]:
    """Split cleaned page text into heading-based sections.

    A heading line (short, uppercase) starts a new section. All following
    paragraphs belong to that section until the next heading. Sections are
    never cut mid-word.
    """
    sections: List[Section] = []
    # Split into paragraphs (preserve line structure within paragraphs)
    raw_paras = re.split(r"\n\s*\n", text)
    paragraphs = [p.strip() for p in raw_paras if p.strip()]

    current_heading = ""
    current_paras: List[str] = []

    def flush():
        nonlocal current_heading, current_paras
        if current_paras:
            content = "\n".join(current_paras)
            # Trim to word boundary (never cut mid-word)
            content = content.strip()
            warnings = extract_warnings(content)
            sentences = split_sentences(content)
            sections.append(Section(
                heading=current_heading,
                content=content,
                page_num=page_num,
                warnings=warnings,
                sentences=sentences,
            ))
        current_paras = []

    for para in paragraphs:
        first_line = para.split("\n", 1)[0].strip()
        if _is_heading_line(first_line) and len(para) < 200:
            # New heading — flush previous section
            flush()
            current_heading = first_line
            # The rest of the paragraph (after heading line) is body
            rest = para.split("\n", 1)
            if len(rest) > 1 and rest[1].strip():
                current_paras = [rest[1].strip()]
            else:
                current_paras = []
        else:
            current_paras.append(para)

    flush()
    return sections


def extract_warnings(content: str) -> str:
    """Extract CAUTION/WARNING blocks from section content."""
    warns = []
    for m in re.finditer(
        r"(?:CAUTION|WARNING)[^\n]*(?:\n[^\n]*){0,3}", content,
        flags=re.IGNORECASE,
    ):
        block = m.group(0).strip()
        if block and block not in warns:
            warns.append(block)
    return " ".join(warns)


def split_sentences(content: str) -> List[str]:
    """Split content into sentences (never mid-word)."""
    # Protect abbreviations
    tmp = content
    tmp = tmp.replace("e.g.", "e<dot>g").replace("i.e.", "i<dot>e")
    tmp = tmp.replace("etc.", "etc<dot>").replace("No.", "No<dot>")
    parts = re.split(r"(?<=[.!?])\s+", tmp)
    sentences = []
    for p in parts:
        p = p.replace("e<dot>g", "e.g.").replace("i<dot>e", "i.e.")
        p = p.replace("etc<dot>", "etc.").replace("No<dot>", "No.")
        p = p.strip()
        if len(p) > 15:
            sentences.append(p)
    return sentences


# ---------------------------------------------------------------------------
# Indexer
# ---------------------------------------------------------------------------

class ManualIndexer:
    """Manual indexer with heading-based extraction and hybrid search."""

    def __init__(self, db_path: str = "managers.db"):
        self.db_path = db_path
        self.db_dir = Path(db_path).parent
        self.db_dir.mkdir(exist_ok=True)
        self._model = None
        self._vocab: List[str] = []
        self._init_db()

    # -- database ----------------------------------------------------------

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                metadata TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                heading TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                page_num INTEGER NOT NULL,
                warnings TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(document_id) REFERENCES documents(id)
            )
        """)
        # FTS5 virtual table for BM25 keyword search (no unsupported tokenizer)
        cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(heading, content)
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                embedding BLOB NOT NULL,
                section_ids TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents(id)
            )
        """)
        conn.commit()
        conn.close()

    # -- PDF extraction ----------------------------------------------------

    def index_manual_from_pdf(
        self,
        pdf_path: str,
        manual_id: int,
        metadata: Dict
    ) -> Tuple[List[Section], int]:
        doc = fitz.open(pdf_path)
        total_pages = doc.page_count

        sections: List[Section] = []
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        # Resolve the document id first. manual_id == 0 means "create a new document".
        current_doc_id = manual_id
        if current_doc_id == 0:
            metadata_json = json.dumps(metadata)
            created_at = datetime.now().timestamp()
            cursor.execute(
                "INSERT INTO documents (metadata, created_at) VALUES (?, ?)",
                (metadata_json, created_at),
            )
            current_doc_id = cursor.lastrowid

        for page_num in range(total_pages):
            page = doc[page_num]
            text = page.get_text()
            if not text.strip():
                continue

            # 1. Strip headers, footers, page codes
            cleaned = strip_page_noise(text)
            if not cleaned.strip():
                continue

            # 2. Split by heading (never cut words)
            page_sections = split_into_sections(cleaned, page_num + 1)

            for sec in page_sections:
                sections.append(sec)
                cursor.execute(
                    "INSERT INTO sections (document_id, heading, content, page_num, warnings) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (current_doc_id, sec.heading, sec.content, sec.page_num, sec.warnings),
                )
                sec.db_id = cursor.lastrowid
                # Populate FTS5
                cursor.execute(
                    "INSERT INTO sections_fts (rowid, heading, content) VALUES (?, ?, ?)",
                    (sec.db_id, sec.heading, sec.content),
                )

        # Build vocab for typo correction from all sections
        self._vocab = build_vocab(sections)

        # Create embeddings for semantic search
        try:
            model = self._get_model(current_doc_id)
            section_texts = [s.heading + " " + s.content for s in sections]
            embeddings = model.encode(section_texts)
            import pickle
            embeddings_2d = np.array(embeddings, dtype=np.float32)
            blob = pickle.dumps(embeddings_2d)
            section_ids = ",".join(str(sec.db_id) for sec in sections if sec.db_id is not None)
            cursor.execute(
                "INSERT INTO embeddings (document_id, embedding, section_ids) VALUES (?, ?, ?)",
                (current_doc_id, blob, section_ids),
            )
        except Exception as e:
            print(f"Warning: Could not create embeddings: {e}")

        db.commit()
        db.close()
        doc.close()

        return sections, total_pages

    # -- sentence-transformers --------------------------------------------

    def _get_model(self, doc_id: int):
        if self._model is not None:
            return self._model
        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError("sentence-transformers not installed")
        model_name = "all-MiniLM-L6-v2"
        self._model = SentenceTransformer(model_name)
        return self._model

    # -- search ------------------------------------------------------------

    def _resolve_document_id(self, cursor, manual_id: Optional[int]) -> int:
        if manual_id:
            return manual_id
        cursor.execute("SELECT id FROM documents ORDER BY id DESC LIMIT 1")
        row = cursor.fetchone()
        if not row:
            return -1
        return row[0]

    def get_all_sections(self, manual_id: Optional[int] = None) -> List[Section]:
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()
        doc_id = self._resolve_document_id(cursor, manual_id)
        if doc_id < 0:
            db.close()
            return []
        cursor.execute(
            "SELECT heading, content, page_num, warnings FROM sections "
            "WHERE document_id = ? ORDER BY id", (doc_id,)
        )
        results = []
        for heading, content, page_num, warnings in cursor.fetchall():
            results.append(Section(
                heading=heading, content=content, page_num=page_num,
                warnings=warnings, sentences=split_sentences(content),
            ))
        db.close()
        return results

    def search_text(self, query: str, manual_id: Optional[int] = None,
                    limit: int = 10) -> List[SearchResult]:
        """BM25 keyword search over individual query terms (not exact phrase)."""
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()

        tokens = [t for t in _word_tokens(query) if t not in FILLER_WORDS]
        if not tokens:
            db.close()
            return []

        # Build FTS5 query: OR of all terms, each as a prefix token for robustness
        fts_query = " OR ".join(f'"{t}"' for t in tokens)

        where = "WHERE document_id = ?" if manual_id else ""
        params: Tuple = ()
        if manual_id:
            cursor.execute(
                "SELECT id FROM documents ORDER BY id DESC LIMIT 1"
            )
            # resolve manual_id to actual document id if needed; assume manual_id is document id
            params = (manual_id,)

        sql = f"""
            SELECT s.id, s.heading, s.content, s.page_num, s.warnings,
                   bm25(sections_fts) AS rank
            FROM sections_fts
            JOIN sections s ON s.id = sections_fts.rowid
            {where}
            AND sections_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """
        if manual_id:
            cursor.execute(sql, params + (fts_query, limit))
        else:
            cursor.execute(sql, (fts_query, limit))

        results: List[SearchResult] = []
        for row in cursor.fetchall():
            sid, heading, content, page_num, warnings, rank = row
            matched = [t for t in tokens if t in (heading + " " + content).lower()]
            # Lower rank = better in BM25; convert to a 0..1 score (higher better)
            score = 1.0 / (1.0 + abs(rank))
            results.append(SearchResult(
                section=Section(heading=heading, content=content,
                                page_num=page_num, warnings=warnings,
                                sentences=split_sentences(content)),
                score=score,
                matched_terms=matched,
                is_heading_match=any(t in heading.lower() for t in tokens),
            ))
        db.close()
        return results

    def search_semantic(self, query: str, manual_id: Optional[int] = None,
                        limit: int = 10) -> List[SearchResult]:
        """Cosine-similarity semantic search using sentence-transformers."""
        if not TRANSFORMERS_AVAILABLE:
            return []
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()
        # Resolve latest document if manual_id not given
        if manual_id is None:
            cursor.execute("SELECT id FROM documents ORDER BY id DESC LIMIT 1")
            row = cursor.fetchone()
            if not row:
                db.close()
                return []
            manual_id = row[0]

        cursor.execute(
            "SELECT embedding, section_ids FROM embeddings "
            "WHERE document_id = ? ORDER BY id DESC LIMIT 1", (manual_id,)
        )
        row = cursor.fetchone()
        db.close()
        if not row:
            return []

        import pickle
        embeddings = np.array(pickle.loads(row[0]), dtype=np.float32)
        section_ids = [int(x) for x in row[1].split(",") if x]

        model = self._get_model(manual_id)
        q_emb = model.encode([query])[0].astype(np.float32)

        # Cosine similarity
        q_norm = q_emb / (np.linalg.norm(q_emb) + 1e-9)
        e_norm = embeddings / (np.linalg.norm(embeddings, axis=1, keepdims=True) + 1e-9)
        sims = e_norm @ q_norm

        top_idx = np.argsort(sims)[-limit:][::-1]

        # Fetch section details
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()
        results: List[SearchResult] = []
        for idx in top_idx:
            sid = section_ids[idx]
            cursor.execute(
                "SELECT heading, content, page_num, warnings FROM sections WHERE id = ?",
                (sid,)
            )
            r = cursor.fetchone()
            if r:
                heading, content, page_num, warnings = r
                results.append(SearchResult(
                    section=Section(heading=heading, content=content,
                                    page_num=page_num, warnings=warnings,
                                    sentences=split_sentences(content)),
                    score=float(sims[idx]),
                    matched_terms=[],
                    is_heading_match=False,
                ))
        db.close()
        return results

    # -- combined search + answer ----------------------------------------

    def _score_section(
        self,
        section: Section,
        query_tokens: List[str],
        bm25_score: float = 0.0,
        semantic_score: float = 0.0,
    ) -> Tuple[float, List[str], bool]:
        """Score a section for a query.

        Returns (combined_score, matched_terms, is_heading_match).
        Keyword match is the primary signal; semantic is a light booster.
        """
        qt = set(query_tokens)
        haystack = (section.heading + " " + section.content).lower()
        heading_l = section.heading.lower()

        matched = [t for t in qt if t in haystack]
        heading_match = any(t in heading_l for t in qt)

        # Base score from keyword matches
        score = 0.0
        if matched:
            # More matched terms = higher score
            score += 0.5 * (len(matched) / max(len(qt), 1))
            if heading_match:
                score += 0.4  # strong boost when heading matches
        # BM25 contribution (lower rank = better; already converted to 0..1)
        score += 0.3 * bm25_score
        # Semantic contribution (light booster only)
        score += 0.2 * semantic_score

        return score, matched, heading_match

    def answer_question(
        self,
        question: str,
        manual_id: Optional[int] = None
    ) -> Dict:
        """Answer a question using hybrid search, no LLM.

        Returns dict with answer, sources, confidence, weak_match, suggestions.
        """
        # --- Step 1: greetings / thanks (no search) ---
        q_lower = question.strip().lower()
        q_tokens = _word_tokens(q_lower)
        if q_tokens and all(t in GREETING_WORDS for t in q_tokens):
            return {
                "answer": "Hello! I'm your ManualMate assistant. Ask me anything about your car's owner manual — for example 'fuel type', 'tyre pressure', or 'how to change a flat tyre'.",
                "sources": [],
                "confidence": 1.0,
                "weak_match": False,
                "suggestions": [],
                "greeting": True,
            }

        # --- Step 2: normalize query ---
        normalized = normalize_query(question)
        if not normalized:
            return {
                "answer": "Please ask a question about your car manual.",
                "sources": [],
                "confidence": 0.0,
                "weak_match": True,
                "suggestions": [],
                "greeting": False,
            }

        # --- Step 3: typo correction using manual vocab ---
        all_sections = self.get_all_sections(manual_id)
        if not all_sections:
            return {
                "answer": "No manual has been indexed yet. Please upload a PDF first.",
                "sources": [],
                "confidence": 0.0,
                "weak_match": True,
                "suggestions": [],
                "greeting": False,
            }
        if not self._vocab:
            self._vocab = build_vocab(all_sections)
        corrected = correct_typos(normalized, self._vocab)
        query_tokens = [t for t in _word_tokens(corrected) if t not in FILLER_WORDS]
        if not query_tokens:
            return {
                "answer": "Please ask a more specific question about your car manual.",
                "sources": [],
                "confidence": 0.0,
                "weak_match": True,
                "suggestions": [],
                "greeting": False,
            }

        # --- Step 4: gather candidate sections via keyword + semantic search ---
        keyword_results = self.search_text(corrected, manual_id, limit=20)
        semantic_results = self.search_semantic(corrected, manual_id, limit=20)

        # Index results by db_id for quick lookup
        kw_by_id: Dict[int, SearchResult] = {}
        for r in keyword_results:
            if r.section.db_id is not None:
                kw_by_id[r.section.db_id] = r
        sem_by_id: Dict[int, SearchResult] = {}
        for r in semantic_results:
            if r.section.db_id is not None:
                sem_by_id[r.section.db_id] = r

        # Candidate set = union of keyword and semantic hits
        candidate_ids = set(kw_by_id.keys()) | set(sem_by_id.keys())

        # Build scored list
        scored: List[SearchResult] = []
        for sid in candidate_ids:
            sec = kw_by_id[sid].section if sid in kw_by_id else sem_by_id[sid].section
            bm25 = kw_by_id[sid].score if sid in kw_by_id else 0.0
            sem = sem_by_id[sid].score if sid in sem_by_id else 0.0
            score, matched, heading_match = self._score_section(
                sec, query_tokens, bm25_score=bm25, semantic_score=sem
            )
            # Only keep sections with at least one real signal
            if score <= 0:
                continue
            scored.append(SearchResult(
                section=sec,
                score=score,
                matched_terms=matched,
                is_heading_match=heading_match,
            ))

        if not scored:
            return {
                "answer": f"I couldn't find specific information about '{question}' in the manual.",
                "sources": [],
                "confidence": 0.0,
                "weak_match": True,
                "suggestions": self._suggest_sections(question, all_sections),
                "greeting": False,
            }

        ranked = sorted(scored, key=lambda x: x.score, reverse=True)
        top = ranked[0]

        # --- Step 5: determine weak match ---
        # Strong if heading matches, or multiple query terms matched, or high score
        strong = (
            top.is_heading_match
            or len(top.matched_terms) >= 2
            or top.score >= 0.55
        )
        weak_match = not strong

        # --- Step 6: build answer ---
        sources = []
        for r in ranked[:3]:
            sec = r.section
            summary_sentences = sec.sentences[:3]
            summary = " ".join(summary_sentences) if summary_sentences else sec.content[:250]
            sources.append({
                "page": sec.page_num,
                "heading": sec.heading,
                "summary": summary,
                "warnings": sec.warnings,
                "full_content": sec.content,
                "matched_terms": r.matched_terms,
                "score": r.score,
            })

        # Compose answer text
        if weak_match:
            answer_lines = [
                f"I couldn't find a strong match for '{question}' in the manual.",
                "The closest related sections are:",
            ]
        else:
            answer_lines = [f"Here's what I found in your manual about '{question}':"]

        for s in sources:
            line = f"\n• {s['heading']} (page {s['page']})\n  {s['summary']}"
            if s['warnings']:
                line += f"\n  ⚠ {s['warnings']}"
            answer_lines.append(line)

        if weak_match:
            answer_lines.append(
                "\nIf this isn't what you're looking for, try rephrasing your question."
            )

        answer = "\n".join(answer_lines)

        suggestions = self._suggest_sections(question, all_sections) if weak_match else []

        return {
            "answer": answer,
            "sources": sources,
            "confidence": round(min(1.0, top.score + 0.15), 3),
            "weak_match": weak_match,
            "suggestions": suggestions,
            "greeting": False,
        }

    def _suggest_sections(self, question: str, all_sections: List[Section]) -> List[str]:
        """Suggest close sections when match is weak."""
        q_tokens = set(_word_tokens(question))
        # Add synonym expansions for suggestions
        expanded = set(q_tokens)
        for t in list(q_tokens):
            if t in SYNONYMS:
                expanded.update(SYNONYMS[t])
        scored = []
        for s in all_sections:
            s_tokens = set(_word_tokens(s.heading + " " + s.content))
            overlap = len(expanded & s_tokens)
            if overlap > 0:
                scored.append((overlap, s.heading, s.page_num))
        scored.sort(reverse=True)
        seen = set()
        suggestions = []
        for overlap, heading, page in scored[:4]:
            key = (heading, page)
            if key not in seen:
                seen.add(key)
                suggestions.append(f"{heading} (page {page})")
        return suggestions

    def get_manual_summary(self, manual_id: Optional[int]) -> str:
        db = sqlite3.connect(self.db_path)
        cursor = db.cursor()
        cursor.execute("SELECT id, metadata FROM documents ORDER BY id DESC LIMIT 1")
        row = cursor.fetchone()
        if not row:
            db.close()
            return "No manuals indexed yet."
        doc_id = row[0]
        metadata = json.loads(row[1])
        cursor.execute("SELECT COUNT(*) FROM sections WHERE document_id = ?", (doc_id,))
        n_chunks = cursor.fetchone()[0]
        db.close()
        return (f"Manual from {metadata.get('make', 'Unknown')} "
                f"{metadata.get('model', 'Unknown')} ({metadata.get('year', '?')}) "
                f"- {n_chunks} sections indexed.")
