from __future__ import annotations

from pathlib import Path

from docx import Document
from pypdf import PdfReader


TEXT_EXTENSIONS = {".txt", ".md", ".rst", ".json", ".yaml", ".yml", ".csv", ".xml", ".html", ".htm"}


def extract_text(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix in TEXT_EXTENSIONS:
        return file_path.read_text(encoding="utf-8", errors="ignore")
    if suffix == ".pdf":
        return _extract_pdf(file_path)
    if suffix == ".docx":
        return _extract_docx(file_path)
    return ""


def _extract_pdf(file_path: Path) -> str:
    try:
        reader = PdfReader(str(file_path))
        chunks = [(page.extract_text() or "") for page in reader.pages]
        return "\n".join(chunks)
    except Exception:  # noqa: BLE001
        return ""


def _extract_docx(file_path: Path) -> str:
    try:
        doc = Document(str(file_path))
        return "\n".join(p.text for p in doc.paragraphs if p.text)
    except Exception:  # noqa: BLE001
        return ""


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(text):
        chunks.append(text[start:start + chunk_size])
        start += step
    return chunks


def rank_chunks(query: str, chunks: list[str], top_k: int = 4) -> list[str]:
    query_terms = {token.strip().lower() for token in query.split() if token.strip()}
    if not query_terms:
        return chunks[:top_k]

    scored = []
    for idx, chunk in enumerate(chunks):
        lowered = chunk.lower()
        score = sum(1 for term in query_terms if term in lowered)
        scored.append((score, -idx, chunk))

    scored.sort(reverse=True)
    return [item[2] for item in scored[:top_k] if item[0] > 0] or chunks[:top_k]
