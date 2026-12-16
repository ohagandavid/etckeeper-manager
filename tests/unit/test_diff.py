from etckeeper_manager.web.diff import parse_unified_diff

PATCH = """diff --git a/etc/a b/etc/a
--- a/etc/a
+++ b/etc/a
@@ -1,2 +1,2 @@
 keep
-old
+new
"""


def test_parse_numbers_and_kinds() -> None:
    [diff] = parse_unified_diff(PATCH)
    assert (diff.old_path, diff.new_path) == ("a/etc/a", "b/etc/a")
    assert len(diff.hunks) == 1
    lines = diff.hunks[0].lines
    assert [(line.kind, line.old_no, line.new_no, line.text) for line in lines] == [
        ("context", 1, 1, "keep"),
        ("del", 2, None, "old"),
        ("add", None, 2, "new"),
    ]


def test_binary_and_no_newline_marker() -> None:
    [binary] = parse_unified_diff(
        "diff --git a/x b/x\nBinary files a/x and b/x differ\n"
    )
    assert binary.binary is True and binary.hunks == ()
    [text] = parse_unified_diff(
        "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n\\ No newline at end of file\n"
    )
    assert text.hunks[0].lines[-1].text == "b"


def test_empty_patch() -> None:
    assert parse_unified_diff("") == []
