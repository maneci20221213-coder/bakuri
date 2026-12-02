"""Reduce embedded HWPX raster images to their largest displayed size."""

from collections import Counter, defaultdict
from io import BytesIO
import math
from pathlib import PurePosixPath
from shutil import copyfileobj
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

from pdf_pages import HP, OPF, q
from .images import encoded, encode_source_jpeg
from .profiles import SkipCompression

HC = "http://www.hancom.co.kr/hwpml/2011/core"
HH = "http://www.hancom.co.kr/hwpml/2011/head"
MANIFEST = "Contents/content.hpf"
DISPLAY_DPI = 150
HWP_UNITS_PER_INCH = 7200
# Hancom expresses native image coordinates at 96 DPI.
HWP_UNITS_PER_PIXEL = 75
IMAGE_FORMATS = {".jpeg": "JPEG", ".jpg": "JPEG", ".png": "PNG"}


def dimensions(node):
    if node is None:
        return None
    width, height = (node.get(key, "") for key in ("width", "height"))
    if width.isdecimal() and height.isdecimal() and int(width) and int(height):
        return int(width), int(height)
    return None


def picture_geometry(picture):
    """Recognize the full-image coordinate system used by ordinary pictures."""
    current = dimensions(picture.find(q(HP, "curSz")))
    original = dimensions(picture.find(q(HP, "orgSz")))
    rect = picture.find(q(HP, "imgRect"))
    clip = picture.find(q(HP, "imgClip"))
    native = picture.find(q(HP, "imgDim"))
    matrices = picture.findall(f"{q(HP, 'renderingInfo')}/{q(HC, 'scaMatrix')}")
    rotation = picture.find(q(HP, "rotationInfo"))
    flip = picture.find(q(HP, "flip"))
    if (
        not current
        or not original
        or rect is None
        or clip is None
        or native is None
        or len(matrices) != 1
        or picture.get("groupLevel", "0") != "0"
        or (rotation is not None and rotation.get("angle", "0") != "0")
        or (
            flip is not None
            and any(flip.get(axis, "0") != "0" for axis in ("horizontal", "vertical"))
        )
    ):
        return None
    width, height = map(str, original)
    if (native.get("dimwidth"), native.get("dimheight")) != (width, height):
        return None
    if tuple(clip.get(key) for key in ("left", "right", "top", "bottom")) != (
        "0",
        width,
        "0",
        height,
    ):
        return None
    corners = [rect.find(q(HC, f"pt{i}")) for i in range(4)]
    expected = [("0", "0"), (width, "0"), (width, height), ("0", height)]
    if any(
        node is None or (node.get("x"), node.get("y")) != xy for node, xy in zip(corners, expected)
    ):
        return None
    matrix = matrices[0]
    try:
        factors = tuple(float(matrix.get(key, "0")) for key in ("e1", "e5"))
        offsets = tuple(float(matrix.get(key, "0")) for key in ("e2", "e3", "e4", "e6"))
    except ValueError:
        return None
    if any(offsets) or not all(math.isfinite(factor) and factor > 0 for factor in factors):
        return None
    return current, original, native, clip, corners, matrix, factors


def update_picture(picture, geometry, size):
    _, original, native, clip, corners, matrix, factors = geometry
    units = tuple(pixels * HWP_UNITS_PER_PIXEL for pixels in size)
    width, height = map(str, units)
    picture.find(q(HP, "orgSz")).attrib.update(width=width, height=height)
    native.attrib.update(dimwidth=width, dimheight=height)
    clip.attrib.update(right=width, bottom=height)
    for corner, (x, y) in zip(corners, (("0", "0"), (width, "0"), (width, height), ("0", height))):
        corner.attrib.update(x=x, y=y)
    for key, factor, before, after in zip(("e1", "e5"), factors, original, units):
        matrix.set(key, format(factor * before / after, ".15g"))


def image_usage(parts, check):
    """A shared picture can shrink only if every reference is understood."""
    cell_sizes = defaultdict(list)
    for root in parts.values():
        check()
        for node in root.iter():
            border = node.get("borderFillIDRef")
            if border:
                size = dimensions(node.find(q(HP, "cellSz"))) if node.tag == q(HP, "tc") else None
                cell_sizes[border].append(size)

    uses = defaultdict(list)
    for name, root in parts.items():
        check()
        parents = {child: node for node in root.iter() for child in node}
        for node, parent in parents.items():
            ref = node.get("binaryItemIDRef")
            if not ref:
                continue
            if parent.tag == q(HP, "pic") and node.tag in {q(HC, "img"), q(HP, "img")}:
                geometry = picture_geometry(parent)
                uses[ref].append((geometry[0], name, parent, geometry) if geometry else None)
                continue
            if (
                node.tag == q(HC, "img")
                and parent.tag == q(HC, "imgBrush")
                and parent.get("mode") == "TOTAL"
            ):
                brush = parents.get(parent)
                border = parents.get(brush)
                if (
                    brush is not None
                    and brush.tag == q(HC, "fillBrush")
                    and border is not None
                    and border.tag == q(HH, "borderFill")
                ):
                    sizes = cell_sizes[border.get("id")]
                    if sizes and all(sizes):
                        uses[ref].extend((size, None, None, None) for size in sizes)
                        continue
            uses[ref].append(None)
    return uses


def reduced_image(data, image_format, uses, strip):
    try:
        with Image.open(BytesIO(data)) as original:
            if (
                original.format != image_format
                or getattr(original, "n_frames", 1) != 1
                or original.getexif().get(274, 1) != 1
                or original.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "CMYK"}
                # Pillow does not copy these PNG color declarations when saving.
                or (
                    image_format == "PNG" and set(original.info) & {"gamma", "srgb", "chromaticity"}
                )
            ):
                return None
            scale = (
                DISPLAY_DPI
                / HWP_UNITS_PER_INCH
                * max(
                    max(width / original.width, height / original.height)
                    for (width, height), *_ in uses
                )
            )
            if scale >= 1:
                return None
            size = tuple(max(1, math.ceil(pixels * scale)) for pixels in original.size)
            if size == original.size:
                return None
            image = original
            if image.mode == "P" or "transparency" in image.info:
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            elif image.mode == "1":
                image = image.convert("L")
            resized = image.resize(size, Image.Resampling.LANCZOS, reducing_gap=3)
            if image_format == "JPEG" and original.quantization:
                candidate = encode_source_jpeg(resized, original, strip)
            else:
                candidate = encoded(resized, image_format, strip=strip)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return (candidate, size) if len(candidate) < len(data) else None


def compress_hwpx(source, target, profile, protect_text, strip, check, tick):
    if protect_text or profile == "lossless":
        raise SkipCompression(
            "이미지 해상도를 유지하는 설정이 적용되어 한글 문서를 건너뛰었습니다."
        )

    with ZipFile(source) as archive:
        members = archive.infolist()
        names = {entry.filename for entry in members}
        if any(entry.flag_bits & 1 for entry in members) or any(
            name.lower().startswith("meta-inf/") and "signature" in name.lower() for name in names
        ):
            raise SkipCompression("암호 또는 전자서명이 있는 한글 문서를 건너뛰었습니다.")
        if MANIFEST not in names or len(members) != len(names):
            raise ValueError("한글 문서의 파일 구조를 확인할 수 없습니다.")
        parts = {}
        for member in members:
            check()
            name = member.filename
            if name.endswith(".xml") and not name.startswith("BinData/"):
                root = ET.fromstring(
                    archive.read(member),
                    parser=ET.XMLParser(
                        target=ET.TreeBuilder(insert_comments=True, insert_pis=True)
                    ),
                )
                if any(
                    node.tag == "{http://www.w3.org/2000/09/xmldsig#}Signature"
                    or node.tag
                    == "{urn:oasis:names:tc:opendocument:xmlns:manifest:1.0}encryption-data"
                    for node in root.iter()
                ):
                    raise SkipCompression("암호 또는 전자서명이 있는 한글 문서를 건너뛰었습니다.")
                parts[name] = root
        uses = image_usage(parts, check)
        package = ET.fromstring(archive.read(MANIFEST))
        manifest = package.find(q(OPF, "manifest"))
        if manifest is None:
            manifest = package.find(q(OPF.rstrip("/"), "manifest"))
        if manifest is None:
            raise ValueError("한글 문서의 이미지 목록을 확인할 수 없습니다.")
        hrefs = Counter(item.get("href") for item in manifest)
        ids = Counter(item.get("id") for item in manifest)

        changed_parts = set()
        replacements = {}
        for index, item in enumerate(manifest):
            check()
            tick(0.15 + 0.55 * (index + 1) / len(manifest))
            image_id, name = item.get("id"), item.get("href", "")
            usages = uses.get(image_id)
            image_format = IMAGE_FORMATS.get(PurePosixPath(name).suffix.lower())
            if (
                not name.startswith("BinData/")
                or name not in names
                or not image_format
                or hrefs[name] != 1
                or ids[image_id] != 1
                or not usages
                or None in usages
            ):
                continue
            candidate = reduced_image(archive.read(name), image_format, usages, strip)
            if not candidate or len(candidate[0]) >= archive.getinfo(name).compress_size:
                continue
            replacements[name], size = candidate
            item.attrib.pop("hashkey", None)  # The optional original payload hash is now stale.
            for _, part, picture, geometry in usages:
                if picture is not None:
                    update_picture(picture, geometry, size)
                    changed_parts.add(part)
        count = len(replacements)
        if not count:
            raise SkipCompression("표시 크기에 맞춰 줄일 수 있는 JPEG·PNG 사진이 없습니다.")
        replacements[MANIFEST] = ET.tostring(package, encoding="utf-8", xml_declaration=True)
        for name in changed_parts:
            replacements[name] = ET.tostring(parts[name], encoding="utf-8", xml_declaration=True)

        with ZipFile(target, "w", allowZip64=True) as result:
            result.comment = archive.comment
            for index, member in enumerate(members):
                check()
                if member.filename in replacements:
                    result.writestr(member, replacements[member.filename])
                else:
                    with archive.open(member) as original, result.open(member, "w") as output:
                        copyfileobj(original, output)
                tick(0.7 + 0.29 * (index + 1) / len(members))
    return f"문서에 표시된 크기 기준 {DISPLAY_DPI}dpi · 사진 {count}개 축소"
