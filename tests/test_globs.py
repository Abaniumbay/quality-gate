from quality_gate.globs import matches, selected


def test_a_pattern_without_a_slash_matches_the_name_in_any_folder():
    assert matches("src/a/b.test.ts", ["*.test.ts"])
    assert matches("b.test.ts", ["*.test.ts"])
    assert not matches("src/a/b.ts", ["*.test.ts"])


def test_a_single_star_stays_inside_one_segment():
    assert matches("src/a.ts", ["src/*.ts"])
    assert not matches("src/a/b.ts", ["src/*.ts"])


def test_a_double_star_spans_any_number_of_segments():
    assert matches("src/a.ts", ["src/**/*.ts"])
    assert matches("src/a/b/c.ts", ["src/**/*.ts"])
    assert matches("src/a/b/c.ts", ["src/**"])
    assert not matches("lib/a.ts", ["src/**"])


def test_braces_offer_alternatives():
    assert matches("app/x.tsx", ["app/**/*.{ts,tsx}"])
    assert matches("app/x.ts", ["app/**/*.{ts,tsx}"])
    assert not matches("app/x.js", ["app/**/*.{ts,tsx}"])


def test_a_folder_pattern_matches_everything_inside_it():
    assert matches("tests/a/b.py", ["tests/"])
    assert matches("tests/a/b.py", ["tests"])
    assert matches("pkg/generated/x.dart", ["generated"])


def test_selected_needs_an_include_match_and_no_exclude_match():
    assert selected("src/a.ts", ["src/**"], ["*.test.ts"])
    assert not selected("src/a.test.ts", ["src/**"], ["*.test.ts"])
    assert not selected("scripts/a.ts", ["src/**"], [])
    assert selected("scripts/a.ts", [], [])
