"""Build an editable HWPX photo sheet with the bundled blank A4 table."""

from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from pdf_pages import HH, HP, OPF, q

HC = "http://www.hancom.co.kr/hwpml/2011/core"
TEMPLATE = Path(__file__).resolve().parents[2] / "assets" / "photo-sheet.hwpx"
SECTION = "Contents/section0.xml"
HEADER = "Contents/header.xml"
PACKAGE = "Contents/content.hpf"


def insert_picture(cell, image_id, pixels, number):
    paragraph = cell.find(f"{q(HP, 'subList')}/{q(HP, 'p')}")
    paragraph.set("paraPrIDRef", "20")  # The template's centered paragraph style.
    dimensions = cell.find(q(HP, "cellSz"))
    # Leave room for the cell margins and the inline picture's text line.
    scale = min(
        (int(dimensions.get("width")) - 1140) / pixels[0],
        (int(dimensions.get("height")) - 1750) / pixels[1],
    )
    width, height = (str(max(1, round(pixels_axis * scale))) for pixels_axis in pixels)
    run = paragraph.find(q(HP, "run"))
    picture = ET.SubElement(
        run,
        q(HP, "pic"),
        {
            "id": str(20000 + number),
            "instid": str(20000 + number),
            "zOrder": str(number),
            "numberingType": "PICTURE",
            "textWrap": "TOP_AND_BOTTOM",
            "textFlow": "BOTH_SIDES",
            "lock": "0",
            "dropcapstyle": "None",
            "href": "",
            "groupLevel": "0",
            "reverse": "0",
        },
    )
    ET.SubElement(picture, q(HP, "offset"), x="0", y="0")
    for name in ("orgSz", "curSz"):
        ET.SubElement(picture, q(HP, name), width=width, height=height)
    ET.SubElement(picture, q(HP, "flip"), horizontal="0", vertical="0")
    ET.SubElement(
        picture,
        q(HP, "rotationInfo"),
        angle="0",
        rotateimage="0",
        centerX=str(int(width) // 2),
        centerY=str(int(height) // 2),
    )
    transforms = ET.SubElement(picture, q(HP, "renderingInfo"))
    for name in ("transMatrix", "scaMatrix", "rotMatrix"):
        ET.SubElement(transforms, q(HC, name), e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
    ET.SubElement(
        picture,
        q(HC, "img"),
        binaryItemIDRef=image_id,
        bright="0",
        contrast="0",
        effect="REAL_PIC",
        alpha="0",
    )
    rect = ET.SubElement(picture, q(HP, "imgRect"))
    for corner, (x, y) in enumerate((("0", "0"), (width, "0"), (width, height), ("0", height))):
        ET.SubElement(rect, q(HC, f"pt{corner}"), x=x, y=y)
    ET.SubElement(picture, q(HP, "imgClip"), left="0", right=width, top="0", bottom=height)
    margins = dict(left="0", right="0", top="0", bottom="0")
    ET.SubElement(picture, q(HP, "inMargin"), margins)
    ET.SubElement(picture, q(HP, "imgDim"), dimwidth=width, dimheight=height)
    ET.SubElement(picture, q(HP, "effects"))
    ET.SubElement(
        picture,
        q(HP, "sz"),
        width=width,
        height=height,
        widthRelTo="ABSOLUTE",
        heightRelTo="ABSOLUTE",
        protect="0",
    )
    ET.SubElement(
        picture,
        q(HP, "pos"),
        treatAsChar="1",
        affectLSpacing="0",
        flowWithText="1",
        allowOverlap="0",
        holdAnchorAndSO="0",
        vertRelTo="PARA",
        horzRelTo="PARA",
        vertAlign="TOP",
        horzAlign="LEFT",
        vertOffset="0",
        horzOffset="0",
    )
    ET.SubElement(picture, q(HP, "outMargin"), margins)


def background_picture(cell, fills, image_id, number):
    fill = deepcopy(next(fill for fill in fills if fill.get("id") == cell.get("borderFillIDRef")))
    fill_id = str(100 + number)
    fill.set("id", fill_id)
    brush = fill.find(q(HC, "fillBrush"))
    if brush is None:
        brush = ET.SubElement(fill, q(HC, "fillBrush"))
    image_brush = ET.SubElement(brush, q(HC, "imgBrush"), mode="TOTAL")
    ET.SubElement(
        image_brush,
        q(HC, "img"),
        binaryItemIDRef=image_id,
        bright="0",
        contrast="0",
        effect="REAL_PIC",
        alpha="0",
    )
    fills.append(fill)
    cell.set("borderFillIDRef", fill_id)


def fitted_background(cell, image, width, height):
    """Fit a cell-shaped canvas around the image without resampling its pixels."""
    dimensions = cell.find(q(HP, "cellSz"))
    cell_w, cell_h = int(dimensions.get("width")), int(dimensions.get("height"))
    canvas_w = max(width, round(height * cell_w / cell_h))
    canvas_h = max(height, round(width * cell_h / cell_w))
    if (canvas_w, canvas_h) == (width, height):
        return image
    target = image.with_name(f"{image.stem}-background.png")
    with Image.open(image) as source:
        mode = "RGBA" if source.has_transparency_data else "RGB"
        canvas = Image.new(
            mode, (canvas_w, canvas_h), (255, 255, 255, 0) if mode == "RGBA" else "white"
        )
        canvas.paste(source.convert(mode), ((canvas_w - width) // 2, (canvas_h - height) // 2))
        canvas.save(target, "PNG")
    return target


def write_photo_sheet(path, entries, columns, placement, check, advance):
    if not entries:
        raise ValueError("사진대지에 넣을 이미지가 없습니다.")
    capacity = columns * columns
    with ZipFile(TEMPLATE) as template, ZipFile(path, "w", ZIP_DEFLATED) as output:
        section = ET.fromstring(template.read(SECTION))
        title_template, table_template = list(section)
        section.remove(title_template)
        section.remove(table_template)
        package = ET.fromstring(template.read(PACKAGE))
        manifest = package.find(q(OPF, "manifest"))
        header = ET.fromstring(template.read(HEADER))
        fills = header.find(f".//{q(HH, 'borderFills')}")
        for file in template.infolist():
            if file.filename not in {SECTION, PACKAGE, HEADER}:
                output.writestr(file, template.read(file))

        for start in range(0, len(entries), capacity):
            check()
            page_entries = entries[start : start + capacity]
            rows_used = (len(page_entries) + columns - 1) // columns
            title = deepcopy(title_template)
            if start:
                title.set("pageBreak", "1")
                # Section and column settings only belong at the start of the document.
                title.remove(title.find(q(HP, "run")))
            section.append(title)
            body = deepcopy(table_template)
            section.append(body)
            table = body.find(f".//{q(HP, 'tbl')}")
            table.set("id", str(10000 + start))
            table.set("colCnt", str(columns))
            table.set("rowCnt", str(rows_used * 2))
            rows = table.findall(q(HP, "tr"))
            for row in rows[rows_used * 2 :]:
                table.remove(row)
            height = 0
            for row in rows[: rows_used * 2]:
                cell = row.find(q(HP, "tc"))
                size = cell.find(q(HP, "cellSz"))
                height += int(size.get("height"))
                if columns == 2:
                    left, remainder = divmod(int(size.get("width")), 2)
                    size.set("width", str(left))
                    right = deepcopy(cell)
                    right.find(q(HP, "cellAddr")).set("colAddr", "1")
                    right.find(q(HP, "cellSz")).set("width", str(left + remainder))
                    row.append(right)
            table.find(q(HP, "sz")).set("height", str(height))
            cells = [cell for row in rows[: rows_used * 2 : 2] for cell in row.findall(q(HP, "tc"))]
            for offset, (image, width, height) in enumerate(page_entries):
                check()
                cell = cells[offset]
                number = start + offset + 1
                image_id = f"image{number}"
                if placement == "background":
                    image = fitted_background(cell, image, width, height)
                suffix = image.suffix
                href = f"BinData/{image_id}{suffix}"
                media_type = "image/jpeg" if suffix == ".jpeg" else "image/png"
                ET.SubElement(
                    manifest,
                    q(OPF, "item"),
                    id=image_id,
                    href=href,
                    **{"media-type": media_type, "isEmbeded": "1"},
                )
                output.write(image, href)
                if placement == "background":
                    background_picture(cell, fills, image_id, number)
                else:
                    insert_picture(cell, image_id, (width, height), number)
                advance(number / len(entries))

        check()
        fills.set("itemCnt", str(len(fills)))
        output.writestr(HEADER, ET.tostring(header, encoding="utf-8", xml_declaration=True))
        output.writestr(SECTION, ET.tostring(section, encoding="utf-8", xml_declaration=True))
        output.writestr(PACKAGE, ET.tostring(package, encoding="utf-8", xml_declaration=True))
