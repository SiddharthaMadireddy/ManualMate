"""
Rule-based question processor for ManualMate (no LLM).

8-step pipeline:
  1. Split the question into single words.
  2. Remove filler words (editable word list).
  3. Find the topic word and the detail word, using section headings +
     a small editable word list.
  4. Collect every section and sentence about the topic, including related words.
  5. Search only inside those results for the detail word(s).
  6. Rank the sentences and show the best 1-2 as the answer, with the
     section title and page number.
  7. If the detail is not found, say so and show the main points about the topic.
  8. Log each step (words, topic, detail, matches, scores).

All rules live in app/question_rules.json so you can edit them without
touching code.

Usage:
    python app/question_processor.py "what's the fuel type"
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
    """Lowercase and split into word tokens, dropping punctuation."""
    return re.findall(r"[a-zA-Z][a-zA-Z'-]*", text.lower())


def normalize_query(tokens: List[str], filler_words: set) -> List[str]:
    """Remove filler words -> list of content words."""
    return [t for t in tokens if t not in filler_words]


def split_sentences(content: str) -> List[str]:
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
    def find_topic_and_detail(self, content_words: List[str]) -> Tuple[str, str, str, List[str]]:
        """
        Returns (topic_name, detail_name, detail_word, detail_words_list).

        Topic is the rule whose trigger/related words overlap the most with
        the query (not just the first one that matches).
        """
        query_set: Set[str] = set(content_words)

        # --- Topic detection: pick the topic with the most word overlaps ---
        topic_name = None
        best_score = 0
        best_hits: List[str] = []
        for t in self.topics:
            topic_words = set(t.get("trigger_words", [])) | set(t.get("related_words", []))
            hits = sorted(query_set & topic_words)
            if len(hits) > best_score:
                best_score = len(hits)
                topic_name = t["name"]
                best_hits = hits
        if topic_name is None:
            topic_name = content_words[0].lower() if content_words else "general"
            best_hits = []

        # --- Detail detection: first detail whose words intersect the query ---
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
    def process(self, question: str, manual_id: Optional[int] = None) -> Dict:
        self.logs = []

        # Step 1: split into single words
        raw_tokens = _word_tokens(question.lower())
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
        all_sections = self.get_all_sections(manual_id)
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
                # Prefer sections whose heading carries the topic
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

        # Step 5: search inside topic results for the detail word(s)
        detail_words: Set[str] = set(detail_words_list)
        if detail_word:
            detail_words.add(detail_word)
        # drop single-character detail words unless they can match as standalone tokens
        # (they are still kept; matching logic requires exact token for 1-char words)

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
            f"detail_words={sorted(detail_words)} sections_to_search={len(topic_sections)}",
        )
        for sec, sent, hits in found_results[:6]:
            self.log(
                "Step 5 match",
                f"[{sec.page_num}] {sec.heading}: \"{sent}\" -> hits={hits}",
            )

        # Step 6: rank sentences, pick best 1-2
        if found_results:
            scored = []
            content_set = set(content_words)
            for sec, sent, hits in found_results:
                score = len(hits) * 10
                # Boost sentences that carry the query's content words
                sent_tokens = set(_word_tokens(sent))
                content_overlap = sum(
                    1 for w in content_set
                    if any(_token_matches_word(tok, w) for tok in sent_tokens)
                )
                score += content_overlap * 20
                # Boost when the section heading is on-topic
                h_tokens = set(_word_tokens(sec.heading))
                heading_overlap = sum(
                    1 for w in content_set
                    if any(_token_matches_word(tok, w) for tok in h_tokens)
                )
                score += heading_overlap * 5
                if topic_name in sec.heading.lower():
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

            parts = []
            if top[3]:
                parts.append(f"{top[2]} (Section: {top[1].heading}, page {top[1].page_num})")
            if second:
                parts.append(f"{second[2]} (Section: {second[1].heading}, page {second[1].page_num})")
            answer_text = "\n\n".join(parts) if parts else "Not enough detail matches."

            confidence = round(min(1.0, top[0] / 200.0 + 0.5), 3)
            weak_match = False
            sources = self._build_sources(scored[:3])

            self.log("Step 7 - detail found", "Returning ranked matches.")
            self.log("Step 8 - final result", f"answer_ready confidence={confidence}")
        else:
            # Step 7: detail not found -> show main points about the topic
            self.log("Step 7 - detail not found", "Showing main points about topic.")
            main_points = []
            for sec in topic_sections[:5]:
                main_points.append(
                    f"[{sec.page_num}] {sec.heading}: {sec.content[:160]}..."
                )
            detail_msg = detail_word if detail_word else detail_name if detail_name else "that detail"
            answer_text = (
                f"The detail '{detail_msg}' was not found in the manual. "
                f"Here are the main points about '{topic_name}':\n\n"
                + "\n\n".join(main_points)
            )
            confidence = 0.0
            weak_match = True
            sources = self._build_sources([(0, s, "", []) for s in topic_sections[:3]])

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
        "whats is the fuel type",
        "fuel tank capacity",
        "tyre pressure",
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
