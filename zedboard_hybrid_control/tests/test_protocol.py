"""Offline tests of the Tcl actually used on the bench; no hardware access."""

from pathlib import Path
from tkinter import Tcl, TclError
import unittest, tempfile, json

P = Path(__file__).resolve().parents[1]
SRC = (P / "controller/runtime/cycling.tcl").read_text()


class CyclingTests(unittest.TestCase):
    def test_all_runtime_files_syntactically_complete(self):
        t = Tcl()
        for p in (P / "controller/runtime").glob("*.tcl"):
            self.assertEqual(int(t.call("info", "complete", p.read_text())), 1, p.name)

    def test_vivado_tcl85_compatibility(self):
        commands = [line.lstrip() for line in SRC.splitlines() if not line.lstrip().startswith("#")]
        self.assertFalse(any(line.startswith("try {") for line in commands))
        self.assertFalse(any(line.startswith("} finally {") for line in commands))

    def dut(self):
        t = Tcl()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        t.setvar("cycling_claim_dir", d.name.replace("\\", "/"))
        t.eval(
            """
set action cycling_run;set jobid 0123456789abcdef0123456789abcdef
set cycling_target {7 23};set calls {};set state 1;set wb_set 40;set wb_reset 15;set scan_set 42;set scan_reset 14
rename puts saved_puts
proc puts {args} {if {[llength $args]==2} {saved_puts {*}$args}}
proc command {op payload args} {lappend ::calls [list command $op $payload];return {0 0}}
proc cancel_check {} {}
proc hold_cpu {args} {lappend ::calls hold}
proc clock_profile {v} {lappend ::calls [list clock $v]}
proc dac {ch v} {command 2 [expr {(0x10+$ch)<<16 | min(39321,round($v*65536.0/5))}]}
proc power_mask_value {mask} {command 2 [expr {(9<<16)|$mask}]}
proc sample_median {v} {return [lindex [lsort -real $v] [expr {[llength $v]/2}]]}
"""
        )
        t.eval(SRC)
        return t

    def test_read_profile_actual_codes(self):
        t = self.dut()
        t.eval("scan_profile;cycling_read_profile_require")
        self.assertEqual(int(t.eval("dict get $cycling_dac 0")), 0)
        self.assertEqual(int(t.eval("dict get $cycling_dac 1")), 0)
        self.assertEqual(int(t.eval("dict get $cycling_dac 2")), 5243)
        self.assertEqual(int(t.eval("dict get $cycling_dac 3")), 32768)
        for channel in (4, 5, 6):
            self.assertEqual(int(t.eval(f"dict get $cycling_dac {channel}")), 0)

    def test_reject_05_macro_and_hidden_ramps(self):
        t = self.dut()
        for op, payload in [
            (2, 0x2AD << 48),
            (8, 0),
            (9, 0),
            (11, 0),
            (12, 0),
            (15, 0),
        ]:
            with self.assertRaises(TclError):
                t.call("command", op, payload)
        self.assertEqual(t.eval("llength $calls"), "0")

    def test_read_requires_profile(self):
        t = self.dut()
        for op in (1, 14):
            with self.assertRaises(TclError):
                t.call("command", op, 0)
        t.eval("scan_profile;dac 2 2.3")
        with self.assertRaises(TclError):
            t.call("command", 14, 0)

    def test_claim_is_exclusive(self):
        t = self.dut()
        t.call("cycling_claim", "c1_wb_set")
        with self.assertRaises(TclError):
            t.call("cycling_claim", "c1_wb_set")

    def test_no_programming_in_screen(self):
        t = self.dut()
        t.setvar("action", "cycling_screen")
        with self.assertRaises(TclError):
            t.call("cycling_claim", "c1_wb_set")
        t.setvar("cycling_pulse_permission", 1)
        with self.assertRaises(TclError):
            t.call("command", 3, 0)

    def test_one_permission_one_transaction(self):
        t = self.dut()
        t.eval("cycling_claim c1_wb_set;command 3 0")
        with self.assertRaises(TclError):
            t.call("command", 3, 0)

    def test_target_frozen(self):
        t = self.dut()
        with self.assertRaises(TclError):
            t.call("cycling_wb", 7, 22, "set", 1)
        self.assertEqual(t.eval("llength $calls"), "0")

    def test_thresholds_are_for_04(self):
        t = self.dut()
        for op, x, want in [
            ("set", 27.999, 0),
            ("set", 28, 1),
            ("reset", 27.40504432, 1),
            ("reset", 27.406, 0),
        ]:
            self.assertEqual(int(t.call("cycling_state", op, (x,) * 5)), want)

    def test_entry_limit(self):
        t = self.dut()
        t.call("cycling_entry", (64,) * 5)
        with self.assertRaises(TclError):
            t.call("cycling_entry", (64.01,) * 5)
        t.call("cycling_entry", (80,) * 5, "reset")
        with self.assertRaises(TclError):
            t.call("cycling_entry", (80.01,) * 5, "reset")

    def mock_sequence(self, t):
        t.eval(
            """
proc cycling_cross {r c label} {
 lappend ::calls [list cross $label $r $c]
 return [dict create "$r,$c" $::state "$r,0" $::ref fixed 1]
}
set ref 1;set scan_steps 0
proc cycling_wb {r c op cycle} {
 cycling_target_require $r $c
 lappend ::calls [list wb $op $cycle $r $c]
 set ::state [expr {$op eq "set" ? $::wb_set : $::wb_reset}]
 return [lrepeat 5 $::state]
}
proc cycling_scan {r c op cycle index v wl} {
 cycling_target_require $r $c
 lappend ::calls [list scan $op $cycle $index $r $c $v $wl]
 incr ::scan_steps
 set ::state [expr {$op eq "set" ? $::scan_set : $::scan_reset}]
 return [lrepeat 5 $::state]
}
"""
        )

    def test_five_cycles_no_fallback_on_success(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("cycling_run 7 23")
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        self.assertEqual(len([x for x in calls if x[0] == "wb"]), 10)
        self.assertEqual(len([x for x in calls if x[0] == "cross"]), 16)
        self.assertEqual(len([x for x in calls if x[0] == "scan"]), 0)
        self.assertEqual(
            [int(x[2]) for x in calls if x[0] == "wb" and x[1] == "set"],
            [1, 2, 3, 4, 5],
        )

    def test_each_failure_gets_correct_fallback(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("set wb_set 5;set wb_reset 40;cycling_run 7 23")
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        scans = [x for x in calls if x[0] == "scan"]
        self.assertEqual(len(scans), 10)
        self.assertEqual([x[1] for x in scans], ["set", "reset"] * 5)
        self.assertTrue(all(tuple(map(int, x[4:6])) == (7, 23) for x in scans))

    def test_set_grid_bounded_and_failure_retained(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("set wb_set 2;set scan_set 3;cycling_run 7 23")
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        self.assertEqual(len([x for x in calls if x[0] == "scan"]), 15)
        self.assertEqual(len([x for x in calls if x[0] == "wb" and x[1] == "reset"]), 0)

    def test_reference_failures_do_not_abort_cycles(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval(
            "rename cycling_cross mocked_cross;proc cycling_cross {r c label} {incr ::ref 11;mocked_cross $r $c $label};cycling_run 7 23"
        )
        self.assertEqual(
            t.eval("llength [lsearch -all -inline -index 0 $calls wb]"), "10"
        )

    def test_new_entry_accepts_low_current_state(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("set state 7.1;cycling_run 7 23")
        self.assertEqual(
            t.eval("llength [lsearch -all -inline -index 0 $calls wb]"), "10"
        )

    def test_new_entry_rejects_at_fresh_threshold(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("set state 8.0")
        with self.assertRaises(TclError):
            t.eval("cycling_run 7 23")
        self.assertEqual(
            t.eval("llength [lsearch -all -inline -index 0 $calls wb]"), "0"
        )

    def test_new_job_cannot_start_at_cycle_two(self):
        t = self.dut()
        self.mock_sequence(t)
        with self.assertRaises(TclError):
            t.eval("cycling_run 7 23 2")
        self.assertEqual(t.eval("llength $calls"), "0")

    def test_failed_set_retains_final_spatial_reads(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval("set wb_set 2;set scan_set 3;cycling_run 7 23")
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        self.assertEqual(len([x for x in calls if x[0] == "cross"]), 16)
        self.assertEqual(len([x for x in calls if x[0] == "wb" and x[1] == "reset"]), 0)

    def test_spatial_set_failure_prevents_reset(self):
        t = self.dut()
        self.mock_sequence(t)
        t.eval(
            "rename cycling_cross mocked_cross;proc cycling_cross {r c label} {if {[string match *_after_set $label]} {set ::state 2};mocked_cross $r $c $label};cycling_run 7 23"
        )
        calls = [t.splitlist(x) for x in t.splitlist(t.getvar("calls"))]
        self.assertEqual(len([x for x in calls if x[0] == "wb" and x[1] == "reset"]), 0)

    def test_scan_command_and_read_restoration(self):
        t = self.dut()
        t.eval(
            """
proc cycling_reads {r c label} {cycling_read_profile_require;return {1 1 1 1 1}}
proc scan_capture {r c op clocks label emit allow} {
 if {$clocks!=2400 || $emit!=0 || $allow!=1} {error "Pulse settings wrong"}
 set payload [expr {($op<<57)|($clocks<<10)|($c<<5)|$r}]
 command 1 $payload
 set a [expr {512|((($op<<15)|($r<<10)|($c<<5)|$r)<<16)}]
 set b [expr {0x53435232<<224}]
 return [list [format %llx $a] [format %llx $b]]
}
scan_profile
"""
        )
        t.call("cycling_scan", 7, 23, "set", 1, 1, 2.0, 0.44)
        t.eval("cycling_read_profile_require")
        commands = [
            t.splitlist(x)
            for x in t.splitlist(t.getvar("calls"))
            if t.splitlist(x)[0] == "command"
        ]
        pulses = [x for x in commands if int(x[1]) == 1]
        self.assertEqual(len(pulses), 1)
        self.assertEqual(int(pulses[0][2]), (1 << 57) | (2400 << 10) | (23 << 5) | 7)
        self.assertEqual(int(t.getvar("cycling_pulse_permission")), 0)

    def test_scan_exception_restores_read_rails(self):
        t = self.dut()
        t.eval(
            """
proc cycling_reads {args} {cycling_read_profile_require;return {1 1 1 1 1}}
proc scan_capture {args} {error "Simulated uncertain pulse"}
scan_profile
"""
        )
        with self.assertRaises(TclError):
            t.call("cycling_scan", 7, 23, "reset", 1, 1, 2.5, 2.5)
        t.eval("cycling_read_profile_require")
        self.assertEqual(int(t.getvar("cycling_scan_pulse")), 0)


if __name__ == "__main__":
    unittest.main()
