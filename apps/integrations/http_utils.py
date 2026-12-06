"""Shared helpers for the integration HTTP clients."""
import json
from urllib.parse import urljoin, urlparse

MESSAGE_KEYS = ('message', 'error_description', 'detail', 'title', 'error', 'Message', 'errorMessage')
MAX_DETAIL_LENGTH = 300


def _find_message(data, depth=0):
    if depth > 3:
        return ''
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        for item in data:
            found = _find_message(item, depth + 1)
            if found:
                return found
        return ''
    if isinstance(data, dict):
        for key in MESSAGE_KEYS:
            if key in data:
                found = _find_message(data[key], depth + 1)
                if found:
                    return found
        for key in ('errors', 'error'):
            if key in data:
                found = _find_message(data[key], depth + 1)
                if found:
                    return found
    return ''


def upstream_error_detail(raw, reason=None):
    """A short, safe description of an upstream error response.

    Only a message field from a JSON error body is passed through (truncated).
    Raw HTML/text bodies are never echoed back to the portal: the configured
    URL could point anywhere, and its response must not be reflected.
    """
    message = ''
    if raw:
        try:
            message = _find_message(json.loads(raw))
        except ValueError:
            message = ''
    message = ' '.join(str(message).split())[:MAX_DETAIL_LENGTH]
    if not message and reason:
        message = str(reason)[:MAX_DETAIL_LENGTH]
    return message


def same_origin_url(base_url, candidate):
    """Resolve ``candidate`` against ``base_url``; None if it leaves the base host.

    Used for server-supplied pagination links, so credentials are never sent
    to a host other than the configured one.
    """
    resolved = urljoin(base_url, candidate)
    base, target = urlparse(base_url), urlparse(resolved)
    if (base.scheme, base.hostname, base.port) != (target.scheme, target.hostname, target.port):
        return None
    return resolved
