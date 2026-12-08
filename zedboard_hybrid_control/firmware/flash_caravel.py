"""Load the matching Caravel management firmware through the evaluation-board FT232H.

Run on Ubuntu/Linux after FPGA initialization has supplied the required rails.
The FPGA JTAG USB cable and the evaluation-board FT232H USB cable are different.
This program does NOT form/SET/RESET an array cell or program the FPGA.
"""

from pathlib import Path
import argparse, hashlib, json, sys
from housekeeping import Caravel, program

HERE = Path(__file__).resolve().parent
EXPECTED = "649437dc7e8c00f8b0e82057a8b928a55dc9a5b9e404d3b9bd0a751fbe976911"


class Spi:
    def __init__(self, serial=None):
        # Import USB dependencies only when an explicit hardware action starts.
        import usb.core, usb.util
        from pyftdi.spi import SpiController

        devices = list(usb.core.find(find_all=True, idVendor=0x0403, idProduct=0x6014))
        if serial:
            devices = [
                d
                for d in devices
                if d.iSerialNumber and usb.util.get_string(d, d.iSerialNumber) == serial
            ]
        if len(devices) != 1:
            raise RuntimeError(
                "Expected one selected FT232H (0403:6014); disconnect others or supply --serial"
            )
        d = devices[0]
        sn = usb.util.get_string(d, d.iSerialNumber) if d.iSerialNumber else ""
        print(
            "FT232H_SELECTED",
            json.dumps(
                {
                    "bus": d.bus,
                    "address": d.address,
                    "serial": sn,
                    "product": usb.util.get_string(d, d.iProduct),
                }
            ),
            flush=True,
        )
        self.controller = SpiController(cs_count=1)
        self.controller.configure(
            f"ftdi://ftdi:232h:{sn}/1" if sn else "ftdi://ftdi:232h/1"
        )
        self.gpio = self.controller.get_gpio()
        # ACBUS0 disables U3/U4 UART buffers during housekeeping SPI.
        # ACBUS1/reset and all other GPIO remain inputs; do not drive reset externally here.
        self.gpio.set_direction(0xFF00, 0x0100)
        self.gpio.write(0x0100)
        self.port = self.controller.get_port(cs=0, freq=100000, mode=0)

    def exchange(self, data, nr=0):
        return bytes(self.port.exchange(bytes(data), nr))

    def pins(self):
        return int(self.gpio.read()).to_bytes(2, "little")

    def close(self):
        self.controller.terminate()


def release(hk):
    """Release housekeeping reset while FPGA still controls the external reset pin."""
    hk.write_reg(9, 1)
    hk.write_reg(8, 0)
    hk.write_reg(11, 0)
    if hk.read_reg(9) != 1 or hk.read_reg(8) != 0 or hk.read_reg(11) != 0:
        raise RuntimeError("Housekeeping release did not read back")
    print(
        "HOUSEKEEPING_RELEASED external_clock_bypass=1; FPGA remains responsible for cell-operation reset"
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["identify", "flash", "verify", "release"])
    p.add_argument(
        "--serial", help="Exact FT232H serial when more than one device is attached"
    )
    p.add_argument(
        "--evidence", type=Path, help="New output directory for flash/verify evidence"
    )
    a = p.parse_args()
    image = HERE / "prebuilt/gui_wb_mode.bin"
    if hashlib.sha256(image.read_bytes()).hexdigest() != EXPECTED:
        raise RuntimeError("Released firmware hash mismatch; refused")
    if a.action in ["flash", "verify"]:
        if a.evidence is None:
            raise RuntimeError("--evidence NEW_DIRECTORY is required")
        a.evidence.mkdir(parents=True, exist_ok=False)
    spi = Spi(a.serial)
    try:
        hk = Caravel(spi)
        if a.action == "flash":
            # The helper backs up affected sectors and verifies every padded byte.
            # CPU stays held after success; run "release" explicitly before screening.
            program(hk, image, a.evidence, hold_after=True)
        elif a.action == "verify":
            hk.identify()
            hk.write_reg(11, 1)
            if hk.read_reg(11) != 1:
                raise RuntimeError("CPU hold not confirmed")
            data = image.read_bytes()
            expected = data + b"\xff" * ((-len(data)) % 4096)
            observed = hk.read_flash(0, len(expected))
            (a.evidence / "readback.bin").write_bytes(observed)
            result = {
                "verified": observed == expected,
                "bytes": len(observed),
                "image_sha256": EXPECTED,
                "CPU_held": True,
            }
            (a.evidence / "verification.json").write_text(json.dumps(result, indent=2))
            if not result["verified"]:
                raise RuntimeError(
                    "Firmware differs; no erase performed. CPU remains held."
                )
            print("CARAVEL_FIRMWARE_VERIFIED", json.dumps(result))
        elif a.action == "release":
            hk.identify()
            release(hk)
        else:
            hk.identify()
    finally:
        spi.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
