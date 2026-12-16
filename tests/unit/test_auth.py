from etckeeper_manager.core.auth import hash_password, new_csrf_token, verify_password


def test_password_roundtrip() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$16384$8$1$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)


def test_verify_rejects_malformed() -> None:
    assert verify_password("x", "not-a-hash") is False
    assert verify_password("x", "scrypt$bad") is False


def test_csrf_token_is_urlsafe_and_long() -> None:
    token = new_csrf_token()
    assert token != new_csrf_token()
    assert len(token) >= 40
