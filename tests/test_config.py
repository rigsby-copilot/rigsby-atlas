"""Where Atlas keeps its data: ATLAS_HOME, else a checkout's data/, else ~/.local/share/atlas (pip)."""
from pathlib import Path

from atlas import config
from atlas.config import Settings


def test_atlas_home_wins_and_every_path_follows_it(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path / "atlas"))
    s = Settings()
    assert s.data_dir == tmp_path / "atlas"
    assert s.db_path == tmp_path / "atlas" / "atlas.db"
    assert s.token_path == tmp_path / "atlas" / "api_token.txt"
    assert s.graphml_path == tmp_path / "atlas" / "networks" / "bengaluru_drive.graphml"
    assert s.network_cache_path.parent == tmp_path / "atlas" / "networks"
    assert s.tls_dir == tmp_path / "atlas" / "tls"


def test_a_checkout_keeps_its_data_folder(monkeypatch):
    monkeypatch.delenv("ATLAS_HOME", raising=False)
    assert Settings().data_dir == config.ROOT / "data"      # these tests run from the checkout


def test_installed_with_pip_it_uses_the_users_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("ATLAS_HOME", raising=False)
    monkeypatch.setattr(config, "ROOT", tmp_path / "site-packages")   # no pyproject.toml beside it
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    assert config.default_home() == tmp_path / "share" / "atlas"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert config.default_home() == Path.home() / ".local" / "share" / "atlas"


def test_explicit_paths_and_ATLAS_DB_PATH_still_win(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_HOME", str(tmp_path))
    assert Settings(db_path=tmp_path / "x.db").db_path == tmp_path / "x.db"
    monkeypatch.setenv("ATLAS_DB_PATH", str(tmp_path / "y.db"))
    assert Settings().db_path == tmp_path / "y.db"
