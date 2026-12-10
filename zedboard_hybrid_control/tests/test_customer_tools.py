"""Customer packaging checks. All hardware calls are simulated or prohibited."""

from pathlib import Path
from tkinter import Tcl, TclError
from unittest.mock import patch
import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "host"))
sys.path.insert(0, str(PACKAGE / "firmware"))
import run
from export_results import export
from housekeeping import program


class CustomerToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = json.loads((PACKAGE / "customer_config.example.json").read_text())
        self.config.update(
            board_id="TEST_BOARD",
            chip_id="TEST_CHIP",
            jtag_target="localhost:3121/xilinx_tcf/test/cable",
        )
        self.config["physical_checks"] = dict.fromkeys(
            self.config["physical_checks"], True
        )

    def test_configuration_requires_named_physical_checks(self):
        config_file = self.root / "config.json"
        run.write_json(config_file, self.config)
        run.configuration(config_file, hardware=True)
        self.config["physical_checks"] = {"a": True, "b": True, "c": True, "d": True}
        run.write_json(config_file, self.config)
        with self.assertRaises(RuntimeError):
            run.configuration(config_file, hardware=True)

    def test_tcl_literals_do_not_execute_configuration_text(self):
        t = Tcl()
        value = 'C:/folder $name [error injected] {spaces}/"quoted"'
        t.eval("set actual " + run.tcl_string(value))
        self.assertEqual(t.getvar("actual"), value)
        with self.assertRaises(ValueError):
            run.tcl_string("first\nsecond")

    def test_screen_requires_all_ten_valid_samples_and_exact_target(self):
        log = self.root / "screen.log"
        good = [
            "CYCLING_SCREEN row=23 col=23 pass=1 values_uA=1,1,1,1,1",
            "CYCLING_SCREEN row=23 col=23 pass=2 values_uA=1.5,1.5,1.5,1.5,1.5",
        ]
        log.write_text("\n".join(good))
        self.assertTrue(run.screen_result(log, 23, 23)["eligible"])
        log.write_text(good[0])
        self.assertFalse(run.screen_result(log, 23, 23)["eligible"])
        log.write_text("\n".join(good).replace("1,1,1,1,1", "1,1,1,1,8"))
        self.assertFalse(run.screen_result(log, 23, 23)["eligible"])
        log.write_text("\n".join(good).replace("row=23", "row=24"))
        with self.assertRaises(RuntimeError):
            run.screen_result(log, 23, 23)

    def test_history_and_reference_axes_are_excluded(self):
        run.write_json(
            self.root / "history/attempt.json",
            dict(board_id="TEST_BOARD", chip_id="TEST_CHIP", row=23, column=23),
        )
        for row, col in [(23, 0), (0, 23), (9, 0), (0, 13)]:
            with self.assertRaises(RuntimeError):
                run.target_allowed(self.config, row, col, self.root)
        run.target_allowed(self.config, 3, 30, self.root)
        with self.assertRaises(ValueError):
            run.target_allowed(self.config, 32, 0, self.root)

    def test_generated_policy_rejects_voltage_or_target_change(self):
        session = self.root / "session"
        run.stage(self.config, session, "experiment", 23, 23)
        policy = (session / "controller/runtime/fresh_policy.tcl").read_text()
        t = Tcl()
        t.eval(
            "set action cycling_run; set setv 3.0; set setwl 2.0; set resetv 2.5; set resetwl 2.5; set hold 2400; set cycles 5; set row 23; set col 23; set here ."
        )
        t.eval(policy)
        self.assertEqual(
            tuple(map(int, t.splitlist(t.getvar("cycling_target")))), (23, 23)
        )
        t.setvar("resetv", 2.7)
        with self.assertRaises(TclError):
            t.eval(policy)
        t.setvar("resetv", 2.5)
        t.setvar("row", 3)
        with self.assertRaises(TclError):
            t.eval(policy)

    def test_already_requested_job_never_starts_process(self):
        session = self.root / "session"
        run.stage(self.config, session, "experiment", 23, 23)
        (session / "cycling_run.request.json").write_text("{}")
        with patch.object(run.subprocess, "Popen") as spawn:
            with self.assertRaises(RuntimeError):
                run.launch(self.config, self.root, session, "cycling_run", program=True)
            spawn.assert_not_called()

    def test_idle_dispatch_never_applies_read_or_program_profile(self):
        t = Tcl()
        control = (PACKAGE / "controller/runtime/control_fresh.tcl").read_text()
        standby = control[
            control.index("proc standby_profile") : control.index("proc phase_p_profile")
        ]
        t.eval(
            """
set action customer_idle;set calls {};set restoring 0
proc status_read {} {return [list 0 [format %064llX [expr {0x53435232<<224}]]]}
proc hold_cpu {} {lappend ::calls hold}
proc dac {ch value} {lappend ::calls [list dac $ch $value]}
proc power_mask_value {mask} {lappend ::calls [list mask $mask]}
proc clock_profile {v} {lappend ::calls [list clock $v]}
proc scan_profile {args} {error "idle must not energize read rails"}
proc cycling_run {args} {error "idle must not program"}
proc cycling_screen {} {error "idle must not read"}
proc close_i2c_bridge {} {}
proc exit {} {}
rename puts real_puts;proc puts {args} {}
"""
        )
        t.eval(standby)
        t.eval((PACKAGE / "controller/runtime/cycling_main.tcl").read_text())
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        writes = [x for x in calls if x[0] == "dac"]
        self.assertEqual({int(x[1]) for x in writes}, {2, 3, 4, 5, 14})
        self.assertTrue(all(int(x[2]) == 0 for x in writes))
        self.assertFalse(any(x[0] == "mask" for x in calls))

    def test_startup_enters_partial_standby_without_zeroing_other_dacs(self):
        source = (PACKAGE / "controller/runtime/initialize.tcl").read_text()
        correction = source[
            source.index("proc startup_dac_write") : source.index("close_i2c_bridge")
        ]
        t = Tcl()
        t.eval(
            """
set toggle 1;set cp command;set sv vio;set rp0 status;set rp1 result;set writes {}
proc set_property {key value object} {lappend ::writes $value}
proc commit_hw_vio {args} {}
proc refresh_hw_vio {args} {}
proc get_property {args} {return [format %X [expr {($::toggle<<15)|512}]]}
rename puts real_puts;proc puts {args} {}
"""
        )
        t.eval(correction)
        commands = [int(x, 16) for x in t.splitlist(t.getvar("writes"))]
        self.assertEqual(len(commands), 6)
        self.assertEqual([(x >> 58) & 15 for x in commands], [2] * 6)
        self.assertEqual(
            [x & ((1 << 58) - 1) for x in commands],
            [(0x10 << 16) | 5243]
            + [((0x10 + ch) << 16) for ch in (2, 3, 4, 5, 14)],
        )

    def test_vdda1_runtime_write_is_limited_to_standby_or_active_voltage(self):
        engine = (PACKAGE / "fpga/rtl/cell_control_engine.v").read_text()
        top = (PACKAGE / "fpga/rtl/zedboard_adc_test.v").read_text()
        self.assertIn("f==24'h1E0000", engine)
        self.assertIn("f==24'h1E9999", engine)
        self.assertIn("5'd9: frame_for_index = 24'h1E0000", top)

    def test_export_retains_individual_steps_and_missing_reset(self):
        run.write_json(self.root / "session.json", dict(row=23, column=23))
        lines = [
            "CYCLING_CROSS_BEGIN label=c1_before",
            "CYCLING_CROSS_CELL label=c1_before row=23 col=23 median_uA=1",
            "CYCLING_ATTEMPT label=c1_wb_set pre_uA=1 post_uA=2",
            "CYCLING_ATTEMPT label=c1_scan_set_1 pre_uA=2 post_uA=3",
            "CYCLING_ATTEMPT label=c1_scan_set_2 pre_uA=3 post_uA=4",
            "CYCLING_CYCLE_COMPLETE cycle=1 set_confirmed=0 reset_confirmed=0",
            "WB_WORD 23 23 set 0 00000000 00000000 0007D234",
            "CELL_RESULT 23 23 test 2400 ABC DEF",
        ]
        (self.root / "cycling_run.console.log").write_text("\n".join(lines))
        with contextlib.redirect_stdout(io.StringIO()):
            summary = export(self.root)
        self.assertFalse(summary["complete"])
        with (self.root / "cycles_detailed.csv").open() as f:
            row = next(csv.DictReader(f))
        self.assertEqual(row["before_scan_set_uA"], "2")
        self.assertEqual(row["after_scan_set_uA"], "4")
        self.assertEqual(row["scan_set_attempts"], "2")
        self.assertEqual(row["after_wb_reset_uA"], "")
        with (self.root / "raw_WB_words.csv").open() as f:
            word = next(csv.DictReader(f))
        self.assertEqual(
            (word["column_tag"], word["coarse_count"], word["fine_code"]),
            ("31", "18", "52"),
        )

    def test_flash_backup_verification_and_cpu_hold(self):
        class FakeCaravel:
            def __init__(self):
                self.memory = bytearray(b"\x11" * 8192)
                self.registers = {11: 0}
                self.operations = []

            def identify(self):
                pass

            def read_reg(self, n):
                return self.registers.get(n, 0)

            def write_reg(self, n, value):
                self.registers[n] = value

            def wait_ready(self, *args):
                pass

            def write_enable(self):
                pass

            def read_flash(self, addr, count):
                return bytes(self.memory[addr : addr + count])

            def flash(self, cmd, count=0):
                if cmd[0] == 0x9F:
                    return b"\xef\x40\x16"
                if cmd[0] == 5:
                    return b"\0"
                self.operations.append(cmd[0])
                addr = int.from_bytes(bytes(cmd[1:4]), "big")
                if cmd[0] == 0x20:
                    self.memory[addr : addr + 4096] = b"\xff" * 4096
                if cmd[0] == 2:
                    self.memory[addr : addr + len(cmd) - 4] = bytes(cmd[4:])
                return b""

        chip = FakeCaravel()
        firmware = self.root / "test.bin"
        firmware.write_bytes(b"\x42" * 5000)
        with contextlib.redirect_stdout(io.StringIO()):
            program(chip, firmware, self.root / "evidence", hold_after=True)
        self.assertEqual(chip.memory, b"\x42" * 5000 + b"\xff" * 3192)
        self.assertEqual(chip.registers[11], 1)
        self.assertEqual(chip.operations.count(0x20), 2)
        self.assertEqual(
            next((self.root / "evidence").glob("flash_before*.bin")).read_bytes(),
            b"\x11" * 8192,
        )


if __name__ == "__main__":
    unittest.main()
