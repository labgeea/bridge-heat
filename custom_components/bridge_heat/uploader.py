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
        total = len(samples)
        chunks = (total + chunk_size - 1) // chunk_size
        sent = 0
        headers = {**self.headers, "Content-Type": "application/json", "Content-Encoding": "gzip"}
        for idx, offset in enumerate(range(0, total, chunk_size), 1):
            if not allowed():
                return UploadResult(False, sent, "Upload authorization ended")
            chunk = samples[offset:offset + chunk_size]
            payload = {"samples": chunk, "device_id": device_id, "location": location}
            try:
                body = await asyncio.to_thread(compress_payload, payload)
            except (TypeError, ValueError):
                return UploadResult(False, sent, "Payload serialization failed")
            error = "Unknown error"
            for attempt in range(1, retries + 1):
                if not allowed():
                    return UploadResult(False, sent, "Upload authorization ended")
                try:
                    async with self.session.post(
                        self._route("env"), data=body, headers=headers,
                        timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False,
                    ) as resp:
                        if resp.status in (200, 201):
                            sent += len(chunk)
                            break
                        error = f"HTTP {resp.status}"
                        # Retry only transient responses; never follow redirects with a key.
                        if resp.status != 429 and not 500 <= resp.status < 600:
                            return UploadResult(False, sent, f"Chunk {idx}/{chunks} rejected: {error}")
                except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
                    return UploadResult(False, sent, "TLS certificate verification failed")
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    error = "Timeout or connection error"
                if not allowed():
                    return UploadResult(False, sent, "Upload authorization ended")
                if attempt < retries:
                    await asyncio.sleep(2 ** attempt)
            else:
                return UploadResult(False, sent, f"Chunk {idx}/{chunks} failed: {error}")
        if not allowed():
            return UploadResult(False, sent, "Upload authorization ended")
        return UploadResult(True, sent, f"Uploaded {sent} samples in {chunks} chunk(s)")

    async def check_pending_uploads(self, device_id, location):
        """Raise on transport/schema failures so diagnostics distinguish them from no requests."""
        self._ensure_authorized()
        async with self.session.get(
            self._route("pending-uploads"), headers=self.headers,
            params={"device_id": device_id, "location": location},
            timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Pending-upload poll returned HTTP {resp.status}")
            data = await resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
                raise ValueError("Invalid pending-upload response")
            return data["requests"]

    async def acknowledge_upload(self, request_id, status, notes=None):
        self._ensure_authorized()
        if (
            not isinstance(request_id, (str, int)) or isinstance(request_id, bool)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(request_id))
        ):
            raise ValueError("Invalid upload request ID")
        payload = {"status": status}
        if notes:
            payload["notes"] = notes
        async with self.session.post(
            self._route(f"acknowledge-upload/{request_id}"),
            headers=self.headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False,
        ) as resp:
            if resp.status not in (200, 201):
                raise RuntimeError(f"Upload acknowledgement returned HTTP {resp.status}")
