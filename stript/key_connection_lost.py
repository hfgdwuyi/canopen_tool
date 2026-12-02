"""Verify SYNC-cycle supervision and the Application safe-state transition."""

import argparse
import sys
import threading
import time

from canopen_test_utils import (
    APPLICATION_EDS,
    add_connection_arguments,
    connect_node,
    read_u16,
    restore_heartbeat_period,
    set_heartbeat_period,
    write_u16,
)


DEFAULT_CYCLES_US = (500_000, 600_000, 700_000, 800_000, 900_000, 1_000_000)
TEST_HEARTBEAT_MS = 100
NMT_OPERATIONAL = 0x01
NMT_PRE_OPERATIONAL = 0x80
HEARTBEAT_OPERATIONAL = 0x05
HEARTBEAT_PRE_OPERATIONAL = 0x7F
EMCY_EARLY_TOLERANCE_MIN_S = 0.002
EMCY_EARLY_TOLERANCE_MAX_S = 0.020
EMCY_EARLY_TOLERANCE_RATIO = 0.02


class TimedHeartbeatMonitor:
    """Capture heartbeat states with the test host's monotonic clock."""

    def __init__(self, network, node_id):
        self._condition = threading.Condition()
        self._records = []
        network.subscribe(0x700 + node_id, self._on_message)

    def _on_message(self, can_id, data, timestamp):
        if not data:
            return
        with self._condition:
            self._records.append((time.monotonic(), data[0]))
            self._condition.notify_all()

    def marker(self):
        with self._condition:
            return len(self._records)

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


class EmcyMonitor:
    def __init__(self, network, cob_id):
        self._condition = threading.Condition()
        self._messages = []
        self.cob_id = cob_id
        network.subscribe(cob_id, self._on_message)

    def _on_message(self, can_id, data, timestamp):
        if len(data) < 2:
            return
        code = int.from_bytes(data[:2], byteorder="little")
        with self._condition:
            self._messages.append((time.monotonic(), code, bytes(data)))
            self._condition.notify_all()

    def marker(self):
        with self._condition:
            return len(self._messages)

    def messages_since(self, marker):
        with self._condition:
            return list(self._messages[marker:])

    def wait_for_message(self, marker, timeout):
        deadline = time.monotonic() + timeout
        with self._condition:
            while len(self._messages) <= marker:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


def read_u32(node, index, subindex=0):
    value = node.sdo.upload(index, subindex)
    if len(value) != 4:
        raise ValueError(f"0x{index:04X}:{subindex:02X} returned {len(value)} bytes, expected 4")
    return int.from_bytes(value, byteorder="little")


def write_u32(node, index, value, subindex=0):
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"Value out of UNSIGNED32 range: {value}")
    node.sdo.download(index, subindex, value.to_bytes(4, byteorder="little"))
    actual = read_u32(node, index, subindex)
    if actual != value:
        raise RuntimeError(
            f"0x{index:04X}:{subindex:02X} read-back mismatch: expected {value}, got {actual}"
        )


def parse_cycle(value):
    try:
        cycle_us = int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("cycle must be an integer in microseconds") from exc
    if not 20_000 <= cycle_us <= 10_000_000:
        raise argparse.ArgumentTypeError("cycle must be between 20000 and 10000000 us")
    return cycle_us


def send_sync(network, sync_cob_id):
    network.send_message(sync_cob_id, b"")


def send_sync_train(network, sync_cob_id, cycle_us, count=5):
    interval_s = cycle_us / 2_000_000
    for _ in range(count):
        send_sync(network, sync_cob_id)
        time.sleep(interval_s)


def verify_operational(node, monitor, network, sync_cob_id, cycle_us, label):
    marker = monitor.marker()
    node.nmt.send_command(NMT_OPERATIONAL)
    send_sync_train(network, sync_cob_id, cycle_us, count=3)
    timeout_s = max(1.0, TEST_HEARTBEAT_MS / 1000 * 5)
    if not monitor.wait_for_state(HEARTBEAT_OPERATIONAL, marker, timeout_s):
        print(f"FAIL: {label}: no Operational heartbeat (0x05) after NMT Start.")
        return False
    states = [state for _, state in monitor.records_since(marker)]
    if HEARTBEAT_PRE_OPERATIONAL in states:
        print(f"FAIL: {label}: returned to Pre-operational while SYNC was being sent.")
        return False
    print(f"PASS: {label}: node remained Operational while SYNC was present.")
    return True


def run_cycle_case(node, network, heartbeat, emcy, sync_cob_id, cycle_us, expected_emcy, index):
    cycle_s = cycle_us / 1_000_000
    write_u32(node, 0x1006, cycle_us)
    print(f"\nCase {index}: 0x1006 = {cycle_us} us ({cycle_s:.3f} s).")

    if not verify_operational(
        node, heartbeat, network, sync_cob_id, cycle_us, f"cycle {cycle_us} us / valid SYNC"
    ):
        return False

    # Start a fresh timeout window from a final, known SYNC. No SYNC is sent during this gap.
    heartbeat_marker = heartbeat.marker()
    emcy_marker = emcy.marker()
    last_sync = time.monotonic()
    send_sync(network, sync_cob_id)
    margin_s = max(0.1, cycle_s * 0.2)
    wait_s = cycle_s + margin_s + (TEST_HEARTBEAT_MS / 1000 * 3)
    deadline = last_sync + wait_s
    print(
        f"SYNC stopped; expect timeout after about {cycle_s:.3f} s and allow up to "
        f"{wait_s:.3f} s for EMCY and Pre-operational heartbeat."
    )

    entered_preop = heartbeat.wait_for_state(
        HEARTBEAT_PRE_OPERATIONAL, heartbeat_marker, wait_s
    )
    elapsed_s = time.monotonic() - last_sync
    if entered_preop:
        print(
            f"PASS: automatic transition to Pre-operational observed after "
            f"{elapsed_s:.3f} s (0x1006={cycle_us} us)."
        )
    else:
        states = [state for _, state in heartbeat.records_since(heartbeat_marker)]
        print(
            f"FAIL: did not observe Pre-operational within {wait_s:.3f} s; "
            f"heartbeat states observed: {[hex(state) for state in states]}"
        )

    remaining_s = max(0.0, deadline - time.monotonic())
    emcy_ok = emcy.wait_for_message(emcy_marker, remaining_s)
    messages = emcy.messages_since(emcy_marker)
    if not emcy_ok:
        print("FAIL: no EMCY was received for the missing-SYNC timeout.")
    elif expected_emcy is None:
        print(
            f"INCOMPLETE: EMCY received (code 0x{messages[0][1]:04X}); exact code was not checked."
        )
        emcy_ok = False
    else:
        matching = [item for item in messages if item[1] == expected_emcy]
        if not matching:
            observed = [f"0x{code:04X}" for _, code, _ in messages]
            print(f"FAIL: expected EMCY 0x{expected_emcy:04X}; received {observed}.")
            emcy_ok = False
        else:
            emcy_delay_s = matching[0][0] - last_sync
            early_tolerance_s = min(
                EMCY_EARLY_TOLERANCE_MAX_S,
                max(EMCY_EARLY_TOLERANCE_MIN_S, cycle_s * EMCY_EARLY_TOLERANCE_RATIO),
            )
            if emcy_delay_s < cycle_s - early_tolerance_s:
                print(
                    f"FAIL: EMCY arrived {emcy_delay_s:.3f} s after the last SYNC, "
                    f"more than {early_tolerance_s * 1000:.0f} ms before the configured "
                    f"Communication Cycle of {cycle_s:.3f} s."
                )
                emcy_ok = False
            error_register = matching[0][2][2] if len(matching[0][2]) >= 3 else None
            required_bits = 0x11  # bit 0: generic error; bit 4: communication error
            reserved_bits = 0x46  # bits 1, 2, and 6 must remain zero
            if not emcy_ok:
                pass
            elif error_register is None:
                print("FAIL: matching EMCY payload has no Error Register byte.")
                emcy_ok = False
            elif (error_register & required_bits) != required_bits:
                print(
                    f"FAIL: EMCY 0x{expected_emcy:04X} Error Register 0x{error_register:02X}; "
                    "generic-error bit 0 and communication-error bit 4 are required."
                )
                emcy_ok = False
            elif error_register & reserved_bits:
                print(
                    f"FAIL: EMCY Error Register 0x{error_register:02X} sets reserved bits 1, 2, or 6."
                )
                emcy_ok = False
            else:
                print(
                    f"PASS: EMCY 0x{expected_emcy:04X} arrived {emcy_delay_s:.3f} s "
                    f"after the last SYNC (early timing tolerance "
                    f"{early_tolerance_s * 1000:.0f} ms); Error Register 0x{error_register:02X} "
                    "includes generic and communication errors."
                )

    return entered_preop and emcy_ok


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Verify that loss of master SYNC in NMT Operational emits EMCY and "
            "automatically returns the Application to Pre-operational"
        )
    )
    add_connection_arguments(parser)
    parser.add_argument(
        "--cycle-us",
        action="append",
        type=parse_cycle,
        dest="cycles_us",
        help="Communication Cycle Period values to test in microseconds; repeat per value",
    )
    parser.add_argument(
        "--expected-emcy-code",
        type=lambda value: int(value, 0),
        default=0x8000,
        help="EMCY code from requirement 3.5.3 (default: 0x8000 connection monitoring)",
    )
    args = parser.parse_args()
    cycles_us = args.cycles_us or list(DEFAULT_CYCLES_US)
    if args.expected_emcy_code is not None and not 0 <= args.expected_emcy_code <= 0xFFFF:
        parser.error("--expected-emcy-code must fit in 16 bits")
    network = None
    node = None
    original_cycle_us = None
    original_heartbeat_ms = None
    passed = True
    result_code = 1
    try:
        print(
            "WARNING: run only on an isolated CAN test bus; this test changes 0x1006/0x1017 "
            "and transmits SYNC frames."
        )
        network, node = connect_node(args, APPLICATION_EDS)
        version = node.sdo.upload(0x100A, 0x00).decode("utf-8", errors="replace").rstrip("\x00 ")
        print(f"Connected to node 0x{args.node_id:02X}: {version}")

        sync_cobid = read_u32(node, 0x1005)
        if sync_cobid & 0x80000000:
            raise RuntimeError("SYNC COB-ID 0x1005 is disabled on the DUT.")
        if sync_cobid & 0x40000000:
            raise RuntimeError("SYNC COB-ID 0x1005 is configured as a SYNC producer.")
        if sync_cobid & 0x3FFFF800:
            raise RuntimeError(
                f"SYNC COB-ID 0x{sync_cobid:08X} uses reserved/unsupported identifier bits."
            )
        sync_cob_id = sync_cobid & 0x7FF
        if sync_cob_id != 0x80:
            print(f"Using configured SYNC COB-ID 0x{sync_cob_id:03X}.")

        emcy_cobid = read_u32(node, 0x1014)
        if emcy_cobid & 0x80000000:
            raise RuntimeError("EMCY COB-ID 0x1014 is disabled on the DUT.")
        if emcy_cobid & 0x20000000:
            raise RuntimeError("Extended EMCY COB-IDs are not supported by this test script.")
        emcy_cob_id = emcy_cobid & 0x7FF
        heartbeat = TimedHeartbeatMonitor(network, args.node_id)
        emcy = EmcyMonitor(network, emcy_cob_id)

        original_cycle_us = read_u32(node, 0x1006)
        original_heartbeat_ms = set_heartbeat_period(node, TEST_HEARTBEAT_MS)
        print(
            f"Original 0x1006={original_cycle_us} us; temporarily setting 0x1017="
            f"{TEST_HEARTBEAT_MS} ms so the test can observe NMT state."
        )
        print("No cable is disconnected: the test controls SYNC frames on the live CAN bus.")

        for index, cycle_us in enumerate(cycles_us, start=1):
            passed = run_cycle_case(
                node,
                network,
                heartbeat,
                emcy,
                sync_cob_id,
                cycle_us,
                args.expected_emcy_code,
                index,
            ) and passed
        result_code = 0 if passed else 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        result_code = 130
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        result_code = 1
    finally:
        if network is not None and node is not None:
            try:
                # The specification permits recovery via a new NMT Operational command.
                node.nmt.send_command(NMT_OPERATIONAL)
                time.sleep(0.1)
            except Exception:
                pass
            if original_cycle_us is not None:
                try:
                    write_u32(node, 0x1006, original_cycle_us)
                    print(f"Restored 0x1006 to {original_cycle_us} us.")
                except Exception as exc:
                    print(f"WARNING: failed to restore 0x1006: {exc}", file=sys.stderr)
                    result_code = 1
            if original_heartbeat_ms is not None:
                try:
                    restore_heartbeat_period(node, original_heartbeat_ms)
                    print(f"Restored 0x1017 to {original_heartbeat_ms} ms.")
                except Exception as exc:
                    print(f"WARNING: failed to restore 0x1017: {exc}", file=sys.stderr)
                    result_code = 1
            try:
                network.disconnect()
            except Exception:
                pass
    return result_code


if __name__ == "__main__":
    raise SystemExit(main())
