from pathlib import Path, PureWindowsPath
import unicodedata


def common_file_stem(files):
    names = [unicodedata.normalize("NFC", p.stem) for p in files]
    low, high = 1, min(map(len, names))
    common = set()
    while low <= high:
        length = (low + high) // 2
        candidates = {names[0][i : i + length] for i in range(len(names[0]) - length + 1)}
        for name in names[1:]:
            candidates.intersection_update(
                name[i : i + length] for i in range(len(name) - length + 1)
            )
            if not candidates:
                break
        if candidates:
            common = candidates
            low = length + 1
        else:
            high = length - 1
    trim = " _-.,()[]{}·"
    candidates = [n.strip(trim) for n in common]
    candidates = [n for n in candidates if sum(c.isalnum() for c in n) >= 2]
    if candidates:
        shared = min(candidates, key=lambda n: (-len(n), names[0].find(n), n))
        return shared[:180].rstrip(trim)
    return ""


def output_folder_stem(files):
    first = unicodedata.normalize("NFC", files[0].stem)
    common = common_file_stem(files) if len(files) > 1 else ""
    # Keep space for collision suffixes in the Windows filename length limit.
    stem = (common or first).encode("utf-16-le")[:360].decode("utf-16-le", errors="ignore")
    stem = stem.rstrip(" .") or "문서"
    return f"_{stem}" if PureWindowsPath(stem).is_reserved() else stem


def merged_path(files, extension, *, source_folders=None):
    files = [Path(p) for p in files]
    if len(files) == 1:
        return files[0].with_suffix("." + extension)
    stem = common_file_stem(files)
    if not stem:
        folder = files[0].resolve().parent
        folder = (source_folders or {}).get(folder, folder)
        stem = folder.name[:180].rstrip(" .") or "문서"
    return files[0].with_name(f"{stem}_통합본.{extension}")
