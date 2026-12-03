"""Verify default TPDO silence and synchronous TPDO transmission types."""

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
        "cob_id_offset": 0x180,
        "mapping": (0x60000108, 0x60000208, 0x60000308, 0x60000408),
        "targets": ((0x6000, 1), (0x6000, 2), (0x6000, 3), (0x6000, 4)),
        "dlc": 4,
    },
    {
        "name": "TPDO2",
        "comm_index": 0x1801,
        "map_index": 0x1A01,
        "cob_id_offset": 0x280,
        "mapping": (0x64010110,),
        "dlc": 2,
    },
)

TRANSMISSION_TYPES = range(1, 241)
DEFAULT_SYNC_INTERVAL_MS = 25.0
DEFAULT_SILENCE_MS = 300.0
INPUT_CHANGE_TIMEOUT_S = 10.0
TEST_HEARTBEAT_MS = 250
NMT_OPERATIONAL = 0x01
NMT_STOPPED = 0x02
NMT_PRE_OPERATIONAL = 0x80
VALID_NMT_STATES = (0x04, 0x05, 0x7F)
HEARTBEAT_OPERATIONAL = 0x05
HEARTBEAT_PRE_OPERATIONAL = 0x7F


class TpdoMonitor:
    """Capture TPDO frames for a single COB-ID."""

    def __init__(self, network, cob_id):
        self._condition = threading.Condition()
        self._messages = []
        self.cob_id = cob_id
        network.subscribe(cob_id, self._on_message)

    def _on_message(self, can_id, data, timestamp):
        with self._condition:
            self._messages.append((time.monotonic(), bytes(data)))
            self._condition.notify_all()

    def marker(self):
        with self._condition:
            return len(self._messages)

    def messages_since(self, marker):
        with self._condition:
            return list(self._messages[marker:])

    def wait_for_count(self, marker, count, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self._messages) - marker < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


def read_u8(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 1:
        raise ValueError(
            f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 1"
        )
    return value[0]


def read_u16(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 2:
        raise ValueError(
            f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 2"
        )
    return int.from_bytes(value, byteorder="little")


def read_u32(node, index, subindex):
    value = node.sdo.upload(index, subindex)
    if len(value) != 4:
        raise ValueError(
            f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 4"
        )
    return int.from_bytes(value, byteorder="little")


def write_u8(node, index, subindex, value):
    node.sdo.download(index, subindex, bytes((value,)))
    actual = read_u8(node, index, subindex)
    if actual != value:
        raise RuntimeError(
            f"0x{index:04X}:{subindex:02X} read-back mismatch: expected {value}, got {actual}"
        )


def write_u32(node, index, subindex, value):
    node.sdo.download(index, subindex, value.to_bytes(4, byteorder="little"))
    actual = read_u32(node, index, subindex)
    if actual != value:
        raise RuntimeError(
            f"0x{index:04X}:{subindex:02X} read-back mismatch: "
            f"expected 0x{value:08X}, got 0x{actual:08X}"
        )


def read_firmware_mode(node):
    raw_version = node.sdo.upload(0x100A, 0x00)
    version = raw_version.decode("utf-8", errors="replace").rstrip("\x00 ")
    if "APPLICATION" not in version.upper():
        raise RuntimeError(f"Expected Application firmware, got '{version}'")


def wait_for_initial_state(monitor, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = monitor.records_since(marker)
        states = [state for _, state in records if state in VALID_NMT_STATES]
        if states:
            return states[-1]
        time.sleep(0.01)
    raise TimeoutError("No valid NMT heartbeat state received")


def transition_nmt(node, heartbeat, state, command, timeout=3.0):
    marker = heartbeat.marker()
    node.nmt.send_command(command)
    if not heartbeat.wait_for_state(state, marker, timeout):
        raise TimeoutError(f"Node did not report NMT state 0x{state:02X}")


def restore_nmt_state(node, heartbeat, state, heartbeat_period_ms):
    state_commands = {
        0x05: (HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL),
        0x7F: (HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL),
        0x04: (0x04, NMT_STOPPED),
    }
    target = state_commands.get(state)
    if target is None:
        return

    if heartbeat_period_ms == 0:
        # Heartbeat monitoring was disabled before the test, so no state
        # transition can be confirmed after restoring its period to zero.
        node.nmt.send_command(target[1])
        time.sleep(0.1)
        return

    timeout = max(3.0, heartbeat_period_ms / 1000.0 * 2.5)
    transition_nmt(node, heartbeat, target[0], target[1], timeout=timeout)


def verify_tpdo_configuration(node, node_id):
    cob_ids = {}
    original = {}
    max_inhibit_s = 0.0

    for spec in TPDO_SPECS:
        comm_index = spec["comm_index"]
        map_index = spec["map_index"]
        cob_id = read_u32(node, comm_index, 1)
        expected_cob_id = node_id + spec["cob_id_offset"]
        if cob_id != expected_cob_id:
            raise RuntimeError(
                f"{spec['name']} COB-ID mismatch: expected 0x{expected_cob_id:03X}, "
                f"got 0x{cob_id:08X}"
            )

        transmission_type = read_u8(node, comm_index, 2)
        inhibit_time = read_u16(node, comm_index, 3)
        event_timer = read_u16(node, comm_index, 5)
        if transmission_type != 0xFE:
            raise RuntimeError(
                f"{spec['name']} default Transmission Type is 0x{transmission_type:02X}, "
                "expected 0xFE"
            )
        if event_timer != 0:
            raise RuntimeError(
                f"{spec['name']} Event Timer is {event_timer} ms, expected 0 for default-silence test"
            )

        mapped_count = read_u8(node, map_index, 0)
        if mapped_count != len(spec["mapping"]):
            raise RuntimeError(
                f"{spec['name']} mapping count mismatch: expected "
                f"{len(spec['mapping'])}, got {mapped_count}"
            )
        for subindex, expected in enumerate(spec["mapping"], start=1):
            actual = read_u32(node, map_index, subindex)
            if actual != expected:
                raise RuntimeError(
                    f"{spec['name']} mapping {subindex} mismatch: "
                    f"expected 0x{expected:08X}, got 0x{actual:08X}"
                )

        cob_ids[spec["name"]] = cob_id
        original[spec["name"]] = {
            "cob_id": cob_id,
            "transmission_type": transmission_type,
        }
        max_inhibit_s = max(max_inhibit_s, inhibit_time * 0.0001)

    sync_cob_id = read_u32(node, 0x1005, 0)
    if sync_cob_id & 0x80000000:
        raise RuntimeError("SYNC COB-ID 0x1005 is disabled")
    if sync_cob_id & 0x40000000:
        raise RuntimeError("DUT is configured as SYNC producer; external SYNC required")
    if sync_cob_id & 0x20000000:
        raise RuntimeError("Extended SYNC COB-IDs are not supported by this test")
    sync_id = sync_cob_id & 0x7FF

    return cob_ids, original, sync_id, max_inhibit_s


def read_all_tpdo_values(node):
    values = {"TPDO1": read_tpdo1_values(node)}
    values["TPDO2"] = read_u16(node, 0x6401, 1)
    return values


def expect_silence(node, monitors, duration_s, label):
    baseline_values = read_all_tpdo_values(node)
    markers = {name: monitor.marker() for name, monitor in monitors.items()}
    time.sleep(duration_s)
    current_values = read_all_tpdo_values(node)
    if current_values != baseline_values:
        raise RuntimeError(
            f"Mapped values changed during {label}; the silence check is inconclusive "
            "because event-driven TPDOs may be valid"
        )
    unexpected = {
        name: monitor.messages_since(markers[name])
        for name, monitor in monitors.items()
        if monitor.messages_since(markers[name])
    }
    if unexpected:
        counts = ", ".join(f"{name}={len(messages)}" for name, messages in unexpected.items())
        raise RuntimeError(f"Unexpected TPDO traffic during {label}: {counts}")


def verify_default_silence(node, network, monitors, sync_id, interval_s, silence_s):
    expect_silence(node, monitors, silence_s, "default idle window")

    baseline_values = read_all_tpdo_values(node)
    markers = {name: monitor.marker() for name, monitor in monitors.items()}
    sync_count = 8
    for _ in range(sync_count):
        network.send_message(sync_id, b"")
        time.sleep(interval_s)

    # Allow a delayed response to the final SYNC to arrive before checking silence.
    time.sleep(interval_s * 2)
    current_values = read_all_tpdo_values(node)
    if current_values != baseline_values:
        raise RuntimeError(
            "Mapped values changed during SYNC-only default test; "
            "repeat with stable physical inputs"
        )
    unexpected = {
        name: monitor.messages_since(markers[name])
        for name, monitor in monitors.items()
        if monitor.messages_since(markers[name])
    }
    if unexpected:
        counts = ", ".join(f"{name}={len(messages)}" for name, messages in unexpected.items())
        raise RuntimeError(f"TPDO sent on SYNC with default type 0xFE: {counts}")


def read_tpdo1_values(node):
    return tuple(read_u8(node, 0x6000, subindex) for subindex in range(1, 5))


def wait_for_tpdo1_object_change(node, monitor, baseline, target_subindex, marker):
    deadline = time.monotonic() + INPUT_CHANGE_TIMEOUT_S
    while time.monotonic() < deadline:
        current = read_tpdo1_values(node)
        changed = [
            index + 1 for index, (old, new) in enumerate(zip(baseline, current)) if old != new
        ]
        if changed:
            if changed != [target_subindex]:
                raise RuntimeError(
                    f"Expected only 0x6000:{target_subindex:02X} to change; "
                    f"observed changed subindexes {changed}"
                )

            remaining = max(0.0, deadline - time.monotonic())
            if not monitor.wait_for_count(marker, 1, remaining):
                raise TimeoutError(
                    f"0x6000:{target_subindex:02X} changed but TPDO1 was not received"
                )

            # Allow the input scan/debounce and corresponding event TPDO to settle.
            time.sleep(0.1)
            current = read_tpdo1_values(node)
            if current[target_subindex - 1] == baseline[target_subindex - 1]:
                continue
            if any(
                current[index] != baseline[index]
                for index in range(4)
                if index != target_subindex - 1
            ):
                raise RuntimeError(
                    f"Other 0x6000 bytes changed while testing subindex {target_subindex}"
                )

            frames = monitor.messages_since(marker)
            if not frames:
                raise TimeoutError("TPDO1 event frame disappeared from the capture")
            if any(len(payload) != 4 for _, payload in frames):
                raise RuntimeError("TPDO1 event frame has an unexpected DLC")
            if frames[-1][1] != bytes(current):
                raise RuntimeError(
                    f"Latest TPDO1 payload {frames[-1][1].hex(' ')} does not match "
                    f"0x6000 values {bytes(current).hex(' ')}"
                )
            return current, frames[-1][1]

        if monitor.messages_since(marker):
            raise RuntimeError(
                "TPDO1 was sent before the selected mapped object changed; "
                "check for another input changing"
            )
        time.sleep(0.05)

    raise TimeoutError(f"No change observed on mapped object 0x6000:{target_subindex:02X}")


def run_tpdo1_object_change_test(node, monitor):
    initial_values = read_tpdo1_values(node)
    current_values = initial_values
    passed = True

    for subindex in range(1, 5):
        marker = monitor.marker()
        print(
            f"ACTION REQUIRED: Change the physical input represented by "
            f"0x6000:{subindex:02X}, then press Enter. Keep the other input bytes stable."
        )
        input()
        try:
            current_values, payload = wait_for_tpdo1_object_change(
                node, monitor, current_values, subindex, marker
            )
            print(
                f"PASS: TPDO1 sent after 0x6000:{subindex:02X} changed; "
                f"payload={payload.hex(' ')}"
            )
        except Exception as exc:
            print(f"FAIL: TPDO1 change trigger for 0x6000:{subindex:02X}: {exc}")
            passed = False
            break

    try:
        current_values = read_tpdo1_values(node)
    except Exception as exc:
        print(f"FAIL: Could not inspect TPDO1 input state before cleanup: {exc}")
        return False

    if current_values != initial_values:
        marker = monitor.marker()
        print(
            "ACTION REQUIRED: Restore all four physical inputs to their initial states, "
            "then press Enter."
        )
        input()
        try:
            deadline = time.monotonic() + INPUT_CHANGE_TIMEOUT_S
            while time.monotonic() < deadline:
                restored = read_tpdo1_values(node)
                if restored == initial_values:
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("The initial 0x6000 values were not restored")
            if not monitor.wait_for_count(marker, 1, 1.0):
                raise TimeoutError("No TPDO1 was received when the inputs were restored")
            time.sleep(0.1)
            frames = monitor.messages_since(marker)
            if not frames or frames[-1][1] != bytes(initial_values):
                raise RuntimeError("Restoration TPDO1 payload did not match initial values")
            print("PASS: TPDO1 sent when mapped inputs were restored.")
        except Exception as exc:
            print(f"FAIL: TPDO1 input restoration trigger: {exc}")
            passed = False

    return passed


def configure_transmission_type(node, saved, transmission_type):
    # CiA 301 requires disabling a PDO before changing its communication parameters.
    for spec in TPDO_SPECS:
        original_cob_id = saved[spec["name"]]["cob_id"]
        write_u32(node, spec["comm_index"], 1, original_cob_id | 0x80000000)

    for spec in TPDO_SPECS:
        write_u8(node, spec["comm_index"], 2, transmission_type)

    for spec in TPDO_SPECS:
        write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"])


def restore_tpdo_configuration(node, saved):
    for spec in TPDO_SPECS:
        original_cob_id = saved[spec["name"]]["cob_id"]
        write_u32(node, spec["comm_index"], 1, original_cob_id | 0x80000000)
    for spec in TPDO_SPECS:
        write_u8(
            node,
            spec["comm_index"],
            2,
            saved[spec["name"]]["transmission_type"],
        )
    for spec in TPDO_SPECS:
        write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"])


def run_transmission_type_test(
    network, node, heartbeat, monitors, saved, sync_id, transmission_type, interval_s
):
    transition_nmt(node, heartbeat, HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL)
    configure_transmission_type(node, saved, transmission_type)

    for spec in TPDO_SPECS:
        actual = read_u8(node, spec["comm_index"], 2)
        if actual != transmission_type:
            raise RuntimeError(
                f"{spec['name']} Transmission Type read-back mismatch: "
                f"expected {transmission_type}, got {actual}"
            )

    transition_nmt(node, heartbeat, HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL)
    # One full N-event window plus one extra SYNC proves the first transmission
    # occurs exactly on event N, with no premature transmission.
    sync_count = transmission_type + 1
    expected_per_tpdo = sync_count // transmission_type
    starts = {name: monitor.marker() for name, monitor in monitors.items()}
    errors = []

    for sync_number in range(1, sync_count + 1):
        frame_started = time.monotonic()
        markers = {name: monitor.marker() for name, monitor in monitors.items()}
        network.send_message(sync_id, b"")
        should_transmit = sync_number % transmission_type == 0

        if should_transmit:
            for name, monitor in monitors.items():
                monitor.wait_for_count(markers[name], 1, max(0.1, interval_s * 3))

        remaining_s = interval_s - (time.monotonic() - frame_started)
        if remaining_s > 0:
            time.sleep(remaining_s)

        for spec in TPDO_SPECS:
            name = spec["name"]
            frames = monitors[name].messages_since(markers[name])
            expected_count = 1 if should_transmit else 0
            if len(frames) != expected_count:
                errors.append(
                    f"{name}: SYNC {sync_number}/{sync_count} expected "
                    f"{expected_count} frame(s), received {len(frames)}"
                )
            for _, payload in frames:
                if len(payload) != spec["dlc"]:
                    errors.append(
                        f"{name}: expected DLC {spec['dlc']}, received DLC {len(payload)}"
                    )

    for spec in TPDO_SPECS:
        name = spec["name"]
        frames = monitors[name].messages_since(starts[name])
        if len(frames) != expected_per_tpdo:
            errors.append(
                f"{name}: expected {expected_per_tpdo} total frames, received {len(frames)}"
            )

    if errors:
        raise RuntimeError("; ".join(errors[:8]))
    return sync_count, expected_per_tpdo


def main():
    args = SimpleNamespace(
        node_id=DEFAULT_NODE_ID,
        channel=DEFAULT_CHANNEL,
        bitrate=DEFAULT_BITRATE,
    )
    sync_interval_s = DEFAULT_SYNC_INTERVAL_MS / 1000.0
    transmission_types = TRANSMISSION_TYPES

    print(
        "WARNING: this acceptance test broadcasts SYNC, changes TPDO settings, "
        "and requires manual DI input changes. Use an isolated CAN test bench."
    )
    if input("Type SAFE to continue: ").strip().upper() != "SAFE":
        print("Test cancelled; isolated test bench was not confirmed.")
        return 2

    network = None
    node = None
    heartbeat = None
    monitors = {}
    saved = None
    original_heartbeat = None
    original_nmt_state = None
    cleanup_error = None
    execution_error = None
    results = []

    try:
        network, node = connect_node(args, eds_path=APPLICATION_EDS)
        read_firmware_mode(node)
        cob_ids, saved, sync_id, max_inhibit_s = verify_tpdo_configuration(node, args.node_id)
        if sync_interval_s <= max_inhibit_s:
            raise RuntimeError(
                f"SYNC interval {sync_interval_s * 1000:.1f} ms must exceed the maximum "
                f"TPDO inhibit time {max_inhibit_s * 1000:.1f} ms"
            )

        heartbeat = HeartbeatMonitor(network, args.node_id)
        monitors = {
            spec["name"]: TpdoMonitor(network, cob_ids[spec["name"]])
            for spec in TPDO_SPECS
        }
        heartbeat_marker = heartbeat.marker()
        original_heartbeat = set_heartbeat_period(node, TEST_HEARTBEAT_MS)
        original_nmt_state = wait_for_initial_state(heartbeat, heartbeat_marker, timeout=3.0)
        event_timers = [read_u16(node, spec["comm_index"], 5) for spec in TPDO_SPECS]
        if any(event_timers):
            raise RuntimeError(f"Default TPDO Event Timers must be zero; got {event_timers}")

        if original_nmt_state != HEARTBEAT_OPERATIONAL:
            transition_nmt(node, heartbeat, HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL)

        verify_default_silence(
            node,
            network,
            monitors,
            sync_id,
            sync_interval_s,
            DEFAULT_SILENCE_MS / 1000.0,
        )
        results.append(("Default TPDO silence", True, "stable inputs; no idle or SYNC-triggered TPDO"))
        print("PASS: default TPDO settings produce no periodic or SYNC-triggered TPDO.")

        transition_nmt(node, heartbeat, HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL)
        for spec in TPDO_SPECS:
            write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"] | 0x80000000)
            write_u8(node, spec["comm_index"], 2, 0xFE)
        for spec in TPDO_SPECS:
            write_u32(node, spec["comm_index"], 1, saved[spec["name"]]["cob_id"])
        transition_nmt(node, heartbeat, HEARTBEAT_OPERATIONAL, NMT_OPERATIONAL)

        object_change_passed = run_tpdo1_object_change_test(node, monitors["TPDO1"])
        results.append(
            (
                "TPDO1 mapped-object change trigger",
                object_change_passed,
                "checked 0x6000:01..04 and input restoration",
            )
        )

        for transmission_type in transmission_types:
            sync_count, expected_frames = run_transmission_type_test(
                network,
                node,
                heartbeat,
                monitors,
                saved,
                sync_id,
                transmission_type,
                sync_interval_s,
            )
            results.append(
                (
                    f"Transmission Type {transmission_type}",
                    True,
                    f"both TPDOs sent {expected_frames} frame(s) for {sync_count} SYNC events",
                )
            )
            print(
                f"PASS: Transmission Type {transmission_type}: both TPDOs sent "
                f"{expected_frames} frame(s) for {sync_count} SYNC events."
            )

    except KeyboardInterrupt:
        execution_error = "Interrupted by user"
    except Exception as exc:
        execution_error = str(exc)
    finally:
        if network is not None and node is not None:
            if saved is not None:
                try:
                    transition_nmt(node, heartbeat, HEARTBEAT_PRE_OPERATIONAL, NMT_PRE_OPERATIONAL)
                    restore_tpdo_configuration(node, saved)
                except Exception as exc:
                    cleanup_error = f"Failed to restore TPDO parameters: {exc}"

            if original_heartbeat is not None:
                try:
                    # The target is in Pre-operational while parameters are restored.
                    restore_heartbeat_period(node, original_heartbeat)
                except Exception as exc:
                    cleanup_error = f"Failed to restore heartbeat period: {exc}"

            if original_nmt_state is not None and heartbeat is not None:
                try:
                    restore_nmt_state(
                        node, heartbeat, original_nmt_state, original_heartbeat or 0
                    )
                except Exception as exc:
                    cleanup_error = f"Failed to restore NMT state: {exc}"

            try:
                network.disconnect()
            except Exception:
                pass

    if execution_error:
        results.append(("TPDO test execution", False, execution_error))
    if not results:
        results.append(("TPDO test setup", False, "Test did not run"))
    for name, passed, detail in results:
        print(f"{name}: {'PASS' if passed else 'FAIL'} - {detail}")
    if cleanup_error:
        print(f"Cleanup: FAIL - {cleanup_error}", file=sys.stderr)

    overall_passed = (
        bool(results)
        and all(passed for _, passed, _ in results)
        and not execution_error
        and not cleanup_error
    )
    print(f"Overall: {'PASS' if overall_passed else 'FAIL'}")
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
