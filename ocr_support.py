"""Locate installed Tesseract language data without modifying originals."""
import os, shutil
from pathlib import Path

def locate_tessdata(explicit=None):
    exe=shutil.which('tesseract')
    paths=[explicit,os.environ.get('TESSDATA_PREFIX'),str(Path(__file__).resolve().parent/'tessdata'),str(Path(exe).parent/'tessdata') if exe else None, '/usr/share/tesseract-ocr/5/tessdata', str(Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Tesseract-OCR/tessdata')]
    for value in paths:
        if value and all((Path(value)/(lang+'.traineddata')).is_file() for lang in ('rus','eng')):
            return str(Path(value))
    return None
