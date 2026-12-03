"""Verify Application RPDO reception and immediate mapped-object updates."""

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


RPDO_SPECS = (
    {
        "name": "RPDO1",
        "comm_index": 0x1400,
        "map_index": 0x1600,
        "cob_id_offset": 0x200,
        "mappings": (0x62000108, 0x62000208, 0x62000308),
        "targets": ((0x6200, 1), (0x6200, 2), (0x6200, 3)),
        "base_values": (0x11, 0x44, 0x88),
    },
    {
        "name": "RPDO2",
        "comm_index": 0x1401,
        "map_index": 0x1601,
        "cob_id_offset": 0x300,
        "mappings": (0x54030108, 0x54030208, 0x54030308, 0x54030408),
        "targets": ((0x5403, 1), (0x5403, 2), (0x5403, 3), (0x5403, 4)),
        "base_values": (10, 30, 50, 70),
    },
)

TEST_HEARTBEAT_MS = 250
NMT_OPERATIONAL = 0x01
NMT_STOPPED = 0x02
NMT_PRE_OPERATIONAL = 0x80
VALID_NMT_STATES = (0x04, 0x05, 0x7F)


def read_u8(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 1:
        raise ValueError(
            f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 1"
        )
    return value[0]


def read_u32(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 4:
        raise ValueError(
            f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 4"
        )
    return int.from_bytes(value, byteorder="little")


def firmware_is_application(node):
    raw_version = node.sdo.upload(0x100A, 0x00)
    version = raw_version.decode("utf-8", errors="replace").rstrip("\x00 ")
    if "APPLICATION" not in version.upper():
        raise RuntimeError(f"Expected Application firmware, got '{version}'")


def verify_rpdo_configuration(node, node_id):
    for spec in RPDO_SPECS:
        expected_cob_id = node_id + spec["cob_id_offset"]
        actual_cob_id = read_u32(node, spec["comm_index"], 1)
        if actual_cob_id != expected_cob_id:
            raise RuntimeError(
                f"{spec['name']} COB-ID mismatch: expected 0x{expected_cob_id:03X}, "
                f"got 0x{actual_cob_id:08X}"
            )

        actual_count = read_u8(node, spec["map_index"], 0)
        if actual_count != len(spec["mappings"]):
            raise RuntimeError(
                f"{spec['name']} mapping count mismatch: expected "
                f"{len(spec['mappings'])}, got {actual_count}"
            )

        for subindex, expected in enumerate(spec["mappings"], start=1):
            actual = read_u32(node, spec["map_index"], subindex)
            if actual != expected:
                raise RuntimeError(
                    f"{spec['name']} mapping {subindex} mismatch: "
                    f"expected 0x{expected:08X}, got 0x{actual:08X}"
                )


def wait_for_initial_nmt_state(monitor, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = monitor.records_since(marker)
        states = [state for _, state in records if state in VALID_NMT_STATES]
        if states:
            return states[-1]
        monitor.wait_for_count(len(records) + 1, marker, max(0.0, deadline - time.monotonic()))
    raise TimeoutError("No valid NMT heartbeat state received")


def values_for_cycle(spec, cycle):
    if spec["name"] == "RPDO1":
        return tuple((value + cycle) & 0xFF for value in spec["base_values"])
    # 0x5403 subentries are duty-cycle values with a 0..100 range.
    return tuple(value + cycle for value in spec["base_values"])


def wait_for_values(node, targets, expected_values, timeout_s):
    deadline = time.monotonic() + timeout_s
    last_values = {}
    while True:
        all_match = True
        for (index, subindex), expected in zip(targets, expected_values):
            actual = read_u8(node, index, subindex)
            last_values[(index, subindex)] = actual
            all_match = all_match and actual == expected

        elapsed = timeout_s - max(0.0, deadline - time.monotonic())
        if all_match:
            return elapsed, last_values
        if time.monotonic() >= deadline:
            mismatches = ", ".join(
                f"0x{index:04X}:{subindex:02X}=0x{last_values[(index, subindex)]:02X} "
                f"(expected 0x{expected:02X})"
                for (index, subindex), expected in zip(targets, expected_values)
                if last_values[(index, subindex)] != expected
            )
            raise TimeoutError(f"Mapped values did not update within {timeout_s:.3f}s: {mismatches}")
        time.sleep(0.005)


def run_rpdo_cycles(network, node, spec, cycles, timeout_s):
    cob_id = node.id + spec["cob_id_offset"]
    passed = True
    details = []

    for cycle in range(cycles):
        payload = bytes(values_for_cycle(spec, cycle))
        try:
            network.send_message(cob_id, payload)
            elapsed, _ = wait_for_values(node, spec["targets"], payload, timeout_s)
            details.append(elapsed)
        except Exception as exc:
            details.append(str(exc))
            passed = False
            break

    if passed and details:
        worst_ms = max(details) * 1000
        return True, f"{cycles} frames; worst read-back latency {worst_ms:.1f} ms"
    reason = details[-1] if details else "No test frames sent"
    return False, reason


def restore_targets(network, node, snapshots):
    for spec in RPDO_SPECS:
        if spec["name"] not in snapshots:
            continue
        payload = bytes(snapshots[spec["name"]])
        network.send_message(node.id + spec["cob_id_offset"], payload)
        wait_for_values(node, spec["targets"], payload, 1.0)


def restore_nmt_state(node, state):
    command_by_state = {
        0x05: NMT_OPERATIONAL,
        0x7F: NMT_PRE_OPERATIONAL,
        0x04: NMT_STOPPED,
    }
    command = command_by_state.get(state)
    if command is not None and state != 0x05:
        node.nmt.send_command(command)


def main():
    args = SimpleNamespace(
        node_id=DEFAULT_NODE_ID,
        channel=DEFAULT_CHANNEL,
        bitrate=DEFAULT_BITRATE,
    )
    cycles = 10
    timeout_s = 0.5

    print(
        "WARNING: RPDO tests update DO/PWM objects. Use a safe test bench with "
        "actuators disconnected or otherwise secured."
    )
    if input("Type SAFE to continue: ").strip().upper() != "SAFE":
        print("Test cancelled; safe test bench was not confirmed.")
        return 2

    network = None
    node = None
    heartbeat_monitor = None
    original_heartbeat = None
    original_nmt_state = None
    snapshots = {}
    writes_started = False
    rpdo_results = {spec["name"]: (False, "Not run") for spec in RPDO_SPECS}
    cleanup_error = None

    try:
        network, node = connect_node(args, eds_path=APPLICATION_EDS)
        firmware_is_application(node)
        verify_rpdo_configuration(node, args.node_id)

        for spec in RPDO_SPECS:
            snapshots[spec["name"]] = tuple(
                read_u8(node, index, subindex) for index, subindex in spec["targets"]
            )

        heartbeat_monitor = HeartbeatMonitor(network, args.node_id)
        heartbeat_marker = heartbeat_monitor.marker()
        original_heartbeat = set_heartbeat_period(node, TEST_HEARTBEAT_MS)
        original_nmt_state = wait_for_initial_nmt_state(
            heartbeat_monitor, heartbeat_marker, timeout=3.0
        )

        if original_nmt_state != 0x05:
            marker = heartbeat_monitor.marker()
            node.nmt.send_command(NMT_OPERATIONAL)
            if not heartbeat_monitor.wait_for_state(0x05, marker, timeout=3.0):
                raise TimeoutError("Node did not enter Operational after NMT Start")

        # Keep SDO polling bounded so a missing update is reported near the requested limit.
        old_timeout = node.sdo.RESPONSE_TIMEOUT
        old_retries = node.sdo.MAX_RETRIES
        node.sdo.RESPONSE_TIMEOUT = min(old_timeout, 0.2)
        node.sdo.MAX_RETRIES = 0
        try:
            for spec in RPDO_SPECS:
                writes_started = True
                rpdo_results[spec["name"]] = run_rpdo_cycles(
                    network, node, spec, cycles, timeout_s
                )
        finally:
            node.sdo.RESPONSE_TIMEOUT = old_timeout
            node.sdo.MAX_RETRIES = old_retries

    except KeyboardInterrupt:
        cleanup_error = "Interrupted by user"
    except Exception as exc:
        cleanup_error = str(exc)
    finally:
        if network is not None and node is not None:
            if writes_started and snapshots:
                try:
                    restore_targets(network, node, snapshots)
                except Exception as exc:
                    cleanup_error = f"Failed to restore original mapped values: {exc}"

            if original_nmt_state is not None:
                try:
                    restore_nmt_state(node, original_nmt_state)
                except Exception as exc:
                    cleanup_error = f"Failed to restore original NMT state: {exc}"

            if original_heartbeat is not None:
                try:
                    restore_heartbeat_period(node, original_heartbeat)
                except Exception as exc:
                    cleanup_error = f"Failed to restore heartbeat period: {exc}"

            try:
                network.disconnect()
            except Exception:
                pass

    for name in ("RPDO1", "RPDO2"):
        passed, detail = rpdo_results[name]
        print(f"{name}: {'PASS' if passed else 'FAIL'} - {detail}")
    if cleanup_error:
        print(f"Cleanup: FAIL - {cleanup_error}")

    overall_passed = all(result[0] for result in rpdo_results.values()) and not cleanup_error
    print(f"Overall: {'PASS' if overall_passed else 'FAIL'}")
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
