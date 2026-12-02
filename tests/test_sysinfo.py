"""Tests for host CPU & memory metrics parsing and API endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from flightdeck.api.app import create_app
from flightdeck.config import ServerConfig, Settings
from flightdeck.sysinfo import (
    compute_cpu_pct,
    parse_proc_meminfo,
    parse_proc_stat,
    parse_vm_stat,
)


def test_compute_cpu_pct_darwin_and_linux() -> None:
    # Darwin tuple: (user, system, idle, nice), idle_index = 2
    assert compute_cpu_pct((100, 50, 800, 0), (140, 80, 1030, 0), idle_index=2) == 23.3
    # Linux tuple: (user, nice, system, idle, iowait, ...), idle_index = 3 (+ iowait at 4)
    assert compute_cpu_pct((100, 0, 50, 800, 10), (150, 0, 75, 900, 35), idle_index=3) == 37.5
    # Zero delta returns None
    assert compute_cpu_pct((10, 10, 10, 0), (10, 10, 10, 0), idle_index=2) is None


def test_parse_proc_stat_and_meminfo() -> None:
    stat = "cpu  1200 10 400 8000 50 0 12 0 0 0\ncpu0 600 5 200 4000 25 0 6 0 0 0\n"
    ticks = parse_proc_stat(stat)
    assert ticks is not None
    assert ticks[:5] == (1200, 10, 400, 8000, 50)

    meminfo = (
        "MemTotal:       16384000 kB\n"
        "MemFree:         2000000 kB\n"
        "MemAvailable:    6384000 kB\n"
    )
    res = parse_proc_meminfo(meminfo)
    assert res == (10_000_000 * 1024, 16_384_000 * 1024)


def test_parse_vm_stat_activity_monitor_formula() -> None:
    sample = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                                5000.\n"
        "Pages active:                            100000.\n"
        "Pages wired down:                        150000.\n"
        "Pages purgeable:                           1000.\n"
        "Anonymous pages:                         201000.\n"
        "Pages occupied by compressor:             50000.\n"
    )
    total = 16 * 1024**3
    res = parse_vm_stat(sample, total)
    assert res is not None
    used, got_total = res
    assert got_total == total
    # (201000 - 1000 + 150000 + 50000) * 16384 = 400000 * 16384
    assert used == 400_000 * 16384


def test_api_system_and_overview_include_host_metrics(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    settings = Settings(server=ServerConfig(database_url=db_url, web_dir=None))
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/api/system")
        assert resp.status_code == 200
        body = resp.json()
        assert body["cpu_count"] is None or body["cpu_count"] >= 1
        assert body["sampled_at"]

        ov = client.get("/api/overview").json()
        assert "system" in ov
        assert ov["system"]["sampled_at"]
