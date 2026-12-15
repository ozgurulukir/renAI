"""Characterization tests for the document-fallback decision path.

Pins the outcomes of the ``FallbackMode`` remap in
``BookProcessor._extract_document_metadata`` (``processors/book.py``) at the
real seam — ``BookProcessor.process_file`` with a real ``TextExtractor`` — so
the safety-critical combination the mapping exists to protect can no longer
regress silently:

- ``VISION`` + ``skip_ocr_checks=True``: the pre-vision quarantine must never
  fire and the file must survive on its original path for the visual pass
  (the invariant ``test_file_processor.py`` previously documented in a
  docstring without enforcing).
- ``NONE`` is remapped to ``OCR`` on the document path: OCR really runs, no
  quarantine, no truncation (``benchmark_extract`` deliberately passes
  ``NONE`` straight through — out of scope here).
- ``MOVE`` quarantines insufficient files without OCR-ing them.
- ``OCR`` + ``skip_ocr_checks=True`` quarantines instead of OCR-ing.

What reaches the extractor per mode is already pinned by
``tests/test_file_processor.py::TestBookProcessor``; these tests pin the
quarantine/survival *outcomes* through the document pipeline.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from renai.models import ProcessingResult
from renai.models.schemas import BookMetadata, ProcessingConfig
from renai.processors.book import BookProcessor

INSUFFICIENT = "short"
SUFFICIENT_OCR = "OCR extracted text"


def _make_processor(config_kwargs):
    """Engines + BookProcessor with a real TextExtractor.

    Must be called inside the ``renai.processors.text_extractor.get_extractor``
    patch so the extractor backend is captured at construction time.
    """
    mock_ocr = MagicMock()
    mock_ocr.extract_text = AsyncMock(return_value=SUFFICIENT_OCR)
    mock_llm = MagicMock()
    mock_llm.model_name = "test-model"
    mock_llm.get_book_metadata = AsyncMock(return_value=None)
    processor = BookProcessor(mock_ocr, ProcessingConfig(**config_kwargs), mock_llm)
    return mock_ocr, mock_llm, processor


def _insufficient_backend(mock_get_extractor):
    mock_backend = MagicMock()
    mock_backend.name = "pymupdf"
    mock_backend.extract_text = MagicMock(return_value=INSUFFICIENT)
    mock_get_extractor.return_value = mock_backend


def _attach_vision(processor, mock_llm, metadata):
    """Replace the visual processor with a mock and arm vision availability."""
    processor.visual_processor = MagicMock()
    processor.visual_processor.llm_engine = mock_llm
    processor.visual_processor.extract_metadata_from_pdf = AsyncMock(return_value=metadata)
    return processor.visual_processor.extract_metadata_from_pdf


@pytest.mark.asyncio
async def test_vision_with_skip_ocr_checks_never_quarantines_and_path_survives(tmp_path):
    """VISION + skip_ocr_checks: no pre-vision quarantine, original path intact.

    The exact combination the VISION pass-through at
    ``_extract_document_metadata`` exists to protect: a skip-armed quarantine
    must not move the file before the visual fallback reads it.
    """
    test_file = tmp_path / "scan.pdf"
    test_file.write_bytes(b"fake pdf content")
    mock_metadata = BookMetadata(title="Vision Book", category="Article", language="en")
    vision_calls: list = []

    with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
        _insufficient_backend(mock_get_extractor)
        mock_ocr, mock_llm, processor = _make_processor(
            {"fallback_mode": "vision", "skip_ocr_checks": True}
        )

        async def record_and_return(file_path, **kwargs):
            # Record, don't assert: book.py wraps the visual pass in a broad
            # except, so an AssertionError here would be swallowed.
            vision_calls.append((file_path, test_file.exists()))
            return mock_metadata

        extract_metadata = _attach_vision(processor, mock_llm, mock_metadata)
        extract_metadata.side_effect = record_and_return
        processor.file_organizer.organize_file = AsyncMock(
            return_value=ProcessingResult(
                success=True,
                file_path=test_file,
                name=test_file.name,
                original_name=test_file.name,
            )
        )
        await processor.setup_move_folders(tmp_path)

        with (
            patch("renai.processors.book.get_file_hash", return_value="hash"),
            patch("renai.cache.middleware.read_metadata_cache", return_value=(None, None)),
            patch("renai.processors.text_extractor.read_text_cache", return_value=None),
            patch("renai.processors.text_extractor.write_text_cache"),
        ):
            result = await processor.process_file(test_file)

    # Quarantine never fired; OCR never ran; the visual pass got the file
    # on its original path; the vision outcome is flagged to the organizer.
    assert mock_ocr.extract_text.await_count == 0
    assert not (tmp_path / "Needs_Scan" / test_file.name).exists()
    assert vision_calls == [(test_file, True)]
    extract_metadata.assert_awaited_once()
    assert result.success is True
    assert processor.file_organizer.organize_file.await_args.kwargs["is_vision_doc"] is True


@pytest.mark.asyncio
async def test_none_fallback_is_remapped_to_real_ocr_on_document_path(tmp_path):
    """NONE on the document pipeline: OCR runs, no quarantine, no truncation."""
    test_file = tmp_path / "book.pdf"
    test_file.write_bytes(b"fake pdf content")

    with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
        _insufficient_backend(mock_get_extractor)
        mock_ocr, mock_llm, processor = _make_processor({"fallback_mode": "none"})
        # Arm the quarantine machinery so the "no quarantine" assertions below
        # bind: the remap must route NONE to OCR, not to a Needs_Scan move.
        await processor.setup_move_folders(tmp_path)

        with (
            patch("renai.processors.book.get_file_hash", return_value="hash"),
            patch("renai.cache.middleware.read_metadata_cache", return_value=(None, None)),
            patch("renai.processors.text_extractor.read_text_cache", return_value=None),
            patch("renai.processors.text_extractor.write_text_cache"),
        ):
            await processor.process_file(test_file)

    # The NONE->OCR remap produced a real OCR fallback attempt (not a
    # truncate and not a quarantine), and the OCR text fed the LLM call.
    mock_ocr.extract_text.assert_awaited_once()
    assert not (tmp_path / "Needs_Scan").exists()
    assert test_file.exists()
    mock_llm.get_book_metadata.assert_awaited_once()
    assert mock_llm.get_book_metadata.await_args.args[0] == SUFFICIENT_OCR


@pytest.mark.asyncio
async def test_move_fallback_quarantines_through_document_pipeline(tmp_path):
    """MOVE on the document pipeline: file lands in Needs_Scan without OCR."""
    test_file = tmp_path / "scan_me.pdf"
    test_file.write_bytes(b"fake pdf content")

    with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
        _insufficient_backend(mock_get_extractor)
        mock_ocr, mock_llm, processor = _make_processor({"fallback_mode": "move"})
        await processor.setup_move_folders(tmp_path)

        with (
            patch("renai.processors.book.get_file_hash", return_value="hash"),
            patch("renai.cache.middleware.read_metadata_cache", return_value=(None, None)),
            patch("renai.processors.text_extractor.read_text_cache", return_value=None),
            patch("renai.processors.text_extractor.write_text_cache"),
        ):
            result = await processor.process_file(test_file)

    assert not test_file.exists()
    assert (tmp_path / "Needs_Scan" / "scan_me.pdf").exists()
    mock_ocr.extract_text.assert_not_called()
    mock_llm.get_book_metadata.assert_not_called()
    assert result.success is False


@pytest.mark.asyncio
async def test_ocr_fallback_with_skip_ocr_checks_quarantines_instead(tmp_path):
    """OCR + skip_ocr_checks: quarantine wins over the OCR fallback."""
    test_file = tmp_path / "skipped.pdf"
    test_file.write_bytes(b"fake pdf content")

    # fallback_mode stays NONE: the remap yields OCR, and the armed
    # skip_ocr_checks then converts that OCR fallback into a quarantine.
    with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
        _insufficient_backend(mock_get_extractor)
        mock_ocr, mock_llm, processor = _make_processor({"skip_ocr_checks": True})
        await processor.setup_move_folders(tmp_path)

        with (
            patch("renai.processors.book.get_file_hash", return_value="hash"),
            patch("renai.cache.middleware.read_metadata_cache", return_value=(None, None)),
            patch("renai.processors.text_extractor.read_text_cache", return_value=None),
            patch("renai.processors.text_extractor.write_text_cache"),
        ):
            result = await processor.process_file(test_file)

    assert not test_file.exists()
    assert (tmp_path / "Needs_Scan" / "skipped.pdf").exists()
    mock_ocr.extract_text.assert_not_called()
    mock_llm.get_book_metadata.assert_not_called()
    assert result.success is False
