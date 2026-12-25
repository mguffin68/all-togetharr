"""Task 126: the optional GeoIP database path setting."""

from pathlib import Path

from all_togetharr.platform.settings import Settings


def test_geoip_path_defaults_to_none():
    assert Settings().geoip_path is None


def test_geoip_path_is_read_from_the_environment(monkeypatch, tmp_path):
    path = tmp_path / "geoip" / "country.mmdb"
    monkeypatch.setenv("GEOIP_PATH", str(path))

    settings = Settings()

    assert settings.geoip_path == path
    assert isinstance(settings.geoip_path, Path)
