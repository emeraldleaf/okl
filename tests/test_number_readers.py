"""A string read as a number is checked with isdecimal(), never isdigit().

isdigit() is true of "²" and the other superscript and circled digits, and int() refuses each: a
setting that passed the check ended in a ValueError instead of the setting's own refusal. The
release sweep before 0.23.0 found it at three readers (#584), and the lesson review of that fix
found a fourth the sweep had not named (fix-the-class-not-the-instance). isdecimal() is true of
exactly the strings of digits int() reads. This holds every Python and shell file the repository
tracks, its hooks' inline Python included, so a fifth reader fails here rather than in a review.
"""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CALL = re.compile(r"\.is" + r"digit\(")   # split, so this file does not name the call it looks for


def tracked() -> dict[str, str]:
    """Every Python and shell file the repository tracks, the scaffold's extensionless git hooks too."""
    names = subprocess.run(["git", "-C", str(REPO), "ls-files", "--", "*.py", "*.sh", "src/okl/scaffold/git-hooks/*"],
                           capture_output=True, text=True, check=True).stdout.split()
    return {n: (REPO / n).read_text(encoding="utf-8") for n in names if (REPO / n).exists()}


def calls(sources: dict[str, str]) -> list[str]:
    """Each file:line that calls isdigit()."""
    return [f"{path}:{i}" for path, text in sources.items()
            for i, line in enumerate(text.splitlines(), 1) if CALL.search(line)]


def test_no_tracked_file_reads_a_number_through_isdigit():
    """Use isdecimal() at every reader, the next one included."""
    assert calls(tracked()) == [], "use isdecimal(): int() refuses digits isdigit() accepts, such as '²'"


def test_the_two_checks_differ_where_int_does():
    """The reason, held: the check finds the call, and int() reads what isdecimal() accepts."""
    assert calls({"a.py": "x = s.is" + "digit()\n", "b.sh": "ok = s.isdecimal()\n"}) == ["a.py:1"]
    assert "²".isdigit() and not "²".isdecimal() and int("٣") == 3 and "٣".isdecimal()
