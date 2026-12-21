"""Text-produced metadata rows must track text-knob freshness.

Pins for the composed version fingerprint: metadata rows produced by the text
path (``is_vision_doc=False``) are gated on the extractor's settings
fingerprint — including rows written under a ``--fallback vision`` key
namespace after text-path success — while vision/image rows consume pixels
only and stay on the bare app/prompts/schemas fingerprint.
"""

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from renai.cache.manager import (
    MetadataCacheKey,
    metadata_version_fingerprint,
    read_metadata_cache,
    write_metadata_cache,
)
from renai.cache.middleware import MetadataRequest, with_metadata_cache
from renai.config.folder_rules import global_categories_signature


class DummyMetadata(BaseModel):
    title: str


@pytest.fixture(autouse=True)
def _hermetic_cache_dir(tmp_path: Path, monkeypatch):
    """Point the cache manager's default CACHE_DIR at a temp dir."""
    monkeypatch.setattr("renai.cache.manager.CACHE_DIR", tmp_path)
    return tmp_path


def _make_request(
    cache_key: MetadataCacheKey,
    text_fingerprint: str | None,
    use_vision_cache: bool = False,
    **extra: Any,
) -> MetadataRequest:
    return MetadataRequest(
        file_path=Path("test.pdf"),
        cache_key=cache_key,
        model_class=DummyMetadata,
        provider="test_provider",
        model="test_model",
        vision_provider="vision_provider",
        vision_model="vision_model",
        use_vision_cache=use_vision_cache,
        fallback_mode="none",
        rename_images=False,
        update_metadata=False,
        add_exif_date=False,
        text_fingerprint=text_fingerprint,
        **extra,
    )


class DummyProcessor:
    """Processor whose extraction always reports the configured producing path."""

    def __init__(self, is_vision_fallback: bool = False):
        self.provider = "test_provider"
        self.model = "test_model"
        self.call_count = 0
        self._is_vision_fallback = is_vision_fallback

    @with_metadata_cache()
    async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
        self.call_count += 1
        return DummyMetadata(title="Extracted Title"), self._is_vision_fallback


def _key(file_hash: str, use_vision: bool = False) -> MetadataCacheKey:
    return MetadataCacheKey(
        file_hash=file_hash,
        provider="test_provider",
        model="test_model",
        mode="doc",
        use_vision=use_vision,
    )


async def test_text_knob_change_misses_previously_cached_metadata(_hermetic_cache_dir):
    """Changing the text settings fingerprint must not serve the stale row.

    Metadata rows are a single slot per (file, namespace): the miss under the
    new fingerprint overwrites the row, and the rewritten row then serves
    further requests under the new fingerprint.
    """
    processor = DummyProcessor()
    fp_a, fp_b = "fp-a" * 4, "fp-b" * 4
    key = _key("knob-change")

    result, _ = await processor.extract(_make_request(key, fp_a))
    assert result.title == "Extracted Title"
    assert processor.call_count == 1

    # A different text fingerprint (knob changed) must not be served the old row.
    await processor.extract(_make_request(key, fp_b))
    assert processor.call_count == 2

    # The row was rewritten under fp_b: further fp_b requests hit.
    await processor.extract(_make_request(key, fp_b))
    assert processor.call_count == 2


async def test_same_text_knobs_serve_cached_metadata_without_re_extraction(_hermetic_cache_dir):
    """Identical text fingerprints share one row like the text cache does."""
    processor = DummyProcessor()
    key = _key("same-knobs")

    await processor.extract(_make_request(key, "fp-a" * 4))
    await processor.extract(_make_request(key, "fp-a" * 4))
    assert processor.call_count == 1


async def test_vision_produced_rows_ignore_text_fingerprint_changes(_hermetic_cache_dir):
    """Vision-produced rows consume pixels only: text-knob changes keep them valid."""
    processor = DummyProcessor(is_vision_fallback=True)
    key = _key("vision-row", use_vision=True)

    await processor.extract(_make_request(key, "fp-a" * 4, use_vision_cache=True))
    assert processor.call_count == 1

    await processor.extract(_make_request(key, "fp-b" * 4, use_vision_cache=True))
    assert processor.call_count == 1


async def test_fallback_vision_text_success_row_is_gated_by_text_fingerprint(_hermetic_cache_dir):
    """A text-success row under a --fallback vision namespace is text-derived.

    The gate discriminates on the persisted row flag (is_vision_doc=False),
    not the request namespace (use_vision_cache=True), so this row must go
    stale when the text knobs change.
    """
    processor = DummyProcessor(is_vision_fallback=False)
    fp_a, fp_b = "fp-a" * 4, "fp-b" * 4
    key = _key("vision-ns-text-success", use_vision=True)

    await processor.extract(_make_request(key, fp_a, use_vision_cache=True))
    assert processor.call_count == 1

    await processor.extract(_make_request(key, fp_b, use_vision_cache=True))
    assert processor.call_count == 2


async def test_bare_fingerprint_rows_written_before_composition_re_extract_once(
    _hermetic_cache_dir,
):
    """Pre-fix rows carry the bare fingerprint: one paid miss, then composed."""
    key = _key("pre-fix-row")
    write_metadata_cache(
        key,
        DummyMetadata(title="Stale Title"),
        is_vision_doc=False,
        rule_signature=global_categories_signature(mode="doc"),
        version_fingerprint=metadata_version_fingerprint(),
    )

    processor = DummyProcessor()
    result, _ = await processor.extract(_make_request(key, "fp-a" * 4))
    assert processor.call_count == 1
    assert result.title == "Extracted Title"

    # The rewritten row is composed and now serves fp_a requests.
    await processor.extract(_make_request(key, "fp-a" * 4))
    assert processor.call_count == 1


async def test_request_without_text_fingerprint_keeps_bare_fingerprint_hits(_hermetic_cache_dir):
    """Requests without a fingerprint keep the bare-fp contract (#247)."""
    key = _key("no-fp-request")
    write_metadata_cache(
        key,
        DummyMetadata(title="Current Version"),
        is_vision_doc=False,
        rule_signature=global_categories_signature(mode="doc"),
        version_fingerprint=metadata_version_fingerprint(),
    )

    processor = DummyProcessor()
    result, _ = await processor.extract(_make_request(key, None))
    assert processor.call_count == 0
    assert result.title == "Current Version"


async def test_text_produced_rows_store_composed_fingerprint(_hermetic_cache_dir):
    """The stored row carries app/prompts/schemas fp + ':' + text fp; vision rows do not."""
    processor = DummyProcessor()
    fp = "fp-a" * 4
    text_key = _key("stored-composed")
    await processor.extract(_make_request(text_key, fp))

    _, source = read_metadata_cache(text_key, DummyMetadata)
    assert source is not None
    assert source.is_vision_doc is False
    assert source.version_fingerprint == f"{metadata_version_fingerprint()}:{fp}"

    vision_processor = DummyProcessor(is_vision_fallback=True)
    vision_key = _key("stored-bare", use_vision=True)
    await vision_processor.extract(_make_request(vision_key, fp, use_vision_cache=True))

    _, vision_source = read_metadata_cache(vision_key, DummyMetadata)
    assert vision_source is not None
    assert vision_source.is_vision_doc is True
    assert vision_source.version_fingerprint == metadata_version_fingerprint()
