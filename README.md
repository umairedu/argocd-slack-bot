# argocd-slack-bot

A Slack bot that lets the people you name sync and roll back ArgoCD applications from a channel. They don't need an ArgoCD login, and every request and every confirmation stays in the channel where the team can see it.

<img src="screenshot/help.png" width="700">

## Why I built it

My production applications don't sync on their own. Someone has to press Sync in ArgoCD, and the developers had no access to production ArgoCD. So every release ended with a message to me: "can you sync orders?" Every rollback started the same way, usually at a worse time. A developer with a finished release was waiting for me, and I was the only way out of a broken deploy.

I didn't want to hand out ArgoCD accounts. I wanted three things:

- only the people on a list can deploy
- nothing happens without a second click
- the channel shows who asked for what and who confirmed it

With the bot, a release looks like this:

```
dev     @Deployment Bot sync orders
bot     @dev wants to sync `orders` to its target revision. Go ahead?   [Yes] [No]
bot     Sync of `orders` started by @dev.
```

Before, that was a message to me, a wait, and me switching context. Now the developer does it in the two messages above, and I read about it afterwards.

## Commands

Mention the bot and add a command. Every command asks for a Yes or No first.

| Command | What it does |
|---|---|
| `list_apps` | Table of all applications with image tag and health |
| `sync APP` | Starts a sync to the application's target revision |
| `rollback_revisions APP` | Table of the revisions ArgoCD still has in its history |
| `rollback APP REVISION` | Starts a rollback to that revision |
| `logs APP` | Uploads the last log lines of the application's pods as a file |
| `help` | The message in the screenshot above. Works for everyone. |

`rollback_revisions` is the one I use most. The revision number alone doesn't tell you which build it was, so the table can show values from the Helm parameters of each revision. With `ROLLBACK_TABLE_FIELDS=replicaCount,image.tag`:

```
+-----------+-----------------+----------------------+--------------+-----------+
| App Name  | Revision Number | Last Deploy Time     | replicaCount | image.tag |
+-----------+-----------------+----------------------+--------------+-----------+
| guestbook | 1               | 2026-12-06T07:55:35Z | 2            | v5        |
| guestbook | 0               | 2026-12-06T07:55:29Z | 1            | v5        |
+-----------+-----------------+----------------------+--------------+-----------+
```

The values come from the chart's values files at that commit, and a parameter set on the Application itself wins over them. That covers a tag written by Argo CD Image Updater too.

ArgoCD refuses to roll back an application that has auto-sync on, because it would sync forward again right away. With `AUTO_DISABLE_SYNC_ON_ROLLBACK=true` the bot switches auto-sync off, rolls back, and says so in its answer. Retry settings and sync options stay as they were. Auto-sync stays off until you turn it on again.

<img src="screenshot/list_apps.png" width="600">

## Setting it up

There are three parts: an ArgoCD account for the bot, a Slack app, and the bot itself. The bot needs an address Slack can reach over HTTPS, so decide on the hostname first. The examples use `deployment-bot.example.com`.

### 1. An ArgoCD account with a token

Add an account that can only use API tokens:

```bash
kubectl -n argocd patch cm argocd-cm --type merge -p '{"data":{"accounts.slackbot":"apiKey"}}'
```

Give it permissions in `policy.csv` of the `argocd-rbac-cm` ConfigMap. Take only the lines for the commands you want:

```
# list_apps, rollback_revisions
p, role:slackbot, applications, get, */*, allow
# sync, rollback
p, role:slackbot, applications, sync, */*, allow
# logs
p, role:slackbot, logs, get, */*, allow
# only for ROLLBACK_TABLE_FIELDS
p, role:slackbot, repositories, get, *, allow
# only for AUTO_DISABLE_SYNC_ON_ROLLBACK
p, role:slackbot, applications, update, */*, allow
g, slackbot, role:slackbot
```

`*/*` is project/application. Write `production/*` there and the bot can't touch anything outside that project, whatever someone types in Slack.

Then create the token:

```bash
argocd account generate-token --account slackbot
```

### 2. A Slack app

On [api.slack.com/apps](https://api.slack.com/apps), create an app from scratch, then:

- **OAuth & Permissions**: add the bot token scopes `app_mentions:read`, `chat:write` and `files:write`. Install the app to the workspace and copy the Bot User OAuth Token (`xoxb-...`).
- **Basic Information**: copy the Signing Secret.

The two request URLs come after the bot is running, because Slack checks them when you save.

### 3. The bot

```bash
git clone https://github.com/umairedu/argocd-slack-bot
cd argocd-slack-bot

kubectl -n argocd create secret generic deployment-bot-tokens \
  --from-literal=SLACK_TOKEN=xoxb-... \
  --from-literal=SIGNING_SECRET=... \
  --from-literal=ARGOCD_TOKEN=...
```

Edit `helm/deployment-bot/production/values.yaml`: the ingress host, `ARGOCD_URL`, and the Slack user IDs in `ALLOWED_USERS`. A user ID is in the profile menu in Slack, under "Copy member ID". Then:

```bash
helm upgrade --install deployment-bot ./helm/deployment-bot -n argocd \
  -f ./helm/deployment-bot/production/values.yaml

kubectl -n argocd get pods -l app.kubernetes.io/app=deployment-bot
```

The image is `docker.io/umairedu/argocd-slack-bot`, built for amd64 and arm64.

Back in the Slack app:

- **Event Subscriptions**: turn on, Request URL `https://deployment-bot.example.com/slack/events`, and subscribe to the bot event `app_mention`.
- **Interactivity & Shortcuts**: turn on, Request URL `https://deployment-bot.example.com/interactions`.

Invite the bot to a channel with `/invite @YourBotName` and send `@YourBotName help`.

## Settings

All of them are environment variables. In the chart they go under `deployment_bot.plain`, and the three tokens under `deployment_bot.secrets` or in the Secret named by `existingSecret`.

| Variable | Default | |
|---|---|---|
| `SLACK_TOKEN` | required | Bot User OAuth Token |
| `SIGNING_SECRET` | required | Signing Secret of the Slack app |
| `ARGOCD_URL` | required | For example `https://argocd-server` inside the cluster |
| `ARGOCD_TOKEN` | required | Token of the bot's ArgoCD account |
| `ALLOWED_USERS` | empty | Slack user IDs, comma-separated. Empty means everyone in the workspace. |
| `ARGOCD_VERIFY_SSL` | `false` | Set to `true` when ArgoCD has a certificate the bot can verify |
| `ROLLBACK_TABLE_FIELDS` | empty | Helm parameter names to add as columns in `rollback_revisions` |
| `AUTO_DISABLE_SYNC_ON_ROLLBACK` | `false` | Switch auto-sync off when a rollback needs it |
| `ARGOCD_LOG_TAIL_LINES` | `50` | Log lines per container for `logs` |
| `BOT_NAME`, `BOT_DESCRIPTION` | | Used in the help message |

## Who can do what

- Both endpoints check Slack's request signature and answer 401 to anything else. The address is public, so this is what keeps a stranger from sending a fake "Yes".
- `ALLOWED_USERS` is checked when a command is typed and again when Yes is clicked. Anyone on the list can confirm someone else's request. `help` works for everyone, and so does No.
- The real limit is the ArgoCD token. The bot can never do more than the RBAC lines above allow, so keep them as small as your commands need.
- The answer to a sync or a rollback names the person who confirmed it, and the bot's log has a line for every confirmation.

## Running it without a Slack workspace

The repo has a test that runs the bot against a real ArgoCD and plays Slack's part itself: it sends signed mentions and button clicks, and reads what the bot would have posted. It needs Docker, kind, kubectl, helm and [uv](https://docs.astral.sh/uv/).

```bash
./e2e/argocd.sh     # kind cluster, ArgoCD 3.6.4, one application; about two minutes
uv run pytest
./e2e/argocd.sh down
```

```
.......                                                                  [100%]
7 passed in 8.50s
```

The cluster gets its own kubeconfig in `e2e/`, so your current kubectl context is not changed. The run syncs the guestbook application, deploys a second revision with auto-sync on, prints the revisions table, rolls back, and fetches the logs. It also checks that a request without a valid signature and a click by someone who isn't on the list do nothing. CI runs the same two commands on every push.

To run the bot from source against that ArgoCD, copy `env.example` to `.env`, fill it in, and start `uv run python main.py`.

## Known gaps

- `sync` and `rollback` answer when ArgoCD has accepted the operation, not when it has finished. `list_apps` shows the health afterwards.
- "Git Tag" in `list_apps` is the tag of the first image the application runs. That is the build for most charts, but an application with several images shows only one.
- The extra columns work for Helm applications with one source. Other applications show `N/A`. Each revision is one more call to ArgoCD: 10 revisions with two columns took 0.2 seconds on kind, and it takes longer when ArgoCD has to fetch the commit first.
- When the application doesn't exist, ArgoCD answers "permission denied", and so does the bot.
- It talks to one ArgoCD, and `sync`, `rollback` and `logs` only find applications in ArgoCD's own namespace.
- The Yes and No buttons use Slack's older message attachments. Slack still supports them, but they are not Block Kit.
- Tested with ArgoCD 3.6.4.
