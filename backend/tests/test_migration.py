import os
import subprocess
import sys
from pathlib import Path

import sqlalchemy as sa


def test_fresh_database_migrates_to_head(tmp_path):
    db = tmp_path / "healops.db"
    env = {**os.environ, "HEALOPS_DB_URL": f"sqlite:///{db}"}
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    with sa.create_engine(f"sqlite:///{db}").connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == "0003"
        columns = {c["name"] for c in sa.inspect(conn).get_columns("containers")}
        assert "failure_streak" in columns
        assert "patch_jobs" in sa.inspect(conn).get_table_names()


def test_existing_0002_database_gains_patch_jobs(tmp_path):
    db = tmp_path / "old.db"
    env = {**os.environ, "HEALOPS_DB_URL": f"sqlite:///{db}"}
    backend = Path(__file__).resolve().parents[1]

    def alembic(*args):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=backend, env=env, capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", "0002")
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:  # simulate a database created before patch jobs existed
        conn.execute(sa.text("DROP TABLE patch_jobs"))
    alembic("upgrade", "head")
    with engine.connect() as conn:
        assert "patch_jobs" in sa.inspect(conn).get_table_names()
    engine.dispose()
