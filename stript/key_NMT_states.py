"""Verify required CANopen NMT services in Bootloader and Application."""

import argparse
import time

from canopen_test_utils import (
    APPLICATION_EDS,
    BOOTLOADER_EDS,
    HeartbeatMonitor,
    add_connection_arguments,
    connect_node,
    restore_heartbeat_period,
    set_heartbeat_period,
)


TEST_HEARTBEAT_MS = 250
STATE_TIMEOUT_S = 3.0
NMT_PRE_OPERATIONAL = ("Pre-operational", 0x80, 0x7F, "CAN_RUN should blink.")
NMT_STOPPED = ("Stopped", 0x02, 0x04, "CAN_RUN should single-flash.")
NMT_OPERATIONAL = ("Operational", 0x01, 0x05, "CAN_RUN should stay on.")
NMT_RESET_NODE = 0x81
NMT_RESET_COMMUNICATION = 0x82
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
        # A reset may interrupt the SDO reply; verify the new mode on a fresh CAN session.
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


def verify_heartbeat_state(
    node, monitor, command, expected_state, case_name, timeout=STATE_TIMEOUT_S
):
    marker = monitor.marker()
    node.nmt.send_command(command)
    return monitor.wait_for_state(expected_state, marker, timeout)


def verify_reset_command(
    args, network, node, monitor, command, expected_firmware
):
    marker = monitor.marker()
    node.nmt.send_command(command)
    if not monitor.wait_for_state(0x00, marker, 10.0):
        return network, node, monitor, False

    try:
        network.disconnect()
    except Exception:
        pass

    # Reset Node can reboot the Application MCU. Recreate the CANopen session
    # after Boot-up instead of reusing its pre-reset SDO client/notifier.
    time.sleep(RESET_SETTLE_S)
    try:
        network, node = connect_until_mode(args, expected_firmware.lower())
        actual_mode, software_version = read_firmware_mode(node)
        if actual_mode != expected_firmware.lower():
            raise RuntimeError(
                f"Expected {expected_firmware} after reset, got '{software_version}'"
            )
        set_heartbeat_period(node, TEST_HEARTBEAT_MS)
    except Exception:
        return network, node, monitor, False

    monitor = HeartbeatMonitor(network, args.node_id)
    preop_marker = monitor.marker()
    if monitor.wait_for_state(0x7F, preop_marker, 5.0):
        return network, node, monitor, True
    return network, node, monitor, False


def run_nmt_state_tests(args, network, node, firmware):
    monitor = HeartbeatMonitor(network, node.id)
    original_heartbeat = set_heartbeat_period(node, TEST_HEARTBEAT_MS)
    passed = True

    try:
        # Normalize the initial state, then verify the reported Pre-operational state.
        result = verify_heartbeat_state(
            node,
            monitor,
            NMT_PRE_OPERATIONAL[1],
            NMT_PRE_OPERATIONAL[2],
            f"{firmware} / Enter Pre-operational",
        )
        passed = passed and result

        start_ok = verify_heartbeat_state(
            node,
            monitor,
            NMT_OPERATIONAL[1],
            NMT_OPERATIONAL[2],
            f"{firmware} / Start remote node",
        )
        passed = passed and start_ok

        stop_ok = verify_heartbeat_state(
            node,
            monitor,
            NMT_STOPPED[1],
            NMT_STOPPED[2],
            f"{firmware} / Stop remote node",
        )
        passed = passed and stop_ok

        # Verify Start from Stopped, then explicitly transition OPERATIONAL -> PRE-OP.
        start_from_stopped = verify_heartbeat_state(
            node,
            monitor,
            NMT_OPERATIONAL[1],
            NMT_OPERATIONAL[2],
            f"{firmware} / Start from Stopped",
        )
        enter_preop_from_operational = verify_heartbeat_state(
            node,
            monitor,
            NMT_PRE_OPERATIONAL[1],
            NMT_PRE_OPERATIONAL[2],
            f"{firmware} / Enter Pre-operational from Operational",
        )
        passed = passed and start_from_stopped and enter_preop_from_operational

        network, node, monitor, reset_node_ok = verify_reset_command(
            args,
            network,
            node,
            monitor,
            NMT_RESET_NODE,
            firmware,
        )
        passed = passed and reset_node_ok

        network, node, monitor, reset_communication_ok = verify_reset_command(
            args,
            network,
            node,
            monitor,
            NMT_RESET_COMMUNICATION,
            firmware,
        )
        passed = passed and reset_communication_ok
    finally:
        try:
            restore_heartbeat_period(node, original_heartbeat)
        except Exception:
            passed = False

    return network, node, passed


def run_nmt_state_tests_safely(args, network, node, firmware):
    try:
        return run_nmt_state_tests(args, network, node, firmware)
    except Exception:
        return network, node, False


def main():
    parser = argparse.ArgumentParser(
        description="Test required NMT services in Bootloader, then Application"
    )
    add_connection_arguments(parser)
    args = parser.parse_args()

    network = None
    node = None
    bootloader_passed = False
    application_passed = False
    try:
        network, node = connect_node(args, eds_path=BOOTLOADER_EDS)
        read_firmware_mode(node)

        network, node = switch_firmware(network, node, args, "bootloader")
        network, node, bootloader_passed = run_nmt_state_tests_safely(
            args, network, node, "Bootloader"
        )

        network, node = switch_firmware(network, node, args, "application")
        network, node, application_passed = run_nmt_state_tests_safely(
            args, network, node, "Application"
        )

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

    passed = bootloader_passed and application_passed
    print(f"Bootloader NMT services: {'PASS' if bootloader_passed else 'FAIL'}")
    print(f"Application NMT services: {'PASS' if application_passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
