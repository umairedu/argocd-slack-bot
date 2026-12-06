"""Everything the bot sends to Slack."""
import logging

import requests
from prettytable import PrettyTable
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

import argocd_api as argocd
from config import Config

log = logging.getLogger(__name__)
client = WebClient(Config.SLACK_TOKEN, base_url=Config.SLACK_API_URL)

# a section block takes 3000 characters, a longer table goes up as a file
BLOCK_LIMIT = 2900


def post(channel, text):
    try:
        client.chat_postMessage(channel=channel, text=text)
    except SlackApiError as e:
        log.error("chat.postMessage failed: %s", e)


def send_help(channel, user, bot_user):
    commands = [
        ("list_apps", "List all active applications in the ArgoCD environment."),
        ("sync APP_NAME", "Synchronize the specified application with the latest release."),
        ("logs APP_NAME", "Download pod logs for the given application."),
        ("rollback_revisions APP_NAME", "Show available revisions for rolling back the specified application."),
        ("rollback APP_NAME REVISION_NUMBER", "Rollback the specified application to the specified revision."),
        ("help", "Show this help message."),
    ]
    lines = [f"• <@{bot_user}> `{cmd}` - *{what}*" for cmd, what in commands]
    post(
        channel,
        f"<@{user}> Welcome to the {Config.BOT_NAME}, {Config.BOT_DESCRIPTION} "
        "Here are the available commands:\n\n" + "\n".join(lines),
    )


def ask_confirmation(channel, callback_id, text):
    # callback_id comes back unchanged with the button click, so it carries
    # the command and its arguments
    try:
        client.chat_postMessage(
            channel=channel,
            text=text,
            attachments=[
                {
                    "fallback": "Confirmation required",
                    "callback_id": callback_id,
                    "color": "#3AA3E3",
                    "actions": [
                        {"name": "confirmation", "text": "Yes", "type": "button", "value": "yes", "style": "primary"},
                        {"name": "confirmation", "text": "No", "type": "button", "value": "no"},
                    ],
                }
            ],
        )
    except SlackApiError as e:
        log.error("chat.postMessage failed: %s", e)


def respond(response_url, text, **extra):
    """Answer a button click. By default this replaces the message with the buttons."""
    try:
        requests.post(response_url, json={"text": text, **extra}, timeout=10)
    except requests.RequestException as e:
        log.error("could not answer the interaction: %s", e)


def send_table(response_url, channel, title, table):
    if len(table) <= BLOCK_LIMIT:
        respond(response_url, f"{title}\n```{table}```")
        return
    respond(response_url, f"{title} (attached, too long for a message)")
    upload(channel, title, table)


def upload(channel, title, content):
    try:
        client.files_upload_v2(channel=channel, title=title, filename=f"{title}.txt".replace(" ", "-"), content=content)
    except SlackApiError as e:
        log.error("file upload failed: %s", e)
        post(channel, f"Could not upload `{title}`: {e.response['error']}")


def apps_table(apps):
    table = PrettyTable(["App Name", "Git Tag", "Status"], align="l")
    for app in apps:
        status = app.get("status", {})
        # the tag of the first image the app runs; for most charts that is the build
        images = status.get("summary", {}).get("images") or []
        tag = images[0].rsplit(":", 1)[-1] if images else "Not Found"
        table.add_row([app["metadata"]["name"], tag, status.get("health", {}).get("status", "Unknown")])
    return table.get_string(sortby="App Name")


def revisions_table(app):
    extra = Config.ROLLBACK_TABLE_FIELDS
    table = PrettyTable(["App Name", "Revision Number", "Last Deploy Time", *extra], align="l")
    for item in app.get("status", {}).get("history") or []:
        params = {}
        if extra:
            try:
                params = argocd.revision_parameters(app, item)
            except argocd.ArgoError:
                pass  # logged in argocd_api; the columns show N/A
        table.add_row(
            [app["metadata"]["name"], item["id"], item.get("deployedAt", "Unknown")]
            + [params.get(field) or "N/A" for field in extra]
        )
    return table.get_string(sortby="Revision Number", reversesort=True)


def logs_text(lines):
    return "\n".join(f"{when} {pod} {line}" for when, pod, line in lines)
