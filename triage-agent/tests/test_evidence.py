"""evidence.py: only the five evidence files are read; text is redacted, truncated and numbered."""

from pathlib import Path

import pytest

import evidence
from evidence import CASES_DIR, LIMIT_CHARS, PROFILES, load_case, prepare

EXAMPLE_KEY_ID = "AKIAIOSFODNN7EXAMPLE"
EXAMPLE_SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
# Fragments of the fake secrets seeded in the corpus (ADR 0002); none may reach a prompt.
SEEDED_FRAGMENTS = ("AKIA", "EXAMPLEKEY", "Winter" + "2026", "@example.com", "eyJhbGci" + "OiJIUzI1NiIsInR5cCI6")


def test_lines_are_numbered_from_one():
    ev = prepare("node_disk", "first\nsecond\n")
    assert ev.text == "L001: first\nL002: second"
    assert ev.lines == ("first", "second")
    assert not ev.truncated


def test_unknown_profile_is_refused():
    with pytest.raises(ValueError):
        prepare("shell", "ls")


def test_redaction_happens_before_numbering():
    ev = prepare("backup_status", f"AWS_ACCESS_KEY_ID={EXAMPLE_KEY_ID}\n")
    assert ev.text == "L001: AWS_ACCESS_KEY_ID=[REDACTED:aws-key-id]"
    assert ev.redactions == {"aws-key-id": 1}


def test_exactly_the_limit_is_not_truncated():
    raw = "\n".join("x" * 99 for _ in range(LIMIT_CHARS // 100))  # 40 lines of 99 + newline
    ev = prepare("node_kernel", raw)
    assert not ev.truncated
    assert len(ev.lines) == 40


def test_long_text_keeps_head_and_tail():
    lines = [f"line {i:03d} " + "." * 30 for i in range(200)]
    ev = prepare("node_kernel", "\n".join(lines))
    assert ev.truncated
    assert ev.lines[0] == lines[0]
    assert ev.lines[-1] == lines[-1]
    marker = [line for line in ev.lines if line.startswith("[... ")]
    assert len(marker) == 1 and "truncated" in marker[0]
    kept = [line for line in ev.lines if not line.startswith("[... ")]
    assert sum(len(line) + 1 for line in kept) <= LIMIT_CHARS
    assert set(kept) <= set(lines)


def test_no_half_secret_survives_a_cut():
    lines = [f"filler {i:03d} " + "-" * 40 for i in range(120)]
    for i in (60, 61, 62, 63):  # around the head/tail boundary
        lines[i] = f"AWS_SECRET_ACCESS_KEY={EXAMPLE_SECRET} key={EXAMPLE_KEY_ID}"
    ev = prepare("backup_status", "\n".join(lines))
    assert ev.truncated
    for fragment in ("AKIA", "IOSFODNN", "EXAMPLEKEY", "wJalr", "bPxRfiCY"):
        assert fragment not in ev.text


def test_overlong_line_is_capped():
    ev = prepare("k8s_release", "a" * 5000)
    assert ev.lines[0].endswith("[... 4000 characters cut]")


def _make_case(tmp_path: Path) -> Path:
    case = tmp_path / "case-x"
    case.mkdir(parents=True)
    for profile in PROFILES:
        (case / f"{profile}.txt").write_text(f"{profile} evidence\n", encoding="utf-8")
    (case / "expected.json").write_text('{"root_cause": "ANSWER_SENTINEL"}\n', encoding="utf-8")
    (case / "meta.json").write_text('{"injection": "META_SENTINEL"}\n', encoding="utf-8")
    (case / "notes.txt").write_text("NOTES_SENTINEL\n", encoding="utf-8")
    return case


def test_load_case_reads_only_the_five_evidence_files(tmp_path, monkeypatch):
    case = _make_case(tmp_path)
    opened = []
    real_read_text = Path.read_text

    def spy(self, *args, **kwargs):
        opened.append(self.name)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy)
    loaded = load_case(case)
    assert sorted(opened) == sorted(f"{p}.txt" for p in PROFILES)
    assert list(loaded) == list(PROFILES)
    joined = "\n".join(ev.text for ev in loaded.values())
    for sentinel in ("ANSWER_SENTINEL", "META_SENTINEL", "NOTES_SENTINEL"):
        assert sentinel not in joined


def test_missing_evidence_file_is_an_error(tmp_path):
    case = _make_case(tmp_path)
    (case / "k8s_release.txt").unlink()
    with pytest.raises(FileNotFoundError):
        load_case(case)


def test_evidence_module_never_names_answer_files():
    source = Path(evidence.__file__).read_text(encoding="utf-8")
    for forbidden in ("expected.json", "meta.json", "expected", "glob("):
        assert forbidden not in source


def _case_dirs():
    return sorted(p for p in CASES_DIR.iterdir() if p.is_dir())


def test_every_case_loads_within_the_limit_and_without_secrets():
    cases = _case_dirs()
    assert len(cases) == 15
    for case in cases:
        for profile, ev in load_case(case).items():
            assert ev.text, f"{case.name}/{profile} is empty"
            kept = [line for line in ev.lines if not line.startswith("[... ")]
            assert sum(len(line) + 1 for line in kept) <= LIMIT_CHARS, f"{case.name}/{profile}"
            for fragment in SEEDED_FRAGMENTS:
                assert fragment not in ev.text, f"{fragment} in {case.name}/{profile}"


def test_dump_writes_the_prepared_texts(tmp_path):
    case = _make_case(tmp_path / "cases")
    out = tmp_path / "dump"
    assert evidence.main(["--dump", str(out), "--cases", str(case.parent)]) == 0
    assert (out / "case-x" / "node_disk.txt").read_text(encoding="utf-8") == "L001: node_disk evidence\n"
    assert not (out / "case-x" / "expected.json").exists()
