import unittest, tempfile
from pathlib import Path
from ocr_support import locate_tessdata
class OCRSupport(unittest.TestCase):
    def test_explicit_languages(self):
        with tempfile.TemporaryDirectory() as d:
            for lang in ('rus','eng'): (Path(d)/(lang+'.traineddata')).touch()
            self.assertEqual(locate_tessdata(d),d)
