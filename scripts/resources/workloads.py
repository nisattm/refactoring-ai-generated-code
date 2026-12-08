"""W1-W3 resource workloads (docs/metrics.md, "Workloads"): one measurement in this process.

Run by measure_resources.py in a fresh subprocess per repetition:

    python scripts/resources/workloads.py --code <dir with lms/> --input <dataset.json> --workload W1 --mode time

The workloads go through the REST API (FastAPI TestClient, in-process, no network). The API is the part of
the LMS that the stopper keeps unchanged (OpenAPI check), so the same workload runs on the start code and on
every refactored version; service-layer functions may be renamed by a refactoring. Only the public names of
INTERFACE.md are used: lms.Settings, lms.FixedClock, lms.create_app, lms.import_dataset.

Setup (database file, import of the input, login) is not measured. With ``--template`` the imported database
is saved once and copied for every later run of the same code and input (the import of 100,000 books is slow). The output is one JSON line on stdout.
Modes: ``time`` = wall-clock (perf_counter) and CPU (process_time) of the workload, and the peak RSS during the
workload (Linux: VmHWM reset through /proc/self/clear_refs before it; elsewhere the process peak, marked as such);
``memory`` = tracemalloc peak of the workload (separate runs, because tracemalloc slows the code down).
"""

from __future__ import annotations

import argparse
import datetime as dt
import gc
import json
import resource
import shutil
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

API = "/api/v1"
TZ = dt.timezone(dt.timedelta(hours=3))
START = dt.datetime(2026, 11, 2, 9, 0, tzinfo=TZ)  # a Monday, the date the tests use
ADMIN = ("admin@library.local", "ChangeMe123")  # Settings defaults (INTERFACE.md)
W3_CYCLES = 1000
W3_LATE_EVERY = 5  # every 5th cycle is returned late, which creates a fee that is then paid
W3_LATE_DAYS = 40


def _ok(response, what: str):
    if response.status_code >= 400:
        raise RuntimeError(f"{what}: HTTP {response.status_code} {response.text[:300]}")
    return response.json() if response.content else None


def facts(data: dict) -> dict:
    """The few values the workloads need, taken from the input before the measurement (so the input itself can be
    freed and does not count in the peak memory)."""
    years = sorted(b["publication_year"] for b in data["books"] if b.get("publication_year"))
    on_loan = {loan["copy_id"] for loan in data.get("loans", []) if loan.get("status") == "open"}
    return {
        "mid_year": years[len(years) // 2] if years else 2000,
        "authors": [a["name"].split()[0] for a in data.get("authors", [])[:5]] or ["a"],
        "members": [m["id"] for m in data["members"] if m.get("status") == "active"],
        # (copy, its branch): returned at the branch it was lent from, so it stays available and is not sent home
        "copies": [(c["id"], c["current_branch_id"]) for c in data["copies"]
                   if c.get("status") == "available" and c["id"] not in on_loan],
    }


def w1_search(client, headers, clock, data) -> int:
    """Search with filters, sorting and pagination (module 9). Returns the number of requests."""
    mid, authors = data["mid_year"], data["authors"]
    queries = [
        {"q": "the"}, {"q": "data"}, {"q": "history", "sort": "title"},
        {"year_from": mid - 10, "year_to": mid, "sort": "year_desc"},
        {"language": "en", "sort": "year_asc"}, {"available_only": "true"},
        {"classification_prefix": "8"}, {"sort": "popularity"},
    ] + [{"author": name} for name in authors]
    requests = 0
    for params in queries:
        for page in (1, 2, 5):
            _ok(client.get(f"{API}/search/books", headers=headers,
                           params={**params, "page": page, "page_size": 50}), "search")
            requests += 1
    return requests


def w2_reports(client, headers, clock, data) -> int:
    """Monthly summary for 12 months and the most-borrowed report (module 10)."""
    requests = 0
    for month_back in range(12):
        day = (START.date().replace(day=1) - dt.timedelta(days=30 * month_back))
        _ok(client.get(f"{API}/reports/monthly-summary", headers=headers,
                       params={"year": day.year, "month": day.month}), "monthly-summary")
        requests += 1
    for first in ("2025-11-03", "2026-05-01", "2026-10-01"):
        _ok(client.get(f"{API}/reports/most-borrowed", headers=headers,
                       params={"from": first, "to": START.date().isoformat(), "limit": 100}), "most-borrowed")
        requests += 1
    return requests


def w3_loans(client, headers, clock, data) -> int:
    """1,000 borrow-return cycles; every 5th return is late and its fee is paid (modules 5 and 7)."""
    late_headers = headers["late"]
    headers = headers["start"]
    members, copies = data["members"], data["copies"]
    if not members or not copies:
        raise RuntimeError("W3 needs active members and available copies in the input")
    requests = 0
    for cycle in range(W3_CYCLES):
        member = members[cycle % len(members)]
        copy, branch = copies[cycle % len(copies)]
        loan = _ok(client.post(f"{API}/loans", headers=headers, json={"member_id": member, "copy_id": copy}), "loan")
        late = cycle % W3_LATE_EVERY == W3_LATE_EVERY - 1
        now_headers = headers
        if late:
            clock.advance(days=W3_LATE_DAYS)
            now_headers = late_headers  # the start session has expired 40 days later (TTL at most 168 h)
        _ok(client.post(f"{API}/loans/{loan['id']}/return", headers=now_headers, json={"branch_id": branch, "condition": "good"}), "return")
        requests += 2
        if late:
            balance = _ok(client.get(f"{API}/members/{member}/balance", headers=now_headers), "balance")
            if balance["total_debt"] not in ("0", "0.00"):
                _ok(client.post(f"{API}/members/{member}/payments", headers=now_headers,
                                json={"amount": balance["total_debt"], "method": "cash"}), "payment")
                requests += 1
            requests += 1
            clock.set(START)  # back to the start, so memberships stay valid and cycles stay comparable
    return requests


def _reset_peak_rss() -> bool:
    """Linux: reset the process's peak resident set (VmHWM), so the peak counts the workload, not the setup."""
    try:
        Path("/proc/self/clear_refs").write_text("5")
        return True
    except OSError:
        return False


def _status_bytes(field: str) -> int | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith(field + ":"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def _peak_rss_bytes(reset: bool) -> int:
    if reset:
        return _status_bytes("VmHWM")
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024  # KiB on Linux; since the process started


def _login(client) -> dict:
    token = _ok(client.post(f"{API}/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}), "login")
    return {"Authorization": f"Bearer {token['access_token']}"}


WORKLOADS = {"W1": w1_search, "W2": w2_reports, "W3": w3_loans}


def scratch_dir() -> Path:
    """Where the database files go. In the Docker image: the container's own /tmp (Linux, fast, and not the
    Windows %TEMP% that lost files in pilot-sm01). A bind-mounted repository folder on Docker Desktop for Windows
    made every SQLite write wait on the host file system, so wall-clock time was 5-7x the CPU time. Outside
    Docker: .work/ in the current folder."""
    if Path("/.dockerenv").exists():
        return Path(tempfile.gettempdir())
    folder = Path.cwd() / ".work"
    folder.mkdir(exist_ok=True)
    return folder


def run(code: Path, input_file: Path, workload: str, mode: str, template: Path | None = None) -> dict:
    sys.path.insert(0, str(code))
    import lms  # noqa: PLC0415  (the code under measurement)
    from fastapi.testclient import TestClient  # noqa: PLC0415

    data = json.loads(input_file.read_text(encoding="utf-8"))
    needed = facts(data)
    with tempfile.TemporaryDirectory(dir=scratch_dir()) as tmp:
        clock = lms.FixedClock(START)
        settings = lms.Settings(database_url=f"sqlite:///{Path(tmp) / 'lms.db'}", clock=clock,
                                token_ttl_hours=168)
        db_file = Path(tmp) / "lms.db"
        if template is not None and template.is_file():
            shutil.copyfile(template, db_file)  # the same imported database, without importing again
        else:
            lms.import_dataset(settings, data)
            if template is not None:
                shutil.copyfile(db_file, template)
        with TestClient(lms.create_app(settings)) as client:
            headers = _login(client)
            if workload == "W3":
                # A session for the late returns, made before the measurement: logging in hashes the
                # password, which would otherwise be most of W3's time.
                clock.advance(days=W3_LATE_DAYS)
                headers = {"start": headers, "late": _login(client)}
                clock.set(START)
            function = WORKLOADS[workload]
            del data
            gc.collect()
            if mode == "memory":
                tracemalloc.start()
                requests = function(client, headers, clock, needed)
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                return {"workload": workload, "mode": mode, "requests": requests, "heap_peak_bytes": peak}
            reset = _reset_peak_rss()
            rss_start = _status_bytes("VmRSS") if reset else None
            wall0, cpu0 = time.perf_counter(), time.process_time()
            requests = function(client, headers, clock, needed)
            wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
            peak = _peak_rss_bytes(reset)
    result = {"workload": workload, "mode": mode, "requests": requests, "wall_s": round(wall, 6),
              "cpu_s": round(cpu, 6), "peak_rss_bytes": peak, "peak_rss_scope": "workload" if reset else "process"}
    if rss_start is not None:
        # The process already holds the app, the database connection and memory freed by the setup but not
        # given back to the system; the growth is what the workload itself added on top.
        result["rss_growth_bytes"] = peak - rss_start
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", type=Path, required=True, help="folder that contains the lms package")
    parser.add_argument("--input", type=Path, required=True, help="dataset JSON (import format, section 22.1)")
    parser.add_argument("--workload", choices=sorted(WORKLOADS), required=True)
    parser.add_argument("--mode", choices=("time", "memory"), default="time")
    parser.add_argument("--template", type=Path, help="database file after the import; made if missing, copied if present")
    args = parser.parse_args(argv)
    print(json.dumps(run(args.code.resolve(), args.input.resolve(), args.workload, args.mode,
                         args.template.resolve() if args.template else None)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
