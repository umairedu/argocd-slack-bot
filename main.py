"""Slack bot for ArgoCD: sync, roll back, list apps and fetch logs from a channel."""
import json
import logging
import re
import threading

from flask import Flask, jsonify, request
from slack_sdk.signature import SignatureVerifier

import argocd_api as argocd
import slack_api as slack
from config import Config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

if Config.missing():
    raise SystemExit(f"Missing required settings: {', '.join(Config.missing())}")

app = Flask(__name__)
verifier = SignatureVerifier(Config.SLACK_SIGNING_SECRET)

APP = r"([a-z0-9][a-z0-9.-]*)"
COMMANDS = [
    (r"list_apps$", "list", "list the running apps"),
    (rf"sync\s+{APP}$", "sync", "sync `{0}` to its target revision"),
    (rf"logs\s+{APP}$", "logs", "get the logs of `{0}`"),
    (rf"rollback_revisions\s+{APP}$", "revisions", "list the revisions of `{0}`"),
    (rf"rollback\s+{APP}\s+(\d+)$", "rollback", "roll `{0}` back to revision `{1}`"),
]
DENIED = "You are not on the list of people who can use this bot. Ask the DevOps team for access."


def from_slack():
    return verifier.is_valid_request(request.get_data(), request.headers)


@app.get("/health")
def health():
    return jsonify(status="healthy")


@app.post("/slack/events")
def events():
    if not from_slack():
        return "", 401
    body = request.get_json(silent=True) or {}
    if body.get("type") == "url_verification":
        return jsonify(challenge=body.get("challenge"))
    # Slack repeats an event when the answer was slow. The first one was handled.
    if request.headers.get("X-Slack-Retry-Num"):
        return "", 200
    event = body.get("event") or {}
    if event.get("type") == "app_mention" and not event.get("subtype") and event.get("user"):
        bot_user = (body.get("authorizations") or [{}])[0].get("user_id", "")
        on_mention(event["channel"], event["user"], bot_user, event.get("text", ""))
    return "", 200


def on_mention(channel, user, bot_user, text):
    text = re.sub(r"<@[^>]+>", "", text).strip()
    if text == "help":
        slack.send_help(channel, user, bot_user)
        return
    if not Config.is_user_authorized(user):
        log.warning("denied: %s tried %r", user, text)
        slack.post(channel, f"<@{user}> {DENIED}")
        return
    for pattern, action, question in COMMANDS:
        match = re.match(pattern, text)
        if match:
            args = match.groups()
            slack.ask_confirmation(
                channel,
                "|".join([action, *args]),
                f"<@{user}> wants to {question.format(*args)}. Go ahead?",
            )
            return
    slack.post(channel, f"<@{user}> I don't know `{text}`. Try `help`.")


@app.post("/interactions")
def interactions():
    if not from_slack():
        return "", 401
    try:
        payload = json.loads(request.form.get("payload", ""))
        action, *args = payload["callback_id"].split("|")
        answer = payload["actions"][0]["value"]
        user = payload["user"]["id"]
        channel = payload["channel"]["id"]
        response_url = payload["response_url"]
    except (ValueError, KeyError, IndexError, TypeError):
        return "", 400

    if answer != "yes":
        slack.respond(response_url, f"Cancelled by <@{user}>.")
    elif not Config.is_user_authorized(user):
        log.warning("denied: %s clicked yes on %s %s", user, action, args)
        slack.respond(response_url, DENIED, response_type="ephemeral", replace_original=False)
    elif action in ACTIONS:
        log.info("%s confirmed %s %s", user, action, args)
        # Slack wants an answer within 3 seconds and ArgoCD can take longer
        threading.Thread(target=run, args=(action, args, user, channel, response_url), daemon=True).start()
    return "", 200


def run(action, args, user, channel, response_url):
    try:
        ACTIONS[action](user, channel, response_url, *args)
    except argocd.ArgoError as e:
        slack.respond(response_url, f"`{' '.join([action, *args])}` failed: {e}")
    except Exception:
        log.exception("%s %s", action, args)
        slack.respond(response_url, f"`{' '.join([action, *args])}` failed, see the bot's log.")


def do_list(user, channel, response_url):
    slack.send_table(response_url, channel, "Applications", slack.apps_table(argocd.list_applications()))


def do_sync(user, channel, response_url, name):
    argocd.sync(name)
    slack.respond(response_url, f"Sync of `{name}` started by <@{user}>.")


def do_logs(user, channel, response_url, name):
    lines = argocd.logs(name)
    if not lines:
        slack.respond(response_url, f"`{name}` has no log lines.")
        return
    slack.respond(response_url, f"Please download the last {Config.ARGOCD_LOG_TAIL_LINES} lines of logs")
    slack.upload(channel, f"Logs for {name}", slack.logs_text(lines))


def do_revisions(user, channel, response_url, name):
    table = slack.revisions_table(argocd.get_application(name))
    slack.send_table(response_url, channel, f"Revisions of {name}", table)


def do_rollback(user, channel, response_url, name, revision):
    auto_sync_disabled = argocd.rollback(name, revision)
    text = f"Rollback of `{name}` to revision `{revision}` started by <@{user}>."
    if auto_sync_disabled:
        text += " Auto-sync was on, so I switched it off. Turn it on again when the fix is deployed."
    slack.respond(response_url, text)


ACTIONS = {
    "list": do_list,
    "sync": do_sync,
    "logs": do_logs,
    "revisions": do_revisions,
    "rollback": do_rollback,
}

if __name__ == "__main__":
    app.run(host=Config.FLASK_HOST, port=Config.FLASK_PORT, debug=Config.FLASK_DEBUG)
