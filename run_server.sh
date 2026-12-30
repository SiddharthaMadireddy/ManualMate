#!/bin/bash
# Start ManualMate backend server

cd "$(dirname "$0")"
source venv/bin/activate

echo "Starting ManualMate backend server..."
echo "API will be available at http://127.0.0.1:8000"
echo ""
echo "Endpoints:"
echo "  GET  /health                 - Health check"
echo "  GET  /manuals               - List all manuals"
echo "  POST /upload-pdf            - Upload and index a PDF"
echo "  POST /chat                  - Ask a question"
echo ""
echo "Press Ctrl+C to stop"
echo ""

python main.py
