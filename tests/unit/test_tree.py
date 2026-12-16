from etckeeper_manager.web.tree import build_tree


def test_build_tree_nested_sorted() -> None:
    roots = build_tree(
        [
            ("z.txt", "file"),
            ("ssh/sshd_config", "file"),
            ("apt/sources.list", "file"),
            ("ssh/link", "symlink"),
        ]
    )
    assert [node.name for node in roots] == ["apt", "ssh", "z.txt"]
    ssh = roots[1]
    assert [child.name for child in ssh.children] == ["link", "sshd_config"]
    assert ssh.children[1].path == "ssh/sshd_config" and ssh.children[1].kind == "file"
