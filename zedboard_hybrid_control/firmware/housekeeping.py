"""Retained Caravel/W25Q32 housekeeping protocol, independent of USB transport.
Back up affected sectors, program only the image extent, verify padded readback,
and leave the management CPU held after a destructive failure.
"""

import hashlib, json, time


class Caravel:
    def __init__(self, spi):
        self.spi = spi

    def read_reg(self, reg):
        return self.spi.exchange([0x48, reg], 1)[0]

    def write_reg(self, reg, value):
        self.spi.exchange([0x88, reg, value])

    def identify(self):
        mfg = self.spi.exchange([0x40, 0x01], 2)
        product = self.read_reg(3)
        project = self.spi.exchange([0x40, 4], 4)
        result = dict(
            mfg=mfg.hex(),
            product=f"{product:02x}",
            project_raw=project.hex(),
            pins=self.spi.pins().hex(),
        )
        print("CARAVEL_IDENTIFICATION", json.dumps(result), flush=True)
        if mfg != b"\x04\x56":
            raise RuntimeError(
                "Caravel manufacturer != 0456; no flash/reset writes performed"
            )
        print(
            "HK_REGISTERS",
            json.dumps(
                {
                    f"{r:02x}": f"{self.read_reg(r):02x}"
                    for r in [8, 9, 10, 11, 12, 13, 14, 15, 16]
                }
            ),
            flush=True,
        )
        return result

    def flash(self, cmd, nr=0):
        return self.spi.exchange([0xC4] + list(cmd), nr)

    def wait_ready(self, seconds=5):
        deadline = time.monotonic() + seconds
        while self.flash([5], 1)[0] & 1:
            if time.monotonic() > deadline:
                raise TimeoutError("Flash WIP remained set")
            time.sleep(0.01)

    def write_enable(self):
        self.flash([6])
        if not self.flash([5], 1)[0] & 2:
            raise RuntimeError("Flash WEL not set")

    def read_flash(self, addr, count):
        result = bytearray()
        while len(result) < count:
            a = addr + len(result)
            n = min(256, count - len(result))
            result.extend(self.flash([3, a >> 16, (a >> 8) & 255, a & 255], n))
        return bytes(result)


def program(hk, firmware, evidence, hold_after=False):
    data = firmware.read_bytes()
    if not 0 < len(data) <= 65536:
        raise ValueError("Unexpected firmware image size")
    hk.identify()
    original_reset = hk.read_reg(11)
    hk.write_reg(11, 1)
    if hk.read_reg(11) != 1:
        raise RuntimeError("CPU reset hold did not read back")
    destructive = False
    try:
        jedec = hk.flash([0x9F], 3)
        print("FLASH_JEDEC", jedec.hex(), flush=True)
        if jedec != b"\xef\x40\x16":
            raise RuntimeError("Expected PCB U8 W25Q32 JEDEC ef4016; erase refused")
        hk.wait_ready()
        if hk.flash([5], 1)[0] & 0x7C:
            raise RuntimeError("Flash protection bits set")
        size = ((len(data) + 4095) // 4096) * 4096
        before = hk.read_flash(0, size)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        evidence.mkdir(exist_ok=True)
        backup = evidence / f"flash_before_firmware_{stamp}.bin"
        backup.write_bytes(before)
        if backup.read_bytes() != before:
            raise RuntimeError("Backup file verification failed")
        expected = data + b"\xff" * (size - len(data))
        print(
            "FLASH_BACKUP",
            str(backup),
            "sha256=" + hashlib.sha256(before).hexdigest(),
            flush=True,
        )
        if before != expected:
            for addr in range(0, size, 4096):
                hk.write_enable()
                destructive = True
                hk.flash([0x20, addr >> 16, (addr >> 8) & 255, addr & 255])
                hk.wait_ready(5)
            for addr in range(0, len(data), 256):
                hk.write_enable()
                hk.flash(
                    [2, addr >> 16, (addr >> 8) & 255, addr & 255]
                    + list(data[addr : addr + 256])
                )
                hk.wait_ready(3)
        after = hk.read_flash(0, size)
        (evidence / f"flash_after_firmware_{stamp}.bin").write_bytes(after)
        if after != expected:
            raise RuntimeError("Flash readback differs; CPU remains held in reset")
        # As in the reference disengage_dll(): use the supplied 10 MHz external clock.
        hk.write_reg(9, 1)
        hk.write_reg(8, 0)
        if hk.read_reg(9) != 1 or hk.read_reg(8) != 0:
            raise RuntimeError("External clock bypass readback failed")
        hk.write_reg(11, 1 if hold_after else 0)
        if hk.read_reg(11) != (1 if hold_after else 0):
            raise RuntimeError("CPU reset state readback failed")
        result = dict(
            firmware=str(firmware),
            bytes=len(data),
            erased_bytes=size,
            sha256=hashlib.sha256(data).hexdigest(),
            verified=True,
            external_clock_bypass=True,
            cpu_reset_released=not hold_after,
            backup=str(backup),
        )
        (evidence / f"flash_result_{stamp}.json").write_text(
            json.dumps(result, indent=2)
        )
        print("CARAVEL_SCAN_FLASH_VERIFIED", json.dumps(result), flush=True)
    except Exception:
        if not destructive:
            hk.write_reg(11, original_reset)
        raise
