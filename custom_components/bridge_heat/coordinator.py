"""Coordinate scheduled, on-demand and manual uploads without overlap."""
import asyncio
import logging
import random
from collections import OrderedDict
from datetime import timedelta
from dataclasses import replace

from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import MIN_UPLOAD_INTERVAL, MAX_UPLOAD_INTERVAL, POLL_INTERVAL, MAX_REQUEST_RESULTS
from .models import UploadResult
from .uploader import valid_device_id, valid_request_id

_LOGGER = logging.getLogger(__name__)


class BridgeHeatCoordinator:
    """Own runtime state, timers and serialization; no database or HTTP details."""

    def __init__(self, hass, collector, api, device_id, location, automatic_enabled=False):
        self.hass = hass
        self.collector = collector
        self.api = api
        self.device_id = device_id
        self.location = location
        self.automatic_enabled = automatic_enabled
        self.status = (
            "Waiting for first upload" if api and automatic_enabled
            else "Manual upload ready" if api else "Uploads disabled"
        )
        self.last_upload = None
        self.last_error = None
        self.last_poll_error = None
        self.last_sample_count = 0
        self.last_stored_count = None
        self.last_skipped_count = None
        self.last_acceptance_uncertain = False
        self.next_upload = None
        self._upload_lock = asyncio.Lock()
        self._poll_lock = asyncio.Lock()
        self._listeners = set()
        self._cancel_schedule = None
        self._cancel_poll = None
        self._stopped = False
        self._recent_results = OrderedDict()
        self._pending_final_acks = set()

    def add_listener(self, listener):
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def _notify(self):
        for listener in tuple(self._listeners):
            listener()

    def start(self):
        """Timers are not registered until the user explicitly enables uploads."""
        if self.api is None or self._stopped or not self.automatic_enabled:
            return
        self._schedule_next()
        self._cancel_poll = async_track_time_interval(
            self.hass, self.poll, timedelta(seconds=POLL_INTERVAL)
        )

    def _schedule_next(self):
        if self._stopped or not self.automatic_enabled:
            return
        delay = random.randint(MIN_UPLOAD_INTERVAL, MAX_UPLOAD_INTERVAL)
        self.next_upload = (dt_util.utcnow() + timedelta(seconds=delay)).isoformat()
        self._cancel_schedule = async_call_later(self.hass, delay, self._scheduled_upload)
        self._notify()

    async def _scheduled_upload(self, _now=None):
        if self._stopped or not self.automatic_enabled:
            return
        self._cancel_schedule = None
        self.next_upload = None
        try:
            await self.upload()
        finally:
            self._schedule_next()

    async def upload(self):
        """One upload at a time; every successful trigger reads a 24-hour window."""
        async with self._upload_lock:
            if self._stopped or self.api is None:
                return UploadResult(False, 0, "Uploads disabled or stopping")
            self.status = "Collecting"
            self.last_error = None
            self.last_sample_count = 0
            self.last_stored_count = None
            self.last_skipped_count = None
            self.last_acceptance_uncertain = False
            self._notify()
            try:
                snapshot = self.collector.authorization_snapshot()
                if not snapshot:
                    self.status = "No eligible samples"
                    return UploadResult(False, 0, "No eligible sensors")

                def authorized():
                    return not self._stopped and self.collector.authorization_current(snapshot)

                samples = await self.collector.collect(self.location, snapshot)
                # User may have disabled sharing while SQLite was reading.
                if self._stopped:
                    return UploadResult(False, 0, "Upload authorization ended")
                self.last_sample_count = len(samples)
                if not authorized():
                    self.status = "Upload failed"
                    self.last_error = "Sensor authorization changed during collection"
                    return UploadResult(False, 0, self.last_error)
                if not samples:
                    self.status = "No eligible samples"
                    return UploadResult(False, 0, "No eligible samples in past 24 hours")
                self.status = "Uploading"
                self._notify()
                result = await self.api.send_data(
                    samples, self.location, self.device_id, authorized=authorized
                )
                self.last_stored_count = result.count
                self.last_skipped_count = result.skipped
                self.last_acceptance_uncertain = result.acceptance_uncertain
                if self._stopped:
                    return replace(result, success=False, message="Upload authorization ended; " + result.message)
                if result.success:
                    self.status = "Idle"
                    self.last_upload = dt_util.utcnow().isoformat()
                else:
                    self.status = "Upload failed"
                    self.last_error = result.message
                return result
            except asyncio.CancelledError:
                if not self._stopped:
                    was_collecting = self.status == "Collecting"
                    self.status = "Upload cancelled"
                    self.last_acceptance_uncertain = not was_collecting
                    self.last_error = (
                        "Collection cancelled; no upload started" if was_collecting
                        else "Upload cancelled; server acceptance may be unknown"
                    )
                raise
            except Exception as err:
                # The exception message might contain private data or a credential.
                if self.status == "Uploading":
                    self.last_acceptance_uncertain = True
                if self._stopped:
                    return UploadResult(False, 0, "Upload authorization ended")
                self.status = "Upload failed"
                self.last_error = f"Collection or upload failed ({type(err).__name__})"
                _LOGGER.warning("%s", self.last_error)
                return UploadResult(False, 0, self.last_error)
            finally:
                self._notify()

    def _matches_request(self, request):
        """Do not trust the shared-key backend to scope requests correctly."""
        if (not valid_device_id(self.device_id) or not isinstance(request, dict)
                or request.get("status") != "pending"
                or type(request.get("id")) is not int
                or not valid_request_id(request["id"]) or "device_id" not in request):
            return False
        target = request["device_id"]
        return target == self.device_id or (
            target is None and bool(self.location) and request.get("location") == self.location
        )

    async def _send_final_ack(self, req_id, result):
        await self.api.acknowledge_upload(
            req_id, "completed" if result.success else "failed", notes=result.message
        )
        self._pending_final_acks.discard(req_id)

    async def poll(self, _now=None):
        """Process each request once per poll; acknowledge before starting upload."""
        if self.api is None or self._stopped or not self.automatic_enabled or self._poll_lock.locked():
            return
        async with self._poll_lock:
            try:
                if not valid_device_id(self.device_id):
                    self.last_poll_error = "Missing or invalid device ID; refusing unscoped poll"
                    return
                # Do not transmit identifiers in a poll if no selected and
                # consented research sensor is currently eligible.
                if not self.collector.eligible_entity_ids():
                    return
                self.last_poll_error = None
                seen = set()
                # The server only returns pending requests. Retry known final statuses
                # directly: an acknowledged request may never appear in the next poll.
                # Memory-only, bounded by the recent-result cache, one attempt per poll.
                for req_id in list(self._recent_results):
                    if req_id not in self._pending_final_acks:
                        continue
                    if self._stopped or not self.collector.eligible_entity_ids():
                        return
                    seen.add(req_id)
                    try:
                        await self._send_final_ack(req_id, self._recent_results[req_id])
                    except Exception as err:
                        self.last_poll_error = f"Final acknowledgement failed ({type(err).__name__})"
                        _LOGGER.warning("%s", self.last_poll_error)
                if self._stopped or not self.collector.eligible_entity_ids():
                    return
                requests = await self.api.check_pending_uploads(self.device_id, self.location)
                for request in requests:
                    if self._stopped:
                        break
                    if not self._matches_request(request):
                        self.last_poll_error = "Ignored invalid or differently targeted upload request"
                        continue
                    req_id = str(request["id"])
                    if req_id in seen:
                        continue
                    if not self.collector.eligible_entity_ids():
                        break
                    seen.add(req_id)
                    try:
                        # Retry the final status, not the data upload, if the
                        # same request ID is returned again in this runtime session.
                        result = self._recent_results.get(req_id)
                        if result is None:
                            await self.api.acknowledge_upload(req_id, "acknowledged")
                            result = await self.upload()
                            if self._stopped:
                                break
                            self._recent_results[req_id] = result
                            if len(self._recent_results) > MAX_REQUEST_RESULTS:
                                old_id, _ = self._recent_results.popitem(last=False)
                                self._pending_final_acks.discard(old_id)
                        else:
                            self._recent_results.move_to_end(req_id)
                        if self._stopped:
                            break
                        self._pending_final_acks.add(req_id)
                        await self._send_final_ack(req_id, result)
                    except Exception as err:
                        self.last_poll_error = f"Request handling failed ({type(err).__name__})"
                        _LOGGER.warning("%s", self.last_poll_error)
            except Exception as err:
                self.last_poll_error = f"Pending request check failed ({type(err).__name__})"
                _LOGGER.warning("%s", self.last_poll_error)
            finally:
                self._notify()

    def revoke(self):
        """Synchronously close the request gate before any awaited cleanup."""
        if self._stopped:
            return
        self._stopped = True
        if self.api is not None:
            self.api.revoke()
        self.status = "Uploads disabled"
        for cancel in (self._cancel_schedule, self._cancel_poll):
            if cancel is not None:
                cancel()
        self._cancel_schedule = self._cancel_poll = None
        self.next_upload = None
        self._notify()

    async def stop(self):
        """Revoke immediately; wait for outstanding work without new requests."""
        self.revoke()
        # Poll may itself be waiting for an upload; maintain this lock order.
        async with self._poll_lock:
            async with self._upload_lock:
                pass
