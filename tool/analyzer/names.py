"""Readable names of the smells the tool counts (docs/tool-api.md, 3.1 ``smells``; open point "smell name table").

``name`` is English: it goes to the API, the model's findings and the repository documents; it follows
``docs/smell-catalog.md`` except S01, which the analyzer counts for every function, not only methods.
``name_tr`` is what the Turkish screens show (``tool/ui``, #252).

S22 (imports outside the LMS library list, LIB-TECH-02) is not here: the tool does not count it; an import that
cannot run is the problem ``unsupported_import`` instead.
"""

from __future__ import annotations

SMELL_NAMES: dict[str, tuple[str, str]] = {
    "S01": ("Long function", "Uzun fonksiyon"),
    "S02": ("Large class", "Büyük sınıf"),
    "S03": ("Long parameter list", "Uzun parametre listesi"),
    "S07": ("Dead code (unused import or variable)", "Ölü kod (kullanılmayan import ya da değişken)"),
    "S09": ("Complex conditional", "Karmaşık koşul"),
    "S10": ("Deep nesting", "Derin iç içe yapı"),
    "S11": ("Magic number", "Sihirli sayı"),
    "S18": ("Cyclic dependency", "Döngüsel bağımlılık"),
    "S19": ("Swallowed or broad exception", "Yutulan ya da fazla genel yakalanan hata"),
    "S20": ("Mutable default argument", "Değiştirilebilir varsayılan argüman"),
    "S21": ("Inconsistent or redundant return", "Tutarsız ya da gereksiz return"),
    "S23": ("Bypassed type safety", "Atlatılmış tip güvenliği"),
}

TOOL_SMELL_IDS = list(SMELL_NAMES)


def name(s_id: str) -> str:
    return SMELL_NAMES.get(s_id, (s_id, s_id))[0]


def name_tr(s_id: str) -> str:
    return SMELL_NAMES.get(s_id, (s_id, s_id))[1]
