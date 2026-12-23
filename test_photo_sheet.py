"""Exercise photo sheets through image/PDF conversion and normal publication."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import fitz
from PIL import Image

from bakuri.conversion.photo_sheet import HC, HEADER, PACKAGE, SECTION, TEMPLATE
from bakuri.conversion.service import convert
from pdf_pages import HH, HP, OPF, q


class PhotoSheetTests(unittest.TestCase):
    def test_image_and_multipage_pdf_keep_order_and_combine_without_merge_requested(self):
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
            for columns in (1, 2):
                with self.subTest(columns=columns):
                    mode = f"photo_sheet_{columns}"
                    (result,) = convert([photo, pdf], "hwpx", image_mode=mode)
                    self.assertRegex(Path(result).name, r"^사진대지\(현장_통합본\)(?:_1)?\.hwpx$")
                    self.verify_document(result, columns, [(130, 80), (300, 600), (600, 300)])
                    with ZipFile(result) as archive:
                        self.assertEqual(archive.read("BinData/image1.jpeg"), photo.read_bytes())
            result = convert([pdf], "hwpx", image_mode="photo_sheet_2")[0]
            self.assertEqual(Path(result).name, "사진대지(현장 자료).hwpx")
            self.verify_document(result, 2, [(300, 600), (600, 300)])

    def verify_document(self, result, columns, pixels):
        with ZipFile(result) as archive:
            self.assertIsNone(archive.testzip())
            section = ET.fromstring(archive.read(SECTION))
            package = ET.fromstring(archive.read(PACKAGE))
            manifest = package.find(q(OPF, "manifest"))
            entries = {item.get("id"): item.get("href") for item in manifest}
            capacity = 2
            page_count = (len(pixels) + capacity - 1) // capacity
            self.assertEqual(
                [p.get("pageBreak") for p in list(section)[::2]], ["0"] + ["1"] * (page_count - 1)
            )
            self.assertEqual(
                [t.text for t in section.iter(q(HP, "t")) if t.text], ["사진대지"] * page_count
            )
            tables = list(section.iter(q(HP, "tbl")))
            self.assertEqual(len(tables), page_count)
            for index, table in enumerate(tables):
                count = min(capacity, len(pixels) - index * capacity)
                rows = table.findall(q(HP, "tr"))
                self.assertEqual(int(table.get("colCnt")), columns)
                self.assertEqual(len(rows), 2 * ((count + columns - 1) // columns))
                for row_number, row in enumerate(rows):
                    cells = row.findall(q(HP, "tc"))
                    self.assertEqual(len(cells), columns)
                    for col_number, cell in enumerate(cells):
                        address = cell.find(q(HP, "cellAddr"))
                        self.assertEqual(
                            address.attrib, {"rowAddr": str(row_number), "colAddr": str(col_number)}
                        )
                        slot = row_number // 2 * columns + col_number
                        self.assertEqual(
                            bool(list(cell.iter(q(HP, "pic")))),
                            row_number % 2 == 0 and slot < count,
                        )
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

    def test_photo_sheets_paginate_without_a_blank_page(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / f"photo{i}.png" for i in range(5)]
            sizes = [(130 + i, 80) for i in range(len(paths))]
            for path, size in zip(paths, sizes, strict=True):
                Image.new("RGB", size, "red").save(path)
            for columns in (1, 2):
                with self.subTest(columns=columns):
                    (result,) = convert(paths, "hwpx", image_mode=f"photo_sheet_{columns}")
                    self.verify_document(result, columns, sizes)

    def test_background_is_attached_to_photo_cells_instead_of_picture_objects(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / f"photo{i}.png" for i in range(3)]
            sizes = [(130, 80), (80, 130), (100, 100)]
            for path, size in zip(paths, sizes, strict=True):
                Image.new("RGB", size, "red").save(path)
            (result,) = convert(
                paths, "hwpx", image_mode="photo_sheet_2", image_placement="background"
            )
            with ZipFile(result) as archive:
                section = ET.fromstring(archive.read(SECTION))
                header = ET.fromstring(archive.read(HEADER))
                self.assertFalse(list(section.iter(q(HP, "pic"))))
                fills = {
                    fill.get("id"): list(fill.iter(q(HC, "img")))
                    for fill in header.iter(q(HH, "borderFill"))
                }
                rows = list(section.iter(q(HP, "tr")))
                photo_cells = [cell for row in rows[::2] for cell in row]
                self.assertFalse(fills[photo_cells[-1].get("borderFillIDRef")])
                for number, (cell, original_size) in enumerate(
                    zip(photo_cells[:3], sizes, strict=True), start=1
                ):
                    (image,) = fills[cell.get("borderFillIDRef")]
                    self.assertEqual(image.get("binaryItemIDRef"), f"image{number}")
                    with Image.open(
                        BytesIO(archive.read(f"BinData/image{number}.png"))
                    ) as embedded:
                        size = cell.find(q(HP, "cellSz"))
                        self.assertAlmostEqual(
                            embedded.width / embedded.height,
                            int(size.get("width")) / int(size.get("height")),
                            delta=0.006,
                        )
                        x, y = (embedded.width - original_size[0]) // 2, (
                            embedded.height - original_size[1]
                        ) // 2
                        self.assertEqual(
                            embedded.crop(
                                (x, y, x + original_size[0], y + original_size[1])
                            ).tobytes(),
                            Image.new("RGB", original_size, "red").tobytes(),
                        )
                self.assertTrue(
                    all(
                        not fills[cell.get("borderFillIDRef")] for row in rows[1::2] for cell in row
                    )
                )

    def test_blank_template_contains_only_generic_title_and_no_photos(self):
        with ZipFile(TEMPLATE) as archive:
            self.assertFalse(any(name.startswith("BinData/") for name in archive.namelist()))
            self.assertNotIn("Preview/PrvImage.png", archive.namelist())
            section = ET.fromstring(archive.read(SECTION))
            self.assertEqual([t.text for t in section.iter(q(HP, "t")) if t.text], ["사진대지"])
            package = ET.fromstring(archive.read(PACKAGE))
            self.assertEqual(list(package.iter(q(OPF, "meta"))), [])
