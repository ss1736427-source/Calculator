"""Original-page preview must be raster-only, bounded and reject invalid pages."""
import unittest
import pymupdf
from local_ui import page_image


class ReferencePageTests(unittest.TestCase):
    def setUp(self):
        with pymupdf.open() as doc:
            doc.new_page(width=595,height=842).insert_text((30,30),"Source page")
            doc.new_page(width=595,height=842)
            self.pdf=doc.tobytes()

    def test_raster_and_page_count(self):
        body,count=page_image(self.pdf,1)
        self.assertEqual(count,2)
        self.assertEqual(body[:8],b'\x89PNG\r\n\x1a\n')
        with pymupdf.open(stream=body,filetype='png') as image:
            self.assertLessEqual(image[0].rect.width,1800)
            self.assertLessEqual(image[0].rect.height,2200)
        self.assertNotEqual(body,page_image(self.pdf,2)[0])

    def test_invalid_page(self):
        for page in (0,-1,3):
            with self.assertRaises(ValueError):
                page_image(self.pdf,page)


if __name__=='__main__':
    unittest.main()
