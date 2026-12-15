import json
import os
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from renai import __version__
from renai.utils import models_dev
from renai.utils.models_dev import (
    CACHE_EXPIRY,
    get_full_catalog,
    get_models_catalog,
    get_providers_catalog,
    is_catalog_available,
    is_vision_supported,
)


@pytest.fixture(autouse=True)
def _reset_catalog_state():
    """Keep the one-time warning flag, failure memo, and parsed-cache LRU isolated per test."""
    models_dev._catalog_unavailable_state["warned"] = False
    models_dev._catalog_fetch_failure_state.update({"failed_at": None, "cache_file": None})
    models_dev._load_cached_catalog_parsed.cache_clear()
    yield
    models_dev._catalog_unavailable_state["warned"] = False
    models_dev._catalog_fetch_failure_state.update({"failed_at": None, "cache_file": None})
    models_dev._load_cached_catalog_parsed.cache_clear()


def test_get_models_catalog_cache_valid(tmp_path):
    cache_file = tmp_path / "models_dev_cache.json"
    mock_data = {
        "models": {"provider/model": {"id": "provider/model", "modalities": {"input": ["text"]}}},
        "providers": {"provider": {"id": "provider", "models": {"model": {}}}},
    }

    # Write cache
    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(mock_data, f)

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("httpx.get") as mock_get,
    ):
        models = get_models_catalog()
        assert models == mock_data["models"]
        providers = get_providers_catalog()
        assert providers == mock_data["providers"]
        mock_get.assert_not_called()


def test_get_models_catalog_fetch_remote(tmp_path):
    cache_file = tmp_path / "models_dev_cache.json"
    mock_data = {
        "models": {
            "provider/model": {
                "id": "provider/model",
                "modalities": {"input": ["text", "image"]},
            }
        },
        "providers": {"provider": {"id": "provider", "models": {"model": {}}}},
    }

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = mock_data

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("httpx.get", return_value=mock_response) as mock_get,
    ):
        result = get_full_catalog()
        assert result == mock_data
        mock_get.assert_called_once_with(
            "https://models.dev/catalog.json",
            headers={
                "User-Agent": f"renAI/{__version__} (https://github.com/ozgurulukir/renAI)",
                "Accept": "application/json",
            },
            timeout=6.0,
        )
        assert cache_file.exists()


def test_get_models_catalog_force_refresh_and_empty_cache(tmp_path):
    cache_file = tmp_path / "models_dev_cache.json"
    # Write empty dict cache
    with cache_file.open("w", encoding="utf-8") as f:
        json.dump({}, f)

    mock_data = {
        "models": {"meta/llama-3.3-70b-instruct": {"id": "meta/llama-3.3-70b-instruct"}},
        "providers": {},
    }
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = mock_data

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("httpx.get", return_value=mock_response) as mock_get,
    ):
        # Empty cache should trigger fresh fetch
        result = get_models_catalog()
        assert result == mock_data["models"]
        assert mock_get.call_count == 1


def test_is_vision_supported():
    mock_catalog = {
        "openai/gpt-4o": {"modalities": {"input": ["text", "image"]}},
        "openai/gpt-3.5-turbo": {"modalities": {"input": ["text"]}},
        "google/gemini-2.0-flash": {"modalities": {"input": ["text", "image"]}},
        "meta/llama-3.3-70b-instruct": {"modalities": {"input": ["text"]}},
    }

    with patch("renai.utils.models_dev.get_models_catalog", return_value=mock_catalog):
        # Direct matches
        assert is_vision_supported("openai/gpt-4o") is True
        assert is_vision_supported("openai/gpt-3.5-turbo") is False

        # Suffix matches
        assert is_vision_supported("gpt-4o") is True
        assert is_vision_supported("gpt-3.5-turbo") is False

        # Tags and prefix aliases
        assert is_vision_supported("google/gemini-2.0-flash:free") is True
        assert is_vision_supported("meta-llama/Llama-3.3-70B-Instruct") is False
        assert is_vision_supported("openrouter/google/gemini-2.0-flash") is True

        # Unknown models
        assert is_vision_supported("unknown/model") is None


def test_filter_vision_models():
    from renai.utils.models_dev import filter_vision_models

    mock_catalog = {
        "openai/gpt-4o": {"modalities": {"input": ["text", "image"]}},
        "openai/gpt-3.5-turbo": {"modalities": {"input": ["text"]}},
        "google/gemini-2.0-flash": {"modalities": {"input": ["text", "image"]}},
        "meta/llama-3.3-70b-instruct": {"modalities": {"input": ["text"]}},
    }

    with patch("renai.utils.models_dev.get_models_catalog", return_value=mock_catalog):
        models = [
            "openai/gpt-4o",
            "openai/gpt-3.5-turbo",
            "google/gemini-2.0-flash",
            "meta/llama-3.3-70b-instruct",
            "custom-local-model",
        ]
        filtered = filter_vision_models(models)
        assert "openai/gpt-4o" in filtered
        assert "google/gemini-2.0-flash" in filtered
        assert "custom-local-model" in filtered  # Unknown retained
        assert "openai/gpt-3.5-turbo" not in filtered
        assert "meta/llama-3.3-70b-instruct" not in filtered


def test_is_openai_supported_provider():
    from renai.utils.models_dev import is_openai_supported_provider

    # Known providers
    assert is_openai_supported_provider("openai", {}) is True
    assert is_openai_supported_provider("deepinfra", {}) is True
    assert is_openai_supported_provider("openrouter", {}) is True
    assert is_openai_supported_provider("groq", {}) is True

    # npm package matching
    assert is_openai_supported_provider("custom1", {"npm": "@ai-sdk/openai-compatible"}) is True
    assert is_openai_supported_provider("custom2", {"npm": "@ai-sdk/openai"}) is True

    # API path matching
    assert (
        is_openai_supported_provider(
            "custom3", {"npm": "other", "api": "https://api.example.com/v1"}
        )
        is True
    )

    # Excluded native non-openai providers
    assert is_openai_supported_provider("anthropic", {"npm": "@ai-sdk/anthropic"}) is False
    assert (
        is_openai_supported_provider("amazon-bedrock", {"npm": "@ai-sdk/amazon-bedrock"}) is False
    )
    assert is_openai_supported_provider("google-vertex", {"npm": "@ai-sdk/google-vertex"}) is False


def test_get_full_catalog_openai_only_filtering(tmp_path):
    cache_file = tmp_path / "models_dev_cache.json"
    mock_data = {
        "models": {
            "openai/gpt-4o": {"id": "openai/gpt-4o"},
            "anthropic/claude-3": {"id": "anthropic/claude-3"},
        },
        "providers": {
            "openai": {"id": "openai", "npm": "@ai-sdk/openai"},
            "anthropic": {"id": "anthropic", "npm": "@ai-sdk/anthropic"},
        },
    }

    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(mock_data, f)

    with patch("renai.utils.models_dev.CACHE_FILE", cache_file):
        # Default openai_only=True should filter out anthropic
        filtered = get_full_catalog(openai_only=True)
        assert "openai" in filtered["providers"]
        assert "anthropic" not in filtered["providers"]
        assert "openai/gpt-4o" in filtered["models"]
        assert "anthropic/claude-3" not in filtered["models"]

        # openai_only=False should return all
        raw = get_full_catalog(openai_only=False)
        assert "anthropic" in raw["providers"]
        assert "anthropic/claude-3" in raw["models"]


def test_non_json_200_body_falls_back_to_stale_cache(tmp_path):
    """A 200 response with a non-JSON body must fall back to the stale cache."""
    cache_file = tmp_path / "models_dev_cache.json"
    mock_data = {
        "models": {"prov/vision-model": {"modalities": {"input": ["text", "image"]}}},
        "providers": {"prov": {"id": "prov"}},
    }
    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(mock_data, f)

    bad_response = MagicMock()
    bad_response.status_code = 200
    bad_response.json.side_effect = json.JSONDecodeError("bad body", "<html>", 0)

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("httpx.get", return_value=bad_response),
    ):
        models = get_models_catalog()
        assert models == mock_data["models"]


def test_is_vision_supported_basename_collision_is_provider_scoped():
    """Basename collisions across providers resolve to the queried provider's flag."""
    mock_catalog = {
        "prov-a/shared-model": {"modalities": {"input": ["text", "image"]}},
        "prov-b/shared-model": {"modalities": {"input": ["text"]}},
    }

    with patch("renai.utils.models_dev.get_models_catalog", return_value=mock_catalog):
        assert is_vision_supported("prov-a/shared-model") is True
        assert is_vision_supported("prov-b/shared-model") is False
        # Bare name without a provider prefix keeps the global basename fallback.
        assert is_vision_supported("shared-model") is True
        # Unknown provider with the same basename yields unknown, not prov-a's flag.
        assert is_vision_supported("prov-c/shared-model") is None


def _write_catalog_cache(cache_file, data):
    with cache_file.open("w", encoding="utf-8") as f:
        json.dump(data, f)


def _unavailable_warning_records(caplog):
    return [r for r in caplog.records if "models.dev catalog unavailable" in r.getMessage()]


def test_is_catalog_available_false_when_no_cache_and_fetches_fail(tmp_path, caplog):
    cache_file = tmp_path / "models_dev_cache.json"
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None),
        patch("renai.utils.models_dev._fetch_models_json", return_value=None),
    ):
        assert is_catalog_available() is False
        assert is_catalog_available() is False

    warnings = _unavailable_warning_records(caplog)
    assert len(warnings) == 1
    assert warnings[0].levelname == "WARNING"


def test_is_catalog_available_true_for_fresh_cache_without_warning(tmp_path, caplog):
    cache_file = tmp_path / "models_dev_cache.json"
    _write_catalog_cache(
        cache_file,
        {
            "models": {
                "openai/gpt-4o": {"modalities": {"input": ["text", "image"]}},
            },
            "providers": {"openai": {"id": "openai", "npm": "@ai-sdk/openai"}},
        },
    )
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json") as mock_fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json") as mock_fetch_models,
    ):
        assert is_catalog_available() is True

    mock_fetch_catalog.assert_not_called()
    mock_fetch_models.assert_not_called()
    assert _unavailable_warning_records(caplog) == []


def test_is_catalog_available_true_for_stale_cache_fallback_without_warning(tmp_path, caplog):
    cache_file = tmp_path / "models_dev_cache.json"
    _write_catalog_cache(
        cache_file,
        {
            "models": {
                "openai/gpt-4o": {"modalities": {"input": ["text", "image"]}},
            },
            "providers": {"openai": {"id": "openai", "npm": "@ai-sdk/openai"}},
        },
    )
    stale_mtime = time.time() - CACHE_EXPIRY - 60
    os.utime(cache_file, (stale_mtime, stale_mtime))
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None),
        patch("renai.utils.models_dev._fetch_models_json", return_value=None),
    ):
        assert is_catalog_available() is True

    assert _unavailable_warning_records(caplog) == []


def test_offline_lookups_do_not_refetch_catalog_within_failure_ttl(tmp_path, caplog):
    """Guard + warning-panel lookups share one failed fetch round (#369).

    Offline with no cache, each endpoint must be attempted exactly once per
    TTL window no matter how many catalog lookups the run performs.
    """
    cache_file = tmp_path / "models_dev_cache.json"
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        # The startup pair: vision guard lookup, then warning-panel check.
        assert is_vision_supported("openai/gpt-4o") is None
        assert is_catalog_available() is False
        assert get_models_catalog() == {}

    fetch_catalog.assert_called_once()
    fetch_models.assert_called_once()
    assert len(_unavailable_warning_records(caplog)) == 1


def test_queued_caller_reuses_fresh_cache_written_by_lock_winner(tmp_path):
    """A caller queued on the fetch lock reuses the winner's fresh cache.

    Simulates the queued caller without threads: its pre-lock freshness
    check runs before the winner writes the cache (``False``), and its
    in-lock recheck runs after (``True``), so it must serve the fresh
    cache instead of paying for a second fetch round.
    """
    cache_file = tmp_path / "models_dev_cache.json"
    payload = {
        "models": {"openai/gpt-4o": {"modalities": {"input": ["text", "image"]}}},
        "providers": {"openai": {"id": "openai", "npm": "@ai-sdk/openai"}},
    }
    _write_catalog_cache(cache_file, payload)

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._cache_is_fresh", side_effect=[False, True]),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        assert get_full_catalog(openai_only=False) == payload

    fetch_catalog.assert_not_called()
    fetch_models.assert_not_called()


def test_concurrent_catalog_callers_share_single_fetch_round(tmp_path):
    """Real threads racing the fetch lock pay for one fetch round (#373).

    The lock winner blocks inside the fetch while the other callers queue;
    on release every caller must serve the winner's payload (fresh-cache
    recheck inside the lock) with exactly one catalog fetch and no
    models.json fallback.
    """
    cache_file = tmp_path / "models_dev_cache.json"
    payload = {
        "models": {"openai/gpt-4o": {"modalities": {"input": ["text", "image"]}}},
        "providers": {"openai": {"id": "openai", "npm": "@ai-sdk/openai"}},
    }
    fetch_started = threading.Event()
    release_fetch = threading.Event()

    def _blocking_fetch():
        fetch_started.set()
        assert release_fetch.wait(timeout=10)
        return payload

    results: list[dict] = []
    errors: list[Exception] = []
    start_barrier = threading.Barrier(4)

    def _call():
        try:
            start_barrier.wait(timeout=10)
            results.append(get_full_catalog(openai_only=False))
        except Exception as exc:  # surfaced by the assertion below
            errors.append(exc)

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch(
            "renai.utils.models_dev._fetch_catalog_json", side_effect=_blocking_fetch
        ) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        threads = [threading.Thread(target=_call) for _ in range(4)]
        for thread in threads:
            thread.start()
        assert fetch_started.wait(timeout=10)
        time.sleep(0.2)  # let the other callers queue on the fetch lock
        release_fetch.set()
        for thread in threads:
            thread.join(timeout=10)
            assert not thread.is_alive()

    assert errors == []
    assert results == [payload] * 4
    fetch_catalog.assert_called_once()
    fetch_models.assert_not_called()


def test_concurrent_catalog_callers_share_single_failure_round(tmp_path):
    """Queued callers reuse the winner's memoized failure instead of refetching (#373)."""
    cache_file = tmp_path / "models_dev_cache.json"
    fetch_started = threading.Event()
    release_fetch = threading.Event()

    def _blocking_fail():
        fetch_started.set()
        assert release_fetch.wait(timeout=10)

    results: list[dict] = []
    errors: list[Exception] = []
    start_barrier = threading.Barrier(4)

    def _call():
        try:
            start_barrier.wait(timeout=10)
            results.append(get_full_catalog(openai_only=False))
        except Exception as exc:  # surfaced by the assertion below
            errors.append(exc)

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch(
            "renai.utils.models_dev._fetch_catalog_json", side_effect=_blocking_fail
        ) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        threads = [threading.Thread(target=_call) for _ in range(4)]
        for thread in threads:
            thread.start()
        assert fetch_started.wait(timeout=10)
        time.sleep(0.2)  # let the other callers queue on the fetch lock
        release_fetch.set()
        for thread in threads:
            thread.join(timeout=10)
            assert not thread.is_alive()

    assert errors == []
    assert results == [{"models": {}, "providers": {}}] * 4
    fetch_catalog.assert_called_once()
    fetch_models.assert_called_once()


def test_force_refresh_bypasses_fetch_failure_ttl(tmp_path):
    """An explicit refresh always retries, even inside the failure TTL (#369)."""
    cache_file = tmp_path / "models_dev_cache.json"

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        assert is_catalog_available() is False
        assert is_catalog_available(force_refresh=True) is False

    assert fetch_catalog.call_count == 2
    assert fetch_models.call_count == 2


def test_providers_only_cache_is_loaded_but_unavailable(tmp_path, caplog):
    """Providers-only payload: loaded for the loader, unavailable for models (#369).

    No unavailable warning fires (the catalog loaded and provider consumers
    can use it), but ``is_catalog_available`` is False because the
    OpenAI-compatible models view is empty.
    """
    cache_file = tmp_path / "models_dev_cache.json"
    providers = {"anthropic": {"id": "anthropic", "npm": "@ai-sdk/anthropic"}}
    _write_catalog_cache(cache_file, {"providers": providers, "models": {}})
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json") as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json") as fetch_models,
    ):
        assert get_providers_catalog(openai_only=False) == providers
        assert is_catalog_available() is False

    fetch_catalog.assert_not_called()
    fetch_models.assert_not_called()
    assert _unavailable_warning_records(caplog) == []


def test_fetch_failure_ttl_expiry_allows_refetch(tmp_path):
    """After FETCH_FAILURE_TTL_SEC the memo expires and endpoints are retried (#369)."""
    cache_file = tmp_path / "models_dev_cache.json"

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        assert is_catalog_available() is False
        # Backdate the failure past the TTL (monotonic clock, no sleep).
        models_dev._catalog_fetch_failure_state["failed_at"] = (
            time.monotonic() - models_dev.FETCH_FAILURE_TTL_SEC - 1
        )
        assert is_catalog_available() is False

    assert fetch_catalog.call_count == 2
    assert fetch_models.call_count == 2


def test_successful_fetch_clears_failure_memo(tmp_path):
    """A successful fetch after a failure clears the memo (#369)."""
    cache_file = tmp_path / "models_dev_cache.json"
    payload = {
        "models": {"openai/gpt-4o": {"modalities": {"input": ["text", "image"]}}},
        "providers": {"openai": {"id": "openai", "npm": "@ai-sdk/openai"}},
    }

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None),
    ):
        assert is_catalog_available() is False
        assert models_dev._catalog_fetch_failure_state["failed_at"] is not None

        fetch_catalog.return_value = payload
        assert is_catalog_available(force_refresh=True) is True
        assert models_dev._catalog_fetch_failure_state["failed_at"] is None

        # The fresh cache now serves without further fetches.
        calls_after_success = fetch_catalog.call_count
        assert is_catalog_available() is True
        assert fetch_catalog.call_count == calls_after_success


def test_fetch_failure_memo_is_keyed_by_cache_file(tmp_path):
    """A failure memoized for one cache file must not suppress another (#369)."""
    cache_a = tmp_path / "a" / "models_dev_cache.json"
    cache_b = tmp_path / "b" / "models_dev_cache.json"

    with (
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None),
    ):
        with patch("renai.utils.models_dev.CACHE_FILE", cache_a):
            assert is_catalog_available() is False
        with patch("renai.utils.models_dev.CACHE_FILE", cache_b):
            assert is_catalog_available() is False

    assert fetch_catalog.call_count == 2


def test_expired_providers_only_cache_falls_back_without_warning(tmp_path, caplog):
    """Stale providers-only cache: served as loaded, still unavailable (#369).

    Fetch fails, the stale payload is returned to provider consumers, no
    unavailable warning fires, and the memoized failure suppresses a
    second fetch round within the TTL.
    """
    cache_file = tmp_path / "models_dev_cache.json"
    providers = {"anthropic": {"id": "anthropic", "npm": "@ai-sdk/anthropic"}}
    _write_catalog_cache(cache_file, {"providers": providers, "models": {}})
    stale_mtime = time.time() - CACHE_EXPIRY - 60
    os.utime(cache_file, (stale_mtime, stale_mtime))
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with (
        patch("renai.utils.models_dev.CACHE_FILE", cache_file),
        patch("renai.utils.models_dev._fetch_catalog_json", return_value=None) as fetch_catalog,
        patch("renai.utils.models_dev._fetch_models_json", return_value=None) as fetch_models,
    ):
        assert get_providers_catalog(openai_only=False) == providers
        assert is_catalog_available() is False

    fetch_catalog.assert_called_once()
    fetch_models.assert_called_once()
    assert _unavailable_warning_records(caplog) == []


def test_is_catalog_available_false_for_filtered_empty_view(tmp_path, caplog):
    cache_file = tmp_path / "models_dev_cache.json"
    raw = {
        "models": {
            "anthropic/claude-3": {"modalities": {"input": ["text", "image"]}},
        },
        "providers": {"anthropic": {"id": "anthropic", "npm": "@ai-sdk/anthropic"}},
    }
    _write_catalog_cache(cache_file, raw)
    caplog.set_level("WARNING", logger="renai.utils.models_dev")

    with patch("renai.utils.models_dev.CACHE_FILE", cache_file):
        assert get_full_catalog(openai_only=False)["models"]
        assert is_catalog_available() is False

    assert _unavailable_warning_records(caplog) == []
