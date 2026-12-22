"""
main.py
-------
Root entrypoint — delegates to app/main.py.

Kept at the backend root so the familiar command still works:
    uv run uvicorn main:app --host 0.0.0.0 --port 8001 --reload
    OR:
    uv run python main.py

All application logic lives in the app/ package.
"""

from app.main import app  # noqa: F401  (re-exported for uvicorn)

if __name__ == "__main__":
    import uvicorn
    from app.core.config import BACKEND_PORT

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=BACKEND_PORT,
        reload=True,
        log_level="info",
    )
