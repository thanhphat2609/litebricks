"""Sends a short message to a channel in Teams, Slack or Discord."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ..errors import BadRequest

SECONDS = 10


def check(url: str) -> str:
    """The host of a usable address. Everybody who knows the address can post, so it is https only."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        host = None
    if not host or parts.scheme != "https" or parts.username:
        raise BadRequest("The address must start with https:// and come from Teams, Slack, Discord or a similar tool")
    return host


def body(host: str, text: str) -> dict:
    """Each tool wants its own shape; Slack's is what most others understand too."""
    if host.endswith(("discord.com", "discordapp.com")):
        return {"content": text}
    if host.endswith((".office.com", ".logic.azure.com", ".powerplatform.com")):
        card = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [{"type": "TextBlock", "text": line, "wrap": True} for line in text.split("\n")],
        }
        return {
            "type": "message",
            "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}],
        }
    return {"text": text}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def send(url: str, text: str) -> None:
    host = check(url)
    data = json.dumps(body(host, text)).encode()
    request = urllib.request.Request(
        url, data, {"Content-Type": "application/json", "User-Agent": "LiteBricks"}, method="POST"
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=SECONDS):
            pass
    except urllib.error.HTTPError as e:
        raise BadRequest(f"{host} answered with error {e.code}") from None
    except OSError as e:  # the address itself is a secret and must not be in the message
        raise BadRequest(f"Could not reach {host}: {getattr(e, 'reason', None) or type(e).__name__}") from None
