"""Resource measurement W1-W3 of one code version (docs/metrics.md, "Resource measurement protocol").

Run it inside the Docker image (Linux: ru_maxrss, the same Python as the analyzer):

    docker run --rm --network none -v "<repo>:/work" -w /work refactoring-env \
      python scripts/resources/measure_resources.py --ref v0-ai-baseline --inputs dataset/lms/inputs \
      --out results/resources/v0-ai-baseline

For every workload x input size: warm-up runs, then ``--repeat`` timed runs (wall-clock, CPU, peak RSS) and
``--repeat`` separate memory runs (tracemalloc peak), each in a fresh subprocess with a fresh copy of the same
imported database. Writes ``raw.csv`` (one row per run), ``summary.csv`` (median, Q1, Q3, IQR per measure) and
``machine.json`` (CPU, RAM, Python, code version). The code is exported with ``git archive`` into the scratch folder
(in Docker the container's /tmp, otherwise ``.work/``; see ``workloads.scratch_dir``) and removed at the end.

Inputs: ``<inputs>/books-<size>.json`` in the import format (requirements section 22.1), built by
``dataset/lms/inputs/generate_inputs.py --check`` (Şevval Sıla). When ``checksums.sha256`` is in the same folder, every
input must match it, or nothing is measured; the SHA-256 of each input goes into ``machine.json``.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import workloads  # noqa: E402
REPO = HERE.parents[1]
CODE_PATH = "dataset/lms/generated"
MEASURES = {"time": ("wall_s", "cpu_s", "peak_rss_bytes", "rss_growth_bytes"), "memory": ("heap_peak_bytes",)}


def export_code(ref: str, dest: Path) -> str:
    """Export ``CODE_PATH`` at ``ref`` into ``dest``; returns the commit SHA."""
    git = ["git", "-c", "safe.directory=*", "-C", str(REPO)]
    sha = subprocess.run([*git, "rev-parse", f"{ref}^{{commit}}"], check=True, capture_output=True, text=True).stdout.strip()
    dest.mkdir(parents=True)
    archive = subprocess.run([*git, "archive", "--format=tar", sha, CODE_PATH], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive, check=True)
    return sha


def check_inputs(inputs: Path, sizes: list[str]) -> dict[str, str]:
    """SHA-256 of every input; with ``checksums.sha256`` next to them (dataset/lms/inputs) they must match it."""
    expected = {}
    listing = inputs / "checksums.sha256"
    if listing.is_file():
        for line in listing.read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, name = line.split()
                expected[name] = digest
    found = {}
    for size in sizes:
        name = f"books-{size}.json"
        path = inputs / name
        if not path.is_file():
            raise SystemExit(f"missing input {path}; build it with: python dataset/lms/inputs/generate_inputs.py --check")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if expected and expected.get(name) != digest:
            raise SystemExit(f"{name}: SHA-256 {digest} differs from {listing}; rebuild with generate_inputs.py --check")
        found[name] = digest
    return found


def one_run(code: Path, input_file: Path, workload: str, mode: str, template: Path) -> dict:
    cmd = [sys.executable, str(HERE / "workloads.py"), "--code", str(code), "--input", str(input_file),
           "--workload", workload, "--mode", mode, "--template", str(template)]
    done = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
    if done.returncode != 0:
        raise RuntimeError(f"{workload} {mode} failed:\n{done.stderr[-2000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def quartiles(values: list[float]) -> tuple[float, float, float]:
    if len(values) == 1:
        return values[0], values[0], values[0]
    q1, median, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, median, q3


def machine_info(ref: str, sha: str, inputs: dict[str, str]) -> dict:
    info = {"ref": ref, "code_sha": sha, "inputs_sha256": inputs, "measured_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "python": platform.python_version(), "platform": platform.platform(), "cpu_count": os.cpu_count()}
    try:
        info["cpu_model"] = next(line.split(":", 1)[1].strip() for line in open("/proc/cpuinfo")
                                 if line.startswith("model name"))
        info["ram_bytes"] = int(next(line.split()[1] for line in open("/proc/meminfo")
                                     if line.startswith("MemTotal"))) * 1024
    except (OSError, StopIteration):
        pass
    return info


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", required=True, help="git ref of the code, e.g. v0-ai-baseline or a run tag")
    parser.add_argument("--inputs", type=Path, required=True, help="folder with books-<size>.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sizes", default="100,10000,100000")
    parser.add_argument("--workloads", default="W1,W2,W3")
    parser.add_argument("--repeat", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    args = parser.parse_args(argv)

    input_sha = check_inputs(args.inputs, args.sizes.split(","))
    work = workloads.scratch_dir() / f"resources-{os.getpid()}"
    rows: list[dict] = []
    try:
        sha = export_code(args.ref, work / "code")
        code = work / "code" / CODE_PATH
        for size in args.sizes.split(","):
            input_file = (args.inputs / f"books-{size}.json").resolve()
            template = work / f"db-{size}.sqlite"
            for workload in args.workloads.split(","):
                for _ in range(args.warmup):  # the first warm-up also writes the template database
                    one_run(code, input_file, workload, "time", template)
                for mode in ("time", "memory"):
                    for repetition in range(1, args.repeat + 1):
                        result = one_run(code, input_file, workload, mode, template)
                        rows.append({"size": size, "repetition": repetition, **result})
                        print(f"{workload} {size} {mode} {repetition}/{args.repeat}: "
                              + ", ".join(f"{k}={result.get(k)}" for k in MEASURES[mode]), flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    args.out.mkdir(parents=True, exist_ok=True)
    fields = ["workload", "size", "mode", "repetition", "requests", "wall_s", "cpu_s", "peak_rss_bytes",
              "rss_growth_bytes", "peak_rss_scope", "heap_peak_bytes"]
    with (args.out / "raw.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    with (args.out / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["workload", "size", "measure", "n", "median", "q1", "q3", "iqr"])
        for workload in args.workloads.split(","):
            for size in args.sizes.split(","):
                for mode, measures in MEASURES.items():
                    for measure in measures:
                        values = [r[measure] for r in rows if r["workload"] == workload and r["size"] == size
                                  and r["mode"] == mode and r.get(measure) is not None]
                        if not values:
                            continue  # rss_growth_bytes exists only on Linux
                        q1, median, q3 = quartiles(values)
                        writer.writerow([workload, size, measure, len(values), median, q1, q3, q3 - q1])
    (args.out / "machine.json").write_text(json.dumps(machine_info(args.ref, sha, input_sha), indent=2) + "\n", encoding="utf-8")
    print(f"written: {args.out}/raw.csv, summary.csv, machine.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
