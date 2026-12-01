"""Shared helpers for CANopen hardware-in-the-loop tests."""

import argparse
import threading
import time
from pathlib import Path

import can
import canopen


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
BOOTLOADER_EDS = REPO_ROOT / "src" / "bootloader" / "obj_dic" / "bootloader.eds"
APPLICATION_EDS = REPO_ROOT / "src" / "application" / "obj_dic" / "application.eds"
DEFAULT_NODE_ID = 0x34
DEFAULT_CHANNEL = 0
DEFAULT_BITRATE = 500000
HEARTBEAT_INDEX = 0x1017


def add_connection_arguments(parser):
    parser.add_argument("--node-id", type=lambda value: int(value, 0), default=DEFAULT_NODE_ID)
    parser.add_argument("--channel", type=int, default=DEFAULT_CHANNEL)
    parser.add_argument("--bitrate", type=int, default=DEFAULT_BITRATE)
    return parser


def connect_node(args, eds_path=BOOTLOADER_EDS):
    if not eds_path.is_file():
        raise FileNotFoundError(f"CANopen EDS not found: {eds_path}")

    network = canopen.Network()
    # Project EDS files contain Windows-1252 punctuation; passing the path makes
    # python-canopen use the system default encoding (GBK on some Windows hosts).
    with eds_path.open("r", encoding="cp1252") as eds_file:
        node = canopen.RemoteNode(args.node_id, eds_file)
    network.add_node(node)
    network.connect(bustype="ixxat", channel=args.channel, bitrate=args.bitrate)
    node.sdo.RESPONSE_TIMEOUT = 1.0
    node.sdo.MAX_RETRIES = 2
    try:
        # Confirm the target actually responds; creating a CAN bus object alone is insufficient.
        node.sdo.upload(0x100A, 0x00)
    except Exception:
        network.disconnect()
        raise
    return network, node


def read_u16(node, index, subindex=0):
    value = node.sdo.upload(index, subindex)
    if len(value) != 2:
        raise ValueError(f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 2")
    return int.from_bytes(value, byteorder="little")


def write_u16(node, index, value, subindex=0):
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"Value out of UNSIGNED16 range: {value}")
    node.sdo.download(index, subindex, value.to_bytes(2, byteorder="little"))


def set_heartbeat_period(node, period_ms):
    """Set producer heartbeat period and return the previous period for restoration."""
    previous = read_u16(node, HEARTBEAT_INDEX)
    if previous != period_ms:
        try:
            write_u16(node, HEARTBEAT_INDEX, period_ms)
            actual = read_u16(node, HEARTBEAT_INDEX)
            if actual != period_ms:
                raise RuntimeError(
                    f"Heartbeat period read-back mismatch: requested {period_ms} ms, "
                    f"got {actual} ms"
                )
        except Exception:
            # A failed verification must not leave the target with a test-only period.
            restore_heartbeat_period(node, previous)
            raise
    return previous


def restore_heartbeat_period(node, period_ms):
    write_u16(node, HEARTBEAT_INDEX, period_ms)
    actual = read_u16(node, HEARTBEAT_INDEX)
    if actual != period_ms:
        raise RuntimeError(
            f"Could not restore heartbeat period: expected {period_ms} ms, got {actual} ms"
        )


class HeartbeatMonitor:
    """Thread-safe capture of CANopen heartbeat state bytes for one node."""

    def __init__(self, network, node_id):
        self._condition = threading.Condition()
        self._records = []
        self.cob_id = 0x700 + node_id
        network.subscribe(self.cob_id, self._on_message)

    def _on_message(self, can_id, data, timestamp):
        if not data:
            return
        with self._condition:
            self._records.append((timestamp, data[0]))
            self._condition.notify_all()

    def marker(self):
        with self._condition:
            return len(self._records)

    def count_since(self, marker):
        with self._condition:
            return len(self._records) - marker

    def records_since(self, marker):
        with self._condition:
            return list(self._records[marker:])

    def wait_for_state(self, expected_state, marker, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                if any(state == expected_state for _, state in self._records[marker:]):
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)

    def wait_for_count(self, expected_count, marker, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self._records) - marker < expected_count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def wait_for_silence(self, marker, duration):
        deadline = time.monotonic() + duration
        with self._condition:
            while True:
                if len(self._records) > marker:
                    return False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                self._condition.wait(remaining)


class BusErrorMonitor(can.Listener):
    """Capture backend/adapter errors so a dead IXXAT notifier cannot look like heartbeat loss."""

    def __init__(self, network):
        self.error = None
        self._condition = threading.Condition()
        network.notifier.add_listener(self)

    def on_message_received(self, msg):
        pass

    def on_error(self, exc):
        with self._condition:
            self.error = exc
            self._condition.notify_all()

    def wait_for_error(self, timeout=0.0):
        with self._condition:
            if self.error is None and timeout > 0:
                self._condition.wait(timeout)
            return self.error
