from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from renai.cache.manager import MetadataCacheKey
from renai.cache.middleware import MetadataRequest, is_image_mode, with_metadata_cache


class DummyMetadata(BaseModel):
    title: str


@pytest.fixture(autouse=True)
def _hermetic_cache_dir(tmp_path: Path, monkeypatch):
    """Point the cache manager's default CACHE_DIR at a temp dir.

    Keys no longer carry their storage location, so tests redirect the
    manager's default instead of encoding a temp dir into a fake path.
    """
    monkeypatch.setattr("renai.cache.manager.CACHE_DIR", tmp_path)
    return tmp_path


def _make_request(
    cache_key: MetadataCacheKey,
    model_class: type[BaseModel],
    update_metadata: bool = False,
    use_vision_cache: bool = False,
    provider: str = "test_provider",
    model: str = "test_model",
    vision_provider: str = "vision_provider",
    vision_model: str = "vision_model",
    **extra: Any,
) -> MetadataRequest:
    base: dict[str, Any] = {
        "file_path": Path("test.pdf"),
        "cache_key": cache_key,
        "model_class": model_class,
        "provider": provider,
        "model": model,
        "vision_provider": vision_provider,
        "vision_model": vision_model,
        "use_vision_cache": use_vision_cache,
        "fallback_mode": "none",
        "rename_images": False,
        "update_metadata": update_metadata,
        "add_exif_date": False,
    }
    base.update(extra)
    return MetadataRequest(**base)


def test_request_is_img_mode_single_owner():
    """The image-mode decision lives on the request: suffix AND rename flag."""
    key = MetadataCacheKey(
        file_hash="hash123", provider="p", model="m", mode="doc", use_vision=False
    )
    image_request = _make_request(
        key,
        DummyMetadata,
        file_path=Path("photo.JPG"),
        rename_images=True,
    )
    doc_request = _make_request(
        key,
        DummyMetadata,
        file_path=Path("report.PDF"),
        rename_images=True,
    )
    non_renamed = _make_request(
        key,
        DummyMetadata,
        file_path=Path("photo.jpg"),
        rename_images=False,
    )
    assert image_request.is_img_mode is True
    assert doc_request.is_img_mode is False
    assert non_renamed.is_img_mode is False
    # The module-level owner itself, incl. the remaining truth-table cells.
    assert is_image_mode(Path("photo.PNG"), True) is True
    assert is_image_mode(Path("report.pdf"), False) is False
    assert is_image_mode(Path("noext"), True) is False


class DummyProcessor:
    """Processor with provider/model attributes like BookProcessor (unused for keying)."""

    def __init__(self):
        self.provider = "test_provider"
        self.model = "test_model"
        self.call_count = 0

    @with_metadata_cache()
    async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
        self.call_count += 1
        return DummyMetadata(title="Extracted Title"), False


@pytest.mark.asyncio
async def test_middleware_cache_miss_and_hit(tmp_path: Path):
    processor = DummyProcessor()
    test_cache_key = MetadataCacheKey(
        file_hash="test", provider="test_provider", model="test_model"
    )

    # First call - cache miss, result written to cache
    result, is_vision = await processor.extract(_make_request(test_cache_key, DummyMetadata))
    assert result.title == "Extracted Title"
    assert is_vision is False
    assert processor.call_count == 1

    # Second call - cache hit, engine not invoked again
    result2, is_vision2 = await processor.extract(_make_request(test_cache_key, DummyMetadata))
    assert result2.title == "Extracted Title"
    assert is_vision2 is False
    assert processor.call_count == 1


@pytest.mark.asyncio
async def test_middleware_update_metadata_skips_read(tmp_path: Path):
    processor = DummyProcessor()
    test_cache_key = MetadataCacheKey(
        file_hash="refresh", provider="test_provider", model="test_model"
    )

    await processor.extract(_make_request(test_cache_key, DummyMetadata))
    assert processor.call_count == 1

    # update_metadata=True forces re-extraction (cache read skipped)
    await processor.extract(_make_request(test_cache_key, DummyMetadata, update_metadata=True))
    assert processor.call_count == 2

    # Without update_metadata the refreshed entry is served from cache
    await processor.extract(_make_request(test_cache_key, DummyMetadata))
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_middleware_identities_come_from_request_not_instance(tmp_path: Path):
    class NoProviderProcessor:
        """No provider/model attributes at all — the request carries the identities."""

        def __init__(self):
            self.call_count = 0

        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            return DummyMetadata(title="Extracted Title"), False

    processor = NoProviderProcessor()
    test_cache_key = MetadataCacheKey(file_hash="unknown", provider="unknown", model="unknown")

    # No provider/model instance attributes: identities ride the request and
    # the cache still round-trips.
    for _ in range(3):
        await processor.extract(
            _make_request(test_cache_key, DummyMetadata, provider="unknown", model="unknown")
        )

    assert processor.call_count == 1


class VisionDummyProcessor:
    """Processor with separate text and vision provider/model attributes."""

    def __init__(self):
        self.provider = "text_provider"
        self.model = "text_model"
        self.vision_provider = "vision_provider"
        self.vision_model = "vision_model"
        self.call_count = 0

    @with_metadata_cache()
    async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
        self.call_count += 1
        return DummyMetadata(title="Extracted Title"), request.use_vision_cache


@pytest.mark.asyncio
async def test_middleware_vision_and_text_caches_are_separate(tmp_path: Path):
    processor = VisionDummyProcessor()
    text_cache_key = MetadataCacheKey(
        file_hash="text", provider="text_provider", model="text_model"
    )
    vision_cache_key = MetadataCacheKey(
        file_hash="vision",
        provider="vision_provider",
        model="vision_model",
        use_vision=True,
    )

    # Vision cache miss + hit
    _result, is_vision = await processor.extract(
        _make_request(vision_cache_key, DummyMetadata, use_vision_cache=True)
    )
    assert is_vision is True
    assert processor.call_count == 1

    _result, is_vision = await processor.extract(
        _make_request(vision_cache_key, DummyMetadata, use_vision_cache=True)
    )
    assert is_vision is True
    assert processor.call_count == 1

    # Text cache is a different namespace -> miss
    _result, is_vision = await processor.extract(_make_request(text_cache_key, DummyMetadata))
    assert is_vision is False
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_middleware_identity_mismatch_reextracts(tmp_path: Path):
    """A row produced by a different engine identity than the request carries is a miss.

    Instance attributes are deliberately misleading: the middleware must key and
    validate purely on the request's identity fields.
    """

    class MisleadingProcessor:
        def __init__(self):
            self.provider = "totally_wrong"
            self.model = "also_wrong"
            self.call_count = 0

        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            return DummyMetadata(title="Extracted Title"), False

    processor: Any = MisleadingProcessor()
    test_cache_key = MetadataCacheKey(
        file_hash="custom", provider="test_provider", model="test_model"
    )

    await processor.extract(_make_request(test_cache_key, DummyMetadata))
    await processor.extract(_make_request(test_cache_key, DummyMetadata))

    assert processor.call_count == 1

    # A different producing identity in the request invalidates the row.
    await processor.extract(_make_request(test_cache_key, DummyMetadata, model="other_model"))
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_middleware_wrong_contract_raises_at_decoration_time():
    """Regression: a method that does not accept ``(self, request: MetadataRequest)``
    must fail loudly at decoration time, never silently at call time."""

    with pytest.raises(ValueError):

        class BadContractProcessor:
            # Missing the explicit MetadataRequest parameter entirely.
            @with_metadata_cache()
            async def extract(self, file_path: Path) -> tuple[DummyMetadata, bool]:
                return DummyMetadata(title="x"), False

        BadContractProcessor()


@pytest.mark.asyncio
async def test_middleware_wrong_request_annotation_raises_at_decoration_time():
    with pytest.raises(ValueError):

        class WrongAnnotationProcessor:
            @with_metadata_cache()
            async def extract(self, not_request: Any) -> tuple[DummyMetadata, bool]:
                return DummyMetadata(title="x"), False

        WrongAnnotationProcessor()


@pytest.mark.asyncio
async def test_middleware_persists_source_stable_across_cache_hits(tmp_path: Path):
    """Regression: a text-path extraction under a vision-cache request must keep
    reporting is_vision_doc=False on cache hits.

    Previously the hit path reconstructed the flag from use_vision_cache, so a
    text-extractable PDF run with --fallback vision got is_vision_doc=False on
    the cold run but True once cached -- same file, same flags, different
    filename template depending on cache warmth.
    """

    class TextPathProcessor(VisionDummyProcessor):
        """Vision-cache request, but the text path succeeds (returns False)."""

        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            return DummyMetadata(title="From Text Path"), False

    processor = TextPathProcessor()
    vision_cache_key = MetadataCacheKey(
        file_hash="text_success_under_vision",
        provider="vision_provider",
        model="vision_model",
        use_vision=True,
    )
    request = _make_request(vision_cache_key, DummyMetadata, use_vision_cache=True)

    _result, cold_is_vision = await processor.extract(request)
    assert cold_is_vision is False
    assert processor.call_count == 1

    # Warm run: the persisted marker (False) must win over the flag-based
    # reconstruction (which would say True).
    _result, warm_is_vision = await processor.extract(request)
    assert warm_is_vision is False
    assert processor.call_count == 1


@pytest.mark.asyncio
async def test_middleware_legacy_record_without_marker_reconstructs(tmp_path: Path):
    """Records written before the marker existed keep the old reconstruction."""
    processor = VisionDummyProcessor()
    vision_cache_key = MetadataCacheKey(
        file_hash="legacy", provider="vision_provider", model="vision_model", use_vision=True
    )

    # Write a record without an is_vision_doc marker but carrying current
    # validity markers (signature + version) so it is served.
    from renai.cache.manager import metadata_version_fingerprint, write_metadata_cache
    from renai.config.folder_rules import global_categories_signature

    write_metadata_cache(
        vision_cache_key,
        DummyMetadata(title="Legacy"),
        rule_signature=global_categories_signature(mode="doc"),
        version_fingerprint=metadata_version_fingerprint(),
    )

    request = _make_request(vision_cache_key, DummyMetadata, use_vision_cache=True)
    result, is_vision = await processor.extract(request)
    assert result is not None and result.title == "Legacy"
    # Legacy reconstruction: use_vision_cache=True and not an image request.
    assert is_vision is True
    assert processor.call_count == 0


@pytest.mark.asyncio
async def test_middleware_rule_signature_mismatch_reextracts(tmp_path: Path):
    """A cached record from a different category universe is a miss, not a hit.

    The mismatched row is not deleted immediately; the re-extraction overwrite
    replaces it atomically.
    """
    processor = DummyProcessor()
    test_cache_key = MetadataCacheKey(
        file_hash="rule_scoped", provider="test_provider", model="test_model"
    )

    # Seed the cache the old way (global categories -> empty signature).
    from renai.cache.manager import write_metadata_cache

    write_metadata_cache(
        test_cache_key,
        DummyMetadata(title="Global Universe"),
        is_vision_doc=False,
    )

    request = _make_request(test_cache_key, DummyMetadata, rule_signature="rule-sig-1")
    result, _ = await processor.extract(request)
    assert processor.call_count == 1  # mismatch -> re-extraction ran
    assert result is not None and result.title == "Extracted Title"

    # The rewrite carries the rule signature, so the next rule run is a hit.
    _result, _ = await processor.extract(request)
    assert processor.call_count == 1

    # A global run (no rule) now mismatches the rule-scoped row -> miss.
    global_request = _make_request(test_cache_key, DummyMetadata)
    await processor.extract(global_request)
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_middleware_rule_signature_match_serves_cache(tmp_path: Path):
    from renai.cache.manager import read_metadata_cache, write_metadata_cache

    processor = DummyProcessor()
    test_cache_key = MetadataCacheKey(
        file_hash="rule_match", provider="test_provider", model="test_model"
    )

    write_metadata_cache(
        test_cache_key,
        DummyMetadata(title="Rule Universe"),
        is_vision_doc=False,
        rule_signature="rule-sig-1",
    )

    request = _make_request(test_cache_key, DummyMetadata, rule_signature="rule-sig-1")
    result, _ = await processor.extract(request)
    assert processor.call_count == 0
    assert result is not None and result.title == "Rule Universe"

    # Sanity: the stored source really carries the signature.
    _meta, source = read_metadata_cache(test_cache_key, DummyMetadata)
    assert source is not None and source.rule_signature == "rule-sig-1"


@pytest.mark.asyncio
async def test_middleware_decorated_method_can_be_invoked_with_request():
    """A correctly-typed method accepts a MetadataRequest and behaves normally."""
    processor = DummyProcessor()
    result, is_vision = await processor.extract(
        _make_request(
            MetadataCacheKey(file_hash="out", provider="test_provider", model="test_model"),
            DummyMetadata,
        )
    )
    assert result.title == "Extracted Title"
    assert is_vision is False


@pytest.mark.asyncio
async def test_text_produced_record_survives_vision_model_change(tmp_path: Path):
    """Acceptance (#193): under a vision-cache request, a record produced by the
    TEXT LLM stays a hit when only the vision model changes.

    The key is identity-free and the row validates against the producing
    (text) engine, so the vision-model swap must not touch it.
    """
    vision_cache = MetadataCacheKey(
        file_hash="text_success_under_vision",
        provider="vision_provider",
        model="vision_model",
        use_vision=True,
    )

    class TextPathProcessor(VisionDummyProcessor):
        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            return DummyMetadata(title="From Text Path"), False

    processor = TextPathProcessor()
    # Cold run: text path succeeds (is_vision_fallback=False) under a
    # vision-cache request keyed for vision_model=v1.
    request_v1 = _make_request(
        vision_cache, DummyMetadata, use_vision_cache=True, vision_model="v1"
    )
    _result, cold_is_vision = await processor.extract(request_v1)
    assert cold_is_vision is False
    assert processor.call_count == 1

    # Vision model changes v1 -> v2: same key (identity-free), text-produced
    # row still validates against the unchanged text engine.
    request_v2 = _make_request(
        vision_cache,
        DummyMetadata,
        use_vision_cache=True,
        vision_model="v2",
    )
    _result, warm_is_vision = await processor.extract(request_v2)
    assert warm_is_vision is False
    assert processor.call_count == 1


@pytest.mark.asyncio
async def test_text_model_change_invalidates_text_produced_record(tmp_path: Path):
    """Acceptance (#193): changing the text model re-extracts a text-produced row."""
    processor = VisionDummyProcessor()
    vision_cache = MetadataCacheKey(
        file_hash="text_model_change",
        provider="vision_provider",
        model="vision_model",
        use_vision=True,
    )

    class TextPathProcessor(VisionDummyProcessor):
        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            return DummyMetadata(title="From Text Path"), False

    processor = TextPathProcessor()
    request_old = _make_request(vision_cache, DummyMetadata, use_vision_cache=True, model="text_m1")
    await processor.extract(request_old)
    assert processor.call_count == 1

    # Same vision model, new text model: the text-produced row is stale.
    request_new = _make_request(vision_cache, DummyMetadata, use_vision_cache=True, model="text_m2")
    await processor.extract(request_new)
    assert processor.call_count == 2

    # And the rewritten row is keyed to the new text engine.
    await processor.extract(request_new)
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_vision_produced_record_invalidated_by_vision_model_change(tmp_path: Path):
    """A vision-engine row validates against the vision engine: a vision model
    change is a miss, while a text model change does not affect it."""
    processor = VisionDummyProcessor()
    vision_cache = MetadataCacheKey(
        file_hash="vision_produced",
        provider="vision_provider",
        model="vision_model",
        use_vision=True,
    )

    request_v1 = _make_request(
        vision_cache, DummyMetadata, use_vision_cache=True, vision_model="v1"
    )
    await processor.extract(request_v1)  # VisionDummyProcessor returns use_vision_cache -> True
    assert processor.call_count == 1

    # Text model change does not invalidate a vision-produced row.
    request_text_change = _make_request(
        vision_cache, DummyMetadata, use_vision_cache=True, vision_model="v1", model="other_text"
    )
    await processor.extract(request_text_change)
    assert processor.call_count == 1

    # Vision model change does.
    request_v2 = _make_request(
        vision_cache, DummyMetadata, use_vision_cache=True, vision_model="v2"
    )
    await processor.extract(request_v2)
    assert processor.call_count == 2


@pytest.mark.asyncio
async def test_middleware_legacy_row_without_producing_identity_is_invalidated(tmp_path: Path):
    """A true legacy row (no _prod_* markers, pre-provenance key format) carries
    no version fingerprint, so it is a MISS under #247: it is re-extracted and
    the row is rewritten with full provenance and the current fingerprint."""
    import json as json_lib

    from renai.cache.manager import _encode_legacy_metadata_key, _get_db_connection

    processor = VisionDummyProcessor()
    # Build the exact pre-provenance key: doc_<hash>_<pmk>_vision.json
    test_cache_key = MetadataCacheKey(
        file_hash="hash123", provider="vision_provider", model="vision_model", use_vision=True
    )
    legacy_key = _encode_legacy_metadata_key(test_cache_key)

    db_dir = tmp_path  # _hermetic_cache_dir points the manager's CACHE_DIR here
    payload = {"title": "Legacy Row"}
    insert_sql = "INSERT OR REPLACE INTO metadata_cache (cache_key, provider, model, metadata_json) VALUES (?, ?, ?, ?)"
    with _get_db_connection(db_dir) as conn, conn:
        conn.execute(
            insert_sql,
            (legacy_key, "vision_provider", "vision_model", json_lib.dumps(payload)),
        )

    request = _make_request(test_cache_key, DummyMetadata, use_vision_cache=True)
    result, _ = await processor.extract(request)
    # #247: no version fingerprint -> cannot prove the row was extracted under
    # the current prompts/schema -> re-extract instead of serving it.
    assert processor.call_count == 1
    assert result is not None and result.title == "Extracted Title"
    # The rewritten row is now a hit.
    result, _ = await processor.extract(request)
    assert processor.call_count == 1
    assert result.title == "Extracted Title"


@pytest.mark.asyncio
async def test_middleware_version_fingerprint_mismatch_reextracts(tmp_path):
    """A row written under a different version fingerprint is a miss (#247)."""
    from renai.cache.manager import write_metadata_cache

    processor = DummyProcessor()
    key = MetadataCacheKey(file_hash="vf-mismatch", provider="test_provider", model="test_model")

    write_metadata_cache(
        key,
        DummyMetadata(title="Stale Version"),
        version_fingerprint="stale-v1",
    )
    result, _ = await processor.extract(_make_request(key, DummyMetadata))
    assert processor.call_count == 1  # re-extracted despite a present row
    assert result.title == "Extracted Title"

    # The re-extraction rewrote the row under the current fingerprint: now a hit.
    await processor.extract(_make_request(key, DummyMetadata))
    assert processor.call_count == 1


@pytest.mark.asyncio
async def test_middleware_legacy_row_without_version_reextracts(tmp_path):
    """Rows predating the version fingerprint are misses, not hits (#247)."""
    import json as _json
    import sqlite3

    key = MetadataCacheKey(file_hash="vf-legacy", provider="test_provider", model="test_model")
    legacy_data = {"title": "Legacy Row"}
    from renai.cache.manager import _get_db_connection

    with _get_db_connection(tmp_path):
        pass  # ensure the store (and its tables) exists before hand-inserting
    conn = sqlite3.connect(str(tmp_path / "cache.db"))
    conn.execute(
        "INSERT OR REPLACE INTO metadata_cache (cache_key, provider, model, metadata_json) "
        "VALUES (?, ?, ?, ?)",
        ("doc_vf-legacy.json", "test_provider", "test_model", _json.dumps(legacy_data)),
    )
    conn.commit()
    conn.close()

    processor = DummyProcessor()
    result, _ = await processor.extract(_make_request(key, DummyMetadata))
    assert processor.call_count == 1
    assert result.title == "Extracted Title"


@pytest.mark.asyncio
async def test_middleware_versioned_row_is_served(tmp_path):
    """A row carrying the current version fingerprint is a hit (#247)."""
    from renai.cache.manager import metadata_version_fingerprint, write_metadata_cache

    processor = DummyProcessor()
    key = MetadataCacheKey(file_hash="vf-hit", provider="test_provider", model="test_model")
    from renai.config.folder_rules import global_categories_signature

    write_metadata_cache(
        key,
        DummyMetadata(title="Current Version"),
        rule_signature=global_categories_signature(mode="doc"),
        version_fingerprint=metadata_version_fingerprint(),
    )

    result, _ = await processor.extract(_make_request(key, DummyMetadata))
    assert processor.call_count == 0
    assert result.title == "Current Version"


@pytest.mark.asyncio
async def test_middleware_signed_global_categories_gate_rows(tmp_path):
    """Rows are gated on the signed global category list like rule rows (#247).

    A row written under the current global signature is served; a row written
    under a stale signature (the list changed) is a miss and re-extracts.
    """
    from renai.cache.manager import write_metadata_cache
    from renai.config.folder_rules import global_categories_signature
    from renai.models.schemas import BookMetadata

    class BookProcessor(DummyProcessor):
        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[BookMetadata, bool]:
            self.call_count += 1
            return BookMetadata(title="Fresh", language="en", category="Science"), False

    processor = BookProcessor()
    key = MetadataCacheKey(file_hash="global-sig", provider="test_provider", model="test_model")

    # Row carrying the CURRENT global signature: served without extraction.
    write_metadata_cache(
        key,
        BookMetadata(title="Signed Book", language="en", category="Fiction"),
        rule_signature=global_categories_signature(mode="doc"),
    )
    result, _ = await processor.extract(_make_request(key, BookMetadata))
    assert processor.call_count == 0
    assert result.title == "Signed Book"

    # Row carrying a STALE global signature (user edited the global list):
    # the middleware re-extracts and rewrites the row under the new signature.
    stale_key = MetadataCacheKey(file_hash="global-sig2", provider="p2", model="m2")
    write_metadata_cache(
        stale_key,
        BookMetadata(title="Stale Universe", language="en", category="Fiction"),
        rule_signature="stale-global-signature",
    )
    result, _ = await processor.extract(_make_request(stale_key, BookMetadata))
    assert processor.call_count == 1

    result, _ = await processor.extract(_make_request(stale_key, BookMetadata))
    assert processor.call_count == 1  # rewritten row is now served


@pytest.mark.asyncio
async def test_concurrent_identical_requests_share_one_call(tmp_path):
    """asyncio.gather over identical requests must trigger ONE extraction (#249)."""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    class GatedProcessor(DummyProcessor):
        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            started.set()
            await release.wait()  # hold the shared extraction open: no wall-clock pile-up window
            return DummyMetadata(title="Extracted Title"), False

    processor = GatedProcessor()
    key = MetadataCacheKey(file_hash="dedup", provider="test_provider", model="test_model")
    request = _make_request(key, DummyMetadata)

    # Calling gather() schedules all eight callers immediately; the future is
    # awaited below, after the gate opens.
    gather_future = asyncio.gather(*[processor.extract(request) for _ in range(8)])
    # Bound both waits so a single-flight regression fails the test instead of
    # hanging the whole CI job.
    await asyncio.wait_for(started.wait(), timeout=5)  # owner registered and parked
    await asyncio.sleep(0)  # let every remaining caller join the in-flight task
    release.set()

    results = await asyncio.wait_for(gather_future, timeout=5)

    assert processor.call_count == 1
    assert all(result.title == "Extracted Title" for result, _ in results)

    # A later sequential request is served from the written cache row.
    await processor.extract(request)
    assert processor.call_count == 1


@pytest.mark.asyncio
async def test_cancelling_owner_does_not_cancel_awaiter(tmp_path):
    """Cancelling the owner of a shared in-flight request must not cancel other awaiters (#286)."""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    class GatedProcessor(DummyProcessor):
        @with_metadata_cache()
        async def extract(self, request: MetadataRequest) -> tuple[DummyMetadata, bool]:
            self.call_count += 1
            started.set()
            await release.wait()
            return DummyMetadata(title="Survived Owner Cancel"), False

    processor = GatedProcessor()
    key = MetadataCacheKey(file_hash="owner-cancel", provider="test_provider", model="test_model")
    request = _make_request(key, DummyMetadata)

    owner = asyncio.create_task(processor.extract(request))
    await started.wait()
    awaiter = asyncio.create_task(processor.extract(request))
    await asyncio.sleep(0)  # let awaiter register on the shared task

    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner

    release.set()
    result, is_vision = await awaiter
    assert processor.call_count == 1
    assert result.title == "Survived Owner Cancel"
    assert is_vision is False
