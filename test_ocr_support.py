import unittest, tempfile
import shutil
import subprocess
import sys
from pathlib import Path
from ocr_support import locate_tessdata
class OCRSupport(unittest.TestCase):
    def test_explicit_languages(self):
        with tempfile.TemporaryDirectory() as d:
            for lang in ('rus','eng'): (Path(d)/(lang+'.traineddata')).touch()
            self.assertEqual(locate_tessdata(d),d)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows native OCR paths')
    def test_embedded_models_in_cyrillic_project_directory(self):
        models = locate_tessdata()
        if not models:
            self.skipTest('OCR models unavailable in source checkout')
        with tempfile.TemporaryDirectory(prefix='Тест OCR ') as directory:
            tessdata = Path(directory) / 'tessdata'
            tessdata.mkdir()
            for name in ('rus.traineddata', 'eng.traineddata'):
                shutil.copyfile(Path(models) / name, tessdata / name)
            probe = '''
import sys
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, sys.argv[1])
from scan_table import read_words_embedded
image = Image.new('RGB', (480, 120), 'white')
ImageDraw.Draw(image).text((20, 25), '123', font=ImageFont.load_default(size=38), fill='black')
words = read_words_embedded(image, sys.argv[2])
assert any(word['text'] == '123' for word in words), words
'''
            result = subprocess.run(
                [sys.executable, '-c', probe, str(Path(__file__).resolve().parent), str(tessdata)],
                cwd=directory, capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

