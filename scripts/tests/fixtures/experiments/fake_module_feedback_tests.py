"""A stand-in for experiments/feedback_tests.py in the Multi-Agent module mode tests: reads --config like the real
script, keeps a snapshot and writes the config it got into the snapshot's meta.json; no real tests. The failing
feedback cases come from any quality.json in the model's lms/ ("fail": {"feedback": [...]})."""

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))       # scripts/
import test_hashes  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    cfg = json.loads(Path(parser.parse_args().config).read_text(encoding="utf-8"))
    state, code = Path(cfg["state"]), Path(cfg["code"])
    counter = state / "runs.txt"
    number = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(number))
    if number > cfg["max_runs"]:
        print("budget used up")
        return 0
    snap = state / "snapshots" / f"{number:02d}"
    snap.mkdir(parents=True)
    shutil.copytree(code / "lms", snap / "lms")
    fail = [case for q in sorted((code / "lms").rglob("quality.json"))
            for case in json.loads(q.read_text()).get("fail", {}).get("feedback", [])]
    text = "".join(f"{case}: AssertionError: expected 200\n" for case in fail) or "All feedback tests passed."
    # the same check run_tests.py --baseline makes: the hash file against the whole tests folder
    differences = test_hashes.compare(json.loads(Path(cfg["hashes"]).read_text()), test_hashes.compute(cfg["tests"]))
    meta = {"run": number, "status": "ok", "feedback_lines": len(fail), "config": cfg,
            "hashes_match": test_hashes.is_unchanged(differences),
            "test_files": sorted(p.name for p in (Path(cfg["tests"]) / "feedback").glob("test_*.py"))}
    (snap / "meta.json").write_text(json.dumps(meta))
    (snap / "feedback.txt").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
