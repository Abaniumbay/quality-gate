import pytest

from quality_gate.errors import Rejected
from quality_gate.git import changes, merge_base


def by_path(root, base):
    return {change.path: change for change in changes(root, base)}


def test_added_lines_carry_their_head_line_numbers(repo):
    repo.write("src/a.ts", "one\ntwo\nthree\n")
    base = repo.commit("base")
    repo.write("src/a.ts", "one\nnew\ntwo\nthree\nlast\n")
    repo.commit()
    change = by_path(repo.root, base)["src/a.ts"]
    assert change.old_path == "src/a.ts"
    assert change.added_lines == [(2, "new"), (5, "last")]


def test_a_new_file_has_no_base_path(repo):
    repo.write("keep.txt", "x\n")
    base = repo.commit("base")
    repo.write("src/new.py", "a\nb\n")
    repo.commit()
    change = by_path(repo.root, base)["src/new.py"]
    assert change.old_path is None
    assert change.added_lines == [(1, "a"), (2, "b")]


def test_a_renamed_file_keeps_its_base_path(repo):
    repo.write("src/old.py", "".join(f"line {n}\n" for n in range(20)))
    base = repo.commit("base")
    repo.git("mv", "src/old.py", "src/new.py")
    repo.write("src/new.py", "".join(f"line {n}\n" for n in range(20)) + "added\n")
    repo.commit()
    change = by_path(repo.root, base)["src/new.py"]
    assert change.old_path == "src/old.py"
    assert change.added_lines == [(21, "added")]


def test_a_deletion_touches_the_line_after_it(repo):
    repo.write("a.py", "one\ntwo\nthree\n")
    base = repo.commit("base")
    repo.write("a.py", "one\nthree\n")
    repo.commit()
    change = by_path(repo.root, base)["a.py"]
    assert change.added_lines == []
    assert change.ranges == [(1, 2)]


def test_deleted_files_are_left_out(repo):
    repo.write("gone.py", "x\n")
    repo.write("keep.py", "x\n")
    base = repo.commit("base")
    repo.remove("gone.py")
    repo.commit()
    assert by_path(repo.root, base) == {}


def test_unusual_file_names_are_decoded(repo):
    repo.write("keep.txt", "x\n")
    base = repo.commit("base")
    repo.write('src/we"ird name é.ts', "x\n")
    repo.commit()
    assert list(by_path(repo.root, base)) == ['src/we"ird name é.ts']


def test_an_unknown_base_is_rejected(repo):
    repo.write("a.py", "x\n")
    repo.commit()
    with pytest.raises(Rejected, match="cannot be resolved"):
        merge_base(repo.root, "no-such-ref")


def test_the_merge_base_ignores_later_commits_on_the_base_branch(repo):
    repo.write("a.py", "x\n")
    base = repo.commit("base")
    repo.branch()
    repo.write("a.py", "x\ny\n")
    repo.commit()
    repo.git("checkout", "-q", "main")
    repo.write("other.py", "z\n")
    repo.commit("later on main")
    repo.git("checkout", "-q", "change")
    assert merge_base(repo.root, "main") == base
