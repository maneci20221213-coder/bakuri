import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import unittest,tempfile
from pathlib import Path
from PIL import Image
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from app import Files,Window,SettingsDialog,QuickPopup
app=QApplication.instance() or QApplication([])
class UiTests(unittest.TestCase):
 def test_check_and_sort(self):
  with tempfile.TemporaryDirectory() as d:
   paths=[]
   for name in ['사진10.png','사진2.png','사진1.png']:
    p=Path(d)/name; Image.new('RGB',(3,3)).save(p); paths.append(str(p))
   files=Files(); files.add_paths(paths); files.item(0).setCheckState(0,Qt.Unchecked)
   files.sort_names()
   self.assertEqual([files.item(i).text(2) for i in range(3)],['사진1.png','사진2.png','사진10.png'])
   self.assertEqual(len(files.checked_paths()),2)
   self.assertEqual(files.item(2).checkState(0),Qt.Unchecked)
   files.check_all(Qt.Unchecked); self.assertEqual(files.checked_paths(),[])
 def test_settings_and_tray(self):
  w=Window(); dialog=SettingsDialog(w)
  self.assertTrue(dialog.key.isReadOnly())
  self.assertIn('설정',[a.text() for a in w.tray.contextMenu().actions()])
  self.assertIn(__import__('version').VERSION,w.windowTitle());self.assertNotIn('시험',w.windowTitle())
  w.tray.hide(); w.deleteLater()
 def test_quick_conversion_settings_group_and_reset(self):
  from PySide6.QtCore import QSettings
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as folder,patch('settings_ui.DEVELOPMENT',True):
   w=Window(); w.settings=QSettings(str(Path(folder)/'config.ini'),QSettings.IniFormat)
   try:
    w.settings.setValue('quick_menu/.png/pdf','pdf_split')
    w.settings.setValue('quick_menu/word/png','pdf_split')
    w.settings.setValue('hotkey','F8')
    dialog=SettingsDialog(w)
    labels=[dialog.profile.itemText(i) for i in range(dialog.profile.count())]
    self.assertEqual(labels,['PDF','이미지','한글 문서','Word','Excel','PPT','CAD 도면','기타 / 혼합'])
    dialog.profile.setCurrentIndex(dialog.profile.findData('word'))
    self.assertEqual(dialog.direction_boxes['png'].currentData(),'pdf_split')
    dialog.reset_quick_menu()
    self.assertEqual(dialog.direction_boxes['png'].currentData(),'')
    self.assertTrue(w.settings.contains('quick_menu/word/png'))
    dialog.save()
    self.assertFalse(any(key.startswith('quick_menu/') for key in w.settings.allKeys()))
    self.assertEqual(w.settings.value('hotkey'),'F8')
   finally:
    w.tray.hide();w.deleteLater()

class PopupTests(unittest.TestCase):
 def test_direction_and_enter(self):
  from PySide6.QtTest import QTest
  popup=QuickPopup(); selected=[]; popup.chosen.connect(selected.append)
  popup.present(['sample.pdf']); app.processEvents()
  QTest.keyClick(popup.buttons['pdf'],Qt.Key_Right)
  QTest.keyClick(popup.buttons['jpeg'],Qt.Key_Return)
  self.assertEqual(selected,['hwpx']); self.assertFalse(popup.isVisible())
 def test_profile_customization_changes_button_actions_and_disables_unsupported(self):
  from unittest.mock import Mock
  settings=Mock()
  configured={'quick_menu/image/pdf':'jpeg','quick_menu/image/png':'pdf_split'}
  settings.value.side_effect=lambda key,default: configured.get(key,default)
  popup=QuickPopup(animate=False,settings=settings); selected=[]
  popup.chosen.connect(selected.append)
  popup.present(['test.png'])
  self.assertEqual(popup.buttons['pdf'].accessibleName(),'JPEG 변환')
  self.assertFalse(popup.buttons['png'].isEnabled())
  popup.pick('png');self.assertEqual(selected,[])
  popup.pick('pdf');self.assertEqual(selected,['jpeg'])
  configured['quick_menu/.png/pdf']='png'
  popup.present(['test.png'])
  self.assertEqual(popup.buttons['pdf'].accessibleName(),'JPEG 변환')
  popup.hide()
  popup.present(['test.dxf'])
  self.assertEqual(popup.buttons['pdf'].accessibleName(),'PDF 변환')
  popup.hide()
 def test_all_incompatible_buttons_stay_disabled(self):
  from unittest.mock import Mock
  from bakuri.domain.quick_actions import DIRECTIONS
  settings=Mock()
  settings.value.return_value='pdf_split'
  popup=QuickPopup(animate=False,settings=settings); selected=[]
  popup.chosen.connect(selected.append)
  self.addCleanup(popup.hide)
  popup.present(['drawing.dxf'])
  self.assertTrue(all(not popup.buttons[key].isEnabled() for key in DIRECTIONS))
  popup.handle_key(Qt.Key_Tab);popup.handle_key(Qt.Key_Return)
  self.assertEqual(selected,[])
 def test_escape(self):
  from PySide6.QtTest import QTest
  popup=QuickPopup(); popup.present(['sample.pdf']); app.processEvents()
  QTest.keyClick(popup.buttons['pdf'],Qt.Key_Escape)
  self.assertFalse(popup.isVisible())

class RecentUiTests(unittest.TestCase):
 def test_delete_keeps_original(self):
  from PySide6.QtTest import QTest
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'original.png'; Image.new('RGB',(30,20)).save(p)
   files=Files(); files.add_paths([str(p),str(p)])
   self.assertEqual(files.count(),1)
   files.item(0).setSelected(True); QTest.keyClick(files,Qt.Key_Delete)
   self.assertEqual(files.count(),0); self.assertTrue(p.exists())
 def test_popup_transparency_and_hidden_timer(self):
  popup=QuickPopup(); self.assertTrue(popup.testAttribute(Qt.WA_TranslucentBackground))
  popup.present(['file.pdf']); self.assertTrue(popup.monitor.isActive())
  popup.hide(); self.assertFalse(popup.monitor.isActive())
 def test_completion_link(self):
  w=Window(); w.settings.setValue('notify',False); w.finished(['/tmp/a.pdf','/tmp/other/b.pdf'])
  self.assertIn('href=',w.status.text()); self.assertEqual(w.output_folders,[str(Path('/tmp')),str(Path('/tmp/other'))])
  w.tray.hide(); w.deleteLater()

class LatestPopupTests(unittest.TestCase):
 def test_blank_click_closes_without_conversion(self):
  from unittest.mock import patch
  import types,sys
  popup=QuickPopup();chosen=[];popup.chosen.connect(chosen.append);popup.present(['a.pdf']);app.processEvents()
  point=popup.mapToGlobal(__import__('PySide6.QtCore',fromlist=['QPoint']).QPoint(1,1))
  # Qt's offscreen backend does not provide a real Win32 HWND. Supply the
  # native coordinate boundary while exercising the actual blank-hit logic.
  native=types.SimpleNamespace(ScreenToClient=lambda hwnd,p:(1,1),GetClientRect=lambda hwnd:(0,0,popup.width(),popup.height()))
  with patch.dict(sys.modules,{'win32gui':native}): popup.clicked_at((point.x(),point.y()))
  self.assertFalse(popup.isVisible());self.assertEqual(chosen,[])
 def test_button_click_still_converts(self):
  from PySide6.QtTest import QTest
  popup=QuickPopup();chosen=[];popup.chosen.connect(chosen.append);popup.present(['a.pdf']);app.processEvents()
  QTest.mouseClick(popup.buttons['pdf'],Qt.LeftButton);self.assertEqual(chosen,['pdf_split'])
 def test_escape_without_focus(self):
  from unittest.mock import patch
  import types,sys
  popup=QuickPopup();popup.present(['a.pdf'],123,0)
  with patch.dict(sys.modules,{'windows':types.SimpleNamespace(source_active=lambda *a:True,escape_pressed=lambda:True)}),patch.object(sys,'platform','win32'):
   popup.check_source()
  self.assertFalse(popup.isVisible())
 def test_xlsx_quick_button_and_header(self):
  popup=QuickPopup();popup.present(['a.xls']);self.assertTrue(popup.buttons['xlsx'].isVisible());self.assertFalse(popup.buttons['hwpx'].isVisible());popup.hide()
  files=Files();files.show();app.processEvents();files.place_master()
  self.assertGreater(files.selection_caption.x(),files.master.geometry().right());self.assertEqual(files.selection_caption.text(),'선택');files.hide()

class SaveModeTests(unittest.TestCase):
 def test_pdf_merge_resets_for_other_formats(self):
  w=Window();w.merge.click();self.assertTrue(w.merge.isChecked())
  w.fmt.setCurrentText('XLSX');self.assertFalse(w.merge.isEnabled());self.assertFalse(w.merge.isChecked());self.assertTrue(w.individual.isChecked())
  w.fmt.setCurrentText('PDF');self.assertTrue(w.merge.isEnabled());self.assertTrue(w.individual.isChecked())
  w.tray.hide();w.deleteLater()

class Popup080Tests(unittest.TestCase):
 def test_center_button_matrix(self):
  popup=QuickPopup()
  cases=[(['a.xlsx'],None),(['a.xls','b.xlsx'],None),(['a.xls','b.csv'],'xlsx'),(['a.hwp'],'hwpx'),(['a.HWP','b.hwp'],'hwpx'),(['a.hwpx'],'compress'),(['a.odt'],None),(['a.hwp','b.hwpx'],None),(['a.bmp','b.webp'],'compress'),(['a.pdf'],'compress')]
  for paths,center in cases:
   popup.present(paths)
   self.assertEqual(popup.buttons['xlsx'].isVisible(),center=='xlsx',paths)
   self.assertEqual(popup.buttons['hwpx'].isVisible(),center=='hwpx',paths)
   self.assertEqual(popup.buttons['compress'].isVisible(),center=='compress',paths)
   popup.hide()
 def test_native_navigation_without_focus_and_border(self):
  popup=QuickPopup();selected=[];popup.chosen.connect(selected.append)
  for iteration in range(60):
   popup.present(['a.xls']);popup.clearFocus()
   for vk,key in [(0x25,'png'),(0x27,'xlsx'),(0x27,'jpeg'),(0x25,'xlsx'),(0x26,'pdf'),(0x28,'xlsx'),(0x28,'more'),(0x26,'xlsx'),(0x26,'pdf'),(0x27,'jpeg')]:
    popup.native_key(vk);self.assertEqual(popup.current,key)
    self.assertEqual([k for k,b in popup.buttons.items() if b.property('selected')],[key])
   popup.native_key(0x0D);self.assertEqual(selected[-1],'png');self.assertFalse(popup.isVisible())
  popup.present(['a.hwp']);popup.native_key(0x09);popup.native_key(0x09)
  self.assertEqual(popup.current,'hwpx');popup.native_key(0x20);self.assertEqual(selected[-1],'hwpx')
 def test_hwpx_merge_requires_only_images(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d);image=d/'a.bmp';Image.new('RGB',(20,20)).save(image)
   w=Window();w.files.add_paths([str(image)]);w.fmt.setCurrentText('HWPX');self.assertTrue(w.merge.isEnabled())
   w.merge.click();self.assertTrue(w.merge.isChecked())
   document=d/'a.hwp';document.write_bytes(b'hwp');w.files.add_paths([str(document)]);self.assertFalse(w.merge.isEnabled());self.assertTrue(w.individual.isChecked())
   w.tray.hide();w.deleteLater()
 def test_image_setting_roundtrip(self):
  w=Window();previous=w.settings.value('image_mode','background');w.settings.setValue('image_mode','background')
  dialog=SettingsDialog(w);self.assertEqual(dialog.image_mode.currentData(),'background')
  dialog.image_mode.setCurrentIndex(1);dialog.save();self.assertEqual(w.settings.value('image_mode'),'inline')
  self.assertEqual(SettingsDialog(w).image_mode.currentData(),'inline');w.settings.setValue('image_mode',previous);w.tray.hide();w.deleteLater()


class SpatialNavigationTests(unittest.TestCase):
 def test_center_traversal_and_edges(self):
  popup=QuickPopup()
  for file,center in [('a.hwp','hwpx'),('a.xls','xlsx'),('a.png','compress')]:
   popup.present([file]);popup.native_key(0x25)
   self.assertEqual(popup.current,'png')
   popup.native_key(0x25);self.assertEqual(popup.current,'png')
   popup.native_key(0x27);self.assertEqual(popup.current,center)
   popup.native_key(0x27);self.assertEqual(popup.current,'jpeg')
   popup.native_key(0x27);self.assertEqual(popup.current,'jpeg')
   popup.native_key(0x25);self.assertEqual(popup.current,center)
   popup.native_key(0x25);self.assertEqual(popup.current,'png')
   popup.select('pdf');popup.native_key(0x26);self.assertEqual(popup.current,'pdf')
   popup.native_key(0x28);self.assertEqual(popup.current,center)
   popup.native_key(0x28);self.assertEqual(popup.current,'more')
   popup.native_key(0x28);self.assertEqual(popup.current,'more')
   popup.native_key(0x26);self.assertEqual(popup.current,center)
   popup.native_key(0x26);self.assertEqual(popup.current,'pdf');popup.hide()
 def test_no_center_skips_empty_position(self):
  popup=QuickPopup()
  for file in ['a.xlsx','a.odt']:
   popup.present([file]);popup.native_key(0x25);popup.native_key(0x27);self.assertEqual(popup.current,'jpeg')
   popup.native_key(0x25);self.assertEqual(popup.current,'png')
   popup.select('pdf');popup.native_key(0x28);self.assertEqual(popup.current,'more')
   popup.native_key(0x26);self.assertEqual(popup.current,'pdf');popup.hide()

class JobUiTests(unittest.TestCase):
 def test_jpeg_label_and_image_pdf_compression_center(self):
  w=Window();self.assertIn('JPEG',[w.fmt.itemText(i) for i in range(w.fmt.count())]);self.assertNotIn('JPG',[w.fmt.itemText(i) for i in range(w.fmt.count())]);w.tray.hide();w.deleteLater()
  popup=QuickPopup();self.assertEqual(popup.buttons['jpeg'].accessibleName(),'JPEG')
  for paths in [['a.jpg'],['a.pdf'],['a.hwpx'],['a.png','b.pdf','c.hwpx']]:
   popup.present(paths);self.assertTrue(popup.buttons['compress'].isVisible());self.assertFalse(popup.buttons['hwpx'].isVisible());popup.select('png');popup.native_key(0x27);self.assertEqual(popup.current,'compress');popup.hide()
 def test_progress_anchor_stop_button_and_cancel_reset(self):
  import threading,time
  from PySide6.QtCore import QPoint
  from PySide6.QtTest import QTest
  from jobs import Cancelled
  for stop_from_tray in [True,False]:
   w=Window();w.settings.setValue('notify',False);entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
   def operation(control):
    control.update(37,'test measured units');entered.set();release.wait(30);control.check()
   center=QPoint(400,300);w.begin_job(operation,'convert',center);self.assertTrue(entered.wait(1));app.processEvents()
   self.assertEqual(w.run.text(),'대기열에 추가');self.assertTrue(w.run.isEnabled());self.assertIn('37%',w.tray.toolTip());self.assertTrue(w.tray_stop_action.isEnabled())
   if stop_from_tray:w.tray_stop_action.trigger()
   else:QTest.mouseClick(w.stop_job,Qt.LeftButton)
   self.assertTrue(w.control.cancelled.is_set());self.assertEqual(w.stop_job.text(),'중지 요청 중');self.assertTrue(w.busy);self.assertTrue(w.run.isEnabled());self.assertFalse(w.stop_job.isEnabled());self.assertFalse(w.tray_stop_action.isEnabled())
   w.update_progress(60,'late queued progress');self.assertIn('중지 요청 중',w.status.text())
   release.set();deadline=time.monotonic()+2
   while w.busy and time.monotonic()<deadline:QTest.qWait(10)
   self.assertFalse(w.busy);self.assertIn('작업 중지',w.status.text());self.assertTrue(w.run.isEnabled());self.assertEqual(w.run.text(),'변환 시작  →');w.tray.hide();w.deleteLater()
 def test_main_compression_mode_and_results(self):
  w=Window();w.settings.setValue('notify',False);w.fmt.setCurrentText('용량 축소');self.assertEqual(w.run.text(),'용량 축소 시작');self.assertFalse(w.merge.isEnabled());self.assertFalse(w.compression_profile.isHidden())
  row=dict(source='/tmp/a.jpeg',output='/tmp/a_용량축소.jpeg',before=2_000_000,after=900_000,status='저장 완료',detail='1MB 목표 달성')
  w.finished(dict(paths=[row['output']],rows=[row],kind='compress',outcome='done',error=''))
  self.assertIn('상세 결과',w.status.text());self.assertIn('저장 폴더',w.status.text());self.assertEqual(w.compression_rows,[row]);w.tray.hide();w.deleteLater()
 def test_quick_conversion_passes_original_popup_center(self):
  from unittest.mock import patch
  w=Window();w.quick_paths=['/tmp/a.pdf'];w.popup.present(w.quick_paths);center=w.popup.geometry().center()
  with patch.object(w,'start_conversion') as start:
   w.quick_selected('jpeg');self.assertEqual(start.call_args.args,(['/tmp/a.pdf'],'jpeg',False,center))
  w.popup.hide();w.tray.hide();w.deleteLater()
 def test_quick_compression_uses_defaults_without_dialog(self):
  from unittest.mock import patch
  from PySide6.QtCore import QPoint
  w=Window()
  with patch.object(w,'begin_job') as begin:
   w.start_compression(['/tmp/a.pdf'],QPoint(400,300));self.assertEqual(begin.call_args.args[1],'compress')
  w.tray.hide();w.deleteLater()
