from httpx import AsyncClient

from tests.support import hidden_csrf

CONFIG = {
    "fields": {
        "VCS": "git",
        "HIGHLEVEL_PACKAGE_MANAGER": "apt",
        "LOWLEVEL_PACKAGE_MANAGER": "dpkg",
        "AVOID_DAILY_AUTOCOMMITS": False,
        "AVOID_SPECIAL_FILE_WARNING": False,
        "AVOID_COMMIT_BEFORE_INSTALL": False,
        "PUSH_REMOTE": "",
        "GIT_COMMIT_OPTIONS": "",
    },
    "choices": {
        "HIGHLEVEL_PACKAGE_MANAGER": ["apt", "dnf"],
        "LOWLEVEL_PACKAGE_MANAGER": ["dpkg", "rpm"],
    },
    "readonly": {"VCS": "git"},
}


async def test_settings_render_and_update(
    client: AsyncClient, fake_helper, login
) -> None:
    fake_helper.responses.update(
        {
            "get_config": CONFIG,
            "status": {
                "head": None,
                "branch": "main",
                "dirty_paths": [],
                "rollback": None,
                "apt_tag_enabled": True,
            },
            "update_config": {"changed": True, "sha": "c" * 40},
            "set_apt_tag": {"enabled": False},
        }
    )
    await login(client)
    page = await client.get("/settings")
    assert (
        page.status_code == 200
        and "AVOID_DAILY_AUTOCOMMITS" in page.text
        and "git" in page.text
    )
    csrf = hidden_csrf(page.text)
    r = await client.post(
        "/settings/etckeeper",
        data={
            "HIGHLEVEL_PACKAGE_MANAGER": "apt",
            "LOWLEVEL_PACKAGE_MANAGER": "dpkg",
            "AVOID_DAILY_AUTOCOMMITS": "1",
            "PUSH_REMOTE": "",
            "GIT_COMMIT_OPTIONS": "",
            "csrf_token": csrf,
        },
    )
    assert r.status_code == 303
    values = [p["values"] for op, p in fake_helper.calls if op == "update_config"][-1]
    assert (
        values["AVOID_DAILY_AUTOCOMMITS"] is True
        and values["AVOID_SPECIAL_FILE_WARNING"] is False
    )
    r = await client.post("/settings/apt-tag", data={"csrf_token": csrf})
    assert r.status_code == 303
    assert [p for op, p in fake_helper.calls if op == "set_apt_tag"][-1] == {
        "enabled": False
    }
