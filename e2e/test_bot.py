"""Drives the bot the way Slack does, against the ArgoCD from ./e2e/argocd.sh.

Slack itself is replaced by a small local server that records what the bot
sends. Run with: uv run pytest e2e
"""
import hashlib
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

SECRET = "e2e-signing-secret"
ALICE, MALLORY, BOT = "U0ALICE", "U0MALLORY", "U0BOT"
sent = []  # (path, body) of every call the bot made to "Slack"


class FakeSlack(BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if "json" in self.headers.get("Content-Type", ""):
            body = json.loads(raw)
        elif self.path.startswith("/upload"):
            body = raw.decode()
        else:
            body = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        sent.append((self.path, body))
        answer = {"ok": True}
        if self.path == "/files.getUploadURLExternal":
            answer.update(upload_url=f"http://127.0.0.1:{self.server.server_port}/upload", file_id="F1")
        if self.path == "/files.completeUploadExternal":
            answer.update(files=[{"id": "F1"}])
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(answer).encode())

    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def bot():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSlack)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for line in (Path(__file__).parent / ".env").read_text().splitlines():
        key, _, value = line.partition("=")
        os.environ[key] = value
    os.environ.update(
        SLACK_TOKEN="xoxb-e2e",
        SIGNING_SECRET=SECRET,
        SLACK_API_URL=f"http://127.0.0.1:{server.server_port}/",
        ALLOWED_USERS=ALICE,
        ROLLBACK_TABLE_FIELDS="replicaCount,image.tag",
        AUTO_DISABLE_SYNC_ON_ROLLBACK="true",
    )
    import main

    main.response_url = f"http://127.0.0.1:{server.server_port}/response"
    return main


def signed(body):
    ts = str(int(time.time()))
    digest = hmac.new(SECRET.encode(), f"v0:{ts}:{body}".encode(), hashlib.sha256).hexdigest()
    return {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": f"v0={digest}"}


def mention(bot, user, text):
    """An app_mention event. Returns what the bot posted to the channel."""
    del sent[:]
    body = json.dumps(
        {
            "type": "event_callback",
            "authorizations": [{"user_id": BOT}],
            "event": {"type": "app_mention", "user": user, "channel": "C1", "text": f"<@{BOT}> {text}"},
        }
    )
    resp = bot.app.test_client().post(
        "/slack/events", data=body, headers={**signed(body), "Content-Type": "application/json"}
    )
    assert resp.status_code == 200
    return sent[-1][1]


def click(bot, user, message, answer="yes"):
    """Press a button on a confirmation message. Returns the bot's answer."""
    del sent[:]
    payload = {
        "callback_id": message["attachments"][0]["callback_id"],
        "actions": [{"name": "confirmation", "value": answer}],
        "user": {"id": user},
        "channel": {"id": "C1"},
        "response_url": bot.response_url,
    }
    body = "payload=" + json.dumps(payload)
    resp = bot.app.test_client().post(
        "/interactions", data=body, headers={**signed(body), "Content-Type": "application/x-www-form-urlencoded"}
    )
    assert resp.status_code == 200
    wait_for(lambda: any(path == "/response" for path, _ in sent), 60)
    return next(body for path, body in sent if path == "/response")


def wait_for(check, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return
        time.sleep(1)
    raise AssertionError("timed out")


def app_state(bot):
    return bot.argocd.get_application("guestbook")


def settled(bot):
    """The last operation finished and nothing is left to sync."""
    status = app_state(bot)["status"]
    return (
        status.get("operationState", {}).get("phase") == "Succeeded"
        and status["sync"]["status"] == "Synced"
    )


def set_spec(bot, patch):
    bot.argocd._call(
        "PATCH",
        "applications/guestbook",
        json={"name": "guestbook", "patchType": "merge", "patch": json.dumps({"spec": patch})},
    )


def test_requests_that_are_not_from_slack_are_refused(bot):
    client = bot.app.test_client()
    forged = "payload=" + json.dumps(
        {
            "callback_id": "sync|guestbook",
            "actions": [{"value": "yes"}],
            "user": {"id": ALICE},
            "channel": {"id": "C1"},
            "response_url": bot.response_url,
        }
    )
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    assert client.post("/interactions", data=forged, headers=form).status_code == 401
    old = {"X-Slack-Request-Timestamp": "1700000000", "X-Slack-Signature": "v0=abc"}
    assert client.post("/interactions", data=forged, headers={**form, **old}).status_code == 401
    assert client.post("/slack/events", json={"type": "url_verification", "challenge": "x"}).status_code == 401


def test_slack_url_check(bot):
    body = json.dumps({"type": "url_verification", "challenge": "abc123"})
    resp = bot.app.test_client().post(
        "/slack/events", data=body, headers={**signed(body), "Content-Type": "application/json"}
    )
    assert resp.get_json() == {"challenge": "abc123"}


def test_help_is_for_everyone_and_commands_are_not(bot):
    assert "rollback APP_NAME REVISION_NUMBER" in mention(bot, MALLORY, "help")["text"]
    denied = mention(bot, MALLORY, "sync guestbook")
    assert "not on the list" in denied["text"] and "attachments" not in denied
    assert "I don't know" in mention(bot, ALICE, "deploy everything")["text"]
    assert "I don't know" in mention(bot, ALICE, "sync guestbook/../../x")["text"]


def test_only_allowed_users_can_confirm(bot):
    question = mention(bot, ALICE, "sync guestbook")
    before = app_state(bot)["status"].get("history") or []
    answer = click(bot, MALLORY, question)
    assert "not on the list" in answer["text"] and answer["replace_original"] is False
    assert "Cancelled" in click(bot, MALLORY, question, answer="no")["text"]
    assert (app_state(bot)["status"].get("history") or []) == before


def test_list_apps(bot):
    answer = click(bot, ALICE, mention(bot, ALICE, "list_apps"))
    assert "guestbook" in answer["text"]


def test_sync_then_roll_back(bot):
    assert "Sync of `guestbook` started" in click(bot, ALICE, mention(bot, ALICE, "sync guestbook"))["text"]
    wait_for(lambda: settled(bot), 180)
    first = app_state(bot)["status"]["history"][-1]["id"]

    # a second deploy with 2 replicas, and auto-sync on like a uat app
    set_spec(
        bot,
        {
            "source": {"helm": {"parameters": [{"name": "replicaCount", "value": "2"}]}},
            "syncPolicy": {"automated": {"prune": True}},
        },
    )
    wait_for(lambda: len(app_state(bot)["status"]["history"]) > 1 and settled(bot), 180)

    table = click(bot, ALICE, mention(bot, ALICE, "rollback_revisions guestbook"))["text"]
    print(table)
    rows = [[cell.strip() for cell in line.split("|")[1:-1]] for line in table.splitlines() if "guestbook " in line]
    assert rows[0][3] == "2" and rows[-1][3] == "1", table
    assert rows[0][4] not in ("", "N/A"), table

    answer = click(bot, ALICE, mention(bot, ALICE, f"rollback guestbook {first}"))["text"]
    assert f"Rollback of `guestbook` to revision `{first}` started" in answer
    assert "Auto-sync was on" in answer
    policy = app_state(bot)["spec"]["syncPolicy"]
    assert "automated" not in policy and policy["syncOptions"] == ["CreateNamespace=true"]
    wait_for(lambda: app_state(bot)["status"].get("operationState", {}).get("phase") == "Succeeded", 180)


def test_logs(bot):
    wait_for(lambda: app_state(bot)["status"]["health"]["status"] == "Healthy", 240)
    answer = click(bot, ALICE, mention(bot, ALICE, "logs guestbook"))
    assert "download the last 50 lines" in answer["text"]
    wait_for(lambda: any(path == "/upload" for path, _ in sent), 30)
    upload = next(body for path, body in sent if path == "/upload")
    print(upload[:400])
    assert "guestbook-helm-guestbook" in upload
