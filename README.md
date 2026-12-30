# ManualMate v1

A local, rule-based Q&A web app that lets you upload your car's owner manual (PDF) and ask questions about it — with **no LLM required**.

Ask things like "What's the fuel type?", "Tyre pressure", "Engine oil type", or "How do I change a flat tyre?" and get answers with section title and page number straight from your manual.

## Demo queries (verified)

| Question | Answer source |
|---|---|
| `whats is the fuel type` | Unleaded petrol, RON 87+ — FUEL RECOMMENDATION, p.2 |
| `fuel tank capacity` | Fuel tank 35 L — SPECIFICATIONS, p.108 |
| `tyre pressure` | Check when cold — TYRES, p.84 |
| `engine oil type` | API SF, SG or SH — ENGINE OIL AND FILTER, p.72 |
| `how to change a flat tyre` | Changing Wheels procedure — p.86 |

## Quick start (5 minutes)

### Prerequisites

- Python 3.11+
- Node.js 18+ (for the frontend)

### 1. Backend

```bash
# Clone the repo
git clone https://github.com/SiddharthaMadireddy/ManualMate.git
cd ManualMate

# Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate

# Install Python dependencies
pip install -r requirements.txt

# Start the FastAPI server
python main.py
# Server: http://127.0.0.1:8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
# Frontend: http://localhost:5173
```

### 3. Upload a manual and ask

1. Open http://localhost:5173
2. Upload your car's owner manual PDF (make, model, year, market)
3. Ask questions in the chat interface

Or test the API directly with curl:

```bash
# Health check
curl http://127.0.0.1:8000/health

# Upload a PDF
curl -X POST "http://127.0.0.1:8000/upload-pdf" \
  -F "make=Suzuki" \
  -F "model=WagonR" \
  -F "year=2020" \
  -F "market=Asia" \
  -F "source=https://manufacturer.com/manual" \
  -F "file=@/path/to/your/manual.pdf"

# Ask a question
curl -X POST "http://127.0.0.1:8000/chat" \
  -H "Content-Type: application/json" \
  -d '{"question": "What's the fuel type?", "manual_id": 1}'

# List indexed manuals
curl http://127.0.0.1:8000/manuals
```

## What's built in v1

| Feature | Status |
|---|---|
| PDF upload & parsing (PyMuPDF) | ✅ Working |
| Heading-based section splitting | ✅ Working |
| SQLite indexing with page numbers | ✅ Working |
| Rule-based Q&A (no LLM) | ✅ Working |
| Editable rules file (`app/question_rules.json`) | ✅ Working |
| FastAPI server with CORS | ✅ Working |
| Frontend (React + Vite + Tailwind) | ✅ Built |
| Chat interface | ✅ Built |
| Car selection screen | ✅ Built |
| Manual upload form | ✅ Built |
| PDF viewer overlay | ✅ Built |

## What's new in v0.1.1

Bug fixes to the rule-based question processor (`app/question_processor.py` and `app/question_rules.json`):

| Fix | Description |
|---|---|
| Multi-word topics as single units | `engine oil`, `gear oil`, `brake fluid`, `tyre pressure`, `fuel tank` are treated as single tokens so they are not split and wrongly matched (e.g. `engine oil` no longer matches gear oil, seat belts, or warning lights). |
| Specification keywords | `kind`/`type`/`grade`/`which`/`to be used` now map to specification words (`specified`, `recommended`, `classification`, `viscosity`). |
| No `that detail` placeholder | Fallback answers never show the placeholder `that detail`. |
| Best 1-2 sentences + Show more | Only the best 1-2 whole sentences are shown, then section title and page number, plus a `Show more` indicator. Sentences are never cut mid-way. |
| Clean fallback | When nothing matches well, says so in one line and suggests up to 3 section names — never dumps whole sections. |
| Tyre pressure values | Looks for actual pressure values in tables/specifications (e.g. `2.3 kg/cm2` in SPECIFICATIONS, p.108); if none exist, says so. |
| Page-number verification | Each page number is best-effort verified against the source PDF so it opens the correct page. |

Verified queries:
- `what kind of engine oil to be used` → API SF, SG or SH — ENGINE OIL AND FILTER, p.72
- `which gear oil` → API GL-4 SAE gear oil — GEAR OIL, p.75
- `tyre pressure` → 2.3 kg/cm2 — SPECIFICATIONS, p.108
- `fuel type` → Unleaded petrol, RON 87+ — FUEL RECOMMENDATION, p.2


### Tested with

The Suzuki Wagon R 2020 Owner Manual was successfully:
- Parsed and indexed into **106 sections across 108 pages**
- Q&A tested on 5 query types (fuel type, tank capacity, tyre pressure, engine oil type, changing a flat tyre)
- Honest fallback: says "not in manual" instead of guessing when information is missing

## Backend API endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Health check |
| GET | `/manuals` | List all indexed manuals |
| POST | `/upload-pdf` | Upload and index a PDF manual |
| POST | `/chat` | Ask a question about the manual (rule-based) |

## Project structure

```
ManualMate/
├── app/
│   ├── manual_simple.py      # PDF parsing, text extraction, section splitting, hybrid search
│   ├── question_processor.py # Rule-based Q&A pipeline (8 steps, no LLM)
│   ├── question_rules.json   # Editable rules: filler words, topics, details
│   ├── synonyms.json         # Synonym map for search expansion
│   ├── providers.py          # LLM provider abstraction (OpenAI)
│   ├── manual.py             # Legacy manual module
│   ├── pkg/                  # Additional packages
│   └── static/               # Static assets
├── frontend/
│   ├── src/
│   │   ├── App.tsx           # Main app router
│   │   ├── api.ts            # Backend API client
│   │   ├── types.ts          # TypeScript types
│   │   ├── components/
│   │   │   ├── CarSelection.tsx
│   │   │   ├── ChatInterface.tsx
│   │   │   ├── ManualUpload.tsx
│   │   │   ├── PdfViewer.tsx
│   │   │   └── LoadingScreen.tsx
│   │   ├── index.css
│   │   └── main.tsx
│   ├── package.json
│   └── vite.config.ts
├── main.py                   # FastAPI server
├── test_backend.py           # Backend tests
├── run_server.sh             # Server startup script
├── requirements.txt          # Python dependencies
├── .env                      # API keys (local, not committed)
└── README.md
```

## How the rule-based Q&A works

The question processor (`app/question_processor.py`) runs an 8-step pipeline:

1. **Split** the question into single words
2. **Remove filler words** (editable list in `question_rules.json`)
3. **Find topic & detail** using section headings + editable word lists
4. **Collect** every section/sentence about the topic, including related words
5. **Search** inside those results for the detail word(s)
6. **Rank** sentences and show the best 1-2 with section title and page number
7. If the detail isn't found, say so and show the main points about the topic
8. **Log** each step (words, topic, detail, matches, scores)

All rules live in `app/question_rules.json` — edit filler words, topics, and detail word lists without touching code.

## Safety features (v1)

- ✅ File size limit: 10MB maximum
- ✅ PDF type validation (rejects non-PDF files)
- ✅ Question honesty: says "not in manual" instead of guessing
- ✅ Local-only processing (no data leaves your machine in rule-based mode)

## Roadmap — future versions

Space is intentionally reserved for upcoming releases:

### v1.1 (planned)
- Semantic / embedding-based search (sentence-transformers)
- Dark/light mode toggle
- Mobile-responsive layouts

### v1.2 (planned)
- Online manual fetching via search API
- Multi-page PDF viewer improvements
- Export answers to text/PDF

### v2.0 (planned)
- LLM-backed answers (OpenAI provider abstraction already in `app/providers.py`)
- User login & authentication
- Manual library with tags and favorites

Contributions and suggestions are welcome — open an issue or pull request!

## License

MIT License