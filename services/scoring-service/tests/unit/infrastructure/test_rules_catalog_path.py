from __future__ import annotations

from pathlib import Path

import pytest

from scoring.infrastructure.config.settings import Settings
from scoring.main import create_app

_DB = "postgresql+asyncpg://u:p@localhost:5432/db"


def test_default_rules_path_points_to_the_shipped_catalog() -> None:
    path = Path(Settings(_env_file=None).rules_path)

    assert path.is_absolute()
    assert path.is_file()
    assert path.parts[-2:] == ("rules", "rules.yaml")


def test_default_rules_path_does_not_depend_on_the_working_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    assert Path(Settings(_env_file=None).rules_path).is_file()


def test_app_refuses_to_start_without_the_rules_catalog(tmp_path) -> None:
    missing = tmp_path / "nope.yaml"

    with pytest.raises(RuntimeError, match="Rules catalog not found"):
        create_app(Settings(_env_file=None, database_url=_DB, rules_path=str(missing)))
