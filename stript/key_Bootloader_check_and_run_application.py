"""Verify Bootloader startup behavior for missing, corrupt, and valid applications.

This is distinct from the online SDO CRC-negative test: each case writes an
image state, prompts for a physical restart, then verifies the startup decision.
"""

import argparse
import queue
import re
import tempfile
import time
from pathlib import Path

import key_Bootloader_download_and_store_application as update_test


LOGGER = update_test.LOGGER
NO_APPLICATION_EMCY_CODE = 0x6201
APPLICATION_CRC_EMCY_CODE = 0x6202
APPLICATION_ERROR_CODES = {NO_APPLICATION_EMCY_CODE, APPLICATION_CRC_EMCY_CODE}
NO_APPLICATION_UART_RE = re.compile(r"no application.{0,64}flash", re.IGNORECASE | re.DOTALL)
APPLICATION_CRC_UART_RE = re.compile(
    r"application.{0,32}crc.{0,32}(?:error|mismatch)|"
    r"(?:error|mismatch).{0,32}application.{0,32}crc",
    re.IGNORECASE | re.DOTALL,
)
STARTUP_SETTLE_S = 2.5
EMCY_TIMEOUT_S = 5.0
IMAGE_SIZE_OFFSET = 0x1C
CASE_OPTIONS = {
    "1": "No application",
    "2": "Corrupted application",
    "3": "Good application",
}


def create_no_application_image():
    """Make an erased header that the startup test must classify as no app."""
    image_size = IMAGE_SIZE_OFFSET + 4
    with tempfile.NamedTemporaryFile(
        mode="wb", suffix="_no_application.bin", delete=False,
        dir=update_test.ARTIFACT_PATH.parent,
    ) as image_file:
        image_file.write(b"\xFF" * image_size)
        return Path(image_file.name)


def drain_events(events):
    while True:
        try:
            events.get_nowait()
        except queue.Empty:
            return


def wait_for_stable_startup_mode(node, stable_time=STARTUP_SETTLE_S):
    """Wait until either Application or Bootloader remains responsive."""
    deadline = time.monotonic() + update_test.MODE_TIMEOUT_S
    candidate_mode = None
    candidate_since = None
    last_version = ""
    last_error = None

    while time.monotonic() < deadline:
        try:
            last_version = update_test.read_version(node)
            mode = update_test.classify_mode(last_version)
            if mode:
                if mode != candidate_mode:
                    candidate_mode = mode
                    candidate_since = time.monotonic()
                elif time.monotonic() - candidate_since >= stable_time:
                    return mode, last_version
        except Exception as exc:
            last_error = exc
            candidate_mode = None
            candidate_since = None
        time.sleep(0.25)

    detail = f"; last 0x100A='{last_version}'" if last_version else ""
    if last_error:
        detail += f"; last SDO error: {last_error}"
    raise TimeoutError(f"No stable Application/Bootloader response{detail}")


def collect_application_emcys(events, timeout):
    deadline = time.monotonic() + timeout
    received = []
    while time.monotonic() < deadline:
        try:
            emcy = events.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            break
        if emcy.code in APPLICATION_ERROR_CODES:
            received.append(emcy)
    return received


def wait_for_uart_match(uart_capture, pattern, timeout=EMCY_TIMEOUT_S):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        text = uart_capture.text()
        if pattern.search(text):
            return True, text
        time.sleep(0.05)
    text = uart_capture.text()
    return bool(pattern.search(text)), text


def wait_for_restart(case_name):
    input(f"[{case_name}] Power-cycle the device now, then press Enter to verify startup: ")


def register_emcy_listener(node, emcy_events, registered_nodes):
    if not any(registered_node is node for registered_node in registered_nodes):
        node.emcy.add_callback(emcy_events.put)
        registered_nodes.append(node)


def run_startup_case(network, node, uart_capture, emcy_events, registered_nodes, case):
    name = case["name"]
    image_path = case["image"]
    expected_mode = case["mode"]
    expected_emcy = case["emcy"]
    uart_pattern = case["uart_pattern"]

    network, node = update_test.ensure_bootloader(network, node)
    register_emcy_listener(node, emcy_events, registered_nodes)
    drain_events(emcy_events)
    uart_capture.clear()
    update_test.transfer_image(
        node, "block", image_path.stat().st_size, image_path
    )
    wait_for_restart(name)
    uart_ok, uart_text = wait_for_uart_match(
        uart_capture, uart_pattern, timeout=update_test.MODE_TIMEOUT_S
    )

    actual_mode, _ = wait_for_stable_startup_mode(node)
    emcys = collect_application_emcys(
        emcy_events,
        EMCY_TIMEOUT_S if expected_emcy is not None else 1.0,
    )
    received_codes = [emcy.code for emcy in emcys]

    passed = actual_mode == expected_mode
    if not passed:
        LOGGER.error("[FAIL] %s: expected %s, got %s", name, expected_mode, actual_mode)

    if expected_emcy is None:
        if received_codes:
            passed = False
            LOGGER.error("[FAIL] Unexpected application EMCY codes: %s", received_codes)
    else:
        if expected_emcy not in received_codes:
            passed = False
            LOGGER.error("[FAIL] Expected EMCY 0x%04X; received %s", expected_emcy, received_codes)

    if not uart_ok:
        passed = False
        excerpt = " ".join(uart_text.split())[-300:] or "<no UART output captured>"
        LOGGER.error("[FAIL] Required UART diagnostic not found; tail: %s", excerpt)

    matching_emcys = [emcy for emcy in emcys if expected_emcy == emcy.code]
    if matching_emcys:
        for emcy in matching_emcys:
            print(f"[EMCY] code=0x{emcy.code:04X} register=0x{emcy.register:02X}")
    elif expected_emcy is not None:
        print(f"[EMCY] expected 0x{expected_emcy:04X}; not captured")

    uart_lines = [line.strip() for line in uart_text.splitlines() if uart_pattern.search(line)]
    if uart_lines:
        for line in uart_lines[-5:]:
            print(f"[UART] {line}")
    else:
        excerpt = " ".join(uart_text.split())[-300:] or "<no UART output captured>"
        print(f"[UART] {excerpt}")
    return network, node, passed, actual_mode


def restore_valid_image(network, node, valid_startup_passed):
    """Leave a known-valid app in flash if the valid startup test did not pass."""
    if valid_startup_passed:
        return network, node

    try:
        mode = update_test.classify_mode(update_test.read_version(node))
    except Exception:
        try:
            network.disconnect()
        except Exception:
            pass
        time.sleep(update_test.RESET_SETTLE_S)
        network, node = update_test.open_can_session(start_operational=True)
        mode, _ = update_test.wait_for_initial_mode(node)

    if mode == "Application":
        network, node = update_test.ensure_bootloader(network, node)
    elif mode != "Bootloader":
        raise RuntimeError("Cannot restore valid image: device mode is unknown")

    update_test.transfer_image(
        node,
        "block",
        update_test.ARTIFACT_PATH.stat().st_size,
        update_test.ARTIFACT_PATH,
    )
    return network, node


def select_case(requested_choice):
    if requested_choice is not None:
        return requested_choice

    print("\nSelect startup test:")
    for number, name in CASE_OPTIONS.items():
        print(f"  {number}. {name}")
    choice = input("Enter choice [1-3]: ").strip()
    if choice not in CASE_OPTIONS:
        raise ValueError("Invalid selection; enter 1, 2, or 3.")
    return choice


def create_startup_case(choice):
    if choice == "1":
        return {
            "name": "No application in flash",
            "image": create_no_application_image(),
            "mode": "Bootloader",
            "emcy": NO_APPLICATION_EMCY_CODE,
            "uart_pattern": NO_APPLICATION_UART_RE,
        }
    if choice == "2":
        return {
            "name": "Corrupted application CRC",
            "image": update_test.create_bad_crc_image(),
            "mode": "Bootloader",
            "emcy": APPLICATION_CRC_EMCY_CODE,
            "uart_pattern": APPLICATION_CRC_UART_RE,
        }
    return {
        "name": "Valid application auto-start",
        "image": update_test.ARTIFACT_PATH,
        "mode": "Application",
        "emcy": None,
        "uart_pattern": update_test.UART_APP_STARTED_RE,
    }


def main():
    update_test.setup_logging()
    parser = argparse.ArgumentParser(
        description="Run one selected Bootloader Application startup test"
    )
    parser.add_argument(
        "--choice",
        choices=tuple(CASE_OPTIONS),
        help="test number; omit to show the interactive menu",
    )
    parser.add_argument(
        "--uart-port",
        help="Bootloader Debug UART COM port at 115200 baud; auto-detected if unique",
    )
    args = parser.parse_args()

    try:
        choice = select_case(args.choice)
    except (EOFError, ValueError) as exc:
        LOGGER.error("Invalid test selection: %s", exc)
        return 1

    if not update_test.ARTIFACT_PATH.is_file():
        LOGGER.error("Valid Application image not found: %s", update_test.ARTIFACT_PATH)
        return 1
    if update_test.ARTIFACT_PATH.stat().st_size <= 0:
        LOGGER.error("Valid Application image is empty")
        return 1
    if not update_test.BOOTLOADER_EDS_PATH.is_file():
        LOGGER.error("Bootloader EDS not found: %s", update_test.BOOTLOADER_EDS_PATH)
        return 1

    uart_capture = None
    network = None
    node = None
    emcy_events = queue.Queue()
    registered_nodes = []
    case = None
    case_passed = False
    valid_startup_passed = False
    restoration_succeeded = False
    try:
        uart_port = args.uart_port or update_test.detect_uart_port()
        if not uart_port:
            raise RuntimeError("No unique Debug UART detected; specify --uart-port COMx")
        uart_capture = update_test.UartCapture(uart_port)

        case = create_startup_case(choice)
        network, node = update_test.open_can_session(start_operational=True)
        update_test.wait_for_initial_mode(node)
        network, node, case_passed, actual_mode = run_startup_case(
            network, node, uart_capture, emcy_events, registered_nodes, case
        )
        valid_startup_passed = case_passed and actual_mode == "Application"

    except KeyboardInterrupt:
        LOGGER.error("Interrupted by user")
    except Exception as exc:
        LOGGER.error("Startup test failed: %s", exc)
    finally:
        if network is not None and node is not None:
            try:
                network, node = restore_valid_image(network, node, valid_startup_passed)
                restoration_succeeded = True
            except Exception as exc:
                LOGGER.error("Could not restore a valid Application image: %s", exc)
        if uart_capture is not None:
            uart_capture.close()
        if network is not None:
            try:
                network.disconnect()
            except Exception:
                pass
        if case is not None and case["image"] != update_test.ARTIFACT_PATH:
            case["image"].unlink(missing_ok=True)

    overall_pass = case_passed and restoration_succeeded
    if not overall_pass:
        LOGGER.error("[FAIL] %s | valid-image restoration: %s", CASE_OPTIONS[choice],
                     "OK" if restoration_succeeded else "FAILED")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
