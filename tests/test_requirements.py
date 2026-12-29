"""A fresh install must get every package the server needs at run time, not only what fastapi pulls in."""
from pathlib import Path

REQ = Path(__file__).resolve().parent.parent / "requirements.txt"


def test_runtime_packages_are_pinned():
    names = {}
    for line in REQ.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, _, version = line.partition("==")
            names[name.strip().lower()] = version.strip()
    for needed in ("fastapi", "uvicorn", "websockets", "python-multipart", "pydantic", "httpx", "edge-tts"):
        assert needed in names, f"{needed} missing from requirements.txt"
        assert names[needed], f"{needed} has no pinned version"
