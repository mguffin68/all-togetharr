"""Stage 3 A2: the Alembic CLI (env.py's own-engine branch) is protected too.

These tests drive the real ``python -m alembic`` command line against a
temporary copy of the migrations folder, with ``CONFIG_DIR`` pointing at a
tmp_path database, so ``env.py`` takes the branch that creates its own
engine (no ``config.attributes["connection"]``).
"""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine

from tests.test_ms_a1 import (
    copy_migrations,
    count_rows,
    current_revision,
    head_revision,
    rebuild_upgrade_lines,
    seed_user_title_session_request,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def write_revision_both(dest, revision_id, down_revision, upgrade_lines, downgrade_lines):
    def body(lines):
        return "\n".join(lines) if lines else "    pass"

    (dest / "versions" / f"{revision_id}.py").write_text(
        f'''"""Temporary A2 revision."""

from collections.abc import Sequence

from alembic import op

revision: str = "{revision_id}"
down_revision: str | None = "{down_revision}"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
{body(upgrade_lines)}


def downgrade() -> None:
{body(downgrade_lines)}
'''
    )


def run_cli(tmp_path, dest, config_dir, *args):
    ini_path = tmp_path / "alembic-test.ini"
    ini_path.write_text(f"[alembic]\nscript_location = {dest}\n")
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ini_path), *args],
        cwd=BACKEND_DIR,
        env={**os.environ, "CONFIG_DIR": str(config_dir)},
        capture_output=True,
        text=True,
    )


def db_engine(config_dir):
    return create_engine(f"sqlite:///{config_dir / 'all-togetharr.db'}")


def test_cli_upgrade_rebuild_users_keeps_sessions_and_requests(tmp_path):
    config_dir = tmp_path / "config"
    dest = copy_migrations(tmp_path)
    result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = db_engine(config_dir)
    try:
        seed_user_title_session_request(engine)
        write_revision_both(
            dest,
            "0099_ms_a2_rebuild_users",
            head_revision(),
            rebuild_upgrade_lines(engine, "users"),
            [],
        )
        result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
        assert result.returncode == 0, result.stderr

        assert count_rows(engine, "users") == 1
        assert count_rows(engine, "sessions") == 1
        assert count_rows(engine, "requests") == 1
        assert current_revision(engine) == "0099_ms_a2_rebuild_users"
    finally:
        engine.dispose()


def test_cli_downgrade_rebuild_users_keeps_sessions_and_requests(tmp_path):
    config_dir = tmp_path / "config"
    dest = copy_migrations(tmp_path)
    result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = db_engine(config_dir)
    try:
        seed_user_title_session_request(engine)
        # Upgrade is a no-op, so only the downgrade rebuilds users.
        write_revision_both(
            dest,
            "0099_ms_a2_downgrade_rebuild_users",
            head_revision(),
            [],
            rebuild_upgrade_lines(engine, "users"),
        )
        result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
        assert result.returncode == 0, result.stderr
        assert current_revision(engine) == "0099_ms_a2_downgrade_rebuild_users"

        result = run_cli(tmp_path, dest, config_dir, "downgrade", "-1")
        assert result.returncode == 0, result.stderr

        assert count_rows(engine, "users") == 1
        assert count_rows(engine, "sessions") == 1
        assert count_rows(engine, "requests") == 1
        assert current_revision(engine) == head_revision()
    finally:
        engine.dispose()


def test_cli_upgrade_new_violation_fails_and_rolls_back(tmp_path):
    config_dir = tmp_path / "config"
    dest = copy_migrations(tmp_path)
    result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
    assert result.returncode == 0, result.stderr

    write_revision_both(
        dest,
        "0099_ms_a2_new_violation",
        head_revision(),
        [
            '    op.execute("INSERT INTO sessions (id, user_id, token_hash, '
            "created_at, expires_at) VALUES (99, 999, 'badtoken', "
            "'2026-01-01 00:00:00', '2027-01-01 00:00:00')\")"
        ],
        [],
    )
    result = run_cli(tmp_path, dest, config_dir, "upgrade", "head")
    assert result.returncode != 0
    assert "foreign key violations" in result.stderr + result.stdout

    engine = db_engine(config_dir)
    try:
        assert current_revision(engine) == head_revision()
        assert count_rows(engine, "sessions") == 0
    finally:
        engine.dispose()
