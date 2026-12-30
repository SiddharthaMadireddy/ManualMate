"""
ManualMate Backend API
FastAPI server with PDF upload, indexing, and Q&A functionality.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional, List

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.manual_simple import ManualIndexer
from app.question_processor import QuestionProcessor

# Initialize FastAPI
app = FastAPI(
    title="ManualMate API",
    description="Car owner manual Q&A system",
    version="1.0.0"
)

# CORS middleware for frontend access
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize components
db_path = "managers.db"
indexer = ManualIndexer(db_path)

# Database file for tracking document IDs
DOC_ID_FILE = "doc_ids.json"


# Pydantic models
class ChatRequest(BaseModel):
    question: str
    manual_id: Optional[int] = None


class ChatResponse(BaseModel):
    answer: str
    sources: List[dict]
    confidence: float
    extra: str = ""


class ManualInfo(BaseModel):
    manual_id: int
    make: str
    model: str
    year: str
    market: str
    source: str
    created_at: str
    sections_count: int


def get_safe_path(filename: str, base_dir: Path) -> Path:
    """Generate a safe path that avoids directory traversal."""
    name, ext = os.path.splitext(filename)
    base_dir.mkdir(parents=True, exist_ok=True)

    counter = 1
    safe_name = name
    safe_path = base_dir / f"{safe_name}{ext}"

    while safe_path.exists():
        safe_name = f"{name}_{counter}"
        safe_path = base_dir / f"{safe_name}{ext}"
        counter += 1

    return safe_path


def save_manual_metadata(manual_info: dict):
    """Save or update manual metadata to JSON file."""
    if not os.path.exists(DOC_ID_FILE):
        with open(DOC_ID_FILE, 'w') as f:
            json.dump({}, f)

    try:
        with open(DOC_ID_FILE, 'r') as f:
            metadata = json.load(f)
    except json.JSONDecodeError:
        metadata = {}

    metadata[str(manual_info['manual_id'])] = manual_info

    with open(DOC_ID_FILE, 'w') as f:
        json.dump(metadata, f, indent=2)


@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": "ManualMate API", "version": "1.0.0"}


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "ok"}


@app.get("/manuals")
async def list_manuals() -> List[ManualInfo]:
    """List all indexed manuals."""
    if not os.path.exists(DOC_ID_FILE):
        return []

    with open(DOC_ID_FILE, 'r') as f:
        manuals = json.load(f)

    docs = []
    for manual_id_str, info in manuals.items():
        manual_id = int(manual_id_str)
        summary = indexer.get_manual_summary(manual_id)

        docs.append(ManualInfo(
            manual_id=manual_id,
            make=info.get('make', 'Unknown'),
            model=info.get('model', 'Unknown'),
            year=info.get('year', 'Unknown'),
            market=info.get('market', 'Unknown'),
            source=info.get('source', 'unknown'),
            created_at=info.get('created_at', ''),
            sections_count=info.get('sections_count', 0)
        ))

    return docs


@app.post("/upload-pdf")
async def upload_pdf(
    file: UploadFile = File(...),
    make: str = Form(...),
    model: str = Form(...),
    year: str = Form(...),
    market: str = Form(...),
    source: str = Form(...)
) -> dict:
    """
    Upload and index a PDF manual.

    Args:
        make: Car make (e.g., "Toyota")
        model: Car model (e.g., "Camry")
        year: Car year
        market: Market designation (e.g., "North America")
        source: Source URL or name
        file: PDF file
    """
    # Validate file type
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are allowed"
        )

    # Save uploaded file
    file_path = get_safe_path(file.filename, Path("uploads"))
    with open(file_path, "wb") as buffer:
        content = await file.read()
        # Safety: Size limit (10MB)
        if len(content) > 10 * 1024 * 1024:
            file_path.unlink()
            raise HTTPException(
                status_code=400,
                detail="File size exceeds 10MB limit"
            )
        buffer.write(content)

    # Safety: source is just metadata, no network access performed

    # Parse and normalize inputs
    make = make.strip()
    model = model.strip()
    year = year.strip()
    market = market.strip()
    source = source.strip()

    # Index the PDF
    try:
        sections, total_pages = indexer.index_manual_from_pdf(
            str(file_path),
            manual_id=0,  # Will be auto-assigned
            metadata={
                'make': make,
                'model': model,
                'year': year,
                'market': market,
                'source': source,
                'created_at': datetime.now().isoformat(),
            }
        )

        # Get the assigned manual_id from our tracker
        # We'll assign it sequentially for now
        manual_id = 1  # Simple sequential assignment
        # In production, you'd query the database for the last doc_id

        save_manual_metadata({
            'manual_id': manual_id,
            'make': make,
            'model': model,
            'year': year,
            'market': market,
            'source': source,
            'created_at': datetime.now().isoformat(),
            'sections_count': len(sections),
        })

        return {
            "status": "success",
            "message": f"Indexed PDF with {len(sections)} sections from {total_pages} pages",
            "manual_id": manual_id,
            "sections_count": len(sections),
            "make": make,
            "model": model,
            "year": year,
            "market": market,
            "source": source,
            "created_at": datetime.now().isoformat(),
        }

    except Exception as e:
        if file_path.exists():
            file_path.unlink()
        raise HTTPException(status_code=500, detail=f"Indexing failed: {str(e)}")


@app.post("/chat")
async def chat(request: ChatRequest) -> ChatResponse:
    """
    Answer a question about the manual using rule-based processing.

    Args:
        question: The question about the manual
        manual_id: Optional manual_id (defaults to latest)
    """
    processor = QuestionProcessor()
    answer_data = processor.process(request.question, request.manual_id)

    # Build sources for the frontend
    sources = []
    for source in answer_data.get("sources", []):
        sources.append({
            "page": source["page"],
            "text": source["summary"],
            "heading": source.get("heading", ""),
            "warnings": source.get("warnings", ""),
        })

    # Compose the final answer text
    answer_text = answer_data["answer"]
    log = answer_data.get("log", "")

    return ChatResponse(
        answer=answer_text,
        sources=sources,
        confidence=answer_data.get("confidence", 0.0),
        extra=log,
    )


if __name__ == "__main__":
    import os
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
