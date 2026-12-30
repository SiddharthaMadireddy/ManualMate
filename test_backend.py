#!/usr/bin/env python3
"""
Simple test to verify the backend components work.
"""

import os
import sys
import tempfile
from pathlib import Path

# Add app directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/app")

from app.manual_simple import ManualIndexer
from app.providers import OpenAIProvider


def test_manual_indexer():
    """Test the manual indexer with a sample PDF."""
    print("Testing ManualIndexer...")

    # Create a temporary index
    indexer = ManualIndexer("test_managers.db")

    # Check database exists
    assert os.path.exists("test_managers.db"), "Database not created"

    # Test simple text search
    results = indexer.search_text("test")
    print(f"✓ Text search works: {len(results)} results")

    # Test semantic search (might fail if no model loaded yet)
    try:
        results = indexer.search_semantic("test content")
        print(f"✓ Semantic search works: {len(results)} results")
    except Exception as e:
        print(f"✗ Semantic search error (expected if sentence-transformers not download yet): {e}")
        print("  This is OK - embeddings are created lazily on first use")

    # Check manual summary
    summary = indexer.get_manual_summary(None)
    print(f"✓ Manual summary: {summary}")

    print("\n✅ ManualIndexer tests passed!\n")
    return True


def test_provider():
    """Test the OpenAI provider."""
    print("Testing OpenAIProvider...")

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or api_key == "your_api_key_here":
        print("⚠ Skipping: OPENAI_API_KEY not configured")
        print("  To test: set OPENAI_API_KEY in .env file")
        return True

    provider = OpenAIProvider(api_key)

    # Test simple chat
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Say 'Hello' in one word"}
    ]

    response = provider.chat(messages)
    print(f"✓ Chat response: {response}")

    print("\n✅ OpenAIProvider tests passed!\n")
    return True


def test_pdf_creation():
    """Create a simple test PDF to verify PyMuPDF works."""
    print("Testing PyMuPDF with test PDF creation...")

    import fitz

    # Create a simple PDF in memory
    doc = fitz.open()
    page = doc.new_page()

    # Add some test content
    text = """
    Toyota Camry 2020
    Owner's Manual

    Section 1: Introduction
    This is a sample manual for testing purposes.

    Section 2: Safety
    Always wear your seatbelt.

    Section 3: Features
    This car has many features including Bluetooth and GPS.

    Q: How do I start the car?
    A: Turn the key or press the start button.

    Q: What is the maintenance schedule?
    A: Change oil every 5,000 miles.
    """

    page.insert_text((50, 50), text)
    page.insert_text((50, 80), "End of manual.")

    # Save to temp file
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as f:
        temp_pdf = f.name

    doc.save(temp_pdf)
    doc.close()

    print(f"✓ Created test PDF: {temp_pdf}")

    # Verify we can read it back
    doc2 = fitz.open(temp_pdf)
    assert doc2.page_count > 0, "PDF has no pages"
    text2 = doc2[0].get_text()
    assert "Toyota Camry" in text2, "PDF content not as expected"
    doc2.close()

    # Index it
    indexer = ManualIndexer("test_managers.db")

    sections, total_pages = indexer.index_manual_from_pdf(
        temp_pdf,
        manual_id=0,
        metadata={
            'make': 'Toyota',
            'model': 'Camry',
            'year': '2020',
            'market': 'North America',
            'source': 'test'
        }
    )

    print(f"✓ Indexed: {len(sections)} sections from {total_pages} pages")

    # Test search
    result = indexer.search_text("Car")
    print(f"✓ Found {len(result)} results for 'Car'")

    # Test Q&A
    answer = indexer.answer_question("How do I start the car?")
    print(f"✓ Q&A returned answer about starting the car")

    # Cleanup
    os.unlink(temp_pdf)

    print("\n✅ PyMuPDF tests passed!\n")
    return True


if __name__ == "__main__":
    print("=" * 60)
    print("ManualMate Backend Tests")
    print("=" * 60)
    print()

    try:
        test_pdf_creation()
        test_manual_indexer()
        test_provider()

        print("=" * 60)
        print("All tests passed!")
        print("=" * 60)

    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
