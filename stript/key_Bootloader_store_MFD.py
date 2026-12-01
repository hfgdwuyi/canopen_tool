"""Run the four CANopen access and EEPROM error-reporting checks."""

import io
import logging
import re
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import canopen
import serial
from canopen.sdo.exceptions import SdoAbortedError

from canopen_test_utils import (
	BOOTLOADER_EDS,
	DEFAULT_BITRATE,
	DEFAULT_CHANNEL,
	DEFAULT_NODE_ID,
)


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
DEFAULT_ERROR_IMAGE = REPO_ROOT / "build" / "application" / "application_error_eeprom.bin"
DEFAULT_RESTORE_IMAGE = REPO_ROOT / "build" / "application" / "application.bin"

BOOTLOADER_MARKER = b"Bootloader"
APPLICATION_MARKER = b"Application"
PROGRAM_CONTROL = (0x1F51, 0x01)
APPLICATION_DOWNLOAD = (0x1F50, 0x01)
STORE_ASSET = (0x1010, 0x01)
EXPECTED_EEPROM_ABORT = 0x06060000
WRITE_ACCESS_ABORT = 0x06010002
UART_DIAGNOSTIC_RE = re.compile(
	r"EEPROM\s+write\s+failed|EEPROM.*(?:fail|error)|assert|hardware.?fault|"
	r"I2C.*(?:fail|error)|storage.*(?:fail|error)",
	re.IGNORECASE,
)
UART_BAUDRATE = 115200
SDO_TIMEOUT = 1.0
SDO_RETRIES = 2
MODE_TIMEOUT = 30.0
UART_DIAGNOSTIC_TIMEOUT = 6.0
TRANSFER_CHUNK_SIZE = 256
DEBUG_UART_PORT = None  # Set a fixed COM port here if auto-detection is ambiguous.

MFD_FIELDS = (
	(0x2008, 0x00, "string"),
	(0x2009, 0x00, "string"),
	(0x2018, 0x01, "u32"),
	(0x2018, 0x02, "u32"),
	(0x2018, 0x03, "u32"),
	(0x2018, 0x04, "u32"),
	(0x2019, 0x01, "u32"),
	(0x2019, 0x02, "u32"),
	(0x2019, 0x03, "u32"),
)

APPLICATION_READ_ONLY = (
	(0x1008, 0x00, "string20"),
	(0x1009, 0x00, "string20"),
	(0x100A, 0x00, "string40"),
	(0x1018, 0x01, "u32"),
	(0x1018, 0x02, "u32"),
	(0x1018, 0x03, "u32"),
	(0x1018, 0x04, "u32"),
	(0x2019, 0x01, "u32"),
	(0x2019, 0x02, "u32"),
	(0x2019, 0x03, "u32"),
)


class UartCapture:
	"""Capture Debug UART and detect an EEPROM/storage failure diagnostic."""

	def __init__(self, port, baudrate):
		self.port = serial.Serial(port, baudrate=baudrate, timeout=0.1)
		self.stop_event = threading.Event()
		self.lock = threading.Lock()
		self.buffer = bytearray()
		self.thread = threading.Thread(target=self._read_loop, daemon=True)
		self.thread.start()

	def _read_loop(self):
		while not self.stop_event.is_set():
			chunk = self.port.read(max(1, self.port.in_waiting))
			if chunk:
				with self.lock:
					self.buffer.extend(chunk)
					if len(self.buffer) > 65536:
						del self.buffer[:-65536]

	def clear(self):
		with self.lock:
			self.buffer.clear()
		self.port.reset_input_buffer()

	def has_diagnostic(self, timeout=UART_DIAGNOSTIC_TIMEOUT):
		deadline = time.monotonic() + timeout
		while time.monotonic() < deadline:
			with self.lock:
				text = self.buffer.decode("utf-8", errors="replace")
			if UART_DIAGNOSTIC_RE.search(text):
				return True
			time.sleep(0.05)
		with self.lock:
			text = self.buffer.decode("utf-8", errors="replace")
		return bool(UART_DIAGNOSTIC_RE.search(text))

	def close(self):
		self.stop_event.set()
		self.thread.join(timeout=0.5)
		self.port.close()


def detect_uart_port():
	if DEBUG_UART_PORT:
		return DEBUG_UART_PORT
	from serial.tools import list_ports

	ports = list(list_ports.comports())
	likely = []
	for port in ports:
		description = f"{port.description or ''} {port.manufacturer or ''} {port.hwid or ''}".lower()
		if any(token in description for token in ("usb serial", "usb-serial", "uart", "cp210", "ch340", "ftdi")):
			likely.append(port.device)
	candidates = likely if likely else [port.device for port in ports]
	if len(candidates) != 1:
		raise RuntimeError("Debug UART port is missing or ambiguous")
	return candidates[0]


def open_session(args):
	network = canopen.Network()
	with BOOTLOADER_EDS.open("r", encoding="cp1252") as eds_file:
		node = canopen.RemoteNode(args.node_id, eds_file)
	network.add_node(node)
	network.connect(bustype="ixxat", channel=args.channel, bitrate=args.bitrate)
	node.sdo.RESPONSE_TIMEOUT = SDO_TIMEOUT
	node.sdo.MAX_RETRIES = SDO_RETRIES
	return network, node


def disconnect(network):
	if network is not None:
		try:
			network.disconnect()
		except Exception:
			pass


def firmware_version(node):
	return node.sdo.upload(0x100A, 0x00).split(b"\x00", 1)[0].strip()


def mode_from_version(version):
	if version.startswith(APPLICATION_MARKER):
		return "Application"
	if version.startswith(BOOTLOADER_MARKER):
		return "Bootloader"
	raise RuntimeError("Cannot identify active firmware")


def reconnect_in_mode(args, expected_mode):
	deadline = time.monotonic() + MODE_TIMEOUT
	while time.monotonic() < deadline:
		network = None
		try:
			network, node = open_session(args)
			if mode_from_version(firmware_version(node)) == expected_mode:
				return network, node
		except Exception:
			pass
		disconnect(network)
		time.sleep(0.5)
	raise TimeoutError("DUT did not enter the requested firmware mode")


def reconnect_detected_mode(args):
	deadline = time.monotonic() + MODE_TIMEOUT
	while time.monotonic() < deadline:
		network = None
		try:
			network, node = open_session(args)
			return network, node, mode_from_version(firmware_version(node))
		except Exception:
			pass
		disconnect(network)
		time.sleep(0.5)
	raise TimeoutError("DUT did not respond in either firmware mode")


def switch_mode(network, node, args, current_mode, target_mode):
	if current_mode == target_mode:
		return network, node
	command = 1 if target_mode == "Application" else 0
	try:
		node.sdo.download(*PROGRAM_CONTROL, bytes((command,)))
	except Exception:
		pass
	disconnect(network)
	return reconnect_in_mode(args, target_mode)


def transfer_image(node, image_path):
	image_path = Path(image_path)
	if not image_path.is_file() or image_path.stat().st_size <= 0:
		raise ValueError("Application image is missing or empty")
	with image_path.open("rb") as image:
		with node.sdo[APPLICATION_DOWNLOAD[0]][APPLICATION_DOWNLOAD[1]].open(
			"wb", size=image_path.stat().st_size, block_transfer=False
		) as domain:
			while True:
				chunk = image.read(TRANSFER_CHUNK_SIZE)
				if not chunk:
					break
				domain.write(chunk)


def save_application_assets(node):
	node.sdo.download(*STORE_ASSET, b"save")


def read_mfd_fields(node):
	return {
		(index, subindex): node.sdo.upload(index, subindex)
		for index, subindex, _ in MFD_FIELDS
	}


def write_mfd_fields(node, values):
	for index, subindex, _ in MFD_FIELDS:
		node.sdo.download(index, subindex, values[(index, subindex)])


def normalized(value, kind):
	return value.rstrip(b"\x00") if kind == "string" else value


def verify_bootloader_values(node, expected):
	passed = True
	for index, subindex, kind in MFD_FIELDS:
		try:
			actual = node.sdo.upload(index, subindex)
			valid_size = len(actual) == 4 if kind == "u32" else len(actual) <= 20
			passed &= valid_size and normalized(actual, kind) == normalized(
				expected[(index, subindex)], kind
			)
		except Exception:
			passed = False
	return bool(passed)


def make_mfd_test_values(snapshot):
	marker = str(int(time.time()) % 100000).zfill(5).encode("ascii")
	values = {
		(0x2008, 0x00): b"MFD-TEST-" + marker,
		(0x2009, 0x00): b"TEST-" + marker,
	}
	for index, subindex, kind in MFD_FIELDS:
		if kind == "u32":
			key = (index, subindex)
			current = int.from_bytes(snapshot[key], "little")
			values[key] = ((current + 1 + subindex) & 0xFFFFFFFF).to_bytes(4, "little")
	return values


def verify_application_objects(node):
	read_passed = True
	write_protected = True
	for index, subindex, kind in APPLICATION_READ_ONLY:
		try:
			value = node.sdo.upload(index, subindex)
			if kind == "u32":
				valid_size = len(value) == 4
			else:
				limit = 40 if kind == "string40" else 20
				valid_size = len(value) <= limit
			if not valid_size or (index == 0x100A and not value.startswith(APPLICATION_MARKER)):
				read_passed = False
				write_protected = False
				continue
		except Exception:
			read_passed = False
			write_protected = False
			continue

		try:
			node.sdo.download(index, subindex, value)
		except SdoAbortedError as exc:
			if exc.code != WRITE_ACCESS_ABORT:
				write_protected = False
		except Exception:
			write_protected = False
		else:
			write_protected = False
	return bool(read_passed), bool(write_protected)


def restore_mfd_snapshot(args, network, node, current_mode, initial_mode, snapshot):
	if network is None or node is None:
		network, node, current_mode = reconnect_detected_mode(args)
	else:
		try:
			current_mode = mode_from_version(firmware_version(node))
		except Exception:
			disconnect(network)
			network, node, current_mode = reconnect_detected_mode(args)
	if current_mode != "Bootloader":
		network, node = switch_mode(network, node, args, current_mode, "Bootloader")
	write_mfd_fields(node, snapshot)
	save_application_assets(node)
	if not verify_bootloader_values(node, snapshot):
		raise RuntimeError("MFD restoration verification failed")
	if initial_mode == "Application":
		network, node = switch_mode(network, node, args, "Bootloader", "Application")
		current_mode = "Application"
	return network, node, current_mode


def test_mfd_access(args):
	results = {"bootloader_rw": False, "application_read": False, "application_write_protected": False}
	network = node = None
	snapshot = None
	initial_mode = None
	current_mode = None
	mutation_started = False
	restored = False
	completed = False
	try:
		network, node = open_session(args)
		initial_mode = mode_from_version(firmware_version(node))
		current_mode = initial_mode
		if current_mode == "Application":
			network, node = switch_mode(network, node, args, current_mode, "Bootloader")
			current_mode = "Bootloader"
		if current_mode != "Bootloader":
			return results, initial_mode, False

		snapshot = read_mfd_fields(node)
		test_values = make_mfd_test_values(snapshot)
		mutation_started = True
		write_mfd_fields(node, test_values)
		all_rewritten = verify_bootloader_values(node, test_values)

		write_mfd_fields(node, snapshot)
		overwrite_key = (0x2008, 0x00)
		node.sdo.download(*overwrite_key, test_values[overwrite_key])
		persisted = dict(snapshot)
		persisted[overwrite_key] = test_values[overwrite_key]
		all_rewritten &= verify_bootloader_values(node, persisted)
		save_application_assets(node)

		network, node = switch_mode(network, node, args, "Bootloader", "Application")
		current_mode = "Application"
		results["application_read"], results["application_write_protected"] = verify_application_objects(node)

		network, node = switch_mode(network, node, args, "Application", "Bootloader")
		current_mode = "Bootloader"
		all_rewritten &= verify_bootloader_values(node, persisted)
		results["bootloader_rw"] = bool(all_rewritten)

		write_mfd_fields(node, snapshot)
		save_application_assets(node)
		if not verify_bootloader_values(node, snapshot):
			raise RuntimeError("MFD restoration verification failed")
		restored = True
		if initial_mode == "Application":
			network, node = switch_mode(network, node, args, "Bootloader", "Application")
			current_mode = "Application"
		completed = True
	except Exception:
		pass
	finally:
		if snapshot is not None and mutation_started and not restored:
			try:
				network, node, current_mode = restore_mfd_snapshot(
					args, network, node, current_mode, initial_mode, snapshot
				)
				restored = True
			except Exception:
				pass
		disconnect(network)

	return results, initial_mode, bool(completed and restored)


def test_eeprom_error(args, uart_capture):
	network = node = None
	image_install_started = False
	sdo_reported = False
	uart_reported = False
	restored = False
	initial_mode = None
	try:
		network, node = open_session(args)
		initial_mode = mode_from_version(firmware_version(node))
		current_mode = initial_mode
		if current_mode == "Application":
			network, node = switch_mode(network, node, args, current_mode, "Bootloader")
			current_mode = "Bootloader"
		if current_mode != "Bootloader":
			return False

		uart_capture.clear()
		image_install_started = True
		transfer_image(node, args.error_image)
		network, node = switch_mode(network, node, args, "Bootloader", "Application")
		if not firmware_version(node).startswith(APPLICATION_MARKER):
			return False

		try:
			save_application_assets(node)
		except SdoAbortedError as exc:
			sdo_reported = exc.code == EXPECTED_EEPROM_ABORT
		uart_reported = uart_capture.has_diagnostic()
	except Exception:
		pass
	finally:
		if image_install_started:
			try:
				try:
					active_mode = mode_from_version(firmware_version(node))
				except Exception:
					disconnect(network)
					network, node, active_mode = reconnect_detected_mode(args)
				if active_mode != "Bootloader":
					network, node = switch_mode(network, node, args, active_mode, "Bootloader")
				transfer_image(node, args.restore_image)
				network, node = switch_mode(network, node, args, "Bootloader", "Application")
				if firmware_version(node).startswith(APPLICATION_MARKER):
					restored = True
				if initial_mode == "Bootloader":
					network, node = switch_mode(network, node, args, "Application", "Bootloader")
			except Exception:
				pass
		disconnect(network)

	return bool(sdo_reported and uart_reported and restored)


def main():
	args = SimpleNamespace(
		node_id=DEFAULT_NODE_ID,
		channel=DEFAULT_CHANNEL,
		bitrate=DEFAULT_BITRATE,
		error_image=DEFAULT_ERROR_IMAGE,
		restore_image=DEFAULT_RESTORE_IMAGE,
	)
	results = {
		"bootloader_rw": False,
		"application_read": False,
		"application_write_protected": False,
		"eeprom_reporting": False,
	}
	logging.disable(logging.CRITICAL)
	silent_output = io.StringIO()
	try:
		with redirect_stdout(silent_output), redirect_stderr(silent_output):
			if (
				not args.error_image.is_file()
				or not args.restore_image.is_file()
				or args.error_image.resolve() == args.restore_image.resolve()
			):
				raise FileNotFoundError

			mfd_results, _, mfd_ready = test_mfd_access(args)
			results.update(mfd_results)
			if mfd_ready and all(mfd_results.values()):
				uart_capture = UartCapture(detect_uart_port(), UART_BAUDRATE)
				try:
					results["eeprom_reporting"] = test_eeprom_error(args, uart_capture)
				finally:
					uart_capture.close()
	except Exception:
		pass

	labels = (
		("bootloader_rw", "Bootloader RW objects can all be rewritten"),
		("application_read", "Application RO objects can all be read"),
		("application_write_protected", "Application cannot rewrite Asset data (SDO 0x06010002)"),
		("eeprom_reporting", "EEPROM errors reported via Debug UART and SDO abort 0x06060000"),
	)
	for key, label in labels:
		print(f"{'PASS' if results[key] else 'FAIL'} - {label}")
	return 0 if all(results.values()) else 1


if __name__ == "__main__":
	raise SystemExit(main())
