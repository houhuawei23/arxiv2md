"""audit5 S5 settings-loader regression tests (G4-2, T-8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arxiv2md_beta.config import loader


@pytest.fixture(autouse=True)
def _fresh_settings_cache():
    loader.reset_settings_cache()
    yield
    loader.reset_settings_cache()


class TestCacheKeySensitivity:
    """audit5 G4-2: cached settings must track what actually feeds them.

    The key only held (user_path, environment): env-var changes and YAML
    edits inside one process returned the stale object forever.
    """

    def test_env_change_invalidates_cache(self) -> None:
        s1 = loader.load_settings()
        assert s1.http.fetch_timeout_s != 99.0
        import os

        os.environ["ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S"] = "99.0"
        try:
            s2 = loader.load_settings()
            assert s2.http.fetch_timeout_s == 99.0
        finally:
            import os

            os.environ.pop("ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S", None)

    def test_user_file_mtime_invalidates_cache(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yml"
        cfg.write_text("http:\n  fetch_max_retries: 1\n", encoding="utf-8")
        s1 = loader.load_settings(config_path=cfg)
        assert s1.http.fetch_max_retries == 1
        # Different content length, not just a different value: two same-size
        # rewrites can land in one mtime granule, and the cache key would then
        # legitimately see "unchanged" (observed as a ~1/3 full-suite flake).
        cfg.write_text("http:\n  fetch_max_retries: 77\n", encoding="utf-8")
        s2 = loader.load_settings(config_path=cfg)
        assert s2.http.fetch_max_retries == 77


class TestEnvStringEscape:
    """audit5 T-8: quoted env values stay strings."""

    def test_quoted_value_not_coerced(self) -> None:
        import os

        os.environ["ARXIV2MD_BETA_HTTP__USER_AGENT"] = '"true"'
        try:
            overlay = loader.env_overlay_from_os()
            assert overlay["http"]["user_agent"] == "true"
        finally:
            import os

            os.environ.pop("ARXIV2MD_BETA_HTTP__USER_AGENT", None)

    def test_leading_zero_not_octal_int(self) -> None:
        import os

        os.environ["ARXIV2MD_BETA_HTTP__LOG_PREFIX"] = '"007"'
        try:
            overlay = loader.env_overlay_from_os()
            assert overlay["http"]["log_prefix"] == "007"
        finally:
            import os

            os.environ.pop("ARXIV2MD_BETA_HTTP__LOG_PREFIX", None)


class TestNoPhantomCacheDirValidator:
    """audit5 T-7: ``expand_cache_dir`` was a no-op validator in name only.

    Real expansion lives in ``CacheSection.resolved_cache_path``; the raw
    ``dir`` value must pass through the model untouched.
    """

    def test_dir_value_preserved_verbatim(self) -> None:
        from arxiv2md_beta.config.schema import CacheSection

        c = CacheSection(dir="~/cache WITH spaces/", ttl_seconds=1)
        assert c.dir == "~/cache WITH spaces/"

    def test_validator_removed(self) -> None:
        from arxiv2md_beta.config.schema import CacheSection

        assert not hasattr(CacheSection, "expand_cache_dir")


class TestEnvUnknownKeyWarning:
    """audit5 T-8: unknown env overlay keys must warn like YAML ones do."""

    def test_unknown_env_key_warns(self, monkeypatch) -> None:
        import os

        os.environ["ARXIV2MD_BETA_OUTPUTS__TYPO"] = "1"
        warnings: list[str] = []
        monkeypatch.setattr(loader.logger, "warning", lambda msg, *a, **k: warnings.append(msg))
        try:
            loader.load_settings(force_reload=True)
            assert any("'outputs'" in msg for msg in warnings)
        finally:
            import os

            os.environ.pop("ARXIV2MD_BETA_OUTPUTS__TYPO", None)


def test_config_path_env_is_not_a_config_key() -> None:
    import os

    os.environ["ARXIV2MD_BETA_CONFIG_PATH"] = "/tmp/x.yml"
    try:
        overlay = loader.env_overlay_from_os()
        assert "config_path" not in overlay
    finally:
        os.environ.pop("ARXIV2MD_BETA_CONFIG_PATH", None)


def test_user_yaml_environment_selects_profile(tmp_path: Path) -> None:
    """app.environment in user YAML must apply that profile, not just report it."""
    user = tmp_path / "config.yml"
    user.write_text("app:\n  environment: test\n", encoding="utf-8")
    s = loader.load_settings(config_path=user)
    assert s.app.environment == "test"
    # environments/test.yml sets cache.ttl_seconds: 0, differing from production.
    assert s.cache.ttl_seconds == 0
