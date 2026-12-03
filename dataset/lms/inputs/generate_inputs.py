"""Input generator for the resource workloads W1-W3 (docs/metrics.md, "Workloads").

Writes ``books-<size>.json`` for the sizes 100, 10,000 and 100,000 books in the import format of the
requirements (section 22.1) and prints the SHA-256 of each file. Run it inside the Docker image, so that every
machine uses the same Python version:

    docker run --rm --network none -v "<repo>:/work" -w /work refactoring-env \
      python dataset/lms/inputs/generate_inputs.py

``--check`` compares the written files with ``checksums.sha256`` (exit code 1 on a difference);
``--write-checksums`` replaces that file. The JSON files are not in git (``.gitignore``); the generator, the
seed, the proportions and the checksums are. Proportions and the reasons for them: README.md in this folder.

The output depends only on the seed and the size: all randomness comes from ``random.Random`` with a fixed
seed, nothing iterates over a set or uses ``hash()``, the clock or uuid, and the JSON is written with sorted
keys, no extra spaces, UTF-8 and ``\\n`` line endings.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = 20261102
SIZES = (100, 10_000, 100_000)
CHECKSUMS = HERE / "checksums.sha256"

D = dt.date
START = D(2026, 11, 2)  # "today" of the workloads (scripts/resources/workloads.py, START)
HISTORY_FROM = D(2025, 11, 3)  # closed loans cover the 12 months before START (W2)
W3_LATE_DAYS = 40  # W3 moves the clock 40 days ahead; active memberships stay valid past that day

# Proportions (README.md)
AUTHORS_PER_BOOK = 0.25
BOOKS_PER_PUBLISHER = 50
MEMBERS_PER_BOOK = 0.2
COPIES_PER_BOOK = ((1, 3), (2, 4), (3, 3))  # (copies, weight): 2.0 on average
PAST_LOANS_PER_COPY = ((0, 3), (1, 2), (2, 1))  # (closed loans, weight): about 0.67 per copy
PASSIVE_SHARE = 0.10
OPEN_LOAN_SHARE = 0.02  # share of copies that are on loan at START (to passive members only)
DAMAGED_SHARE = 0.01
WITHDRAWN_SHARE = 0.01
LATE_RETURN_SHARE = 0.15
MEMBERSHIP_TYPES = (("student", 60), ("academic", 15), ("staff", 10), ("guest", 15))

# Section 7.1 of the requirements: loan period (days) and loan limit per membership type
LOAN_PERIOD = {"student": 14, "academic": 30, "staff": 21, "guest": 7}
LOAN_LIMIT = {"student": 5, "academic": 10, "staff": 7, "guest": 2}

# LIB-COM-06: official holidays 2026-2027 (for 2025 only weekends count, LIB-COM-07)
HOLIDAYS = frozenset(D.fromisoformat(s) for s in (
    "2026-01-01", "2026-03-20", "2026-03-21", "2026-03-22", "2026-04-23", "2026-05-01", "2026-05-19",
    "2026-05-27", "2026-05-28", "2026-05-29", "2026-05-30", "2026-07-15", "2026-08-30", "2026-10-29",
    "2027-01-01", "2027-03-09", "2027-03-10", "2027-03-11", "2027-04-23", "2027-05-01", "2027-05-16",
    "2027-05-17", "2027-05-18", "2027-05-19", "2027-07-15", "2027-08-30", "2027-10-29",
))

BRANCHES = (
    {"id": 1, "code": "MERKEZ", "name": "Central Library", "address": "Kızılay, Ankara", "is_active": True},
    {"id": 2, "code": "KAMPUS", "name": "Campus Library", "address": "Çankaya, Ankara", "is_active": True},
    {"id": 3, "code": "TIP", "name": "Medical Library", "address": "Sıhhiye, Ankara", "is_active": True},
)
FIRST_NAMES = (
    "Ayşe", "Mehmet", "Zeynep", "Ali", "Elif", "Mustafa", "Fatma", "Ahmet", "Şevval", "Işıl", "Nisa", "Fatima",
    "İlay", "Emre", "Can", "Deniz", "Gökhan", "Özge", "Barış", "Ece", "John", "Mary", "David", "Sarah",
    "Michael", "Emma", "Daniel", "Laura", "Thomas", "Anna",
)
LAST_NAMES = (
    "Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Yıldız", "Öztürk", "Aydın", "Arslan", "Doğan", "Kılıç",
    "Aslan", "Çetin", "Koç", "Kurt", "Özdemir", "Smith", "Johnson", "Brown", "Miller", "Davis", "Wilson",
    "Taylor", "Clark", "Walker", "Young",
)
# W1 searches for "the", "data" and "history", so these words appear often in titles.
TITLE_WORDS = (
    "the", "the", "the", "data", "data", "history", "history", "of", "and", "a", "modern", "introduction",
    "science", "world", "art", "theory", "practice", "systems", "analysis", "design", "language", "city",
    "river", "night", "garden", "music", "mind", "society", "economy", "law", "medicine", "engineering",
    "network", "algorithms", "poetry", "war", "peace", "ocean", "mountain", "light", "time", "memory",
    "tarih", "veri", "bilim", "şehir", "gece", "deniz", "aşk", "yolculuk", "kitap", "ışık",
)
PUBLISHER_WORDS = ("Atlas", "Kuzey", "Delta", "Pegasus", "Orion", "Liman", "Mavi", "Kalem", "Harbor", "Summit")
LANGUAGES = (("en", 50), ("tr", 35), ("de", 8), ("fr", 7))


def weighted(rng: random.Random, options) -> object:
    values = [value for value, _ in options]
    weights = [weight for _, weight in options]
    return rng.choices(values, weights=weights, k=1)[0]


def is_working_day(day: dt.date) -> bool:
    return day.weekday() < 5 and day not in HOLIDAYS


def next_working_day(day: dt.date) -> dt.date:
    """LIB-COM-08: the date itself if it is a working day, else the next working day."""
    while not is_working_day(day):
        day += dt.timedelta(days=1)
    return day


def random_day(rng: random.Random, first: dt.date, last: dt.date) -> dt.date:
    return first + dt.timedelta(days=rng.randint(0, (last - first).days))


def isbn13(number: int) -> str:
    digits = f"978{number:09d}"
    total = sum((1 if k % 2 == 0 else 3) * int(c) for k, c in enumerate(digits))
    return digits + str((10 - total % 10) % 10)


def amount(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def person(rng: random.Random) -> str:
    return f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"


def title(rng: random.Random) -> str:
    words = [rng.choice(TITLE_WORDS) for _ in range(rng.randint(2, 5))]
    return " ".join(words).capitalize()


def make_members(rng: random.Random, count: int) -> list[dict]:
    members = []
    for i in range(1, count + 1):
        kind = weighted(rng, MEMBERSHIP_TYPES)
        passive = rng.random() < PASSIVE_SHARE
        if kind == "guest":
            # 90-day membership (LIB-MEM-03); an active guest is still valid after W3's 40-day jump
            start = random_day(rng, D(2026, 9, 20) if not passive else D(2025, 6, 1), START)
            valid_until = start + dt.timedelta(days=89)
        else:
            # Registered some time in the last years and renewed every year (LIB-MEM-09)
            start = random_day(rng, D(2021, 9, 1), START)
            valid_until = start + dt.timedelta(days=364)
            renew_until = START + dt.timedelta(days=W3_LATE_DAYS + 20)
            while valid_until < renew_until and not passive:
                valid_until += dt.timedelta(days=365)
        members.append({
            "id": i,
            "full_name": person(rng),
            "email": f"member{i:06d}@example.edu.tr",
            "phone": f"+90532{rng.randint(0, 9_999_999):07d}" if kind == "guest" or rng.random() < 0.3 else None,
            "membership_type": kind,
            "university_id": None if kind == "guest" else f"U{i:07d}",
            "home_branch_id": rng.randint(1, len(BRANCHES)),
            "status": "passive" if passive else "active",
            "membership_start": start.isoformat(),
            "valid_until": valid_until.isoformat(),
        })
    if not any(m["status"] == "active" for m in members):  # W3 needs at least one active member
        members[0]["status"] = "active"
    if not any(m["status"] == "passive" for m in members):  # the open loans go to passive members
        members[-1]["status"] = "passive"
    return members


def generate(books: int, seed: int = SEED) -> dict:
    """The dataset for ``books`` books (section 22.1)."""
    rng = random.Random(seed * 1_000_003 + books)

    authors = [{"id": i, "name": person(rng)} for i in range(1, max(10, round(books * AUTHORS_PER_BOOK)) + 1)]
    publishers = [{"id": i, "name": f"{rng.choice(PUBLISHER_WORDS)} Publishing {i}"}
                  for i in range(1, max(5, books // BOOKS_PER_PUBLISHER) + 1)]

    book_list = []
    for i in range(1, books + 1):
        author_count = weighted(rng, ((1, 80), (2, 15), (3, 5)))
        author_ids = rng.sample(range(1, len(authors) + 1), author_count)
        year = min(2026, max(1450, int(rng.triangular(1900, 2026, 2015))))
        major = rng.randint(0, 999)
        classification = f"{major:03d}" + (f".{rng.randint(1, 999)}" if rng.random() < 0.6 else "")
        book_list.append({
            "id": i,
            "isbn": isbn13(100_000 + i),
            "title": title(rng),
            "subtitle": title(rng) if rng.random() < 0.3 else None,
            "author_ids": author_ids,
            "publisher_id": rng.randint(1, len(publishers)),
            "publication_year": year,
            "language": weighted(rng, LANGUAGES),
            "classification": classification,
        })

    copies = []
    for book in book_list:
        for _ in range(weighted(rng, COPIES_PER_BOOK)):
            copy_id = len(copies) + 1
            branch = rng.randint(1, len(BRANCHES))
            roll = rng.random()
            status = "withdrawn" if roll < WITHDRAWN_SHARE else "damaged" if roll < WITHDRAWN_SHARE + DAMAGED_SHARE else "available"
            copies.append({
                "id": copy_id,
                "book_id": book["id"],
                "barcode": f"C{copy_id:07d}",
                "home_branch_id": branch,
                "current_branch_id": branch,
                "price": amount(rng.randint(1500, 90_000)),
                "status": status,
                "acquired_on": random_day(rng, D(2015, 1, 1), D(2025, 10, 1)).isoformat(),
                "shelf_location": f"{rng.choice('ABCDEFGH')}-{rng.randint(1, 40)}" if rng.random() < 0.8 else None,
            })

    members = make_members(rng, max(20, round(books * MEMBERS_PER_BOOK)))
    member_start = {m["id"]: D.fromisoformat(m["membership_start"]) for m in members}
    member_type = {m["id"]: m["membership_type"] for m in members}

    loans = []

    def add_loan(copy: dict, member_id: int, loan_date: dt.date, returned_on: dt.date | None) -> None:
        due = next_working_day(loan_date + dt.timedelta(days=LOAN_PERIOD[member_type[member_id]]))
        loans.append({
            "id": len(loans) + 1,
            "copy_id": copy["id"],
            "member_id": member_id,
            "branch_id": copy["current_branch_id"],
            "loan_date": loan_date.isoformat(),
            "due_date": due.isoformat(),
            "renewal_count": 0,
            "status": "returned" if returned_on else "open",
            "returned_on": returned_on.isoformat() if returned_on else None,
            "return_branch_id": copy["current_branch_id"] if returned_on else None,
        })

    last_return: dict[int, dt.date] = {}
    # Closed loans in the 12 months before START (W2): one after another per copy, never overlapping.
    for copy in copies:
        if copy["status"] == "withdrawn":
            continue
        count = weighted(rng, PAST_LOANS_PER_COPY)
        free_from = HISTORY_FROM
        for slot in range(count):
            # each loan gets its own part of the window, so a copy's loans never overlap
            part_days = (START - dt.timedelta(days=1) - HISTORY_FROM).days // count
            first = max(free_from, HISTORY_FROM + dt.timedelta(days=part_days * slot))
            last = HISTORY_FROM + dt.timedelta(days=part_days * (slot + 1) - 1)
            if first > last:
                break
            loan_date = next_working_day(random_day(rng, first, last))
            member_id = rng.randint(1, len(members))
            for _ in range(10):  # the borrower was a member on the loan date
                if member_start[member_id] <= loan_date:
                    break
                member_id = rng.randint(1, len(members))
            else:
                continue
            due = next_working_day(loan_date + dt.timedelta(days=LOAN_PERIOD[member_type[member_id]]))
            if rng.random() < LATE_RETURN_SHARE:
                returned_on = due + dt.timedelta(days=rng.randint(1, 30))
            else:
                returned_on = loan_date + dt.timedelta(days=rng.randint(0, (due - loan_date).days))
            returned_on = min(returned_on, START - dt.timedelta(days=1), last)
            if returned_on < loan_date:
                continue
            add_loan(copy, member_id, loan_date, returned_on)
            free_from = returned_on + dt.timedelta(days=1)
            last_return[copy["id"]] = returned_on

    # Open loans at START, only to passive members (LIB-IO-06 allows it): W3 lends to every active member in
    # turn, and an active member with an overdue loan would be refused (LIB-LOAN-05, MEMBER_HAS_OVERDUE).
    passive = [m["id"] for m in members if m["status"] == "passive"]
    open_count = {member_id: 0 for member_id in passive}
    available = [c for c in copies if c["status"] == "available"]
    target = round(len(copies) * OPEN_LOAN_SHARE)
    for copy in rng.sample(available, min(target, len(available) - 1)):
        member_id = rng.choice(passive)
        if open_count[member_id] >= LOAN_LIMIT[member_type[member_id]]:
            continue
        first = max(last_return.get(copy["id"], HISTORY_FROM) + dt.timedelta(days=1), D(2026, 10, 5))
        if first > D(2026, 10, 30):
            continue
        loan_date = next_working_day(random_day(rng, first, D(2026, 10, 30)))
        if loan_date >= START or loan_date < member_start[member_id]:
            continue
        open_count[member_id] += 1
        copy["status"] = "on_loan"
        add_loan(copy, member_id, loan_date, None)

    loans.sort(key=lambda loan: (loan["loan_date"], loan["copy_id"]))
    for new_id, loan in enumerate(loans, start=1):
        loan["id"] = new_id

    return {
        "format_version": 1,
        "branches": [dict(b) for b in BRANCHES],
        "authors": authors,
        "publishers": publishers,
        "books": book_list,
        "copies": copies,
        "members": members,
        "loans": loans,
    }


def to_bytes(data: dict) -> bytes:
    """The same bytes on every machine: sorted keys, no spaces, UTF-8, one ``\\n`` at the end."""
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def write(books: int, folder: Path = HERE) -> tuple[Path, str]:
    path = folder / f"books-{books}.json"
    content = to_bytes(generate(books))
    path.write_bytes(content)  # bytes, so no newline translation on Windows
    return path, hashlib.sha256(content).hexdigest()


def read_checksums(path: Path = CHECKSUMS) -> dict[str, str]:
    sums = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            sums[name.strip()] = digest
    return sums


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=list(SIZES), help="book counts (default: 100 10000 100000)")
    parser.add_argument("--out", type=Path, default=HERE, help="output folder (default: this folder)")
    parser.add_argument("--check", action="store_true", help="compare with checksums.sha256")
    parser.add_argument("--write-checksums", action="store_true", help="replace checksums.sha256")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    results = {}
    for books in args.sizes:
        path, digest = write(books, args.out)
        results[path.name] = digest
        print(f"{digest}  {path.name}")
    if args.write_checksums:
        CHECKSUMS.write_bytes("".join(f"{d}  {n}\n" for n, d in results.items()).encode("utf-8"))
    if args.check:
        expected = read_checksums()
        wrong = [name for name, digest in results.items() if expected.get(name) != digest]
        if wrong:
            print("checksum mismatch: " + ", ".join(wrong), file=sys.stderr)
            return 1
        print("checksums OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
