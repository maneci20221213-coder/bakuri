"""HWPX compression changes embedded pixels and keeps document geometry."""

from io import BytesIO
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

from bakuri.application.control import JobControl
from bakuri.compression.hwpx import HC, HH, HP, q
from bakuri.compression.service import compress
from bakuri.conversion.service import convert


class HwpxCompressionTests(unittest.TestCase):
    def test_shared_picture_uses_largest_size_and_preserves_page_geometry(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            large, extra, small = (folder / f"{name}.png" for name in ("large", "extra", "small"))
            noisy = Image.effect_noise((1600, 1000), 75).convert("RGBA")
            noisy.putalpha(165)
            noisy.save(large)
            noisy.save(extra)
            Image.new("RGBA", (70, 50), (10, 30, 60, 165)).save(small)
            generated = Path(
                convert([large, extra, small], "hwpx", merge=True, image_mode="photo_sheet_2")[0]
            )
            with ZipFile(generated) as document:
                contents = {item.filename: document.read(item) for item in document.infolist()}
            section = ET.fromstring(contents["Contents/section0.xml"])
            pictures = list(section.iter(q(HP, "pic")))
            pictures[1].find(q(HC, "img")).set("binaryItemIDRef", "image1")
            # The smaller occurrence also uses the first image.
            for tag in ("curSz", "sz"):
                pictures[0].find(q(HP, tag)).attrib.update(width="9000", height="5625")
            contents["Contents/section0.xml"] = ET.tostring(section)
            source = folder / "report.hwpx"
            with ZipFile(source, "w") as document:
                for name, data in contents.items():
                    document.writestr(name, data)
            before = source.read_bytes()
            (output,) = compress([source])
            self.assertEqual(Path(output).name, "report_용량축소.hwpx")
            self.assertLess(Path(output).stat().st_size, len(before))
            self.assertEqual(source.read_bytes(), before)

            with ZipFile(output) as document:
                self.assertIsNone(document.testzip())
                self.assertEqual(set(document.namelist()), set(contents))
                largest = pictures[1].find(q(HP, "curSz"))
                expected = math.ceil(int(largest.get("width")) / 48)
                with Image.open(BytesIO(document.read("BinData/image1.png"))) as image:
                    self.assertGreaterEqual(image.width, expected)
                    self.assertLess(image.width, expected + 2)
                    self.assertEqual(image.getchannel("A").getextrema(), (165, 165))
                for key in (
                    "Contents/header.xml",
                    "Preview/PrvText.txt",
                    "BinData/image2.png",
                    "BinData/image3.png",
                ):
                    self.assertEqual(document.read(key), contents[key])
                new_section = ET.fromstring(document.read("Contents/section0.xml"))
                for old, new in zip(pictures, new_section.iter(q(HP, "pic")), strict=True):
                    for tag in ("curSz", "sz", "pos"):
                        self.assertEqual(old.find(q(HP, tag)).attrib, new.find(q(HP, tag)).attrib)
                first = next(new_section.iter(q(HP, "pic")))
                native = first.find(q(HP, "orgSz"))
                matrix = first.find(f"{q(HP,'renderingInfo')}/{q(HC,'scaMatrix')}")
                self.assertAlmostEqual(
                    int(native.get("width")) * float(matrix.get("e1")),
                    int(pictures[0].find(q(HP, "orgSz")).get("width")),
                )

    def test_table_background_and_protected_document(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            raster = folder / "photo.jpg"
            Image.effect_noise((1800, 1200), 65).save(raster, quality=92)
            source = Path(convert([raster], "hwpx", image_mode="photo_sheet_1")[0])
            header_path, section_path = "Contents/header.xml", "Contents/section0.xml"
            with ZipFile(source) as document:
                parts = {item.filename: document.read(item) for item in document.infolist()}
            header = ET.fromstring(parts[header_path])
            section = ET.fromstring(parts[section_path])
            cell = next(section.iter(q(HP, "tc")))
            borders = next(header.iter(q(HH, "borderFills")))
            border = ET.SubElement(borders, q(HH, "borderFill"), id="99")
            brush = ET.SubElement(
                ET.SubElement(border, q(HC, "fillBrush")), q(HC, "imgBrush"), mode="TOTAL"
            )
            ET.SubElement(brush, q(HC, "img"), binaryItemIDRef="image1")
            cell.set("borderFillIDRef", "99")
            run = next(cell.iter(q(HP, "run")))
            run.remove(run.find(q(HP, "pic")))
            parts.update({header_path: ET.tostring(header), section_path: ET.tostring(section)})
            with ZipFile(source, "w") as document:
                for name, data in parts.items():
                    document.writestr(name, data)

            (output,) = compress([source])
            with ZipFile(output) as document:
                for key in (section_path, header_path):
                    self.assertEqual(document.read(key), parts[key])
                with Image.open(BytesIO(document.read("BinData/image1.jpeg"))) as image:
                    self.assertLess(image.width, 1800)
                    self.assertEqual(image.format, "JPEG")

            control = JobControl()
            self.assertEqual(compress([source], protect_text=True, control=control), [])
            self.assertEqual(control.rows[0]["status"], "건너뜀")

            with ZipFile(source, "a") as document:
                document.writestr("META-INF/documentsignatures.xml", "<signed/>")
            control = JobControl()
            self.assertEqual(compress([source], control=control), [])
            self.assertIn("전자서명", control.rows[0]["detail"])
