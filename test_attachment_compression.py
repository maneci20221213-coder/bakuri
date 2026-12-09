import io
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz
from PIL import Image
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtWidgets import QApplication
from bakuri.application.control import JobControl
from bakuri.compression.service import compress
from bakuri.ui.main_window import Window
from work_ui import CompressionDialog


def noisy_png(path, size):
    Image.frombytes("RGB", size, Random(117).randbytes(size[0] * size[1] * 3)).save(path)


class TargetCompressionTests(unittest.TestCase):
    def test_one_resize_factor_including_an_image_already_under_the_limit(self):
        with TemporaryDirectory() as folder:
            large, small = (Path(folder) / name for name in ("large.png", "small.png"))
            noisy_png(large, (400, 300))
            noisy_png(small, (200, 150))
            limit = 130_000
            self.assertLess(small.stat().st_size, limit)
            control = JobControl()
            outputs = compress([large, small], target_bytes=limit, control=control)
            self.assertEqual(len(outputs), 2, control.rows)
            self.assertTrue(all(Path(path).stat().st_size <= limit for path in outputs))
            with Image.open(outputs[0]) as first, Image.open(outputs[1]) as second:
                self.assertLess(first.width, 400)
                self.assertEqual(first.size, tuple(dimension * 2 for dimension in second.size))

    def test_over_limit_results_are_held_together_until_confirmed(self):
        with TemporaryDirectory() as folder:
            large, small = (Path(folder) / name for name in ("large.png", "small.png"))
            noisy_png(large, (400, 300))
            Image.new("RGBA", (200, 150), (20, 50, 80, 140)).save(small)
            limit = 600
            control = JobControl()
            self.assertEqual(compress([large, small], target_bytes=limit, control=control), [])
            self.assertEqual([row["status"] for row in control.rows], ["목표 미달", "목표 미달"])
            saved = compress([large, small], target_bytes=limit, accept_oversize=True)
            with Image.open(saved[0]) as first, Image.open(saved[1]) as second:
                self.assertEqual(first.size, tuple(dimension * 2 for dimension in second.size))
                self.assertEqual(second.getchannel("A").getextrema(), (140, 140))

    def test_searchable_pdf_target_keeps_text_and_vectors(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.pdf"
            image = io.BytesIO()
            raw = Image.effect_noise((600, 440), 65).convert("RGB")
            raw.save(image, "PNG")
            with fitz.open() as document:
                page = document.new_page()
                page.insert_text((40, 30), "Searchable title")
                page.draw_rect(fitz.Rect(40, 40, 250, 72))
                page.insert_image(fitz.Rect(40, 85, 210, 210), stream=image.getvalue())
                document.save(source)
            original = source.read_bytes()
            limit = 125_000
            control = JobControl()
            outputs = compress([source], target_bytes=limit, control=control)
            self.assertEqual(len(outputs), 1, control.rows)
            self.assertLessEqual(Path(outputs[0]).stat().st_size, limit)
            self.assertEqual(source.read_bytes(), original)
            with fitz.open(outputs[0]) as document:
                self.assertIn("Searchable title", document[0].get_text())
                self.assertEqual(document[0].get_drawings()[0]["rect"], fitz.Rect(40, 40, 250, 72))


class TargetCompressionUiTests(unittest.TestCase):
    def test_main_and_quick_popup_pass_the_selected_target_to_the_queue(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder:
            window = Window()
            try:
                window.settings = QSettings(str(Path(folder) / "ui.ini"), QSettings.IniFormat)
                window.compression_profile.setCurrentIndex(
                    window.compression_profile.findData("target")
                )
                window.fmt.setCurrentText("용량 축소")

                def select_target(dialog):
                    self.assertEqual(dialog.mode.currentData(), "target")
                    self.assertTrue(dialog.form.isRowVisible(dialog.preset))
                    dialog.preset.setCurrentIndex(dialog.preset.count() - 1)
                    dialog.target.setValue(4.25)
                    dialog.save()
                    return dialog.result()

                paths = [str(Path(folder) / "report.pdf")]
                with (
                    patch.object(window, "begin_job") as queued,
                    patch.object(CompressionDialog, "exec", select_target),
                ):
                    window.start_compression(paths)
                    window.start_compression(paths, QPoint(400, 300))
                    self.assertEqual(queued.call_count, 2)
                    for call in queued.call_args_list:
                        self.assertEqual(call.args[0].options.target_bytes, 4_250_000)
            finally:
                window.tray.hide()
                window.deleteLater()
                app.processEvents()
