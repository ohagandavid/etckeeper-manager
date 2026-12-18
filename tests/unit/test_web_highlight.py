from etckeeper_manager.web.highlight import highlight_file


def test_python_file_gets_python_lexer_and_token_classes() -> None:
    result = highlight_file(
        "python/app.py",
        "def greet(name):\n    return f'hi {name}'\n",
    )
    assert result.language == "Python"
    assert result.language_slug == "python"
    assert 'class="k"' in result.html
    assert 'class="nf"' in result.html


def test_extensionless_config_file_gets_config_highlighting() -> None:
    result = highlight_file("ssh/sshd_config", "Port 22\n")
    assert result.language == "INI"
    assert result.language_slug == "ini"
    assert 'class="na"' in result.html
    assert "Port 22" in result.html


def test_shebang_detects_script_language() -> None:
    result = highlight_file("bin/backup", "#!/bin/bash\necho hi\n")
    assert result.language == "Bash"
    assert result.language_slug == "bash"
    assert 'class="nb"' in result.html


def test_html_is_escaped_not_injected() -> None:
    result = highlight_file("www/index.html", "<script>alert(1)</script>\n")
    assert "&lt;" in result.html and "&gt;" in result.html
    assert "<script>" not in result.html


def test_unknown_plain_text_uses_safe_plain_rendering() -> None:
    result = highlight_file("notes.unknown", "plain <text> & more\n")
    assert result.language == "Plain text"
    assert result.language_slug == "plain-text"
    assert "plain &lt;text&gt; &amp; more" in result.html


def test_shebang_handles_env_options_and_crlf() -> None:
    env_result = highlight_file(
        "bin/tool", "#!/usr/bin/env -S python3.12 -u\nprint(1)\n"
    )
    assert env_result.language == "Python"
    crlf_result = highlight_file("bin/tool", "#!/bin/bash\r\necho hi\r\n")
    assert crlf_result.language == "Bash"


def test_large_content_skips_pygments_and_stays_escaped() -> None:
    content = "<x>" * 40_000
    result = highlight_file("python/big.py", content)
    assert result.language == "Python"
    assert "&lt;x&gt;" in result.html
    assert '<span class="' not in result.html
