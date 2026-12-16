from httpx import AsyncClient

PATCH = """diff --git a/a.conf b/a.conf
--- a/a.conf
+++ b/a.conf
@@ -1,2 +1,2 @@
 keep
-old <script>
+new
"""


async def test_compare_renders_combined_and_steps(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses["compare"] = {
        "path": "a.conf",
        "sections": [
            {
                "kind": "combined",
                "from_ref": "a" * 40,
                "to_ref": "c" * 40,
                "patch": PATCH,
                "truncated": False,
            },
            {
                "kind": "step",
                "from_ref": "a" * 40,
                "to_ref": "b" * 40,
                "patch": PATCH,
                "truncated": False,
            },
            {
                "kind": "step",
                "from_ref": "b" * 40,
                "to_ref": "c" * 40,
                "patch": PATCH,
                "truncated": False,
            },
        ],
    }
    await login(client)
    r = await client.get(
        "/diff",
        params=[
            ("path", "a.conf"),
            ("commits", "a" * 40),
            ("commits", "b" * 40),
            ("commits", "c" * 40),
        ],
    )
    assert r.status_code == 200
    assert "Combined" in r.text and r.text.count('class="diff-add"') >= 3
    assert (
        'class="diff-del"' in r.text
        and "&lt;script&gt;" in r.text
        and "<script>" not in r.text
    )
    assert fake_helper.calls[-1] == (
        "compare",
        {
            "path": "a.conf",
            "commits": ["a" * 40, "b" * 40, "c" * 40],
        },
    )


async def test_compare_requires_file_and_two_commits(
    client: AsyncClient, fake_helper, login
) -> None:
    await login(client)
    r = await client.get("/diff", params={"path": "a.conf", "commits": ["a" * 40]})
    assert r.status_code == 400 and "at least two commits" in r.text
    assert not any(op == "compare" for op, _ in fake_helper.calls)
