from quality_gate.checks import complexity
from quality_gate.git import changes, merge_base

SIMPLE = "def simple(a):\n    return a\n"
# Cyclomatic complexity 4 against a limit of 3.
BRANCHY = (
    "def branchy(a):\n"
    "    if a == 1:\n        return 1\n"
    "    if a == 2:\n        return 2\n"
    "    if a == 3:\n        return 3\n"
    "    return 0\n"
)
BRANCHIER = BRANCHY.replace("    return 0\n", "    if a == 4:\n        return 4\n    return 0\n")


def judge(repo, config):
    base = merge_base(repo.root, "main")
    return complexity.run(repo.root, base, config, changes(repo.root, base))


def start(repo, files):
    for path, text in files.items():
        repo.write(path, text)
    repo.commit("base")
    repo.branch()


def test_a_new_function_over_a_limit_is_a_violation(repo, config_of):
    start(repo, {"src/a.py": SIMPLE})
    repo.write("src/a.py", SIMPLE + BRANCHY)
    repo.commit()
    check = judge(repo, config_of())
    assert [(v.file, v.line, v.message) for v in check.violations] == [
        ("src/a.py", 3, "branchy is new with 4 cyclomatic complexity (limit 3)."),
    ]


def test_too_many_parameters_and_lines_are_violations_too(repo, config_of):
    start(repo, {"keep.py": SIMPLE})
    body = "".join(f"    x{n} = {n}\n" for n in range(11))
    repo.write("src/long.py", f"def long(a, b, c):\n{body}    return a\n")
    repo.commit()
    messages = [v.message for v in judge(repo, config_of()).violations]
    assert messages == [
        "long is new with 13 lines of code (limit 10).",
        "long is new with 3 parameters (limit 2).",
    ]


def test_a_function_already_over_the_limit_may_change_without_getting_worse(repo, config_of):
    start(repo, {"src/a.py": BRANCHY})
    repo.write("src/a.py", BRANCHY.replace("return 1", "return 10"))
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_a_function_over_the_limit_that_gets_worse_is_a_violation(repo, config_of):
    start(repo, {"src/a.py": BRANCHY})
    repo.write("src/a.py", BRANCHIER)
    repo.commit()
    assert [v.message for v in judge(repo, config_of()).violations] == [
        "branchy rose from 4 to 5 cyclomatic complexity (limit 3).",
    ]


def test_a_function_the_change_does_not_touch_is_not_judged(repo, config_of):
    start(repo, {"src/a.py": BRANCHY + SIMPLE})
    repo.write("src/a.py", BRANCHY + SIMPLE.replace("return a", "return a + 1"))
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_a_renamed_file_is_compared_with_its_old_path(repo, config_of):
    start(repo, {"src/old.py": BRANCHY + "\n" * 3 + SIMPLE})
    repo.git("mv", "src/old.py", "src/new.py")
    repo.write("src/new.py", BRANCHY.replace("return 1", "return 10") + "\n" * 3 + SIMPLE)
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_overloads_are_paired_by_signature(repo, config_of):
    branchy_cs = "    if (a == 1) return 1;\n    if (a == 2) return 2;\n    if (a == 3) return 3;\n"
    base = (
        "class C {\n"
        f"  int F(int a) {{\n{branchy_cs}    return 0;\n  }}\n"
        "  int F(string a) {\n    return 0;\n  }\n"
        "}\n"
    )
    start(repo, {"src/C.cs": base})
    # The overloads swap places, so both are touched; pairing by name alone would compare the
    # branchy one with the simple one and call it worse.
    swapped = (
        "class C {\n"
        "  int F(string a) {\n    return 1;\n  }\n"
        f"  int F(int a) {{\n{branchy_cs}    return 0;\n  }}\n"
        "}\n"
    )
    repo.write("src/C.cs", swapped)
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_functions_that_share_a_name_are_paired_by_where_they_stood(repo, config_of):
    branchy = "  if (a == 1) return 1;\n  if (a == 2) return 2;\n  if (a == 3) return 3;\n"
    start(repo, {"src/a.ts": f"run(() => 1);\nrun(() => {{\n{branchy}  return 0;\n}});\n"})
    # The small anonymous function goes and the branchy one changes without getting worse; paired in
    # order, the branchy one would be compared with the small one and called worse.
    repo.write("src/a.ts", f"run(() => {{\n{branchy}  return 5;\n}});\n")
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_a_new_function_does_not_take_the_place_of_the_one_beside_it(repo, config_of):
    branchy = "  if (a == 1) return 1;\n  if (a == 2) return 2;\n  if (a == 3) return 3;\n"
    start(repo, {"src/a.ts": f"run(() => 1);\nrun(() => {{\n{branchy}  return 0;\n}});\n"})
    # A new small function lands where the branchy one stood; paired in order, it would take the branchy one's
    # counterpart and every function after it would shift by one, so the branchy one would look new.
    repo.write("src/a.ts", f"run(() => 1);\nrun(() => 2);\nrun(() => {{\n{branchy}  return 5;\n}});\n")
    repo.commit()
    assert judge(repo, config_of()).violations == []


def test_excluded_paths_and_unknown_languages_are_skipped(repo, config_of):
    start(repo, {"keep.py": SIMPLE})
    repo.write("vendor/lib.py", BRANCHY)
    repo.write("notes/data.unknown", "if if if if\n")
    repo.commit()
    assert judge(repo, config_of('[complexity]\nexclude = ["vendor/**"]\n')).violations == []


def test_dart_and_tsx_are_measured(repo, config_of):
    start(repo, {"keep.py": SIMPLE})
    dart = "int f(int a) {\n  if (a == 1) return 1;\n  if (a == 2) return 2;\n  if (a == 3) return 3;\n  return 0;\n}\n"
    tsx = "export function View(a: number) {\n  if (a === 1) return <b/>;\n  if (a === 2) return <i/>;\n  if (a === 3) return <u/>;\n  return null;\n}\n"
    repo.write("lib/f.dart", dart)
    repo.write("web/View.tsx", tsx)
    repo.commit()
    assert sorted(v.file for v in judge(repo, config_of()).violations) == ["lib/f.dart", "web/View.tsx"]


def test_a_violation_is_listed_but_passes_by_default(repo, config_of):
    start(repo, {"src/a.py": SIMPLE})
    repo.write("src/a.py", SIMPLE + BRANCHY)
    repo.commit()
    check = judge(repo, config_of())
    assert (check.status, len(check.violations)) == ("pass", 1)
    assert check.summary == "1 complexity limit violation(s) in changed functions. Reported only: this does not fail the gate."


def test_a_violation_fails_when_the_repository_makes_complexity_blocking(repo, config_of):
    start(repo, {"src/a.py": SIMPLE})
    repo.write("src/a.py", SIMPLE + BRANCHY)
    repo.commit()
    check = judge(repo, config_of("[complexity]\nblocking = true\n"))
    assert (check.status, check.summary) == ("fail", "1 complexity limit violation(s) in changed functions.")
