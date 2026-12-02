"""Lightweight, zero-dependency host CPU and memory metrics sampler.

Supports macOS (Mach ``host_statistics`` for CPU ticks + ``sysctl``/``vm_stat``
using Activity Monitor's App + Wired + Compressed memory formula) and Linux
(``/proc/stat`` + ``/proc/meminfo``). Pure parsing helpers stay I/O-free so unit
tests cover both platforms deterministically.
"""

from __future__ import annotations

import ctypes
import os
import re
import socket
import subprocess
import sys
from datetime import datetime

from pydantic import BaseModel, Field

from flightdeck.models import utcnow


class SystemMetrics(BaseModel):
    cpu_pct: float | None = None
    load_1m: float | None = None
    load_5m: float | None = None
    load_15m: float | None = None
    cpu_count: int | None = None
    mem_pct: float | None = None
    mem_used_bytes: int | None = None
    mem_total_bytes: int | None = None
    host: str | None = None
    sampled_at: datetime = Field(default_factory=utcnow)


# -- Pure parsers -----------------------------------------------------------


def compute_cpu_pct(prev: tuple[int, ...], curr: tuple[int, ...], idle_index: int) -> float | None:
    """Compute busy CPU percentage (0..100) between two cumulative tick tuples."""
    if len(prev) != len(curr) or idle_index >= len(curr):
        return None
    deltas = [b - a for a, b in zip(prev, curr, strict=True)]
    if any(d < 0 for d in deltas):
        return None
    total = sum(deltas)
    if total <= 0:
        return None
    idle = deltas[idle_index]
    # Linux /proc/stat also has iowait at index 4 right after idle (index 3).
    if idle_index == 3 and len(deltas) > 4:
        idle += deltas[4]
    busy = max(0, total - idle)
    return round(min(100.0, max(0.0, (busy / total) * 100.0)), 1)


def parse_proc_stat(text: str) -> tuple[int, ...] | None:
    """Parse the aggregate ``cpu ...`` line from Linux ``/proc/stat``."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            try:
                ticks = tuple(int(p) for p in parts)
            except ValueError:
                return None
            return ticks if len(ticks) >= 4 else None
    return None


def parse_proc_meminfo(text: str) -> tuple[int, int] | None:
    """Return ``(used_bytes, total_bytes)`` from Linux ``/proc/meminfo``."""
    vals: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if not tokens:
            continue
        try:
            vals[key.strip()] = int(tokens[0]) * 1024  # kB -> bytes
        except ValueError:
            continue
    total = vals.get("MemTotal")
    if not total or total <= 0:
        return None
    avail = vals.get("MemAvailable")
    if avail is None:
        avail = (
            vals.get("MemFree", 0)
            + vals.get("Buffers", 0)
            + vals.get("Cached", 0)
        )
    used = max(0, min(total, total - avail))
    return used, total


_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")
_VM_STAT_LINE_RE = re.compile(r'^"?([^":]+)"?:\s+(\d+)\.?$')


def parse_vm_stat(
    text: str, total_bytes: int, default_page_size: int = 4096
) -> tuple[int, int] | None:
    """Return ``(used_bytes, total_bytes)`` from macOS ``vm_stat`` output.

    Matches macOS Activity Monitor's "Memory Used":
    ``(anonymous - purgeable) + wired + occupied_by_compressor``, with a
    fallback to ``active + wired + occupied_by_compressor`` if anonymous pages
    are absent.
    """
    if total_bytes <= 0:
        return None
    page_size = default_page_size
    m_ps = _PAGE_SIZE_RE.search(text)
    if m_ps:
        page_size = int(m_ps.group(1))

    pages: dict[str, int] = {}
    for line in text.splitlines():
        m = _VM_STAT_LINE_RE.match(line.strip())
        if m:
            pages[m.group(1).strip().lower()] = int(m.group(2))

    if not pages:
        return None

    wired = pages.get("pages wired down", 0)
    compressed = pages.get("pages occupied by compressor", 0)
    if "anonymous pages" in pages:
        app_pages = max(0, pages["anonymous pages"] - pages.get("pages purgeable", 0))
    else:
        app_pages = pages.get("pages active", 0)

    used = max(0, min(total_bytes, (app_pages + wired + compressed) * page_size))
    return used, total_bytes


# -- Live platform readers --------------------------------------------------


class SystemSampler:
    """Stateful sampler keeping previous CPU ticks so each sample yields exact CPU %."""

    def __init__(self, *, host: str | None = None) -> None:
        self.host = host or socket.gethostname()
        self._prev_cpu: tuple[int, ...] | None = None
        self._cpu_idle_index: int = 2 if sys.platform == "darwin" else 3
        self._total_mem: int | None = None
        self._libc: ctypes.CDLL | None = None
        if sys.platform == "darwin":
            try:
                self._libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            except OSError:
                self._libc = None
        # Capture baseline CPU ticks immediately so the first sample() has a real delta.
        self._prev_cpu = self._read_cpu_ticks()

    def _read_darwin_cpu_ticks(self) -> tuple[int, ...] | None:
        if self._libc is None:
            return None
        try:
            host_port = self._libc.mach_host_self()
            info = (ctypes.c_uint * 4)()
            count = ctypes.c_uint(4)
            # HOST_CPU_LOAD_INFO = 3 -> (user, system, idle, nice)
            kr = self._libc.host_statistics(host_port, 3, info, ctypes.byref(count))
            if kr != 0:
                return None
            return tuple(int(x) for x in info)
        except Exception:
            return None

    def _read_linux_cpu_ticks(self) -> tuple[int, ...] | None:
        try:
            with open("/proc/stat", encoding="utf-8") as fh:
                return parse_proc_stat(fh.readline())
        except OSError:
            return None

    def _read_cpu_ticks(self) -> tuple[int, ...] | None:
        if sys.platform == "darwin":
            return self._read_darwin_cpu_ticks()
        if sys.platform.startswith("linux"):
            return self._read_linux_cpu_ticks()
        return None

    def _read_darwin_mem(self) -> tuple[int, int] | None:
        if self._total_mem is None:
            try:
                out = subprocess.check_output(
                    ["sysctl", "-n", "hw.memsize"], text=True, timeout=1.5
                ).strip()
                self._total_mem = int(out)
            except Exception:
                return None
        try:
            vm = subprocess.check_output(["vm_stat"], text=True, timeout=1.5)
        except Exception:
            return None
        try:
            default_ps = os.sysconf("SC_PAGE_SIZE")
        except (AttributeError, OSError, ValueError):
            default_ps = 4096
        return parse_vm_stat(vm, self._total_mem, default_page_size=default_ps)

    def _read_linux_mem(self) -> tuple[int, int] | None:
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                return parse_proc_meminfo(fh.read())
        except OSError:
            return None

    def _read_mem(self) -> tuple[int, int] | None:
        if sys.platform == "darwin":
            return self._read_darwin_mem()
        if sys.platform.startswith("linux"):
            return self._read_linux_mem()
        return None

    def sample(self) -> SystemMetrics:
        now = utcnow()
        cpu_count = os.cpu_count()
        load_1m = load_5m = load_15m = None
        try:
            l1, l5, l15 = os.getloadavg()
            load_1m, load_5m, load_15m = round(l1, 2), round(l5, 2), round(l15, 2)
        except (AttributeError, OSError):
            pass

        cpu_pct: float | None = None
        ticks = self._read_cpu_ticks()
        if ticks is not None:
            if self._prev_cpu is not None:
                cpu_pct = compute_cpu_pct(self._prev_cpu, ticks, self._cpu_idle_index)
            self._prev_cpu = ticks
        if cpu_pct is None and load_1m is not None and cpu_count:
            # First-sample estimate until the second tick arrives 10s later.
            cpu_pct = round(min(100.0, max(0.0, (load_1m / cpu_count) * 100.0)), 1)

        mem_used = mem_total = None
        mem_pct: float | None = None
        mem = self._read_mem()
        if mem is not None:
            mem_used, mem_total = mem
            mem_pct = round((mem_used / mem_total) * 100.0, 1) if mem_total > 0 else None

        return SystemMetrics(
            cpu_pct=cpu_pct,
            load_1m=load_1m,
            load_5m=load_5m,
            load_15m=load_15m,
            cpu_count=cpu_count,
            mem_pct=mem_pct,
            mem_used_bytes=mem_used,
            mem_total_bytes=mem_total,
            host=self.host,
            sampled_at=now,
        )
