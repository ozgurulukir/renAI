"""
BookProcessor - Main orchestrator for document and image processing.
Unified and refactored to eliminate redundancy between text, vision, and image modes.
"""

import asyncio
import logging
from pathlib import Path
from typing import cast

from ..cache.manager import MetadataCacheKey
from ..cache.middleware import MetadataRequest, is_image_mode, with_metadata_cache
from ..config import get_max_text_read_size
from ..config.folder_rules import FolderRule, get_folder_rule_for, rule_cache_signature
from ..engines.llm import LLMEngine
from ..engines.ocr import OCREngine
from ..exceptions import ConfigurationError
from ..file_ops.organizer import FileOrganizer
from ..models import ProcessingResult
from ..models.schemas import (
    EVALUATE_FORCED_FLAGS,
    BookMetadata,
    ImageMetadata,
    ProcessingConfig,
)
from ..utils import get_file_hash
from .text_extractor import SUPPORTED_EXTENSIONS, FallbackMode, TextExtractor
from .visual import VisualProcessor

logger = logging.getLogger(__name__)


class BookProcessor:
    """
    Main orchestrator for processing any supported file type asynchronously.
    Coordinates TextExtractor and VisualProcessor with unified caching and file logic.
    """

    def __init__(
        self,
        ocr_engine: OCREngine,
        config: ProcessingConfig,
        llm_engine: LLMEngine | None = None,
        vision_llm_engine: LLMEngine | None = None,
    ):
        if ocr_engine is None:
            raise ConfigurationError("An OCR engine is required to instantiate BookProcessor.")
        if config is None:
            raise ConfigurationError("A processing configuration is required for BookProcessor.")

        self.ocr_engine = ocr_engine
        self.config = self._normalize_evaluate_config(config)
        self.llm_engine = llm_engine
        self.vision_llm_engine = vision_llm_engine if vision_llm_engine is not None else llm_engine
        self.target_length = config.text_length
        self.extractor_name = config.extractor
        # Resolved once at construction so the extractor never reads the
        # settings singleton at call time (also keeps the text-cache key and
        # the plain-text read cap in lockstep).
        self.max_text_read_size = get_max_text_read_size()

        self.text_extractor = self._build_text_extractor(config.extractor)
        self.visual_processor = VisualProcessor(
            llm_engine=self.vision_llm_engine,
            vision_max_pages=config.vision_max_pages,
            image_max_size=config.vision_image_max_size,
            image_quality=config.vision_image_quality,
            vision_dpi=config.vision_dpi,
        )
        self.file_organizer = FileOrganizer(max_filename_length=config.max_filename_length)

        # Tracking for reporting/failure handling
        self.root_dir: Path | None = None
        self.scan_failed_files: set[Path] = set()
        # Single registry of extractable extensions (owned by text_extractor).
        self.supported_extensions = SUPPORTED_EXTENSIONS

    def _build_text_extractor(self, extractor_name: str) -> TextExtractor:
        """Build a TextExtractor from the processor's config — the single recipe.

        ``__init__`` and :meth:`swap_extractor` must construct extractors
        identically, so a new extractor knob is added here exactly once and
        can never drift between construction and a benchmark mid-run swap.
        """
        return TextExtractor(
            ocr_engine=self.ocr_engine,
            extractor_name=extractor_name,
            target_length=self.config.text_length,
            text_extraction=self.config.text_extraction,
            extraction_pages=self.config.extraction_pages,
            head_ratio=self.config.head_ratio,
            min_sufficient_text=self.config.min_sufficient_text,
            max_text_read_size=self.max_text_read_size,
        )

    @property
    def provider(self) -> str:
        """Text engine's provider, read live from the engine (no snapshot)."""
        return getattr(self.llm_engine, "provider", "") if self.llm_engine is not None else ""

    @property
    def model(self) -> str:
        """Text engine's model, read live from the engine (no snapshot)."""
        return getattr(self.llm_engine, "model_name", "") if self.llm_engine is not None else ""

    @property
    def _active_vision_engine(self) -> LLMEngine | None:
        """The engine that actually runs vision: ``visual_processor.llm_engine``.

        Single reference behind vision identity and availability (#361).
        Tolerates minimal test doubles that carry no visual processor at
        all. Attached-ness is an ``is not None`` check, never truthiness,
        so a falsy-but-attached engine still counts as attached.
        """
        visual_processor = getattr(self, "visual_processor", None)
        if visual_processor is None:
            return None
        return getattr(visual_processor, "llm_engine", None)

    @property
    def vision_llm_engine(self) -> LLMEngine | None:
        """The vision engine: delegates to the visual processor once it exists.

        Before the visual processor is built (during ``__init__``) this
        reads the construction-time snapshot; afterwards it reads
        ``visual_processor.llm_engine`` live, and assignment writes through
        to the visual processor — so reassigning ``vision_llm_engine``
        moves execution, identity, and availability together (#361).
        """
        visual_processor = getattr(self, "visual_processor", None)
        if visual_processor is not None:
            return getattr(visual_processor, "llm_engine", None)
        return getattr(self, "_vision_llm_engine_snapshot", None)

    @vision_llm_engine.setter
    def vision_llm_engine(self, value: LLMEngine | None) -> None:
        self._vision_llm_engine_snapshot = value
        visual_processor = getattr(self, "visual_processor", None)
        if visual_processor is not None:
            visual_processor.llm_engine = value

    @property
    def vision_provider(self) -> str:
        """Active vision engine's provider; empty when no vision engine is attached.

        The text-engine fallback happens once at construction (the visual
        processor is built with the text engine when no dedicated vision
        engine is configured), not here: reporting the text identity while
        vision is detached would mislabel cache provenance and eval logs.
        Non-string identity attributes (partial test doubles) fall back to
        the text identity instead of leaking into cache keys.
        """
        engine = self._active_vision_engine
        if engine is not None:
            value = getattr(engine, "provider", None)
            if isinstance(value, str):
                return value
            text_provider = self.provider
            return text_provider if isinstance(text_provider, str) else ""
        return ""

    @property
    def vision_model(self) -> str:
        """Active vision engine's model; empty when no vision engine is attached."""
        engine = self._active_vision_engine
        if engine is not None:
            value = getattr(engine, "model_name", None)
            if isinstance(value, str):
                return value
            text_model = self.model
            return text_model if isinstance(text_model, str) else ""
        return ""

    @staticmethod
    def _normalize_evaluate_config(config: ProcessingConfig) -> ProcessingConfig:
        """Force evaluate mode to never relocate files (issue #245).

        Evaluate is documented as side-effect free with respect to file
        placement, so all three quarantine/relocation paths are disabled:
        ``move_scan_failures`` and ``skip_ocr_checks`` are forced off and the
        ``move`` fallback (which relocates files to ``Needs_Scan``) is remapped
        to ``ocr``. Other modes pass through unchanged.
        """
        if config.mode != "evaluate":
            return config
        # The quarantine knobs come from the shared "#245" constant; the
        # fallback policy here intentionally differs from the pipeline's
        # (only MOVE is remapped; VISION passes through for direct library
        # use — see EVALUATE_FORCED_FLAGS).
        updates: dict = dict(EVALUATE_FORCED_FLAGS)
        if config.fallback_mode == FallbackMode.MOVE_TO_FOLDER:
            updates["fallback_mode"] = FallbackMode.OCR
        return config.model_copy(update=updates)

    def swap_extractor(self, extractor_name: str) -> None:
        """Swap the text extractor backend, rebuilding TextExtractor from config.

        The single place where ``extractor_name`` may change after construction;
        benchmark mode uses this instead of hand-building a TextExtractor so the
        constructor arguments can never drift from ``__init__``. Quarantine
        run-state set by ``setup_move_folders`` is carried across the swap so
        every extractor in a benchmark run shares the same fallback policy.
        """
        run_state = self.text_extractor.capture_run_state()
        self.extractor_name = extractor_name
        self.text_extractor = self._build_text_extractor(extractor_name)
        self.text_extractor.apply_run_state(run_state)

    async def setup_move_folders(self, root_dir: Path) -> None:
        """Delegate to text_extractor and store root_dir for organization.

        Quarantine policy (``skip_ocr_checks``, ``move_scan_failures``) and
        ``dry_run`` come from ``self.config`` — populated once at construction —
        not from per-call kwargs that would mirror config fields.
        """
        self.root_dir = root_dir
        self.file_organizer.root_dir = root_dir
        await asyncio.to_thread(
            self.text_extractor.setup_move_folders,
            root_dir,
            self.config.skip_ocr_checks,
            self.config.move_scan_failures,
            self.config.dry_run,
        )

    def quarantine_contains(self, path: Path) -> bool:
        """Whether ``path`` lies inside an active quarantine folder (live read).

        Narrow query so the pipeline never reaches through
        ``text_extractor.quarantine``; tolerates minimal test doubles whose
        extractor carries no quarantine state (the historical
        ``collect_files`` guard).
        """
        quarantine = getattr(self.text_extractor, "quarantine", None)
        return quarantine is not None and quarantine.contains(path)

    @property
    def vision_available(self) -> bool:
        """Whether a vision-capable LLM engine is attached.

        Drives the vision fallback gate and reads the same
        :attr:`_active_vision_engine` reference as the vision identity
        properties (#361), so the gate and the logged identity can never
        disagree after the visual processor's engine is reassigned. Mirrors
        the gate's historical truthiness: with no dedicated vision engine
        the text engine runs vision, so this reads "an LLM engine exists",
        not "a dedicated vision engine is configured".
        """
        return self._active_vision_engine is not None

    def _build_metadata_request(
        self,
        file_path: Path,
        file_hash: str,
        fallback_mode: FallbackMode,
        rename_images: bool,
        *,
        folder_rule: FolderRule | None = None,
        update_metadata: bool = False,
        add_exif_date: bool = False,
    ) -> MetadataRequest:
        """Build the explicit ``MetadataRequest`` contract for the cache middleware.

        Determines the structured cache key, model class, and vision-cache selection from the
        caller's inputs and returns them as a single type-safe value the decorator
        relies on instead of a set of bare keyword arguments. The governing
        folder rule rides the same contract: its category overrides feed the
        engines and its signature makes the cache rule-scoped.

        This is the single place that decides the cache namespace (the
        ``use_vision_cache`` flag): both engine identities ride the request and
        the middleware picks the producing one from the extraction outcome, so
        the request-flag/instance-attribute duplication is gone.
        """
        is_img_mode = is_image_mode(file_path, rename_images)
        cache_mode = "img" if is_img_mode else "doc"
        use_vision_cache = is_img_mode or (
            fallback_mode == FallbackMode.VISION and file_path.suffix.lower() == ".pdf"
        )

        # The requested identity rides the key (for legacy reads and row
        # observability); the key encoding itself stays identity-free (#193).
        cache_key = MetadataCacheKey(
            file_hash=file_hash,
            provider=self.vision_provider if use_vision_cache else self.provider,
            model=self.vision_model if use_vision_cache else self.model,
            mode=cache_mode,
            use_vision=use_vision_cache,
        )
        model_class: type[BookMetadata] | type[ImageMetadata] = (
            ImageMetadata if is_img_mode else BookMetadata
        )
        return MetadataRequest(
            file_path=file_path,
            cache_key=cache_key,
            model_class=model_class,
            provider=self.provider,
            model=self.model,
            vision_provider=self.vision_provider,
            vision_model=self.vision_model,
            use_vision_cache=use_vision_cache,
            fallback_mode=fallback_mode,
            rename_images=rename_images,
            update_metadata=update_metadata,
            add_exif_date=add_exif_date,
            doc_categories=folder_rule.categories if folder_rule else None,
            image_categories=folder_rule.image_categories if folder_rule else None,
            rule_signature=rule_cache_signature(folder_rule, mode=cache_mode),
            # Doc-mode rows can be text-produced, so the request carries the
            # extractor's settings fingerprint for the freshness gate; image
            # rows consume pixels only and never gate on it.
            text_fingerprint=(None if is_img_mode else self.text_extractor.settings_fingerprint()),
        )

    @with_metadata_cache()
    async def _resolve_metadata(
        self,
        request: MetadataRequest,
        *,
        dry_run: bool = False,
    ) -> tuple[BookMetadata | ImageMetadata | None, bool]:
        """Resolve metadata by executing extraction engines (caching handled by middleware).

        All cache-middleware inputs — including the folder rule's category
        overrides — arrive through the explicit ``request`` contract; the body
        consumes only the fields it actually needs.
        """
        file_path = request.file_path
        if request.is_img_mode:
            metadata = await self.visual_processor.extract_metadata_from_image(
                file_path,
                add_exif_date=request.add_exif_date,
                image_categories=request.image_categories,
            )
            return metadata, False

        metadata, is_vision_doc = await self._extract_document_metadata(
            file_path,
            request.fallback_mode,
            request.cache_key.file_hash,
            doc_categories=request.doc_categories,
            dry_run=dry_run,
        )
        return metadata, is_vision_doc

    def _no_metadata_result(self, file_path: Path, dry_run: bool) -> ProcessingResult:
        """Build the ProcessingResult when metadata extraction yields None."""
        if dry_run:
            quarantine_folder = self.text_extractor.pop_dry_run_quarantine(file_path)
            if quarantine_folder:
                return ProcessingResult(
                    success=True,
                    file_path=file_path,
                    name=file_path.name,
                    original_name=file_path.name,
                    category=quarantine_folder,
                    error=f"[DRY-RUN] Would move to {quarantine_folder}",
                )
        return ProcessingResult(
            success=False,
            name=file_path.name,
            original_name=file_path.name,
            error="Extraction failed (No metadata generated)",
        )

    async def process_file(self, file_path: Path) -> ProcessingResult:
        """Unified processing entry point for documents and images asynchronously.

        Every behavioral knob — ``mode``, ``fallback_mode``, ``rename_images``,
        ``update_metadata``, ``add_exif_date``, ``dry_run`` — is read from
        ``self.config`` (the ``ProcessingConfig`` supplied at construction), so
        per-call kwargs cannot drift from pipeline configuration. ``mode`` lives
        on the processor's config rather than being passed per file: the
        orchestrator runs one mode per pipeline.
        """
        mode = self.config.mode
        fallback_mode = self.config.fallback_mode
        dry_run = self.config.dry_run
        try:
            if file_path.is_symlink():
                logger.warning(f"Skipping symlink: {file_path.name}")
                return ProcessingResult(
                    success=False,
                    name=file_path.name,
                    original_name=file_path.name,
                    error="Symlink skipped",
                )

            folder_rule = get_folder_rule_for(file_path)
            file_hash = await asyncio.to_thread(get_file_hash, file_path)
            request = self._build_metadata_request(
                file_path,
                file_hash,
                fallback_mode,
                self.config.rename_images,
                folder_rule=folder_rule,
                update_metadata=self.config.update_metadata,
                add_exif_date=self.config.add_exif_date,
            )

            metadata, is_vision_doc = await self._resolve_metadata(
                request=request,
                dry_run=dry_run,
            )

            if not metadata:
                return self._no_metadata_result(file_path, dry_run)

            if mode in ("rename", "organize", "copy"):
                if not isinstance(metadata, (BookMetadata, ImageMetadata)):
                    return ProcessingResult(
                        success=False,
                        file_path=file_path,
                        name=file_path.name,
                        original_name=file_path.name,
                        error=(
                            f"Internal error: Expected metadata model, "
                            f"got {type(metadata).__name__}"
                        ),
                    )

                return await self.file_organizer.organize_file(
                    file_path,
                    metadata,
                    mode=mode,
                    add_exif_date=self.config.add_exif_date,
                    file_hash=file_hash,
                    is_vision_doc=is_vision_doc,
                    dry_run=dry_run,
                    folder_rule=folder_rule,
                )
            # evaluate mode
            return ProcessingResult(
                success=True,
                file_path=file_path,
                name=file_path.name,
                original_name=file_path.name,
                metadata=(
                    metadata.model_dump()
                    if hasattr(metadata, "model_dump")
                    else cast("dict", metadata)
                ),
                used_vision=bool(is_vision_doc),
            )

        except Exception as e:
            # One-line reason for the log stream: the summary's Failed Files
            # table already reports the same message, and buffered records are
            # replayed after the Live display closes, so a traceback here
            # would flood the terminal. Full traceback only at DEBUG level.
            logger.error("Failed to process %s: %s", file_path.name, e)
            logger.debug("Failure details for %s", file_path.name, exc_info=True)
            return ProcessingResult.failure(file_path.name, e)

    async def _extract_document_metadata(
        self,
        file_path: Path,
        fallback_mode: FallbackMode,
        file_hash: str | None = None,
        doc_categories: dict[str, list] | None = None,
        dry_run: bool = False,
    ) -> tuple[BookMetadata | None, bool]:
        """Internal helper to extract document metadata using text first, then vision."""
        # The move-fallback lives inside TextExtractor. VISION must be passed through so
        # skip_needs_ocr quarantine cannot fire before the vision fallback runs on the
        # original path; every other mode (none/ocr) keeps the extractor's OCR fallback.
        fallback = (
            fallback_mode
            if fallback_mode in (FallbackMode.MOVE_TO_FOLDER, FallbackMode.VISION)
            else FallbackMode.OCR
        )
        text = await self.text_extractor.extract(
            file_path, file_hash=file_hash, fallback=fallback, dry_run=dry_run
        )

        if self.llm_engine is not None and text and text.strip():
            metadata = await self.llm_engine.get_book_metadata(
                text, allowed_categories=doc_categories, context_name=file_path.name
            )
            if metadata:
                return metadata, False

        # Fallback to vision processing if enabled
        if fallback_mode == FallbackMode.VISION and self.vision_available:
            logger.info(
                "Text extraction yielded no metadata for %s. Trying Vision LLM fallback...",
                file_path.name,
            )
            try:
                metadata = await self.visual_processor.extract_metadata_from_pdf(
                    file_path, allowed_categories=doc_categories
                )
                if metadata:
                    return metadata, True
            except Exception as e:
                logger.error(f"Vision LLM fallback failed for {file_path.name}: {e}")

        return None, False

    async def benchmark_extract(self, file_path: Path) -> bool:
        """Run one extraction-only pass for benchmark mode.

        Times must reflect the extractor, not the cache or the LLM: both caches
        are bypassed (the text cache via ``use_cache=False``, the metadata
        cache and the LLM by never entering the metadata path), so every
        extractor pass performs real extraction work on the same files.

        Matches the old ``process_file(mode="evaluate")`` contract: no fallback
        side effects (NONE would OCR/quarantine files mid-benchmark) and the
        success bar is ``min_sufficient_text``, the same boundary the pipeline
        uses to decide extraction was good enough.
        """
        try:
            text = await self.text_extractor.extract(
                file_path,
                fallback=FallbackMode.NONE,
                use_cache=False,
            )
        except Exception as e:
            # One unreadable file must not abort the whole benchmark run.
            logger.error(f"Benchmark extraction failed for {file_path.name}: {e}")
            return False
        return len(text.strip()) > self.text_extractor.min_sufficient_text
