"""The ArgoCD REST calls the bot needs."""
import json
import logging
from urllib.parse import quote

import requests
import urllib3

from config import Config

log = logging.getLogger(__name__)

if not Config.ARGOCD_VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class ArgoError(Exception):
    """An error answer from ArgoCD. The text is ArgoCD's own message."""


def _call(method, path, **kwargs):
    try:
        resp = requests.request(
            method,
            f"{Config.ARGOCD_URL}/api/v1/{path}",
            headers={"Authorization": f"Bearer {Config.ARGOCD_TOKEN}"},
            verify=Config.ARGOCD_VERIFY_SSL,
            timeout=30,
            **kwargs,
        )
    except requests.RequestException as e:
        log.error("ArgoCD %s %s: %s", method, path, e)
        raise ArgoError("could not reach ArgoCD") from e
    if resp.status_code != 200:
        try:
            body = resp.json()
            message = body.get("message") or body["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = f"HTTP {resp.status_code}"
        log.error("ArgoCD %s %s: %s", method, path, message)
        raise ArgoError(message)
    return resp


def list_applications():
    return _call("GET", "applications").json().get("items") or []


def get_application(name):
    return _call("GET", f"applications/{name}").json()


def sync(name):
    # Starts a sync to the target revision. ArgoCD answers as soon as the
    # operation is accepted, not when it has finished.
    _call("POST", f"applications/{name}/sync", json={})


def rollback(name, history_id):
    """Returns True when auto-sync had to be switched off first."""
    body = {"name": name, "id": int(history_id)}
    try:
        _call("POST", f"applications/{name}/rollback", json=body)
        return False
    except ArgoError as e:
        # ArgoCD refuses to roll back an app that would sync itself forward again
        if "auto-sync" not in str(e):
            raise
        if not Config.AUTO_DISABLE_SYNC_ON_ROLLBACK:
            raise ArgoError(f"{e}. Switch auto-sync off in ArgoCD first, or set AUTO_DISABLE_SYNC_ON_ROLLBACK=true.")
    disable_auto_sync(name)
    _call("POST", f"applications/{name}/rollback", json=body)
    return True


def disable_auto_sync(name):
    # a merge patch that removes only syncPolicy.automated; retry and syncOptions stay
    patch = {"spec": {"syncPolicy": {"automated": None}}}
    _call(
        "PATCH",
        f"applications/{name}",
        json={"name": name, "patchType": "merge", "patch": json.dumps(patch)},
    )


def logs(name):
    """Last lines of every pod of the app, as (time, pod, line), oldest first."""
    resp = _call(
        "GET",
        f"applications/{name}/logs",
        params={"tailLines": Config.ARGOCD_LOG_TAIL_LINES},
    )
    lines = []
    for raw in resp.text.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if "error" in entry:
            raise ArgoError(entry["error"].get("message", "could not read logs"))
        result = entry.get("result") or {}
        if result.get("content"):
            # ArgoCD sends null for a field it doesn't know, not a missing key
            lines.append((result.get("timeStamp") or "", result.get("podName") or "", result["content"]))
    return sorted(lines)


def revision_parameters(app, history_item):
    """Helm parameters as they were when this history entry was deployed.

    ArgoCD only answers for a source that matches the history entry exactly,
    with the commit it resolved to as targetRevision. Overrides stored on the
    Application (for example an image tag written by Image Updater) win over
    the values files.
    """
    source = history_item.get("source")
    if not source or not source.get("repoURL"):
        return {}  # multi-source apps keep their history in "sources"
    source = {**source, "targetRevision": history_item.get("revision", "")}
    spec = app.get("spec", {})
    details = _call(
        "POST",
        f"repositories/{quote(source['repoURL'], safe='')}/appdetails",
        json={
            "source": source,
            "appName": app["metadata"]["name"],
            "appProject": spec.get("project", "default"),
            "versionId": history_item["id"],
        },
    ).json()
    helm = details.get("helm") or {}
    params = {p["name"]: p.get("value", "") for p in helm.get("parameters") or []}
    for p in (source.get("helm") or {}).get("parameters") or []:
        params[p["name"]] = p.get("value", "")
    return params
