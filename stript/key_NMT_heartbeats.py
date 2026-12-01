"""Test heartbeat periods in Bootloader first, then Application."""

import argparse
import time

from canopen_test_utils import (
    APPLICATION_EDS,
    BOOTLOADER_EDS,
    HEARTBEAT_INDEX,
    HeartbeatMonitor,
    add_connection_arguments,
    connect_node,
    read_u16,
    restore_heartbeat_period,
    set_heartbeat_period,
    write_u16,
)


DEFAULT_HEARTBEAT_PERIODS_MS = (100, 250, 500)
MIN_PERIOD_RATIO = 0.5
MAX_PERIOD_RATIO = 2.5
MODE_TIMEOUT_S = 30.0
RESET_SETTLE_S = 1.0
COMMAND_BOOTLOADER = 0
COMMAND_APPLICATION = 1


def read_firmware_mode(node):
    raw_version = node.sdo.upload(0x100A, 0x00)
    version = raw_version.decode("utf-8", errors="replace").rstrip("\x00 ")
    normalized = version.upper()
    if "BOOTLOADER" in normalized:
        return "bootloader", version
    if "APPLICATION" in normalized:
        return "application", version
    raise RuntimeError(f"Unrecognized firmware version in 0x100A: '{version}'")


def connect_until_mode(args, expected_mode):
    eds_path = APPLICATION_EDS if expected_mode == "application" else BOOTLOADER_EDS
    deadline = time.monotonic() + MODE_TIMEOUT_S
    last_error = None

    while time.monotonic() < deadline:
        network = None
        try:
            network, node = connect_node(args, eds_path=eds_path)
            actual_mode, version = read_firmware_mode(node)
            if actual_mode == expected_mode:
                return network, node
            last_error = f"device still reports {version}"
            network.disconnect()
        except Exception as exc:
            last_error = str(exc)
            if network is not None:
                try:
                    network.disconnect()
                except Exception:
                    pass
        time.sleep(0.25)

    raise TimeoutError(
        f"Timed out waiting for {expected_mode} after reset; last result: {last_error}"
    )


def switch_firmware(network, node, args, expected_mode):
    current_mode, _ = read_firmware_mode(node)
    if current_mode == expected_mode:
        return network, node

    command = COMMAND_BOOTLOADER if expected_mode == "bootloader" else COMMAND_APPLICATION
    old_timeout = node.sdo.RESPONSE_TIMEOUT
    old_retries = node.sdo.MAX_RETRIES
    node.sdo.RESPONSE_TIMEOUT = min(old_timeout, 0.5)
    node.sdo.MAX_RETRIES = 0
    try:
        # A reset may interrupt the SDO response; confirm the target mode on a new session.
        node.sdo[0x1F51][1].raw = command
    except Exception:
        pass
    finally:
        node.sdo.RESPONSE_TIMEOUT = old_timeout
        node.sdo.MAX_RETRIES = old_retries
        try:
            network.disconnect()
        except Exception:
            pass

    time.sleep(RESET_SETTLE_S)
    return connect_until_mode(args, expected_mode)


def test_heartbeat_producer(network, node, periods_ms):
    monitor = None
    original_period = None
    passed = True

    try:
        monitor = HeartbeatMonitor(network, node.id)
        original_period = read_u16(node, HEARTBEAT_INDEX)
        node.nmt.send_command(0x01)
        for heartbeat_ms in periods_ms:
            set_heartbeat_period(node, heartbeat_ms)

            marker = monitor.marker()
            if not monitor.wait_for_count(
                6, marker, max(5.0, heartbeat_ms / 1000 * 8)
            ):
                passed = False
                continue

            records = monitor.records_since(marker)[:6]
            intervals = [records[i + 1][0] - records[i][0] for i in range(5)]
            low = heartbeat_ms / 1000 * MIN_PERIOD_RATIO
            high = heartbeat_ms / 1000 * MAX_PERIOD_RATIO
            for interval in intervals:
                result = low <= interval <= high
                passed = passed and result

        write_u16(node, HEARTBEAT_INDEX, 0)
        if read_u16(node, HEARTBEAT_INDEX) != 0:
            raise RuntimeError("0x1017 read-back was not zero.")
        longest_period_s = max(periods_ms) / 1000
        time.sleep(max(0.5, longest_period_s * 2))
        marker = monitor.marker()
        silence_s = max(1.0, longest_period_s * 3)
        passed = monitor.wait_for_silence(marker, silence_s) and passed
    except Exception:
        passed = False
    finally:
        if original_period is not None:
            try:
                restore_heartbeat_period(node, original_period)
            except Exception:
                passed = False
    return passed


def main():
    parser = argparse.ArgumentParser(
        description="Test CANopen heartbeat production in Bootloader, then Application"
    )
    add_connection_arguments(parser)
    parser.add_argument(
        "--heartbeat-ms",
        type=int,
        action="append",
        help=(
            "heartbeat period to test in milliseconds; may be supplied more than once "
            f"(default: {', '.join(map(str, DEFAULT_HEARTBEAT_PERIODS_MS))})"
        ),
    )
    args = parser.parse_args()
    periods_ms = args.heartbeat_ms or DEFAULT_HEARTBEAT_PERIODS_MS
    if any(not 50 <= period_ms <= 5000 for period_ms in periods_ms):
        parser.error("each --heartbeat-ms value must be between 50 and 5000")

    network = None
    node = None
    bootloader_passed = False
    application_passed = False
    try:
        network, node = connect_node(args, eds_path=BOOTLOADER_EDS)
        read_firmware_mode(node)

        network, node = switch_firmware(network, node, args, "bootloader")
        bootloader_passed = test_heartbeat_producer(network, node, periods_ms)

        network, node = switch_firmware(network, node, args, "application")
        application_passed = test_heartbeat_producer(network, node, periods_ms)
    except KeyboardInterrupt:
        pass
    except Exception:
        pass
    finally:
        if network is not None and node is not None:
            try:
                network.disconnect()
            except Exception:
                pass

    overall_passed = bootloader_passed and application_passed
    print(f"Bootloader: {'PASS' if bootloader_passed else 'FAIL'}")
    print(f"Application: {'PASS' if application_passed else 'FAIL'}")
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
