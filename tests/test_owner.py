"""Desktop setup logic with HTTP replaced. No Tk window or credentials required."""

import runpy
from secrets import token_urlsafe
import pytest


@pytest.mark.parametrize(
    "scenario", ["cycle", "conflict", "declined", "wrong_secret", "wrong_bot"]
)
def test_owner_actions(scenario, monkeypatch):
    manage = runpy.run_path("tools/telegram_setup.pyw")["manage"]
    origin = "https://tasksync-example.onrender.com"
    state = {
        "url": "https://other.invalid" if scenario == "conflict" else "",
        "pending_update_count": 0,
    }
    changes = []
    secret = token_urlsafe(32)

    def post(host, path, data, headers=None):
        if host == "tasksync-example.onrender.com":
            assert (
                path == "/telegram/webhook"
                and headers["X-Telegram-Bot-Api-Secret-Token"] == secret
            )
            if scenario == "wrong_secret":
                return 403, {}
            return 422, {"detail": "Invalid update"}
        assert host == "api.telegram.org"
        method = path.split("/")[-1]
        if method == "getMe":
            result = {
                "username": "other" if scenario == "wrong_bot" else "TaskSyncTestBot"
            }
        elif method == "getWebhookInfo":
            result = state
        else:
            assert data["drop_pending_updates"] is False
            changes.append(method)
            state["url"] = data.get("url", "")
            result = True
        return 200, {"ok": True, "result": result}

    monkeypatch.setitem(manage.__globals__, "post", post)
    args = (
        origin,
        "TaskSyncTestBot",
        "23:" + token_urlsafe(24),
        secret,
        lambda question: scenario != "declined",
    )
    manage("check", *args)
    assert not changes
    manage("set", *args)
    if scenario == "cycle":
        assert state["url"] == origin + "/telegram/webhook"
        manage("delete", *args)
        assert changes == ["setWebhook", "deleteWebhook"] and state["url"] == ""
    else:
        assert not changes
