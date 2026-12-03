"""Standalone CANopen TPDO transmission-link acceptance test."""

import sys
import threading
import time
from types import SimpleNamespace

from canopen_test_utils import (
    APPLICATION_EDS,
    DEFAULT_BITRATE,
    DEFAULT_CHANNEL,
    DEFAULT_NODE_ID,
    HeartbeatMonitor,
    connect_node,
    restore_heartbeat_period,
    set_heartbeat_period,
)


TPDO_SPECS = (
    {
        "name": "TPDO1",
        "comm_index": 0x1800,
        "map_index": 0x1A00,
        "cob_id": DEFAULT_NODE_ID + 0x180,
        "mapping": (0x60000108, 0x60000208, 0x60000308, 0x60000408),
        "dlc": 4,
    },
    {
        "name": "TPDO2",
        "comm_index": 0x1801,
        "map_index": 0x1A01,
        "cob_id": DEFAULT_NODE_ID + 0x280,
        "mapping": (0x64010110,),
        "dlc": 2,
    },
)

TRANSMISSION_TYPES = range(1, 241)
SYNC_INTERVAL_S = 0.025
TEST_HEARTBEAT_MS = 250
NMT_OPERATIONAL = 0x01
NMT_PRE_OPERATIONAL = 0x80
HEARTBEAT_OPERATIONAL = 0x05
HEARTBEAT_PRE_OPERATIONAL = 0x7F
VALID_NMT_STATES = (0x04, HEARTBEAT_OPERATIONAL, HEARTBEAT_PRE_OPERATIONAL)


class TpdoMonitor:
    """Capture all frames for one TPDO COB-ID."""

    def __init__(self, network, cob_id):
        self._condition = threading.Condition()
        self._frames = []
        network.subscribe(cob_id, self._on_message)

    def _on_message(self, can_id, data, timestamp):
        with self._condition:
            self._frames.append((time.monotonic(), bytes(data)))
            self._condition.notify_all()

    def marker(self):
        with self._condition:
            return len(self._frames)

    def frames_since(self, marker):
        with self._condition:
            return list(self._frames[marker:])

    def wait_for_one(self, marker, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self._frames) <= marker:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


def read_u8(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 1:
        raise ValueError(f"0x{index:04X}:{subindex:02X}: expected 1 byte, got {len(value)}")
    return value[0]


def read_u16(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 2:
        raise ValueError(f"0x{index:04X}:{subindex:02X}: expected 2 bytes, got {len(value)}")
    return int.from_bytes(value, "little")


def read_u32(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 4:
        raise ValueError(f"0x{index:04X}:{subindex:02X}: expected 4 bytes, got {len(value)}")
    return int.from_bytes(value, "little")


def write_u8(node, index, subindex, value):
    node.sdo.download(index, subindex, bytes((value,)))
    actual = read_u8(node, index, subindex)
    if actual != value:
        raise RuntimeError(f"0x{index:04X}:{subindex:02X}: wrote {value}, read {actual}")


def write_u32(node, index, subindex, value):
    node.sdo.download(index, subindex, value.to_bytes(4, "little"))
    actual = read_u32(node, index, subindex)
    if actual != value:
        raise RuntimeError(
            f"0x{index:04X}:{subindex:02X}: wrote 0x{value:08X}, read 0x{actual:08X}"
        )


def read_firmware_mode(node):
    raw = node.sdo.upload(0x100A, 0x00)
    version = raw.decode("utf-8", errors="replace").rstrip("\x00 ")
    if "APPLICATION" not in version.upper():
        raise RuntimeError(f"Expected Application firmware, got '{version}'")


def wait_for_initial_state(heartbeat, marker, timeout_s):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        states = [state for _, state in heartbeat.records_since(marker) if state in VALID_NMT_STATES]
        if states:
            return states[-1]
        time.sleep(0.01)
    raise TimeoutError("No valid NMT heartbeat state received")


def transition_nmt(node, heartbeat, state, command, timeout_s=3.0):
    marker = heartbeat.marker()
    node.nmt.send_command(command)
    if not heartbeat.wait_for_state(state, marker, timeout_s):
        raise TimeoutError(f"Node did not report NMT state 0x{state:02X}")


def restore_nmt_state(node, heartbeat, state, original_heartbeat_ms):
    command_by_state = {
        0x05: (HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL),
        0x7F: (HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL),
        0x04: (0x04, 0x02),
    }
    target = command_by_state.get(state)
    if target is None:
        return
    if original_heartbeat_ms == 0:
        node.nmt.send_command(target[1])
        time.sleep(0.1)
    else:
        timeout_s = max(3.0, original_heartbeat_ms / 1000.0 * 2.5)
        transition_nmt(node, heartbeat, target[0], target[1], timeout_s)


def verify_configuration(node):
    saved = {}
    max_inhibit_s = 0.0
    for spec in TPDO_SPECS:
        cob_id = read_u32(node, spec["comm_index"], 1)
        if cob_id != spec["cob_id"]:
            raise RuntimeError(
                f"{spec['name']} COB-ID mismatch: expected 0x{spec['cob_id']:03X}, "
                f"got 0x{cob_id:08X}"
            )

        mapping_count = read_u8(node, spec["map_index"], 0)
        if mapping_count != len(spec["mapping"]):
            raise RuntimeError(
                f"{spec['name']} mapping count mismatch: expected "
                f"{len(spec['mapping'])}, got {mapping_count}"
            )
        for subindex, expected in enumerate(spec["mapping"], start=1):
            actual = read_u32(node, spec["map_index"], subindex)
            if actual != expected:
                raise RuntimeError(
                    f"{spec['name']} mapping {subindex} mismatch: "
                    f"expected 0x{expected:08X}, got 0x{actual:08X}"
                )

        saved[spec["name"]] = {
            "cob_id": cob_id,
            "transmission_type": read_u8(node, spec["comm_index"], 2),
        }
        max_inhibit_s = max(
            max_inhibit_s,
            read_u16(node, spec["comm_index"], 3) * 0.0001,
        )

    sync_cob_id = read_u32(node, 0x1005, 0)
    if sync_cob_id & 0x80000000:
        raise RuntimeError("SYNC COB-ID 0x1005 is disabled")
    if sync_cob_id & 0x40000000:
        raise RuntimeError("DUT is configured as SYNC producer; external SYNC required")
    if sync_cob_id & 0x20000000:
        raise RuntimeError("Extended SYNC COB-IDs are not supported")

    return saved, sync_cob_id & 0x7FF, max_inhibit_s


def configure_type(node, saved, transmission_type):
    # Disable both PDOs before changing communication parameters.
    for spec in TPDO_SPECS:
        cob_id = saved[spec["name"]]["cob_id"]
        write_u32(node, spec["comm_index"], 1, cob_id | 0x80000000)
    for spec in TPDO_SPECS:
        write_u8(node, spec["comm_index"], 2, transmission_type)
    for spec in TPDO_SPECS:
        write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"])


def restore_configuration(node, saved):
    for spec in TPDO_SPECS:
        write_u32(
            node,
            spec["comm_index"],
            1,
            saved[spec["name"]]["cob_id"] | 0x80000000,
        )
    for spec in TPDO_SPECS:
        write_u8(
            node,
            spec["comm_index"],
            2,
            saved[spec["name"]]["transmission_type"],
        )
    for spec in TPDO_SPECS:
        write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"])


def test_transmission_type(network, node, heartbeat, monitors, saved, sync_id, transmission_type):
    transition_nmt(node, heartbeat, HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL)
    configure_type(node, saved, transmission_type)
    for spec in TPDO_SPECS:
        actual = read_u8(node, spec["comm_index"], 2)
        if actual != transmission_type:
            raise RuntimeError(
                f"{spec['name']} type read-back mismatch: expected {transmission_type}, got {actual}"
            )
    transition_nmt(node, heartbeat, HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL)

    # N+1 events must produce a TPDO on event N, and not before it.
    sync_count = transmission_type + 1
    expected_per_tpdo = sync_count // transmission_type
    starts = {name: monitor.marker() for name, monitor in monitors.items()}
    errors = []

    for sync_number in range(1, sync_count + 1):
        started = time.monotonic()
        markers = {name: monitor.marker() for name, monitor in monitors.items()}
        network.send_message(sync_id, b"")
        should_transmit = sync_number % transmission_type == 0

        if should_transmit:
            for name, monitor in monitors.items():
                monitor.wait_for_one(markers[name], max(0.1, SYNC_INTERVAL_S * 3))

        remaining_s = SYNC_INTERVAL_S - (time.monotonic() - started)
        if remaining_s > 0:
            time.sleep(remaining_s)

        for spec in TPDO_SPECS:
            name = spec["name"]
            frames = monitors[name].frames_since(markers[name])
            expected_count = 1 if should_transmit else 0
            if len(frames) != expected_count:
                errors.append(
                    f"{name} SYNC {sync_number}/{sync_count}: expected "
                    f"{expected_count} frame(s), received {len(frames)}"
                )
            for _, payload in frames:
                if len(payload) != spec["dlc"]:
                    errors.append(
                        f"{name}: expected DLC {spec['dlc']}, received {len(payload)}"
                    )

    for spec in TPDO_SPECS:
        name = spec["name"]
        total = len(monitors[name].frames_since(starts[name]))
        if total != expected_per_tpdo:
            errors.append(f"{name}: expected {expected_per_tpdo} total frame(s), received {total}")

    if errors:
        raise RuntimeError("; ".join(errors[:6]))
    return sync_count, expected_per_tpdo


def main():
    print(
        "WARNING: this standalone link test broadcasts SYNC and temporarily changes TPDO "
        "communication parameters. Use an isolated CAN test bus."
    )
    if input("Type SAFE to continue: ").strip().upper() != "SAFE":
        print("Test cancelled.")
        return 2

    args = SimpleNamespace(
        node_id=DEFAULT_NODE_ID,
        channel=DEFAULT_CHANNEL,
        bitrate=DEFAULT_BITRATE,
    )
    network = None
    node = None
    heartbeat = None
    saved = None
    original_heartbeat_ms = None
    original_nmt_state = None
    monitors = {}
    tested_types = 0
    execution_error = None
    cleanup_error = None

    try:
        network, node = connect_node(args, eds_path=APPLICATION_EDS)
        read_firmware_mode(node)
        saved, sync_id, max_inhibit_s = verify_configuration(node)
        if SYNC_INTERVAL_S <= max_inhibit_s:
            raise RuntimeError(
                f"SYNC interval {SYNC_INTERVAL_S * 1000:.1f} ms must exceed TPDO inhibit "
                f"time {max_inhibit_s * 1000:.1f} ms"
            )

        heartbeat = HeartbeatMonitor(network, args.node_id)
        markers = {spec["name"]: TpdoMonitor(network, spec["cob_id"]) for spec in TPDO_SPECS}
        heartbeat_marker = heartbeat.marker()
        original_heartbeat_ms = set_heartbeat_period(node, TEST_HEARTBEAT_MS)
        original_nmt_state = wait_for_initial_state(heartbeat, heartbeat_marker, 3.0)
        if original_nmt_state != HEARTBEAT_OPERATIONAL:
            transition_nmt(node, heartbeat, HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL)

        print("Testing both TPDOs for every Transmission Type from 1 through 240...")
        for transmission_type in TRANSMISSION_TYPES:
            sync_count, expected = test_transmission_type(
                network,
                node,
                heartbeat,
                markers,
                saved,
                sync_id,
                transmission_type,
            )
            tested_types += 1
            print(
                f"PASS: Transmission Type {transmission_type}: TPDO1 and TPDO2 each "
                f"sent {expected} frame(s) for {sync_count} SYNC event(s)."
            )

    except KeyboardInterrupt:
        execution_error = "Interrupted by user"
    except Exception as exc:
        execution_error = str(exc)
    finally:
        if network is not None and node is not None:
            if saved is not None and heartbeat is not None:
                try:
                    transition_nmt(node, heartbeat, HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL)
                    restore_configuration(node, saved)
                except Exception as exc:
                    cleanup_error = f"Failed to restore TPDO parameters: {exc}"

            if original_heartbeat_ms is not None:
                try:
                    restore_heartbeat_period(node, original_heartbeat_ms)
                except Exception as exc:
                    cleanup_error = f"Failed to restore heartbeat period: {exc}"

            if original_nmt_state is not None and heartbeat is not None:
                try:
                    restore_nmt_state(
                        node, heartbeat, original_nmt_state, original_heartbeat_ms or 0
                    )
                except Exception as exc:
                    cleanup_error = f"Failed to restore NMT state: {exc}"

            try:
                network.disconnect()
            except Exception:
                pass

    if execution_error:
        print(f"FAIL: {execution_error}", file=sys.stderr)
    if cleanup_error:
        print(f"FAIL: cleanup: {cleanup_error}", file=sys.stderr)

    passed = tested_types == 240 and not execution_error and not cleanup_error
    print(f"TPDO1 link: {'PASS' if passed else 'FAIL'} ({tested_types}/240 types)")
    print(f"TPDO2 link: {'PASS' if passed else 'FAIL'} ({tested_types}/240 types)")
    print(f"Overall: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
