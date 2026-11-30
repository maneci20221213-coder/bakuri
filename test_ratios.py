import unittest,tempfile
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw
import fitz
from compression import compress,compress_image,compress_pdf,RATIO_PROFILES
class RatioTests(unittest.TestCase):
 def test_exact_pixels_and_alpha(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d);src=d/'alpha.png';Image.new('RGBA',(400,300),(50,100,200,100)).save(src)
   for key,settings in RATIO_PROFILES.items():
    out,ext,detail=compress_image(src,d,key,False,False,lambda:None,lambda f:None)
    with Image.open(out) as im:
     self.assertEqual(im.size,(round(400*settings['ratio']),round(300*settings['ratio'])))
     self.assertIn('A',im.getbands())
 def test_pdf_pixels_text_and_page_size(self):
  import io
  with tempfile.TemporaryDirectory() as d:
   d=Path(d);src=d/'source.pdf';out=d/'out.pdf'
   data=io.BytesIO();Image.effect_noise((1000,800),100).save(data,'PNG')
   with fitz.open() as doc:
    page=doc.new_page();page.insert_text((20,20),'Retain text');page.insert_image(fitz.Rect(30,40,500,500),stream=data.getvalue());doc.save(src)
   compress_pdf(src,out,'p50',False,False,lambda:None,lambda f:None)
   with fitz.open(out) as doc:
    self.assertIn('Retain text',doc[0].get_text());self.assertEqual(doc[0].rect.width,595)
    self.assertEqual(doc[0].get_images()[0][2:4],(500,400))


class PdfJpegRatioTests(unittest.TestCase):
    def test_precompressed_photo_and_scan_get_smaller_without_duplicate_streams(self):
        photo = Image.effect_noise((1200, 1600), 45).convert("RGB")
        scan = Image.new("RGB", photo.size, "white")
        drawing = ImageDraw.Draw(scan)
        for y in range(35, 1560, 30):
            drawing.text((40, y), "Small scanned text across the page. " * 4, fill="black")

        with tempfile.TemporaryDirectory() as directory:
            for name, image, quality in [("photo", photo, 45), ("scan", scan, 55)]:
                with self.subTest(name=name):
                    source = Path(directory) / f"{name}.pdf"
                    jpeg = BytesIO()
                    image.save(jpeg, "JPEG", quality=quality)
                    with fitz.open() as document:
                        page = document.new_page(width=595, height=842)
                        page.insert_image(page.rect, stream=jpeg.getvalue())
                        page.insert_text((20, 20), "Searchable text")
                        document.save(source, garbage=4, deflate=True, use_objstms=1)

                    original = source.read_bytes()
                    outputs = compress([source], "p80")
                    self.assertEqual(len(outputs), 1)
                    result = Path(outputs[0])
                    self.assertLess(result.stat().st_size, len(original) * 0.75)
                    self.assertEqual(source.read_bytes(), original)
                    with fitz.open(result) as document:
                        page = document[0]
                        images = page.get_images()
                        self.assertEqual(len({entry[0] for entry in images}), 1)
                        self.assertEqual(images[0][2:4], (960, 1280))
                        self.assertEqual(page.rect, fitz.Rect(0, 0, 595, 842))
                        self.assertIn("Searchable text", page.get_text())
