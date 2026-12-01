"""Exercise photo sheets through image/PDF conversion and normal publication."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import fitz
from PIL import Image

from bakuri.conversion.photo_sheet import HC, PACKAGE, SECTION, TEMPLATE
from bakuri.conversion.service import convert
from pdf_pages import HP, OPF, q


class PhotoSheetTests(unittest.TestCase):
    def test_image_and_multipage_pdf_keep_order_and_fill_one_or_two_rows(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            photo = folder / "현장 사진.jpg"
            Image.new("RGB", (130, 80), "red").save(photo, "JPEG")
            pdf = folder / "현장 자료.pdf"
            with fitz.open() as document:
                for width, height in ((72, 144), (144, 72)):
                    page = document.new_page(width=width, height=height)
                    page.insert_text((10, 30), "Sample page")
                document.save(pdf)
            for rows in (1, 2):
                with self.subTest(rows=rows):
                    mode = f"photo_sheet_{rows}"
                    result = convert([photo, pdf], "hwpx", merge=True, image_mode=mode)[0]
                    self.assertRegex(Path(result).name, r"^사진대지\(현장_통합본\)(?:_1)?\.hwpx$")
                    self.verify_document(result, rows, [(130, 80), (300, 600), (600, 300)])
                    with ZipFile(result) as archive:
                        self.assertEqual(archive.read("BinData/image1.jpeg"), photo.read_bytes())
            result = convert([pdf], "hwpx", image_mode="photo_sheet_2")[0]
            self.assertEqual(Path(result).name, "사진대지(현장 자료).hwpx")
            self.verify_document(result, 2, [(300, 600), (600, 300)])

    def verify_document(self, result, rows, pixels):
        with ZipFile(result) as archive:
            self.assertIsNone(archive.testzip())
            section = ET.fromstring(archive.read(SECTION))
            package = ET.fromstring(archive.read(PACKAGE))
            manifest = package.find(q(OPF, "manifest"))
            entries = {item.get("id"): item.get("href") for item in manifest}
            page_count = (len(pixels) + rows - 1) // rows
            self.assertEqual(
                [p.get("pageBreak") for p in list(section)[::2]], ["0"] + ["1"] * (page_count - 1)
            )
            self.assertEqual(
                [t.text for t in section.iter(q(HP, "t")) if t.text], ["사진대지"] * page_count
            )
            tables = list(section.iter(q(HP, "tbl")))
            self.assertEqual(len(tables), page_count)
            self.assertTrue(all(len(table.findall(q(HP, "tr"))) == 2 * rows for table in tables))
            pictures = list(section.iter(q(HP, "pic")))
            self.assertEqual(len(pictures), len(pixels))
            for index, (picture, size) in enumerate(zip(pictures, pixels, strict=True), start=1):
                image_ref = picture.find(q(HC, "img")).get("binaryItemIDRef")
                self.assertEqual(image_ref, f"image{index}")
                with Image.open(BytesIO(archive.read(entries[image_ref]))) as image:
                    self.assertEqual(image.size, size)
                dimensions = picture.find(q(HP, "sz"))
                width, height = int(dimensions.get("width")), int(dimensions.get("height"))
                self.assertAlmostEqual(width / height, size[0] / size[1], delta=0.001)

    def test_blank_template_contains_only_generic_title_and_no_photos(self):
        with ZipFile(TEMPLATE) as archive:
            self.assertFalse(any(name.startswith("BinData/") for name in archive.namelist()))
            self.assertNotIn("Preview/PrvImage.png", archive.namelist())
            section = ET.fromstring(archive.read(SECTION))
            self.assertEqual([t.text for t in section.iter(q(HP, "t")) if t.text], ["사진대지"])
            package = ET.fromstring(archive.read(PACKAGE))
            self.assertEqual(list(package.iter(q(OPF, "meta"))), [])
