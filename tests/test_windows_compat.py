"""Windows-compatibility and cross-platform regression tests."""

from __future__ import annotations

import io
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.db as db_mod
import backend.main as main_mod
from py_dashboard import data_access as da
from scripts import generate_report
from scripts import pull_drax_supplier_compensation as drax_script


def _make_seeded_zip(zip_path: Path, party_id: str = "HAVEN") -> None:
    """Create a minimal valid SQLite DB with one party_daily_settlement row and zip it."""
    staging_db = zip_path.parent / "_staging_seed.db"
    db_mod.init_db(staging_db)
    with db_mod.get_conn(staging_db) as conn:
        conn.execute(
            """
            INSERT INTO ingested_days (
                settlement_date, run_type, has_bmu_sp, has_party_level,
                has_sp_level, has_sbmu_baselines, ingested_at
            ) VALUES ('2026-10-01', 'SF', 1, 1, 1, 0, '2026-10-02T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO party_daily_settlement (
                settlement_date, party_id, run_type, sccp, scvp
            ) VALUES ('2026-10-01', ?, 'SF', 1234.5, 678.9)
            """,
            (party_id,),
        )

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(staging_db, arcname="vtp_analysis.db")

    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{staging_db}{suffix}")
        candidate.unlink(missing_ok=True)


class TestInitDbConnectionClosure:
    def test_init_db_explicitly_closes_connection_and_allows_unlink(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "wal_close_test.db"
        closed_flags: list[bool] = []
        real_connect = sqlite3.connect

        class TrackingConnection(sqlite3.Connection):
            def close(self) -> None:
                closed_flags.append(True)
                super().close()

        def tracked_connect(*args, **kwargs):
            kwargs["factory"] = TrackingConnection
            return real_connect(*args, **kwargs)

        monkeypatch.setattr(db_mod.sqlite3, "connect", tracked_connect)

        db_mod.init_db(db_path)

        assert closed_flags == [True], "init_db() must explicitly close its SQLite connection"
        assert db_path.exists()

        # On Windows (and macOS/Linux), unlinking the DB + WAL/SHM sidecars immediately
        # requires all open handles to have been closed.
        for suffix in ("", "-wal", "-shm"):
            sidecar = Path(f"{db_path}{suffix}")
            if sidecar.exists():
                sidecar.unlink()
        assert not db_path.exists()


class TestEnsureDbReady:
    def test_py_dashboard_reexports_single_implementation(self) -> None:
        assert da.ensure_db_ready is db_mod.ensure_db_ready

    def test_extracts_local_zip_in_tmp_path_cleanly(self, tmp_path: Path) -> None:
        zip_path = tmp_path / "vtp_analysis_db.zip"
        _make_seeded_zip(zip_path)

        target_db = tmp_path / "vtp_analysis.db"
        assert not target_db.exists()

        resolved = db_mod.ensure_db_ready(target_db)
        assert resolved == target_db
        assert target_db.exists()
        assert not (tmp_path / "vtp_analysis.db.extracting").exists()

        with db_mod.get_conn(target_db) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM ingested_days").fetchone()[0]
        assert cnt == 1

    def test_custom_vtp_db_path_does_not_extract_bundled_repo_zip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Place a fake "repo default" zip in one directory and point DEFAULT_DB_PATH there.
        default_dir = tmp_path / "repo_data"
        default_dir.mkdir()
        _make_seeded_zip(default_dir / "vtp_analysis_db.zip")
        monkeypatch.setattr(db_mod, "DEFAULT_DB_PATH", default_dir / "vtp_analysis.db")

        # Point VTP_DB_PATH to an unrelated empty temp directory (no zip alongside it).
        custom_dir = tmp_path / "isolated_test"
        custom_db = custom_dir / "empty_test.db"
        monkeypatch.setenv("VTP_DB_PATH", str(custom_db))

        resolved = db_mod.ensure_db_ready()
        assert resolved == custom_db
        assert custom_db.exists()

        # Must NOT have extracted the default repo zip into the custom path.
        with db_mod.get_conn(custom_db) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM ingested_days").fetchone()[0]
        assert cnt == 0

    def test_explicit_custom_db_path_does_not_extract_bundled_repo_zip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        default_dir = tmp_path / "repo_data"
        default_dir.mkdir()
        _make_seeded_zip(default_dir / "vtp_analysis_db.zip")
        monkeypatch.setattr(db_mod, "DEFAULT_DB_PATH", default_dir / "vtp_analysis.db")
        monkeypatch.delenv("VTP_DB_PATH", raising=False)

        custom_db = tmp_path / "other_dir" / "custom.db"
        resolved = db_mod.ensure_db_ready(custom_db)
        assert resolved == custom_db
        assert custom_db.exists()

        with db_mod.get_conn(custom_db) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM ingested_days").fetchone()[0]
        assert cnt == 0

    def test_default_target_extracts_bundled_zip_when_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        default_dir = tmp_path / "repo_data"
        default_dir.mkdir()
        _make_seeded_zip(default_dir / "vtp_analysis_db.zip")
        default_db = default_dir / "vtp_analysis.db"
        monkeypatch.setattr(db_mod, "DEFAULT_DB_PATH", default_db)
        monkeypatch.delenv("VTP_DB_PATH", raising=False)

        resolved = db_mod.ensure_db_ready()
        assert resolved == default_db
        assert default_db.exists()

        with db_mod.get_conn(default_db) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM ingested_days").fetchone()[0]
        assert cnt == 1


class TestFastApiLifespanAndReportBootstrap:
    def test_fastapi_lifespan_calls_ensure_db_ready_and_extracts_zip(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_seeded_zip(tmp_path / "vtp_analysis_db.zip")
        target_db = tmp_path / "vtp_analysis.db"
        monkeypatch.setenv("VTP_DB_PATH", str(target_db))

        called: list[bool] = []
        orig_ensure = db_mod.ensure_db_ready

        def spy_ensure(db_path: Path | None = None) -> Path:
            called.append(True)
            return orig_ensure(db_path)

        monkeypatch.setattr(main_mod, "ensure_db_ready", spy_ensure)

        with TestClient(main_mod.app) as client:
            resp = client.get("/api/status")
            assert resp.status_code == 200
            assert resp.json()["granular_days"] == 1

        assert called == [True]
        assert target_db.exists()

    def test_generate_report_calls_ensure_db_ready(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called: list[bool] = []

        class _StopAfterBootstrap(RuntimeError):
            pass

        def spy_ensure() -> Path:
            called.append(True)
            raise _StopAfterBootstrap("bootstrap verified")

        monkeypatch.setattr(generate_report, "ensure_db_ready", spy_ensure)

        with pytest.raises(_StopAfterBootstrap):
            generate_report.build_report("2026-10-01", "2026-10-02")

        assert called == [True]


class TestPullDraxScriptCrossPlatform:
    def test_no_hardcoded_tmp_and_explicit_utf8_in_source(self) -> None:
        source = Path(drax_script.__file__).read_text(encoding="utf-8")
        assert '"/tmp/' not in source
        assert "'/tmp/" not in source
        assert "tempfile.gettempdir()" in source
        assert "shutil.copyfileobj" in source
        assert source.count('encoding="utf-8"') >= 2

    def test_load_cached_streams_zip_to_tempdir_and_reads_utf8_csv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        zip_path = data_dir / "vtp_analysis_db.zip"
        _make_seeded_zip(zip_path, party_id="HAVEN")

        fake_temp = tmp_path / "os_temp"
        fake_temp.mkdir()
        csv_path = tmp_path / "reports" / "drax_haven_daily_sccp.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text(
            "date,run_type,sccp,scvp,ssc,implied_mwh\n"
            "2026-10-02,SF,250.0,100.0,106.47,2.3481\n",
            encoding="utf-8",
        )

        monkeypatch.setattr(drax_script, "OUT_CSV", csv_path)
        monkeypatch.setattr(drax_script, "DB_PATH", data_dir / "missing.db")
        monkeypatch.setattr(drax_script, "DB_ZIP", zip_path)
        monkeypatch.setattr(drax_script.tempfile, "gettempdir", lambda: str(fake_temp))

        records = drax_script.load_cached()

        assert "2026-10-01" in records
        assert records["2026-10-01"]["sccp"] == pytest.approx(1234.5)
        assert "2026-10-02" in records
        assert records["2026-10-02"]["sccp"] == pytest.approx(250.0)

        cached_db = fake_temp / "vtp_analysis_drax_cache.db"
        assert cached_db.exists()
        assert not (fake_temp / "vtp_analysis_drax_cache.db.extracting").exists()
        # Verify the SQLite connection was closed and the extracted cache can be removed cleanly
        cached_db.unlink()
        assert not cached_db.exists()

    def test_safe_print_handles_ascii_stdout_and_preserves_utf8(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 1. UTF-8 stream preserves '£'
        utf8_buf = io.BytesIO()
        utf8_stream = io.TextIOWrapper(utf8_buf, encoding="utf-8")
        monkeypatch.setattr(sys, "stdout", utf8_stream)
        drax_script._safe_print("Net sccp: £1,234.56")
        utf8_stream.flush()
        assert "£1,234.56" in utf8_buf.getvalue().decode("utf-8")

        # 2. Strict ASCII stream falls back cleanly instead of raising UnicodeEncodeError
        ascii_buf = io.BytesIO()
        ascii_stream = io.TextIOWrapper(ascii_buf, encoding="ascii", errors="strict")
        monkeypatch.setattr(sys, "stdout", ascii_stream)
        drax_script._safe_print("Net sccp: £1,234.56")
        ascii_stream.flush()
        assert "GBP 1,234.56" in ascii_buf.getvalue().decode("ascii")
