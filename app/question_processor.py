"""
Rule-based question processor for ManualMate (no LLM).

8-step pipeline:
  1. Collapse multi-word topic names (engine oil, gear oil, ...) into single tokens.
  2. Split the question into single words.
  3. Remove filler words (editable word list).
  4. Find the topic word and the detail word, using section headings +
     a small editable word list.
  5. Collect every section and sentence about the topic, including related words.
  6. Search only inside those results for the detail word(s).
  7. Rank the sentences and show the best 1-2 as the answer, with the
     section title and page number. Never cut a sentence mid-way.
  8. If the detail is not found, say so in one line and suggest up to 3
     section names. Never dump whole sections.
  9. Log each step (words, topic, detail, matches, scores).

All rules live in app/question_rules.json so you can edit them without
touching code.

Usage:
    python app/question_processor.py "what kind of engine oil to be used"
"""

import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Set
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Editable rules file
# ---------------------------------------------------------------------------
RULES_PATH = Path(__file__).with_name("question_rules.json")

# PDF used to verify page numbers (requirement 7). Best-effort only.
PDF_PATH = Path(__file__).resolve().parent.parent / "uploads" / "Wagon_R__Owner_Manual.pdf"


def load_rules(path: Path = RULES_PATH) -> dict:
    """Load the JSON rules file."""
    if path.exists():
        with open(path, "r") as f:
            return json.load(f)
    return {"filler_words": [], "topics": [], "details": []}


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _word_tokens(text: str) -> List[str]:
    """Lowercase and split into word tokens, dropping punctuation.

    Underscore is kept so collapsed multi-word topic names like
    "engine_oil" stay as a single token (requirement 1).
    """
    return re.findall(r"[a-zA-Z][a-zA-Z'_-]*", text.lower())


def normalize_query(tokens: List[str], filler_words: set) -> List[str]:
    """Remove filler words -> list of content words."""
    return [t for t in tokens if t not in filler_words]


def split_sentences(content: str) -> List[str]:
    """Split content into whole sentences (never cut mid-sentence)."""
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


HEADING_RE = re.compile(r"^[A-Z][A-Z0-9 &'()/.,\-]{3,}$")
DOT_LEADER_RE = re.compile(r"\.{5,}")
PAGE_CODE_RE = re.compile(r"^\d{2}[A-Z]-\d{2,3}[A-Z]?$")
SECTION_NUM_RE = re.compile(r"^\d+-\d+$")
# Pressure value pattern: number + unit (kg/cm2, psi, bar, kpa)
PRESSURE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(kg/cm2|kg/cm\s*2|psi|bar|kpa|kPa)\b", re.IGNORECASE
)


def extract_section_title(text: str) -> str:
    """Guess a section title from the first uppercase heading-like line."""
    for line in text.split("\n"):
        s = line.strip()
        if len(s) < 4 or len(s) > 60:
            continue
        if not HEADING_RE.match(s):
            continue
        if DOT_LEADER_RE.search(s) or SECTION_NUM_RE.match(s) or PAGE_CODE_RE.match(s):
            continue
        if s.upper() in {
            "BEFORE DRIVING", "OPERATING YOUR VEHICLE", "INSPECTION AND MAINTENANCE",
            "EMERGENCY SERVICE", "DRIVING TIPS AND SAFE DRIVING", "OTHER CONTROLS AND EQUIPMENT",
            "INSTRUMENT PANEL", "VEHICLE CLEANING", "CORROSION PREVENTION",
        }:
            continue
        return s
    for line in text.split("\n"):
        s = line.strip()
        if s:
            return s[:60]
    return "(untitled section)"


@dataclass
class Section:
    heading: str
    content: str
    page_num: int
    warnings: str = ""
    sentences: List[str] = field(default_factory=list)


@dataclass
class LogEntry:
    step: str
    details: str


def strip_heading_prefix(sent: str, heading: str) -> str:
    """Remove a leading section heading from a sentence so answers read cleanly.

    Headings are embedded in section content in the DB, so a "sentence" can
    start with the heading text (e.g. "GEAR OIL Oil filler..."). Strip it.
    """
    if not heading or not sent:
        return sent
    h = heading.strip()
    # Handle multi-line headings: take the first line.
    first_line = h.split("\n")[0].strip()
    if sent.startswith(first_line):
        sent = sent[len(first_line):].lstrip(" :\t\n")
    # Also handle heading followed by newline.
    if sent.startswith(h):
        sent = sent[len(h):].lstrip(" :\t\n")
    return sent.strip()


def _token_matches_word(tok: str, word: str) -> bool:
    """True if sentence token matches a detail/content word.

    Exact match always. For multi-character words also allow a prefix match
    (e.g. "pressures" matches "pressure", "tyres" matches "tyre") so that
    plurals/variants are caught without matching single characters inside
    unrelated words (e.g. detail word "l" must not match inside "fuel").
    """
    if tok == word:
        return True
    if len(word) > 1 and tok.startswith(word):
        return True
    return False


class QuestionProcessor:
    def __init__(self, db_path: str = "managers.db", rules_path: Path = RULES_PATH):
        self.db_path = db_path
        self.rules = load_rules(rules_path)
        self.filler_words = set(self.rules.get("filler_words", []))
        self.topics = self.rules.get("topics", [])
        self.details = self.rules.get("details", [])
        self.logs: List[LogEntry] = []

        # Multi-word topic names -> single underscore token (requirement 1).
        # e.g. "engine oil" -> "engine_oil" so it is treated as one unit.
        self.multiword_topics: Dict[str, str] = {}
        for t in self.topics:
            name = t["name"]
            if " " in name:
                self.multiword_topics[name.lower()] = name.lower().replace(" ", "_")

    def log(self, step: str, details: str) -> None:
        entry = LogEntry(step=step, details=details)
        self.logs.append(entry)
        print(f"[STEP LOG] {step}: {details}")

    def show_log(self) -> str:
        lines = ["=== RULE-BASED QUESTION PROCESSING LOG ==="]
        for e in self.logs:
            lines.append(f"[{e.step}] {e.details}")
        lines.append("=== END LOG ===")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    def _collapse_multiword_topics(self, text: str) -> str:
        """Replace multi-word topic phrases with a single underscore token.

        So "engine oil" becomes one token "engine_oil" and cannot be split
        into "engine" + "oil" which would wrongly match gear oil.
        """
        lowered = text.lower()
        # Longest phrases first so "tyre pressure" wins over "tyre".
        for phrase in sorted(self.multiword_topics, key=len, reverse=True):
            token = self.multiword_topics[phrase]
            lowered = re.sub(r"\b" + re.escape(phrase) + r"\b", token, lowered)
        return lowered

    # ------------------------------------------------------------------
    def get_all_sections(self, manual_id: Optional[int] = None) -> List[Section]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            if manual_id:
                cursor.execute(
                    "SELECT heading, content, page_num, warnings FROM sections "
                    "WHERE document_id = ? ORDER BY id", (manual_id,)
                )
            else:
                cursor.execute(
                    "SELECT heading, content, page_num, warnings FROM sections ORDER BY id"
                )
            results = []
            for heading, content, page_num, warnings in cursor.fetchall():
                heading = heading or extract_section_title(content or "")
                results.append(Section(
                    heading=heading,
                    content=content or "",
                    page_num=page_num or 1,
                    warnings=warnings or "",
                    sentences=split_sentences(content or ""),
                ))
            conn.close()
            return results
        except Exception as e:
            print(f"[ERROR] Could not fetch sections: {e}")
            return []

    # ------------------------------------------------------------------
    def _topic_words(self, t: dict) -> Set[str]:
        """All searchable words for a topic, with multi-word names collapsed."""
        words: Set[str] = set()
        for w in t.get("trigger_words", []) + t.get("related_words", []):
            words.add(self.multiword_topics.get(w, w))
        words.add(self.multiword_topics.get(t["name"], t["name"]))
        return words

    def find_topic_and_detail(self, content_words: List[str]) -> Tuple[str, str, str, List[str]]:
        """
        Returns (topic_name, detail_name, detail_word, detail_words_list).

        Topic is the rule whose trigger/related words overlap the most with
        the query (not just the first one that matches). Multi-word topic
        names (engine oil, gear oil, ...) are matched as single tokens.
        """
        query_set: Set[str] = set(content_words)

        # --- Topic detection: pick the topic with the most word overlaps ---
        topic_name = None
        best_score = 0
        best_hits: List[str] = []
        for t in self.topics:
            topic_words = self._topic_words(t)
            hits = sorted(query_set & topic_words)
            if len(hits) > best_score:
                best_score = len(hits)
                topic_name = t["name"]
                best_hits = hits
        if topic_name is None:
            topic_name = content_words[0].lower() if content_words else "general"
            best_hits = []

        # --- Detail detection: first detail whose words intersect the query ---
        # kind/type/grade/which/"to be used" (mapped to "used") all ask for a
        # specification (requirement 2).
        detail_name = None
        detail_word = ""
        detail_words_list: List[str] = []
        for d in self.details:
            words = d.get("words", [])
            if not isinstance(words, list):
                words = [words] if words else []
            hits = [w for w in words if w in query_set]
            if hits:
                detail_name = d["name"]
                detail_word = hits[0]
                detail_words_list = list(words)
                break

        self.log(
            "Step 3 - topic/detail",
            f"topic='{topic_name}' trigger_hits={best_hits} "
            f"detail='{detail_name}' detail_word='{detail_word}'",
        )
        return topic_name, detail_name, detail_word, detail_words_list

    # ------------------------------------------------------------------
    def _collect_topic_sections(self, topic_name: str) -> List[Section]:
        """Step 4/5 combined: collect sections about the topic, heading first."""
        all_sections = self.get_all_sections()
        matched_topic_obj = next((t for t in self.topics if t["name"] == topic_name), None)
        topic_related: Set[str] = {topic_name.lower()}
        if matched_topic_obj:
            topic_related.update(w.lower() for w in matched_topic_obj.get("trigger_words", []))
            topic_related.update(w.lower() for w in matched_topic_obj.get("related_words", []))

        heading_sections: List[Section] = []
        content_sections: List[Section] = []
        for sec in all_sections:
            haystack = (sec.heading + " " + sec.content).lower()
            if any(w in haystack for w in topic_related):
                h = sec.heading.lower()
                if any(w in h for w in topic_related):
                    heading_sections.append(sec)
                else:
                    content_sections.append(sec)

        topic_sections = heading_sections + content_sections

        self.log(
            "Step 4 - collect topic sections",
            f"topic='{topic_name}' related_words={sorted(topic_related)} "
            f"sections_matched={len(topic_sections)} "
            f"(heading={len(heading_sections)}, content={len(content_sections)})",
        )
        for sec in topic_sections[:5]:
            self.log(
                "Step 4 candidate",
                f"[{sec.page_num}] {sec.heading}: {sec.content[:90]}...",
            )
        return topic_sections

    # ------------------------------------------------------------------
    def _find_pressure_values(self, sections: List[Section]) -> List[Tuple[int, str, str]]:
        """Requirement 6: look for actual tyre pressure values in tables/specs.

        Returns list of (page_num, value_string, section_heading).
        """
        found: List[Tuple[int, str, str]] = []
        seen = set()
        for sec in sections:
            for m in PRESSURE_RE.finditer(sec.content):
                value = f"{m.group(1)} {m.group(2)}"
                key = (sec.page_num, value)
                if key in seen:
                    continue
                seen.add(key)
                found.append((sec.page_num, value, sec.heading))
        return found

    # ------------------------------------------------------------------
    def _verify_page_number(self, page_num: int, heading: str) -> str:
        """Requirement 7: best-effort check that page_num opens the right PDF page.

        Returns a short verification note (empty if PDF unavailable or check passes).
        """
        if not PDF_PATH.exists():
            return ""
        try:
            import fitz  # PyMuPDF
        except Exception:
            return ""
        try:
            doc = fitz.open(str(PDF_PATH))
            if page_num < 1 or page_num > doc.page_count:
                doc.close()
                return f"[page {page_num} out of range: PDF has {doc.page_count} pages]"
            text = doc[page_num - 1].get_text()
            doc.close()
            key = heading.split("\n")[0].strip().lower() if heading else ""
            if key and key not in text.lower():
                return f"[page {page_num} does not contain '{heading}']"
            return ""
        except Exception:
            return ""

    # ------------------------------------------------------------------
    def process(self, question: str, manual_id: Optional[int] = None) -> Dict:
        self.logs = []

        # Step 1: collapse multi-word topic names, then split into words
        collapsed = self._collapse_multiword_topics(question.lower())
        raw_tokens = _word_tokens(collapsed)
        self.log("Step 1 - split into words", f"raw tokens: {raw_tokens}")

        # Step 2: remove filler words
        content_words = normalize_query(raw_tokens, self.filler_words)
        self.log("Step 2 - remove filler words", f"content words: {content_words}")

        if not content_words:
            return self._build_empty("Please ask a more specific question about your car manual.")

        # Step 3: find topic and detail
        topic_name, detail_name, detail_word, detail_words_list = self.find_topic_and_detail(
            content_words
        )

        # Step 4: collect sections/sentences about the topic, heading matches first
        topic_sections = self._collect_topic_sections(topic_name)

        # Requirement 6: tyre pressure -> look for actual pressure values in specs.
        is_tyre_pressure = (
            topic_name == "tyre pressure"
            or (topic_name == "tyre" and detail_name == "pressure")
        )
        pressure_values: List[Tuple[int, str, str]] = []
        if is_tyre_pressure:
            pressure_values = self._find_pressure_values(topic_sections)
            self.log(
                "Step 6 - tyre pressure values",
                f"found={pressure_values}",
            )

        # Step 5/6: search inside topic results for the detail word(s)
        detail_words: Set[str] = set(detail_words_list)
        if detail_word:
            detail_words.add(detail_word)

        found_results: List[Tuple[Section, str, List[str]]] = []
        for sec in topic_sections:
            for sent in sec.sentences:
                sent_tokens = set(_word_tokens(sent))
                hits = [d for d in detail_words if any(
                    _token_matches_word(tok, d) for tok in sent_tokens
                )]
                if hits:
                    found_results.append((sec, sent, hits))

        self.log(
            "Step 5 - search for detail",
            f"detail_words={sorted(detail_words)} sections_to_search={len(topic_sections)} "
            f"matches={len(found_results)}",
        )
        for sec, sent, hits in found_results[:6]:
            self.log(
                "Step 5 match",
                f"[{sec.page_num}] {sec.heading}: \"{sent}\" -> hits={hits}",
            )

        # ------------------------------------------------------------------
        # Build answer
        # ------------------------------------------------------------------
        if pressure_values:
            # Requirement 6: report actual tyre pressure values.
            parts = []
            for page_num, value, heading in pressure_values[:3]:
                note = self._verify_page_number(page_num, heading)
                parts.append(f"Tyre pressure: {value} (Section: {heading}, page {page_num}){note}")
            answer_text = " ".join(parts)
            if not answer_text.endswith("Show more"):
                answer_text += "\n\nShow more"
            confidence = 0.9
            weak_match = False
            sources = self._build_sources(
                [(0, sec, "", []) for sec in topic_sections[:3]]
            )
            self.log("Step 7 - detail found", "tyre pressure values reported.")
            self.log("Step 8 - final result", f"answer_ready confidence={confidence}")

        elif found_results:
            # Requirement 4: best 1-2 whole sentences, then section and page,
            # plus a "Show more" indicator. Never cut a sentence mid-way.
            scored = []
            content_set = set(content_words)
            for sec, sent, hits in found_results:
                score = len(hits) * 10
                sent_tokens = set(_word_tokens(sent))
                content_overlap = sum(
                    1 for w in content_set
                    if any(_token_matches_word(tok, w) for tok in sent_tokens)
                )
                score += content_overlap * 20
                h_tokens = set(_word_tokens(sec.heading))
                heading_overlap = sum(
                    1 for w in content_set
                    if any(_token_matches_word(tok, w) for tok in h_tokens)
                )
                score += heading_overlap * 5
                if topic_name.lower().replace(" ", "_") in sec.heading.lower().replace(" ", "_"):
                    score += 10
                scored.append((score, sec, sent, hits))

            scored.sort(key=lambda x: x[0], reverse=True)
            top = scored[0]
            second = scored[1] if len(scored) > 1 else None

            self.log("Step 6 - ranking", f"top_score={top[0]}, n_candidates={len(scored)}")
            if top[3]:
                self.log("Step 6 - best", f"score={top[0]} text='{top[2]}' hits={top[3]}")
            if second:
                self.log("Step 6 - second", f"score={second[0]} text='{second[2]}' hits={second[3]}")

            # Build answer from whole sentences only (never cut mid-sentence).
            # Strip any heading prefix leaked into the sentence text.
            top_sent = strip_heading_prefix(top[2], top[1].heading)
            parts = []
            note = self._verify_page_number(top[1].page_num, top[1].heading)
            parts.append(f"{top_sent} (Section: {top[1].heading}, page {top[1].page_num}){note}")
            if second:
                second_sent = strip_heading_prefix(second[2], second[1].heading)
                note2 = self._verify_page_number(second[1].page_num, second[1].heading)
                parts.append(f"{second_sent} (Section: {second[1].heading}, page {second[1].page_num}){note2}")
            answer_text = " ".join(parts) + "\n\nShow more"

            confidence = round(min(1.0, top[0] / 200.0 + 0.5), 3)
            weak_match = False
            sources = self._build_sources(scored[:3])

            self.log("Step 7 - detail found", "Returning ranked matches.")
            self.log("Step 8 - final result", f"answer_ready confidence={confidence}")

        else:
            # Step 7: detail not found -> one line + up to 3 section suggestions.
            # Never dump whole sections (requirement 5). Never show "that detail"
            # placeholder (requirement 3).
            detail_msg = detail_word if detail_word else (detail_name if detail_name else "that information")
            # Requirement 3: never show the placeholder "that detail".
            if detail_msg == "that detail":
                detail_msg = detail_name if detail_name else "that information"
            section_names = [s.heading for s in topic_sections[:3]]
            suggestions = (
                f" Related sections: {', '.join(section_names)}."
                if section_names else ""
            )
            answer_text = (
                f"I couldn't find '{detail_msg}' for '{topic_name}' in the manual.{suggestions}"
            )
            confidence = 0.0
            weak_match = True
            sources = self._build_sources([(0, s, "", []) for s in topic_sections[:3]])

            self.log("Step 7 - detail not found", "One-line message + up to 3 section suggestions.")
            self.log("Step 8 - final result", "detail_not_found weak_match=True")

        self.logs.append(LogEntry("Step 8 - final answer", answer_text[:200] + "..."))

        return {
            "answer": answer_text,
            "sources": sources,
            "confidence": confidence,
            "weak_match": weak_match,
            "topic": topic_name,
            "detail": detail_name,
            "log": self.show_log(),
        }

    def _build_sources(self, scored: List[Tuple]):
        sources = []
        for score, sec, sent, hits in scored:
            if isinstance(sec, Section):
                sources.append({
                    "page": sec.page_num,
                    "heading": sec.heading,
                    "summary": sent[:250] if sent else sec.content[:250],
                    "warnings": sec.warnings,
                    "full_content": sec.content,
                    "matched_terms": hits,
                    "score": score,
                })
        return sources

    def _build_empty(self, msg: str) -> Dict:
        return {
            "answer": msg,
            "sources": [],
            "confidence": 0.0,
            "weak_match": True,
            "topic": "",
            "detail": "",
            "log": self.show_log(),
        }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    processor = QuestionProcessor()

    default_tests = [
        "what kind of engine oil to be used",
        "which gear oil",
        "tyre pressure",
        "fuel type",
        "whats is the fuel type",
        "fuel tank capacity",
        "engine oil type",
        "how to change a flat tyre",
    ]

    questions = sys.argv[1:] if len(sys.argv) > 1 else default_tests

    for q in questions:
        print(f"\n{'=' * 60}")
        print(f"QUERY: '{q}'")
        print(f"{'=' * 60}")
        result = processor.process(q)
        print("\n--- ANSWER ---")
        print(result["answer"])
        print(f"\n[confidence={result['confidence']} weak_match={result['weak_match']} "
              f"topic={result['topic']} detail={result['detail']}]")
        print("\n[SOURCES]")
        for s in result["sources"]:
            print(f"  [{s['page']}] {s['heading']} -> {s['summary'][:120]}... (matched={s['matched_terms']})")
        print("\n[LOG]")
        print(result["log"])
