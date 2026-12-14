"""Conversion routing and batch orchestration; adapters own format details."""

from pathlib import Path
import tempfile
from PIL import Image
import fitz
from image_inputs import frames, white_rgb, save_png
from bakuri.domain.formats import (
    IMAGES,
    HANCOM,
    CAD,
    HWPX_PICTURE_INPUTS,
    PHOTO_SHEET_COLUMNS,
    SUPPORTED,
    can_convert,
    can_merge,
    combines_photo_sheet,
)
from bakuri.domain.models import InputFile, OutputLocation, SheetsRequest
from bakuri.application.control import JobControl
from merged_names import merged_path
from .office import OfficeSession
from .pdf import to_pdf


def convert(
    files,
    fmt,
    merge=False,
    progress=lambda s: None,
    dpi=150,
    image_mode="background",
    control=None,
    *,
    orientation="auto",
    image_placement="inline",
    output_mode="source",
    output_folder="",
    source_folders=None,
):
    files = [Path(p).resolve() for p in files]
    fmt = fmt.lower()
    fmt = "jpeg" if fmt == "jpg" else fmt
    control = control or JobControl()
    results = []
    if not files:
        raise ValueError("파일을 추가해 주세요.")
    if fmt not in {"png", "jpeg", "pdf", "hwpx", "xlsx", "docx", "pptx"}:
        raise ValueError("지원하지 않는 출력 형식")
    merge = merge or combines_photo_sheet(files, fmt, image_mode)
    if merge and fmt not in {"pdf", "hwpx", "pptx", "xlsx"}:
        raise ValueError("합치기는 PDF·PPTX 또는 이미지의 HWPX 변환만 가능합니다.")
    if merge and not can_merge(files, fmt):
        raise ValueError(
            "선택한 파일은 이 방식으로 합칠 수 없습니다. 파일 형식과 개수를 확인해 주세요."
        )
    for path in files:
        control.check()
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            raise ValueError(f"지원하지 않는 파일: {path}")
        if not can_convert(path, fmt):
            raise ValueError("선택한 입력과 출력 형식의 조합을 지원하지 않습니다.")

    def message(text):
        control.check()
        progress(text)

    location = OutputLocation(
        output_mode,
        str(Path(output_folder).resolve()) if output_mode == "custom" else output_folder,
    )
    first_folder = (source_folders or {}).get(files[0].parent, files[0].parent)
    if merge and fmt == "xlsx":
        from .spreadsheets import process_sheets

        with control.save_to(location, first_folder, files):
            return process_sheets(
                SheetsRequest(tuple(InputFile(p) for p in files), merge=True), control
            )
    publish = control.publish
    photo_sheet = fmt == "hwpx" and image_mode in PHOTO_SHEET_COLUMNS
    image_options = {"image_placement": image_placement} if photo_sheet else {}
    with (
        control.save_to(location, first_folder, files),
        OfficeSession() as session,
        tempfile.TemporaryDirectory() as td,
    ):
        session.control = control
        td = Path(td)
        pdfs = []
        if merge and fmt == "pptx":
            temp = td / "merged.pptx"
            session.slides_document(files, temp, td, dpi)
            control.check()
            results.append(publish(temp, merged_path(files, "pptx", source_folders=source_folders)))
        elif merge and fmt == "hwpx":
            session.advance = lambda f, t: control.update(f * 95, t)
            temp = td / "merged.hwpx"
            destination = merged_path(files, "hwpx", source_folders=source_folders)
            if all(p.suffix.lower() in HANCOM for p in files):
                from hancom_merge import merge_documents

                merge_documents(session.hwp(), files, temp, session.check, session.advance)
            else:
                session.image_document(
                    files,
                    temp,
                    td,
                    image_mode,
                    message,
                    **image_options,
                )
                if photo_sheet:
                    destination = destination.with_name(f"사진대지({destination.stem}).hwpx")
            control.check()
            results.append(publish(temp, destination))
        else:
            weights = (
                [max(1, p.stat().st_size) for p in files]
                if all(p.suffix.lower() in CAD for p in files)
                else [1] * len(files)
            )
            total_weight = sum(weights)
            completed_weight = 0
            for index, src in enumerate(files):
                base = completed_weight * 90 / total_weight
                width = weights[index] * 90 / total_weight
                completed_weight += weights[index]

                def advance(fraction, text=""):
                    control.update(base + width * min(0.98, fraction), text or src.name)

                session.advance = advance
                advance(0)
                message(f"{index+1}/{len(files)} · {src.name}")
                temp = td / f"{index}.{fmt}"
                destination = src.with_suffix("." + fmt)
                if fmt == "pptx":
                    session.slides_document([src], temp, td, dpi)
                elif fmt == "docx" and src.suffix.lower() in IMAGES | {".pdf"}:
                    session.word_document(src, temp, td, dpi)
                elif fmt == "hwpx" and src.suffix.lower() in HWPX_PICTURE_INPUTS:
                    session.image_document(
                        [src],
                        temp,
                        td,
                        image_mode,
                        message,
                        **image_options,
                    )
                    if photo_sheet:
                        destination = src.with_name(f"사진대지({src.stem}).hwpx")
                elif fmt in {"hwpx", "xlsx", "docx"}:
                    advance(0.15)
                    session.export(src, temp, fmt.upper())
                    advance(0.9)
                elif fmt in {"png", "jpeg"} and src.suffix.lower() in IMAGES:
                    with Image.open(src) as image:
                        pages = (
                            getattr(image, "n_frames", 1)
                            if src.suffix.lower() in {".tif", ".tiff"}
                            else 1
                        )
                    for number, image in enumerate(frames(src)):
                        advance(0.1 + 0.7 * number / pages)
                        if fmt == "jpeg":
                            image = white_rgb(image)
                        if fmt == "png":
                            save_png(image, temp, src)
                        else:
                            image.save(temp, "JPEG", quality=95, optimize=True)
                        control.check()
                        name = (
                            f"{src.stem}.{fmt}" if pages == 1 else f"{src.stem}_{number+1:03}.{fmt}"
                        )
                        results.append(publish(temp, src.with_name(name)))
                        advance(0.1 + 0.8 * (number + 1) / pages)
                    continue
                else:
                    pdf = src if src.suffix.lower() == ".pdf" else td / f"{index}.pdf"
                    advance(0.05)
                    if pdf != src:
                        to_pdf(
                            src,
                            pdf,
                            session,
                            control,
                            (
                                (
                                    lambda fraction, text="": advance(
                                        fraction * (0.94 if fmt == "pdf" else 0.35), text
                                    )
                                )
                                if src.suffix.lower() in CAD
                                else advance
                            ),
                            orientation=orientation if fmt == "pdf" else "auto",
                        )
                    control.check()
                    advance(0.35)
                    if fmt == "pdf":
                        temp = pdf
                    if merge:
                        pdfs.append(pdf)
                        advance(0.98)
                        continue
                    if fmt != "pdf":
                        with fitz.open(pdf) as document:
                            if document.needs_pass:
                                raise ValueError("암호가 있는 PDF는 지원하지 않습니다.")
                            for number, page in enumerate(document):
                                advance(0.35 + 0.6 * number / len(document))
                                message(
                                    f"{index+1}/{len(files)} · {src.name} · {number+1}/{len(document)}페이지"
                                )
                                pix = page.get_pixmap(dpi=dpi, alpha=False)
                                control.check()
                                if fmt == "jpeg":
                                    pix.save(str(temp), jpg_quality=95)
                                else:
                                    pix.save(str(temp))
                                name = (
                                    f"{src.stem}.{fmt}"
                                    if len(document) == 1
                                    else f"{src.stem}_{number+1:03}.{fmt}"
                                )
                                results.append(publish(temp, src.with_name(name)))
                                advance(0.35 + 0.6 * (number + 1) / len(document))
                        continue
                advance(0.95)
                results.append(publish(temp, destination))
            if merge:
                merged = td / "merged.pdf"
                with fitz.open() as document:
                    for number, pdf in enumerate(pdfs):
                        control.update(90 + 7 * number / len(pdfs), "PDF 합치기")
                        with fitz.open(pdf) as part:
                            if part.needs_pass:
                                raise ValueError("암호가 있는 PDF는 지원하지 않습니다.")
                            control.check()
                            document.insert_pdf(part)
                            control.check()
                    control.check()
                    document.save(
                        merged, garbage=4, deflate=True, deflate_images=True, use_objstms=1
                    )
                    control.check()
                results.append(
                    publish(merged, merged_path(files, "pdf", source_folders=source_folders))
                )
        control.update(99, "저장 확인")
    control.complete()
    return results
