import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from renai.models.schemas import ProcessingConfig
from renai.processors.book import BookProcessor
from renai.processors.text_extractor import FallbackMode, TextExtractor


@pytest.mark.asyncio
async def test_sufficient_text_threshold_at_boundary():
    """Test text exactly at min_sufficient_text (strict > check) triggers fallback."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "test.pdf"
        test_file.write_bytes(b"fake pdf content A")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR fallback text")
        mock_llm_engine = MagicMock()
        mock_llm_engine.model_name = "test"

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="1234567890")  # exactly 10
            mock_get_extractor.return_value = mock_extractor

            extractor = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=10,
            )

            result = await extractor.extract(test_file, fallback=FallbackMode.OCR)
            assert result == "OCR fallback text"


@pytest.mark.asyncio
async def test_sufficient_text_threshold_below_boundary():
    """Test text just below min_sufficient_text triggers OCR fallback."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "test.pdf"
        test_file.write_bytes(b"fake pdf content B")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR fallback text")
        mock_llm_engine = MagicMock()
        mock_llm_engine.model_name = "test"

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            extractor = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=100,
            )

            result = await extractor.extract(test_file, fallback=FallbackMode.OCR)
            assert result == "OCR fallback text"


@pytest.mark.asyncio
async def test_sufficient_text_threshold_above_boundary():
    """Test text just above min_sufficient_text is accepted without fallback."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "test.pdf"
        test_file.write_bytes(b"fake pdf content C")

        mock_ocr_engine = MagicMock()
        mock_llm_engine = MagicMock()
        mock_llm_engine.model_name = "test"

        text_content = "12345678901"  # 11 chars > threshold of 10

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value=text_content)
            mock_get_extractor.return_value = mock_extractor

            with patch("renai.cache.manager.read_text_cache", return_value=None):
                with patch("renai.cache.manager.write_text_cache"):
                    extractor = TextExtractor(
                        ocr_engine=mock_ocr_engine,
                        extractor_name="pymupdf",
                        text_extraction="regular",
                        min_sufficient_text=10,
                    )

                    result = await extractor.extract(test_file, fallback=FallbackMode.OCR)
                    assert result == text_content
                    mock_ocr_engine.extract_text.assert_not_called()


@pytest.mark.asyncio
async def test_ocr_skip_functionality():
    """
    Test that files requiring scan are moved to Needs_Scan folder
     zaman skip_ocr_files is enabled.
    """

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="")
        mock_llm_engine = MagicMock()
        mock_llm_engine.model_name = "test"

        test_file = tmp_path / "test.pdf"
        test_file.write_bytes(b"fake pdf content 1")

        with patch("renai.utils.sys.platform", "linux"):
            metadata_patch = "renai.processors.text_extractor.get_extractor"
            with patch(metadata_patch) as mock_get_extractor:
                mock_mu_instance = MagicMock()
                # Internal one is usually sync or mocked as such
                mock_mu_instance.extract_text = MagicMock(return_value="")
                mock_mu_instance.name = "pymupdf"
                mock_get_extractor.return_value = mock_mu_instance

                processor = BookProcessor(
                    mock_ocr_engine, ProcessingConfig(skip_ocr_checks=True), mock_llm_engine
                )
                # Need to use the async version of folder setup if applicable
                await processor.setup_move_folders(tmp_path)

                result = await processor.text_extractor.extract(
                    test_file, fallback=FallbackMode.MOVE_TO_FOLDER
                )

            needs_ocr_dir = tmp_path / "Needs_Scan"
            assert needs_ocr_dir.exists()
            assert result == ""


@pytest.mark.asyncio
async def test_ocr_skip_disabled():
    """Test that OCR is attempted when skip_ocr_files is disabled"""

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        mock_ocr_engine = MagicMock()
        mock_llm_engine = MagicMock()
        mock_llm_engine.model_name = "test"

        test_file = tmp_path / "test.pdf"
        test_file.write_bytes(b"fake pdf content 2")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_mu_instance = MagicMock()
            mock_mu_instance.extract_text = MagicMock(return_value="")  # Insufficient
            mock_mu_instance.name = "pymupdf"
            mock_get_extractor.return_value = mock_mu_instance

            processor = BookProcessor(mock_ocr_engine, ProcessingConfig(), mock_llm_engine)
            # OCR skip is disabled by default (config skip_ocr_checks=False)
            await processor.setup_move_folders(tmp_path)

            mock_ocr_engine.extract_text = AsyncMock(return_value="OCR extracted text")

            result = await processor.text_extractor.extract(test_file, fallback=FallbackMode.OCR)

        assert result == "OCR extracted text"


@pytest.mark.asyncio
async def test_move_fallback_moves_insufficient_file_to_needs_scan():
    """Test that --fallback-mode move actually moves insufficient files to Needs_Scan."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "scan_me.pdf"
        test_file.write_bytes(b"fake pdf content")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR text")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            with (
                patch("renai.processors.text_extractor.read_text_cache", return_value=None),
                patch("renai.processors.text_extractor.write_text_cache"),
            ):
                extractor = TextExtractor(
                    ocr_engine=mock_ocr_engine,
                    extractor_name="pymupdf",
                    text_extraction="regular",
                    min_sufficient_text=100,
                )
                extractor.setup_move_folders(tmp_path)

                result = await extractor.extract(test_file, fallback=FallbackMode.MOVE_TO_FOLDER)

        assert result == ""
        assert not test_file.exists()
        assert (tmp_path / "Needs_Scan" / "scan_me.pdf").exists()
        # The move fallback must not OCR the file
        mock_ocr_engine.extract_text.assert_not_called()


@pytest.mark.asyncio
async def test_skip_scan_files_moves_insufficient_file_without_ocr():
    """Test that skip_needs_ocr quarantines insufficient files instead of OCR-falling back."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "skipped.pdf"
        test_file.write_bytes(b"fake pdf content")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR text")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            with (
                patch("renai.processors.text_extractor.read_text_cache", return_value=None),
                patch("renai.processors.text_extractor.write_text_cache"),
            ):
                extractor = TextExtractor(
                    ocr_engine=mock_ocr_engine,
                    extractor_name="pymupdf",
                    text_extraction="regular",
                    min_sufficient_text=100,
                )
                extractor.setup_move_folders(tmp_path, skip_ocr_checks=True)

                result = await extractor.extract(test_file, fallback=FallbackMode.OCR)

        assert result == ""
        mock_ocr_engine.extract_text.assert_not_called()
        assert not test_file.exists()
        assert (tmp_path / "Needs_Scan" / "skipped.pdf").exists()


@pytest.mark.asyncio
async def test_move_scan_failures_moves_files_when_ocr_fails():
    """Test that --move-scan-failures quarantines files where OCR also fails."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "broken.pdf"
        test_file.write_bytes(b"fake pdf content")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="")  # OCR yields nothing

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            with (
                patch("renai.processors.text_extractor.read_text_cache", return_value=None),
                patch("renai.processors.text_extractor.write_text_cache"),
            ):
                extractor = TextExtractor(
                    ocr_engine=mock_ocr_engine,
                    extractor_name="pymupdf",
                    text_extraction="regular",
                    min_sufficient_text=100,
                )
                extractor.setup_move_folders(tmp_path, move_scan_failures=True)

                result = await extractor.extract(test_file, fallback=FallbackMode.OCR)

        assert result == ""
        assert not test_file.exists()
        assert (tmp_path / "Scan_Failures" / "broken.pdf").exists()


def test_setup_move_folders_assigns_quarantine_flags_unconditionally(tmp_path):
    """Re-running setup with flags off clears them — no one-way latch (#360).

    The text-cache key reads these flags, so a stale ``True`` would both
    quarantine against config and key rows under the wrong fingerprint.
    """
    extractor = TextExtractor(ocr_engine=MagicMock())

    extractor.setup_move_folders(tmp_path, skip_ocr_checks=True, move_scan_failures=True)
    assert extractor.skip_scan_files is True
    assert extractor.move_scan_failures is True
    assert extractor.quarantine.needs_scan_dir is not None
    assert extractor.quarantine.scan_failures_dir is not None

    extractor.setup_move_folders(tmp_path, skip_ocr_checks=False, move_scan_failures=False)
    assert extractor.skip_scan_files is False
    assert extractor.move_scan_failures is False
    assert extractor.quarantine.needs_scan_dir is None
    assert extractor.quarantine.scan_failures_dir is None


@pytest.mark.asyncio
async def test_move_fallback_recreates_quarantine_dir_after_toggle_off_reset():
    """MOVE fallback still quarantines after toggle-off cleared the dir pointers.

    ``setup_move_folders`` assigns the flags unconditionally, so re-setup
    with the flags off clears ``needs_scan_dir``/``scan_failures_dir``. The
    MOVE fallback does not depend on those pointers: ``_quarantine_dir_path``
    lazily recreates the ``Needs_Scan`` dir under ``fallback_base_dir`` on
    the next quarantine.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "scan_me.pdf"
        test_file.write_bytes(b"fake pdf content")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR text")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            with (
                patch("renai.processors.text_extractor.read_text_cache", return_value=None),
                patch("renai.processors.text_extractor.write_text_cache"),
            ):
                extractor = TextExtractor(
                    ocr_engine=mock_ocr_engine,
                    extractor_name="pymupdf",
                    text_extraction="regular",
                    min_sufficient_text=100,
                )
                extractor.setup_move_folders(
                    tmp_path, skip_ocr_checks=True, move_scan_failures=True
                )
                assert extractor.quarantine.needs_scan_dir is not None

                extractor.setup_move_folders(
                    tmp_path, skip_ocr_checks=False, move_scan_failures=False
                )
                assert extractor.skip_scan_files is False
                assert extractor.move_scan_failures is False
                assert extractor.quarantine.needs_scan_dir is None
                assert extractor.quarantine.scan_failures_dir is None
                # Remove the on-disk dir so recreation is observable, not reuse.
                (tmp_path / "Needs_Scan").rmdir()

                result = await extractor.extract(test_file, fallback=FallbackMode.MOVE_TO_FOLDER)

        assert result == ""
        assert not test_file.exists()
        assert (tmp_path / "Needs_Scan" / "scan_me.pdf").exists()
        assert extractor.quarantine.needs_scan_dir == tmp_path / "Needs_Scan"
        mock_ocr_engine.extract_text.assert_not_called()


@pytest.mark.asyncio
async def test_cached_ocr_text_not_served_when_skip_scan_files_enabled():
    """End-to-end #360: OCR text cached with skip off must miss when skip is on.

    Uses the real text cache (isolated per-test by conftest): the first run
    caches OCR text under ``skip_scan_files=False``; the second run with
    ``skip_scan_files=True`` must not serve it and must quarantine instead.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        test_file = tmp_path / "scan_me.pdf"
        test_file.write_bytes(b"fake pdf content for cache quarantine test")

        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR recovered text")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            first = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=100,
            )
            first.setup_move_folders(tmp_path, skip_ocr_checks=False)
            first_result = await first.extract(test_file, fallback=FallbackMode.OCR)
            assert first_result == "OCR recovered text"
            assert test_file.exists()

            second = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=100,
            )
            second.setup_move_folders(tmp_path, skip_ocr_checks=True)
            second_result = await second.extract(test_file, fallback=FallbackMode.OCR)

        assert second_result == ""
        assert not test_file.exists()
        assert (tmp_path / "Needs_Scan" / "scan_me.pdf").exists()


@pytest.mark.asyncio
async def test_cached_text_not_served_when_move_scan_failures_enabled():
    """End-to-end #375: text cached with move_scan_failures off must miss when on.

    Mirrors the skip_scan_files analogue above on the one path where cached
    text would bypass quarantining: ``FallbackMode.NONE`` with a non-PDF
    file, whose fallback quarantines to ``Scan_Failures`` when the flag is
    on. Uses the real text cache; dropping ``move_scan_failures`` from the
    fingerprint payload or the key kwargs makes run 2 serve the cached
    ``"short"`` text instead of quarantining.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        test_file = tmp_path / "notes.txt"
        test_file.write_text("short", encoding="utf-8")  # <= min_sufficient_text=100

        # Same mock instance both runs: its fingerprint inputs must be stable,
        # or the runs would miss the cache regardless of the flag.
        mock_ocr_engine = MagicMock()
        mock_ocr_engine.extract_text = AsyncMock(return_value="OCR recovered text")

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_get_extractor.return_value = mock_extractor

            first = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=100,
            )
            first.setup_move_folders(tmp_path, move_scan_failures=False)
            first_result = await first.extract(test_file, fallback=FallbackMode.NONE)
            assert first_result == "short"
            assert test_file.exists()

            second = TextExtractor(
                ocr_engine=mock_ocr_engine,
                extractor_name="pymupdf",
                text_extraction="regular",
                min_sufficient_text=100,
            )
            second.setup_move_folders(tmp_path, move_scan_failures=True)
            second_result = await second.extract(test_file, fallback=FallbackMode.NONE)

        assert second_result == ""
        assert not test_file.exists()
        assert (tmp_path / "Scan_Failures" / "notes.txt").exists()
        mock_ocr_engine.extract_text.assert_not_called()


@pytest.mark.asyncio
async def test_dry_run_move_fallback_does_not_touch_filesystem():
    """Test that dry-run only logs the move-fallback and never moves files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        test_file = tmp_path / "keepme.pdf"
        test_file.write_bytes(b"fake pdf content")

        mock_ocr_engine = MagicMock()

        with patch("renai.processors.text_extractor.get_extractor") as mock_get_extractor:
            mock_extractor = MagicMock()
            mock_extractor.name = "pymupdf"
            mock_extractor.extract_text = MagicMock(return_value="short")
            mock_get_extractor.return_value = mock_extractor

            with (
                patch("renai.processors.text_extractor.read_text_cache", return_value=None),
                patch("renai.processors.text_extractor.write_text_cache"),
            ):
                extractor = TextExtractor(
                    ocr_engine=mock_ocr_engine,
                    extractor_name="pymupdf",
                    text_extraction="regular",
                    min_sufficient_text=100,
                )
                extractor.setup_move_folders(tmp_path, skip_ocr_checks=True, dry_run=True)

                result = await extractor.extract(
                    test_file, fallback=FallbackMode.MOVE_TO_FOLDER, dry_run=True
                )

        assert result == ""
        # Dry run must not move the file nor even create the quarantine folder
        assert test_file.exists()
        assert not (tmp_path / "Needs_Scan").exists()
