"""Select and program a prebuilt Bootloader HEX over ST-LINK/SWD."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


BUILD = Path(__file__).resolve().parents[2] / "build" / "bootloader"
FIRMWARES = {
    "1": ("RAM test fail", BUILD / "bootloader_ram_test_fail.hex"),
    "2": ("Flash test fail", BUILD / "bootloader_flash_test_fail.hex"),
    "3": ("Program bootloader", BUILD / "bootloader.hex"),
}
DEFAULT_CLI = Path(
    r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe"
)


def find_programmer(path=None):
    if path:
        candidate = Path(path).expanduser()
    else:
        candidate = Path(shutil.which("STM32_Programmer_CLI.exe") or DEFAULT_CLI)
    if not candidate.is_file():
        raise FileNotFoundError(f"STM32_Programmer_CLI.exe not found: {candidate}")
    return str(candidate.resolve())


def program_hex(programmer, image):
    if not image.is_file():
        raise FileNotFoundError(f"HEX file not found: {image}")
    command = [programmer, "-c", "port=SWD", "-q", "-w", str(image), "-v", "-rst"]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail[-1500:] or f"Programmer exited with code {result.returncode}.")


def main():
    parser = argparse.ArgumentParser(description="Program one prebuilt Bootloader HEX over ST-LINK/SWD")
    parser.add_argument("--stlink-cli", help="Path to STM32_Programmer_CLI.exe")
    args = parser.parse_args()

    for number, (name, _) in FIRMWARES.items():
        print(f"{number}. {name}")
    choice = input("Select firmware [1/2/3]: ").strip()
    if choice not in FIRMWARES:
        raise ValueError("Invalid selection.")

    name, image = FIRMWARES[choice]
    program_hex(find_programmer(args.stlink_cli), image)
    print(f"{name} programmed and verified.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        raise SystemExit(130)
