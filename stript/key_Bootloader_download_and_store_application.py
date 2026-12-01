"""Select and verify CANopen application download and mode-switch workflows."""

import argparse
import logging
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import canopen
import serial
from canopen.sdo.exceptions import SdoAbortedError

LOGGER = logging.getLogger("canopen_update")
APP_MARKER = "APPLICATION"
BOOT_MARKER = "BOOTLOADER"
EXPECTED_APP_VERSION = "0.1.2"
EXPECTED_BOOT_VERSION = "2.0.0"
NODE_ID = 0x34
CAN_CHANNEL = 0
CAN_BITRATE = 500000
SDO_TIMEOUT_S = 1.0
MODE_TIMEOUT_S = 30.0
RESET_SETTLE_S = 1.0
READ_CHUNK_SIZE = 256
APP_CRC_EMCY_CODE = 0x6202
BAD_CRC_SDO_ABORT_CODE = 0x08000000
COMMAND_BOOTLOADER = 0
COMMAND_APPLICATION = 1
UART_BAUDRATE = 115200
UART_CRC_DIAGNOSTIC_RE = re.compile(
    r"(?:invalid|wrong|incorrect|mismatch|error).{0,32}(?:crc|checksum)"
    r"|(?:crc|checksum).{0,32}(?:invalid|wrong|incorrect|mismatch|error)",
    re.IGNORECASE | re.DOTALL,
)
UART_APP_STARTED_RE = re.compile(r"\bApplication started\b", re.IGNORECASE)
CRC_TEST_TIMEOUT_S = 3.0
UART_APP_START_TIMEOUT_S = 10.0
WORKFLOWS = {
    "1": "Block download",
    "2": "Segmented download",
    "3": "CRC App download/rejection test",
    "4": "App/Boot switching",
}

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
ARTIFACT_PATH = REPO_ROOT / "build" / "application" / "application.bin"
BOOTLOADER_EDS_PATH = REPO_ROOT / "src" / "bootloader" / "obj_dic" / "bootloader.eds"


class RunnerOnlyFilter(logging.Filter):
    """Hide CANopen/IXXAT setup chatter; retain acceptance results."""

    def filter(self, record):
        return record.name == LOGGER.name or record.name.startswith(LOGGER.name + ".")


def setup_logging():
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RunnerOnlyFilter())
    logging.basicConfig(
        level=logging.CRITICAL + 1,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[handler],
        force=True,
    )


class UartCapture:
    """Capture bootloader debug output from its 115200-baud serial console."""

    def __init__(self, port, baudrate=UART_BAUDRATE):
        self.serial_port = serial.Serial(port, baudrate=baudrate, timeout=0.1)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._data = bytearray()
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def _read_loop(self):
        while not self._stop.is_set():
            chunk = self.serial_port.read(max(1, self.serial_port.in_waiting))
            if chunk:
                with self._lock:
                    self._data.extend(chunk)
                    if len(self._data) > 65536:
                        del self._data[:-65536]

    def clear(self):
        with self._lock:
            self._data.clear()
        self.serial_port.reset_input_buffer()

    def text(self):
        with self._lock:
            return self._data.decode("utf-8", errors="replace")

    def wait_for_pattern(self, pattern, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = self.text()
            if pattern.search(text):
                return True, text
            time.sleep(0.05)
        text = self.text()
        return bool(pattern.search(text)), text

    def wait_for_crc_diagnostic(self, timeout=CRC_TEST_TIMEOUT_S):
        return self.wait_for_pattern(UART_CRC_DIAGNOSTIC_RE, timeout)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=0.5)
        self.serial_port.close()


def detect_uart_port():
    """Return a unique likely USB-UART port, or None when selection is ambiguous."""
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    likely = []
    for port in ports:
        description = f"{port.description or ''} {port.manufacturer or ''} {port.hwid or ''}".lower()
        if any(token in description for token in ("usb serial", "usb-serial", "uart", "cp210", "ch340", "ftdi")):
            likely.append(port.device)
    candidates = likely if likely else [port.device for port in ports]
    return candidates[0] if len(candidates) == 1 else None


def read_version(node):
    raw = node.sdo.upload(0x100A, 0x00)
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace").rstrip("\x00 ")
    return str(raw).rstrip("\x00 ")


def classify_mode(version):
    normalized = version.upper()
    if APP_MARKER in normalized:
        return "Application"
    if BOOT_MARKER in normalized:
        return "Bootloader"
    return None


def verify_version(version, expected_mode):
    normalized = version.upper()
    if expected_mode == "Bootloader":
        valid = BOOT_MARKER in normalized and EXPECTED_BOOT_VERSION in version
        expected = f"{EXPECTED_BOOT_VERSION} Bootloader"
    else:
        valid = APP_MARKER in normalized and EXPECTED_APP_VERSION in version
        expected = f"Application {EXPECTED_APP_VERSION}"

    if not valid:
        raise RuntimeError(f"Expected {expected}, got '{version}'")
    return version


def open_can_session(start_operational=False):
    network = canopen.Network()
    node = canopen.RemoteNode(NODE_ID, str(BOOTLOADER_EDS_PATH))
    network.add_node(node)
    network.connect(bustype="ixxat", channel=CAN_CHANNEL, bitrate=CAN_BITRATE)
    node.sdo.RESPONSE_TIMEOUT = SDO_TIMEOUT_S
    node.sdo.MAX_RETRIES = 2
    if start_operational:
        node.nmt.send_command(0x01)
    return network, node


def wait_for_mode(node, expected_mode):
    deadline = time.monotonic() + MODE_TIMEOUT_S
    last_version = ""
    last_error = None

    while time.monotonic() < deadline:
        try:
            last_version = read_version(node)
            if classify_mode(last_version) == expected_mode:
                return verify_version(last_version, expected_mode)
        except Exception as exc:
            last_error = exc
        time.sleep(0.25)

    detail = f"; last 0x100A='{last_version}'" if last_version else ""
    if last_error:
        detail += f"; last SDO error: {last_error}"
    raise TimeoutError(f"Timed out waiting for {expected_mode}{detail}")


def wait_for_initial_mode(node):
    deadline = time.monotonic() + MODE_TIMEOUT_S
    last_version = ""
    last_error = None

    while time.monotonic() < deadline:
        try:
            last_version = read_version(node)
            mode = classify_mode(last_version)
            if mode:
                return mode, verify_version(last_version, mode)
        except Exception as exc:
            last_error = exc
        time.sleep(0.25)

    detail = f"; last 0x100A='{last_version}'" if last_version else ""
    if last_error:
        detail += f"; last SDO error: {last_error}"
    raise TimeoutError(f"No Application/Bootloader response{detail}")


def switch_mode(network, node, command, expected_mode):
    old_timeout = node.sdo.RESPONSE_TIMEOUT
    old_retries = node.sdo.MAX_RETRIES
    node.sdo.RESPONSE_TIMEOUT = min(old_timeout, 0.5)
    node.sdo.MAX_RETRIES = 0
    try:
        node.sdo[0x1F51][1].raw = command
    except Exception:
        # Reset may interrupt the SDO reply; verify the new mode on a fresh session.
        pass
    finally:
        node.sdo.RESPONSE_TIMEOUT = old_timeout
        node.sdo.MAX_RETRIES = old_retries

    try:
        network.disconnect()
    except Exception:
        pass

    time.sleep(RESET_SETTLE_S)
    network, node = open_can_session()
    version = wait_for_mode(node, expected_mode)
    return network, node, version


def ensure_bootloader(network, node):
    current_version = read_version(node)
    current_mode = classify_mode(current_version)

    if current_mode == "Bootloader":
        verify_version(current_version, "Bootloader")
        return network, node
    if current_mode != "Application":
        raise RuntimeError(f"Unknown firmware mode: '{current_version}'")

    network, node, version = switch_mode(
        network,
        node,
        COMMAND_BOOTLOADER,
        "Bootloader",
    )
    LOGGER.info("APP -> BOOT | %s", version)
    return network, node


def transfer_image(node, transfer_mode, file_size, image_path=ARTIFACT_PATH):
    block_transfer = transfer_mode == "block"
    with Path(image_path).open("rb") as image:
        with node.sdo[0x1F50][1].open(
            "wb",
            size=file_size,
            block_transfer=block_transfer,
        ) as domain:
            while True:
                chunk = image.read(READ_CHUNK_SIZE)
                if not chunk:
                    break
                domain.write(chunk)


def launch_and_verify(network, node, transfer_mode, uart_capture=None):
    if uart_capture is not None:
        uart_capture.clear()

    network, node, version = switch_mode(
        network,
        node,
        COMMAND_APPLICATION,
        "Application",
    )
    if uart_capture is not None:
        uart_started, uart_text = uart_capture.wait_for_pattern(
            UART_APP_STARTED_RE,
            UART_APP_START_TIMEOUT_S,
        )
        if not uart_started:
            excerpt = " ".join(uart_text.split())[-240:] or "<no UART output captured>"
            raise RuntimeError(f"Application start was not confirmed on Debug UART: {excerpt}")

    LOGGER.info("BOOT -> APP | %s", version)
    if transfer_mode == "mode switch":
        LOGGER.info("Application mode verified | %s", version)
    else:
        LOGGER.info("%s upgrade complete | %s", transfer_mode.title(), version)
    return network, node


def run_mode_switching(network, node, current_mode):
    """Verify both App -> Bootloader and Bootloader -> App transitions."""
    if current_mode == "Bootloader":
        network, node = launch_and_verify(network, node, "mode switch")

    network, node = ensure_bootloader(network, node)
    network, node = launch_and_verify(network, node, "mode switch")
    return network, node


def create_bad_crc_image():
    """Create a temporary copy with only the stored CRC word corrupted."""
    image = bytearray(ARTIFACT_PATH.read_bytes())
    if len(image) < 0x20:
        raise ValueError("Application image is too small to contain its size field")

    image_length = int.from_bytes(image[0x1C:0x20], byteorder="little")
    crc_offset = image_length
    if image_length == 0 or crc_offset + 4 > len(image):
        raise ValueError(
            f"Invalid application image length {image_length}; file size is {len(image)}"
        )

    image[crc_offset] ^= 0x01
    with tempfile.NamedTemporaryFile(
        mode="wb", suffix="_bad_crc.bin", delete=False, dir=ARTIFACT_PATH.parent
    ) as temp_image:
        temp_image.write(image)
        return Path(temp_image.name)


def wait_for_crc_emcy(events, timeout=CRC_TEST_TIMEOUT_S):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            emcy = events.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            break
        if emcy.code == APP_CRC_EMCY_CODE:
            return emcy
    return None


def reconnect_and_ensure_bootloader(network, node):
    try:
        mode = classify_mode(read_version(node))
    except Exception:
        try:
            network.disconnect()
        except Exception:
            pass
        time.sleep(RESET_SETTLE_S)
        network, node = open_can_session(start_operational=True)
        mode, _ = wait_for_initial_mode(node)

    if mode == "Application":
        network, node = ensure_bootloader(network, node)
    elif mode != "Bootloader":
        raise RuntimeError("Cannot restore application: device mode is unknown")
    return network, node


def verify_bad_application_crc(network, node, uart_capture, results):
    """Verify CRC rejection over SDO/EMCY/UART, then restore the valid image."""
    LOGGER.info("Step 2: Upload invalid-CRC image and verify rejection")
    network, node = ensure_bootloader(network, node)
    emcy_events = queue.Queue()
    node.emcy.add_callback(emcy_events.put)
    bad_image_path = create_bad_crc_image()
    bad_image_installed = False
    failures = []

    try:
        if uart_capture is not None:
            uart_capture.clear()
        bad_image_installed = True
        transfer_image(node, "block", bad_image_path.stat().st_size, bad_image_path)
        LOGGER.info("Invalid-CRC image upload complete")

        try:
            node.sdo[0x1F51][1].raw = COMMAND_APPLICATION
        except SdoAbortedError as exc:
            if exc.code == BAD_CRC_SDO_ABORT_CODE:
                results["crc_rejected"] = True
                LOGGER.info("Application start rejected | SDO abort 0x%08X", exc.code)
            else:
                failures.append(f"Unexpected SDO abort 0x{exc.code:08X}")
        else:
            failures.append("Bootloader accepted the start request for the invalid-CRC application")

        emcy = wait_for_crc_emcy(emcy_events)
        if emcy is None:
            failures.append(f"Application CRC EMCY 0x{APP_CRC_EMCY_CODE:04X} was not received")
        else:
            results["crc_emcy"] = True
            LOGGER.info("EMCY received | code 0x%04X, register 0x%02X", emcy.code, emcy.register)

        time.sleep(0.5)
        current_version = read_version(node)
        if classify_mode(current_version) == "Bootloader":
            results["crc_app_rejected"] = True
            LOGGER.info("Invalid application did not start | Bootloader remains active | %s", current_version)
        else:
            failures.append(f"Invalid application may have started; 0x100A='{current_version}'")

        if uart_capture is None:
            failures.append("Debug UART was not captured; specify --uart-port COMx")
        else:
            has_uart_diagnostic, uart_text = uart_capture.wait_for_crc_diagnostic()
            if has_uart_diagnostic:
                results["crc_uart"] = True
                LOGGER.info("CRC diagnostic found on Debug UART")
            else:
                uart_lines = [line.strip() for line in uart_text.splitlines() if line.strip()]
                if uart_lines:
                    LOGGER.info("Debug UART output during CRC test:")
                    for line in uart_lines[-20:]:
                        LOGGER.info("  UART | %s", line)
                excerpt = " ".join(uart_text.split())[-240:] or "<no UART output captured>"
                failures.append(f"No CRC-specific Debug UART diagnostic captured; UART tail: {excerpt}")
    except Exception as exc:
        failures.append(str(exc))
    finally:
        try:
            if bad_image_installed:
                LOGGER.info("Step 3: Restore the valid application image")
                network, node = reconnect_and_ensure_bootloader(network, node)
                LOGGER.info("Bootloader ready | %s", read_version(node))
                transfer_image(node, "segmented", ARTIFACT_PATH.stat().st_size)
                network, node = launch_and_verify(
                    network, node, "segmented", uart_capture=uart_capture
                )
                results["restored"] = True
        except Exception as exc:
            failures.append(f"Could not restore the valid Application: {exc}")
        try:
            bad_image_path.unlink(missing_ok=True)
        except OSError:
            pass

    if failures:
        raise RuntimeError("CRC rejection test failed: " + "; ".join(failures))
    return network, node


def verify_eeprom_assert_error(network, node, uart_capture, results, error_image, recovery_image):
    """Install the EEPROM-error Application, trigger 0x1010:01, then restore the normal image."""
    failures = []
    error_image_attempted = False
    LOGGER.warning(
        "EEPROM test replaces the stored Application temporarily; the normal recovery image "
        "will be uploaded afterward."
    )

    try:
        network, node = ensure_bootloader(network, node)
        if uart_capture is not None:
            uart_capture.clear()

        # Set before transfer: a failed/partial transfer still requires recovery.
        error_image_attempted = True
        transfer_image(node, "segmented", error_image.stat().st_size, error_image)
        LOGGER.info("EEPROM-error Application upload complete")

        network, node, version = switch_mode(
            network,
            node,
            COMMAND_APPLICATION,
            "Application",
        )
        LOGGER.info("EEPROM-error Application active | %s", version)

        if uart_capture is None:
            failures.append("Debug UART capture is required for the EEPROM assertion test")
        else:
            uart_capture.clear()

        try:
            node.sdo.download(EEPROM_SAVE_INDEX, EEPROM_SAVE_SUBINDEX, b"save")
        except SdoAbortedError as exc:
            if exc.code == EEPROM_WRITE_ABORT_CODE:
                results["eeprom_sdo"] = True
                LOGGER.info("EEPROM save rejected | SDO abort 0x%08X", exc.code)
            else:
                failures.append(
                    f"Expected EEPROM SDO abort 0x{EEPROM_WRITE_ABORT_CODE:08X}, "
                    f"got 0x{exc.code:08X}"
                )
        except Exception as exc:
            failures.append(f"EEPROM save did not return the expected SDO abort: {exc}")
        else:
            failures.append("EEPROM save unexpectedly succeeded; no fault was reported by SDO")

        if uart_capture is not None:
            has_diagnostic, uart_text = uart_capture.wait_for_pattern(
                UART_EEPROM_DIAGNOSTIC_RE,
                EEPROM_TEST_TIMEOUT_S,
            )
            uart_lines = [line.strip() for line in uart_text.splitlines() if line.strip()]
            if uart_lines:
                LOGGER.info("Debug UART output during EEPROM test:")
                for line in uart_lines[-30:]:
                    LOGGER.info("  UART | %s", line)
            if has_diagnostic:
                results["eeprom_uart"] = True
                LOGGER.info("EEPROM/assert diagnostic found on Debug UART")
            else:
                excerpt = " ".join(uart_text.split())[-300:] or "<no UART output captured>"
                failures.append(f"No EEPROM/assert diagnostic on Debug UART: {excerpt}")
    except Exception as exc:
        failures.append(str(exc))
    finally:
        if error_image_attempted:
            try:
                LOGGER.info("Restoring normal Application image")
                network, node = reconnect_and_ensure_bootloader(network, node)
                transfer_image(
                    node,
                    "segmented",
                    recovery_image.stat().st_size,
                    recovery_image,
                )
                network, node = launch_and_verify(
                    network,
                    node,
                    "segmented",
                    uart_capture=uart_capture,
                )
                results["restored"] = True
                LOGGER.info("Normal Application image restored")
            except Exception as exc:
                failures.append(f"Could not restore the normal Application image: {exc}")

    if failures:
        raise RuntimeError("EEPROM assertion test failed: " + "; ".join(failures))
    return network, node


def select_workflow(requested_choice):
    if requested_choice is not None:
        return requested_choice

    print("\nSelect workflow:")
    for number, name in WORKFLOWS.items():
        print(f"  {number}. {name}")
    choice = input("Enter choice [1-4]: ").strip()
    if choice not in WORKFLOWS:
        raise ValueError("Invalid selection; enter 1, 2, 3, or 4.")
    return choice


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="Run a selected CANopen application workflow")
    parser.add_argument(
        "--choice",
        choices=tuple(WORKFLOWS),
        help="workflow number; omit to show the interactive menu",
    )
    parser.add_argument(
        "--uart-port",
        help="Bootloader Debug UART COM port (115200 baud); auto-detected if unique",
    )
    args = parser.parse_args()

    try:
        choice = select_workflow(args.choice)
    except (EOFError, ValueError) as exc:
        LOGGER.error("[FAIL] %s", exc)
        print("Workflow selection: FAIL")
        return 1

    LOGGER.info("Selected workflow: %s", WORKFLOWS[choice])
    if not BOOTLOADER_EDS_PATH.is_file():
        LOGGER.error("[FAIL] Bootloader EDS not found: %s", BOOTLOADER_EDS_PATH)
        print(f"{WORKFLOWS[choice]}: FAIL")
        return 1

    if choice in {"1", "2", "3"}:
        if not ARTIFACT_PATH.is_file():
            LOGGER.error("[FAIL] Application binary not found: %s", ARTIFACT_PATH)
            print(f"{WORKFLOWS[choice]}: FAIL")
            return 1
        image_size = ARTIFACT_PATH.stat().st_size
        if image_size <= 0:
            LOGGER.error("[FAIL] Application binary is empty")
            print(f"{WORKFLOWS[choice]}: FAIL")
            return 1

    network = None
    uart_capture = None
    success = False
    results = {
        "crc_rejected": False,
        "crc_emcy": False,
        "crc_app_rejected": False,
        "crc_uart": False,
        "restored": False,
    }
    try:
        if choice in {"1", "2", "3"}:
            uart_port = args.uart_port or detect_uart_port()
            if not uart_port:
                raise RuntimeError("No unique Debug UART detected; specify --uart-port COMx")
            uart_capture = UartCapture(uart_port)
            if choice == "3":
                LOGGER.warning(
                    "CRC test temporarily overwrites the stored Application; a valid image restore is attempted afterward"
                )

        network, node = open_can_session(start_operational=True)
        initial_mode, initial_version = wait_for_initial_mode(node)
        LOGGER.info("Initial mode | %s | %s", initial_mode, initial_version)

        if choice in {"1", "2"}:
            transfer_mode = "block" if choice == "1" else "segmented"
            LOGGER.info("Starting valid %s application download", transfer_mode)
            network, node = ensure_bootloader(network, node)
            transfer_image(node, transfer_mode, image_size)
            network, node = launch_and_verify(
                network, node, transfer_mode, uart_capture=uart_capture
            )
        elif choice == "3":
            network, node = verify_bad_application_crc(network, node, uart_capture, results)
        else:
            network, node = run_mode_switching(network, node, initial_mode)

        success = True
    except KeyboardInterrupt:
        LOGGER.error("[FAIL] Interrupted by user")
    except Exception as exc:
        LOGGER.error("[FAIL] %s", exc)
    finally:
        if uart_capture is not None:
            uart_capture.close()
        if network is not None:
            try:
                network.disconnect()
            except Exception:
                pass

    print(f"{WORKFLOWS[choice]}: {'PASS' if success else 'FAIL'}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
