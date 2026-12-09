"""Find measurable attachment-size candidates without stretching an image batch."""

from dataclasses import dataclass
from pathlib import Path

from bakuri.application.control import Cancelled
from bakuri.domain.formats import IMAGES
from user_messages import friendly_error
from .images import compress_image_ratio
from .pdf import compress_pdf
from .profiles import SkipCompression


@dataclass(frozen=True)
class Candidate:
    path: Path
    suffix: str
    size: int
    detail: str


def size_label(size):
    return f"{size / 1_000_000:.2f} MB" if size >= 1_000_000 else f"{size / 1_000:.1f} KB"


def discard(candidates, sources):
    for index, candidate in candidates.items():
        if candidate.path != sources[index]:
            candidate.path.unlink(missing_ok=True)


def image_candidates(
    sources, indexes, rows, folder, limit, protect, strip, intensive, control, tick
):
    # The first fit uses the highest tested common scale. Every image is
    # measured at that scale, including ones already below the byte limit.
    ratios = [1.0] if protect else [value / 10 for value in range(10, 0 if intensive else 4, -1)]
    best, best_score = {}, None
    excluded = set()
    stage = folder / "image"
    stage.mkdir()
    for attempt, ratio in enumerate(ratios):
        trial = {}
        for offset, index in enumerate(indexes):
            control.check()
            if index in excluded:
                continue
            tick((attempt + offset / len(indexes)) / len(ratios))
            source = sources[index]
            before = rows[index]["before"]
            if ratio == 1 and before <= limit:
                trial[index] = Candidate(source, source.suffix, before, "")
                continue
            try:
                candidate, suffix, detail = compress_image_ratio(
                    source,
                    stage,
                    ratio,
                    protect,
                    strip,
                    control.check,
                    lambda _: None,
                    target_bytes=limit,
                    intensive=intensive,
                )
                size = candidate.stat().st_size
                if ratio == 1 and size >= before:
                    trial[index] = Candidate(source, source.suffix, before, detail)
                    continue
                retained = folder / f"image-{attempt}-{index}"
                candidate.replace(retained)
                trial[index] = Candidate(retained, suffix, size, detail)
            except Cancelled:
                raise
            except Exception as error:
                excluded.add(index)
                rows[index].update(
                    status="건너뜀" if isinstance(error, SkipCompression) else "실패",
                    detail=(
                        str(error)
                        if isinstance(error, SkipCompression)
                        else friendly_error(error, "compression")
                    ),
                )
                if index in best:
                    discard({index: best.pop(index)}, sources)
                    best_score = None
        misses = [max(0, item.size - limit) for item in trial.values()]
        score = (sum(value > 0 for value in misses), sum(misses))
        if best_score is None or score < best_score:
            discard(best, sources)
            best, best_score = trial, score
        else:
            discard(trial, sources)
        if not any(misses):
            break
    tick(1)
    return best


def pdf_candidate(source, folder, index, limit, protect, strip, intensive, control, tick):
    size = source.stat().st_size
    best = Candidate(source, ".pdf", size, "")
    if size <= limit:
        return best
    profiles = ("lossless", "quality", "size") if not protect else ("lossless",)
    if intensive and not protect:
        profiles += ("p80", "p70", "p60", "p50", "p40", "p30", "p20", "p10")
    for attempt, profile in enumerate(profiles):
        control.check()
        path = folder / f"pdf-{index}-{attempt}.pdf"
        detail = compress_pdf(
            source,
            path,
            profile,
            protect,
            strip,
            control.check,
            lambda progress: tick((attempt + progress) / len(profiles)),
        )
        size = path.stat().st_size
        if size < best.size:
            if best.path != source:
                best.path.unlink()
            best = Candidate(path, ".pdf", size, detail)
        else:
            path.unlink()
        if best.size <= limit:
            break
    return best


def publish_candidate(source, row, candidate, limit, control, *, fits):
    row["detail"] = candidate.detail
    if not fits:
        row.update(
            status="목표 미달",
            candidate_size=candidate.size if candidate.path != source else None,
            detail=f"목표 {size_label(limit)} · 현재 가능한 용량 {size_label(candidate.size)}"
            + (f" · {candidate.detail}" if candidate.detail else ""),
        )
    elif candidate.path != source:
        row.update(
            output=control.publish(
                candidate.path, source.with_name(source.stem + "_용량축소" + candidate.suffix)
            ),
            after=candidate.size,
            status="저장 완료" if candidate.size <= limit else "목표 초과로 저장",
        )
    elif candidate.size <= limit:
        row.update(status="이미 목표 이하", detail=f"목표 {size_label(limit)} 이하입니다.")
    else:
        row.update(status="축소 효과 없음", detail="현재 설정에서 더 작은 결과가 없습니다.")


def collect_rows(sources, control):
    rows = []
    for source in sources:
        control.check()
        try:
            size = source.stat().st_size
        except OSError as error:
            rows.append(
                dict(
                    source=str(source),
                    before=0,
                    after=0,
                    output="",
                    status="실패",
                    detail=friendly_error(error, "compression"),
                )
            )
        else:
            rows.append(
                dict(source=str(source), before=size, after=size, output="", status="", detail="")
            )
    return rows


def compress_to_limit(sources, folder, limit, protect, strip, control, intensive, accept_oversize):
    rows = collect_rows(sources, control)
    images = [
        i
        for i, path in enumerate(sources)
        if not rows[i]["status"] and path.suffix.lower() in IMAGES
    ]
    image_budget = len(images) / len(sources)
    budget = 95
    cursor = 0
    try:
        if images:
            candidates = image_candidates(
                sources,
                images,
                rows,
                folder,
                limit,
                protect,
                strip,
                intensive,
                control,
                lambda part: control.update(
                    budget * image_budget * part, "이미지 공통 축소율 확인"
                ),
            )
            fits = accept_oversize or all(item.size <= limit for item in candidates.values())
            for index, candidate in candidates.items():
                control.check()
                try:
                    publish_candidate(
                        sources[index], rows[index], candidate, limit, control, fits=fits
                    )
                except OSError as error:
                    rows[index].update(status="실패", detail=friendly_error(error, "compression"))
            cursor = len(images)

        for index, source in enumerate(sources):
            control.check()
            if index in images or rows[index]["status"]:
                continue
            row = rows[index]
            try:
                if source.suffix.lower() != ".pdf":
                    raise SkipCompression("목표 용량은 이미지와 PDF에 적용됩니다.")
                candidate = pdf_candidate(
                    source,
                    folder,
                    index,
                    limit,
                    protect,
                    strip,
                    intensive,
                    control,
                    lambda part: control.update(
                        budget * (cursor + part) / len(sources), source.name
                    ),
                )
                publish_candidate(
                    source,
                    row,
                    candidate,
                    limit,
                    control,
                    fits=accept_oversize or candidate.size <= limit,
                )
            except Cancelled:
                raise
            except SkipCompression as error:
                row.update(status="건너뜀", detail=str(error))
            except Exception as error:
                row.update(status="실패", detail=friendly_error(error, "compression"))
            cursor += 1
    finally:
        control.rows.extend(row for row in rows if row["status"])
