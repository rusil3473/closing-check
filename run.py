"""Entry point for running the Closing Check server with uvicorn."""
from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from app.settings import load_env_file

if __name__ == "__main__":
    load_env_file(Path(__file__).resolve().parent / ".env")  # real environment variables win
    uvicorn.run("app.server:app", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
