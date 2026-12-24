"""Existing PDF, DOCX and UTF-8 extraction."""
from pathlib import Path
from pypdf import PdfReader
from docx import Document

def read_script(path:Path):
    if path.suffix.lower()=='.pdf': return '\n'.join((p.extract_text() or '') for p in PdfReader(str(path)).pages)
    if path.suffix.lower()=='.docx': return '\n'.join(p.text for p in Document(str(path)).paragraphs)
    return path.read_text(encoding='utf-8',errors='ignore')
