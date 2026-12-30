---
name: rule-based-question-processor
description: Plan to replace LLM/hybrid question processing with a rule-based pipeline driven by an editable rules file (topic/detail detection, sentence ranking, step logging).
metadata:
  type: project
---

Build `app/question_rules.json` (editable rules: filler words, topics with trigger words/related words/section headings, detail word lists) and `app/question_processor.py` implementing the 8-step no-LLM pipeline. Wire it into `/chat` in `main.py`. Tests: whats is the fuel type, fuel tank capacity, tyre pressure, engine oil type, how to change a flat tyre. Uses the existing indexed Wagon R manual in managers.db.
