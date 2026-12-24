"""Authenticated, asynchronous BridgeHeat API client."""
import asyncio
import gzip
import json
import re
from urllib.parse import urlsplit, urlunsplit

import aiohttp

from .const import CHUNK_SIZE
from .models import UploadResult, valid_api_base_url

def compress_payload(payload: dict) -> bytes:
    return gzip.compress(json.dumps(payload, allow_nan=False).encode("utf-8"))


def valid_device_id(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 255


def valid_request_id(value):
    return (isinstance(value, (str, int)) and not isinstance(value, bool)
            and re.fullmatch(r"[1-9][0-9]{0,19}", str(value)) is not None)


def batch_counts(data, size):
    """Validate documented counters; never infer storage from HTTP status alone."""
    if not isinstance(data, dict):
        raise ValueError("Invalid upload response")
    stored, skipped = data.get("stored"), data.get("skipped")
    if (type(stored) is not int or type(skipped) is not int
            or stored < 0 or skipped < 0 or stored + skipped != size):
        raise ValueError("Invalid upload response counts")
    return stored, skipped


class UploadRevokedError(RuntimeError):
    """Authorization ended; do not initiate another HTTP request."""


class BridgeHeatApi:
    """Reuse HA's managed HTTP session; preserve the existing API envelope."""

    def __init__(self, session, base_url: str, api_key: str):
        if not valid_api_base_url(base_url) or not api_key:
            raise ValueError("An HTTPS API base URL and API key are required")
        self.session = session
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-API-Key": api_key, "Accept": "application/json"}
        self._revoked = False

    def revoke(self):
        """Irreversibly close this client's request gate."""
        self._revoked = True

    def _ensure_authorized(self):
        if self._revoked:
            raise UploadRevokedError("Upload authorization ended")

    def _route(self, route: str) -> str:
        """Append a validated route to the parsed base path, not to a query."""
        parsed = urlsplit(self.base_url)
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path + "/" + route, "", ""))

    async def send_data(self, samples, location, device_id, *, authorized, retries=3,
                        timeout=60, chunk_size=CHUNK_SIZE):
        if retries < 1 or chunk_size < 1:
            raise ValueError("Retries and chunk size must be positive")

        def allowed():
            # The callback runs on the event loop immediately before each request.
            try:
                return not self._revoked and authorized() is True
            except Exception:
                return False

        if not allowed():
            return UploadResult(False, 0, "Upload authorization ended")
        if not samples:
            return UploadResult(False, 0, "No eligible samples")
        if not valid_device_id(device_id):
            return UploadResult(False, 0, "Missing or invalid device ID")
        total = len(samples)
        chunks = (total + chunk_size - 1) // chunk_size
        stored = skipped = 0
        uncertain = False

        def result(success, message):
            counts = f"Server confirmed {stored} stored, {skipped} skipped"
            suffix = "; acceptance on an earlier or failed attempt may be unknown" if uncertain else ""
            return UploadResult(success, stored, f"{message}; {counts}{suffix}", skipped, uncertain)

        headers = {**self.headers, "Content-Type": "application/json", "Content-Encoding": "gzip"}
        for idx, offset in enumerate(range(0, total, chunk_size), 1):
            if not allowed():
                return result(False, "Upload authorization ended")
            chunk = samples[offset:offset + chunk_size]
            payload = {"samples": chunk, "device_id": device_id}
            if location:
                payload["location"] = location
            try:
                body = await asyncio.to_thread(compress_payload, payload)
            except (TypeError, ValueError):
                return result(False, "Payload serialization failed")
            error = "Unknown error"
            for attempt in range(1, retries + 1):
                if not allowed():
                    return result(False, "Upload authorization ended")
                try:
                    async with self.session.post(
                        self._route("env"), data=body, headers=headers,
                        timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False,
                    ) as resp:
                        if resp.status == 201:
                            try:
                                new_stored, new_skipped = batch_counts(await resp.json(), len(chunk))
                            except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
                                # The server may have persisted readings, but there is no
                                # trustworthy receipt. Do not retry a malformed success.
                                uncertain = True
                                return result(False, f"Chunk {idx}/{chunks} has an unverified receipt")
                            stored += new_stored
                            skipped += new_skipped
                            break
                        error = f"HTTP {resp.status}"
                        if 200 <= resp.status < 300 or 500 <= resp.status < 600:
                            uncertain = True
                        # Retry only transient responses; never follow redirects with a key.
                        if resp.status != 429 and not 500 <= resp.status < 600:
                            return result(False, f"Chunk {idx}/{chunks} rejected or unverified: {error}")
                except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
                    return result(False, "TLS certificate verification failed")
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    uncertain = True
                    error = "Timeout or connection error"
                if not allowed():
                    return result(False, "Upload authorization ended")
                if attempt < retries:
                    await asyncio.sleep(2 ** attempt)
            else:
                return result(False, f"Chunk {idx}/{chunks} failed: {error}")
        if not allowed():
            return result(False, "Upload authorization ended")
        return result(True, f"Processed {chunks} chunk(s)")

    async def check_pending_uploads(self, device_id, location):
        """Raise on transport/schema failures so diagnostics distinguish them from no requests."""
        self._ensure_authorized()
        if not valid_device_id(device_id):
            raise ValueError("Missing or invalid device ID; refusing unscoped poll")
        params = {"device_id": device_id}
        if location:
            params["location"] = location
        async with self.session.get(
            self._route("pending-uploads"), headers=self.headers,
            params=params,
            timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Pending-upload poll returned HTTP {resp.status}")
            data = await resp.json()
            if (not isinstance(data, dict) or not isinstance(data.get("requests"), list)
                    or type(data.get("count")) is not int or data["count"] != len(data["requests"])):
                raise ValueError("Invalid pending-upload response")
            return data["requests"]

    async def acknowledge_upload(self, request_id, status, notes=None):
        self._ensure_authorized()
        if not valid_request_id(request_id):
            raise ValueError("Invalid upload request ID")
        if status not in ("acknowledged", "completed", "failed"):
            raise ValueError("Invalid acknowledgment status")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 1000):
            raise ValueError("Invalid acknowledgment notes")
        payload = {"status": status}
        if notes:
            payload["notes"] = notes
        async with self.session.post(
            self._route(f"acknowledge-upload/{request_id}"),
            headers=self.headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Upload acknowledgement returned HTTP {resp.status}")
            data = await resp.json()
            request = data.get("request") if isinstance(data, dict) else None
            if (not isinstance(request, dict) or type(request.get("id")) is not int
                    or request["id"] != int(request_id) or request.get("status") != status):
                raise ValueError("Invalid upload acknowledgement response")
