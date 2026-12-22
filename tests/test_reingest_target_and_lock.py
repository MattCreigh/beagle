"""Single-flight RAG lock and default reingest target tests (P0-1 / P0-2)."""

from __future__ import annotations

from pathlib import Path

from beagle.infrastructure._locks import cross_process_lock


def test_cross_process_lock_is_single_flight(tmp_path, monkeypatch):
    monkeypatch.setenv("BEAGLE_RAG_LOCK", str(tmp_path / "instance_rag.lock"))
    with cross_process_lock() as first:
        assert first is True
        with cross_process_lock() as second:
            assert second is False
    with cross_process_lock() as third:
        assert third is True


def test_default_reingest_target_never_site_packages(tmp_path, monkeypatch):
    from beagle.context import rag_staleness as rs

    monkeypatch.delenv("BEAGLE_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("BEAGLE_CONFIG_ROOT", str(tmp_path / "no-config"))
    site = tmp_path / "site-packages" / "beagle"
    site.mkdir(parents=True)
    monkeypatch.chdir(site)
    assert rs._default_reingest_target() == str(Path.home() / "Projects" / "beagle")

    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("BEAGLE_PROJECT_ROOT", str(proj))
    assert rs._default_reingest_target() == str(proj.resolve())
