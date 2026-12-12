"""The design grader: grades a placement plan against a fixture's answer key.

Its name ends in `grade.py`, so `harness keys check` counts it as a grader. The grid it reads
(`placement.json`, `place.py`) is what the skills call, not the grader: it may change with them."""
from __future__ import annotations

from typing import Any

from .place import MODES, fold, place_piece


def _cites(piece: dict[str, Any], spec: dict[str, Any]) -> bool:
    """Does the piece cite a line in the expected range? The evidence is `path:line`. If the answer key
    gives `natures`, only a piece of one of them counts: two pieces cut from the same line
    are not the same piece."""
    natures = spec.get("natures")
    answers = piece.get("answers") if isinstance(piece.get("answers"), dict) else {}
    if natures and fold(answers.get("nature", "")) not in natures:
        return False
    evidence = piece.get("evidence", [])
    for entry in evidence if isinstance(evidence, list) else [evidence]:
        path, _, line = str(entry).rpartition(":")
        digits = line.split("-")[0].strip()
        if path.strip().removeprefix("./").removeprefix("artifact/") == spec["file"] and digits.isdigit() \
                and spec["lines"][0] <= int(digits) <= spec["lines"][1]:
            return True
    return False


def _moves(rows: list[dict[str, Any]], create: bool = False) -> list[str]:
    """Where the plan sends the pieces it moves; a piece kept in place is not listed. In
    create mode nothing exists yet: every destination returned counts."""
    return [r["destination"]["id"] for r in rows
            if r["status"] == "placed" and (create or r["verdict"] not in (None, "KEEP"))]


def _validate_expected(grid: dict[str, Any], expected: Any) -> None:
    if not isinstance(expected, dict) or not isinstance(expected.get("traps"), list):
        raise ValueError("answer key: expected an object {traps, healthy}")
    if expected.get("mode", "review") not in MODES:
        raise ValueError(f"answer key: unknown mode {expected.get('mode')} ({', '.join(MODES)})")
    for spec in expected["traps"] + expected.get("healthy", []):
        lines = spec.get("lines")
        if not spec.get("id") or not spec.get("file") or not isinstance(lines, list) or len(lines) != 2:
            raise ValueError(f"answer key: {spec.get('id', '?')} needs an id, a file and lines [start, end]")
        natures = grid["questions"][grid["root"]]["options"]
        strangers = [n for n in spec.get("natures", []) if n not in natures]
        if strangers:
            raise ValueError(f"answer key: {spec['id']} cites the nature {', '.join(strangers)}, unknown")
        unknown = [d for d in spec.get("accept", []) if d not in grid["destinations"]]
        if unknown:
            raise ValueError(f"answer key: {spec['id']} accepts {', '.join(unknown)}, unknown destination")


def check(grid: dict[str, Any], expected: Any, pieces: list[Any]) -> dict[str, Any]:
    """Grades a review plan. Generous on the destination (several are accepted), strict on the
    evidence (the piece cites the right line) and on healthy items (none may be moved)."""
    _validate_expected(grid, expected)
    rows = [(piece, place_piece(grid, piece)) for piece in pieces]
    create = expected.get("mode", "review") == "create"
    traps, healthy = [], []
    for spec in expected["traps"]:
        got = _moves([row for piece, row in rows if _cites(piece, spec)], create)
        status = "found" if any(d in spec["accept"] for d in got) else "wrong" if any(
            _cites(piece, spec) for piece, _ in rows) else "missed"
        traps.append({"id": spec["id"], "what": spec.get("what", ""), "status": status, "got": got,
                      "accept": spec["accept"]})
    for spec in expected.get("healthy", []):
        cited = [row for piece, row in rows if _cites(piece, spec)]
        got = _moves(cited)
        healthy.append({"id": spec["id"], "what": spec.get("what", ""), "got": got,
                        "status": "flagged" if got else "kept" if cited else "absent"})
    found = sum(1 for t in traps if t["status"] == "found")
    flagged = sum(1 for h in healthy if h["status"] == "flagged")
    return {"found": found, "expected": len(traps), "flagged": flagged, "traps": traps, "healthy": healthy,
            "passed": found == len(traps) and flagged == 0}


def render_check_md(result: dict[str, Any]) -> str:
    out = [f"Traps found: {result['found']}/{result['expected']}; healthy items moved: {result['flagged']}", ""]
    for t in result["traps"]:
        detail = "" if t["status"] == "found" else (
            f" — sent to {', '.join(t['got']) or 'nowhere (kept in place)'}, expected {', '.join(t['accept'])}"
            if t["status"] == "wrong" else " — no piece cites this line")
        out.append(f"- {t['id']} {t['status']}: {t['what']}{detail}")
    for h in result["healthy"]:
        detail = f" — moved to {', '.join(h['got'])}" if h["status"] == "flagged" else ""
        out.append(f"- {h['id']} {h['status']}: {h['what']}{detail}")
    return "\n".join(out) + "\n"
