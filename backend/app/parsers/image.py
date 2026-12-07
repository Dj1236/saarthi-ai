"""PNG and JPEG parser (SPEC FR-PAR-4, FR-OCR-1). Runs only in the worker child.

The upload already checked the header; here pixels are decoded for the first time, so
the pixel limits are checked again after EXIF orientation is applied.
"""

from __future__ import annotations

import io
import warnings
from importlib.metadata import version as pkg_version

from PIL import Image, ImageOps, UnidentifiedImageError

from app.domain import ParsedDocument, ParsedPage, warning
from app.enums import TextSource
from app.parsers.ocr import PageOcr
from app.parsers.pdf import preview_name
from app.pipeline import JobSpec, PipelineError, Report

PREVIEW_MAX_SIDE = 2000
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG"}


class ImageParser:
    name = "image"
    version = "1"

    def supports(self, spec: JobSpec) -> bool:
        return spec.detected_mime in _FORMATS

    def parse(self, spec: JobSpec, report: Report) -> ParsedDocument:
        limits = spec.limits
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(spec.file_path, formats=[_FORMATS[spec.detected_mime]]) as raw:
                    if (
                        raw.width * raw.height > limits.max_image_pixels
                        or max(raw.size) > limits.max_image_side_px
                    ):
                        raise PipelineError("image_too_large")
                    image = ImageOps.exif_transpose(raw)
                    image.load()
            except (Image.DecompressionBombError, Image.DecompressionBombWarning):
                raise PipelineError("image_too_large") from None
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
                raise PipelineError("malformed_image") from None
        if image.mode not in ("L", "RGB"):
            image = image.convert("RGB")
        png = io.BytesIO()
        image.save(png, "PNG")

        ocr = PageOcr(spec, report)
        blocks, status, page_warnings = ocr.page(1, lambda: (png.getvalue(), 1.0, None))
        preview = image.copy()
        preview.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE))
        (spec.scratch_dir / "derived").mkdir(exist_ok=True)
        preview.save(spec.scratch_dir / "derived" / preview_name(1), "PNG")
        if not blocks:
            page_warnings.append(warning("no_text"))
        return ParsedDocument(
            source_format=_FORMATS[spec.detected_mime].lower(),
            parser=self.name,
            parser_version=f"{self.version}+pillow-{pkg_version('pillow')}",
            pages=[
                ParsedPage(
                    page_number=1,
                    width=float(image.width),
                    height=float(image.height),
                    unit="px",
                    text_source=TextSource.OCR if blocks else TextSource.NONE,
                    ocr_status=status,
                    needs_ocr=True,
                    blocks=blocks,
                    warnings=page_warnings,
                    image_ref=preview_name(1),
                )
            ],
            warnings=ocr.warnings,
        )
