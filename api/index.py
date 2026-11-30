"""Vercel serverless entrypoint: serves the FastAPI app from backend/app.

The voice websocket endpoint is not supported on Vercel's serverless runtime;
the browser falls back to in-browser speech automatically.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.main import app  # noqa: E402

handler = app
