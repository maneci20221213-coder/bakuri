"""Read settings once on the UI thread; pass immutable options to workers."""

from typing import Protocol
from bakuri.domain.models import CompressionOptions, ConversionOptions, OutputLocation
from bakuri.domain.formats import HWPX_IMAGE_MODES
from bakuri.compression.profiles import RATIO_PROFILES


class SettingsStore(Protocol):
    def value(self, key, defaultValue=None, **kwargs): ...


def output_location(settings: SettingsStore) -> OutputLocation:
    mode = settings.value("output_mode", "smart")
    folder = settings.value("output_folder", "")
    return OutputLocation(
        mode if mode in {"smart", "source", "subfolder", "custom"} else "smart", folder
    )


def hwpx_image_mode(settings: SettingsStore):
    mode = settings.value("image_mode", "background")
    return mode if mode in HWPX_IMAGE_MODES else "background"


def conversion_options(
    settings: SettingsStore, orientation="auto", *, image_mode=None
) -> ConversionOptions:
    dpi = settings.value("dpi", 150, type=int)
    if dpi not in {96, 150, 200, 300}:
        dpi = 150
    location = output_location(settings)
    return ConversionOptions(
        dpi,
        hwpx_image_mode(settings) if image_mode is None else image_mode,
        orientation,
        location.mode,
        location.folder,
    )


def compression_options(settings: SettingsStore) -> CompressionOptions:
    profile = settings.value("compress_profile", "p80")
    target = settings.value("compress_target_bytes", 5_000_000, type=int)
    return CompressionOptions(
        profile if profile in RATIO_PROFILES else "p80",
        settings.value("compress_protect", False, type=bool),
        settings.value("compress_strip", False, type=bool),
        target if settings.value("compress_mode") == "target" and target > 0 else None,
    )
