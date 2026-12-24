import sys
import tkinter
import unittest
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1]
RUNTIME = PACKAGE / "controller" / "runtime"
MODES = [(f"cycle_state{n}", n * 5, min(n * 2, 5)) for n in range(1, 7)]


class CycleDangerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tcl = tkinter.Tcl()
        self.controller = (RUNTIME / "hybrid_gui.tcl").read_text(encoding="utf-8")
        self.tcl.eval((RUNTIME / "cycle_danger.tcl").read_text(encoding="utf-8"))
        first = self.controller.index("proc hybrid_median5")
        last = self.controller.index("proc hybrid_read_once", first)
        self.tcl.eval(self.controller[first:last])
        self.tcl.eval("""
            set reset_wl_sequence [lrepeat 10 2.5]
            set calls {}
            set read_batches {}
            proc cancel_check {} {}
            proc hybrid_wb_pwm {r c operation tag pulse wl} { lappend ::calls "$operation:pwm:$pulse:$wl" }
            proc hybrid_scan_pulse {r c operation tag pulse wl} { lappend ::calls "$operation:scan:$pulse:$wl" }
            proc hybrid_sense_read5 {r c stage} {
                if {[llength $::read_batches] == 0} { error "Unexpected pulse or confirmation read" }
                set ::last_values [lindex $::read_batches 0]
                set ::read_batches [lrange $::read_batches 1 end]
                return $::last_values
            }
        """)

    def test_controller_and_model_agree_on_profiles(self):
        sys.path.insert(0, str(PACKAGE))
        try:
            from model import plan, validate
            for mode, movement, neighbor in MODES:
                with self.subTest(mode=mode):
                    job = validate({"mode": mode})
                    limits = plan(job)["cycle_danger_zone"]
                    self.assertEqual((movement, movement, neighbor), (
                        limits["selected_set_delta_uS"], limits["selected_reset_delta_uS"],
                        limits["neighbor_set_delta_uS"],
                    ))
                    expected = self.tcl.splitlist(self.tcl.eval(f"dict get $cycle_thresholds {mode}"))
                    self.assertEqual((movement, neighbor), tuple(map(float, expected)))
            self.assertFalse(plan(validate({"mode": "set"}))["cycle_danger_zone"]["enabled"])
        finally:
            sys.path.pop(0)

    def test_tcl_entry_normalizes_each_cycle_before_hardware_access(self):
        start = self.controller.index("if {$argc != 10}")
        end = self.controller.index("set package_root ", start)
        preflight = self.controller[start:end]
        preflight = preflight.replace("source [file join $runtime_dir cycle_danger.tcl]", "")
        for mode, _, _ in MODES:
            with self.subTest(mode=mode):
                self.tcl.setvar("argv", (mode,"0","31","2.2","1.75","2.7","2.5","2400","1","0"*32))
                self.tcl.setvar("argc", 10)
                self.tcl.eval(preflight)
                self.assertEqual("cycle", self.tcl.eval("set requested_action"))
                self.assertEqual(mode.removeprefix("cycle_"), self.tcl.eval("set cycle_profile"))

    def test_reset_stops_on_target(self):
        self.tcl.eval("set read_batches {{139 139 139 139 140}}")
        result = self.tcl.eval("hybrid_cycle_program 0 31 reset 1 {170 170 170 170 170} 140")
        self.assertEqual("reset:pwm:1:2.5", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} passed"))

    def test_set_confirms_reversal_before_recovery(self):
        self.tcl.eval("set read_batches {{144 144 144 144 150} {143 143 143 144 144}}")
        result = self.tcl.eval("hybrid_cycle_program 0 31 set 1g1 {150 150 150 150 150} 180")
        self.assertEqual("set:pwm:1:0.44", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} wrong_way"))

    def test_reverse_set_falls_back_to_scan_and_stops_below_set_target(self):
        self.tcl.eval("""
            set read_batches {{144 144 144 144 144} {148 148 148 148 148}}
            set stages {}
            set values [dict create 31 {145 145 145 145 145}]
            set base [dict create row_values $values scans 1 recovery_operations 0 recovery_pwm_pulses 0 recovery_scan_pulses 0 recovered_cols {}]
            proc hybrid_clear_danger_zone {r c tag stage row_baseline recovered} {
                lappend ::stages $stage
                return [dict replace $::base row_values [dict create $c $::last_values]]
            }
            set result [dict create wrong_way 1 pwm_pulses 9 scan_pulses 0]
            lassign [hybrid_recover_reverse_set 0 31 1 1 175 $result $values $base] result guard
        """)
        self.assertEqual("set:pwm:10:1.75 set:scan:1:1.75", self.tcl.eval("set calls"))
        self.assertEqual("setrecovery1_pwmp10 setrecovery1_scanp1", self.tcl.eval("set stages"))
        self.assertEqual("0", self.tcl.eval("dict get $result passed"))
        self.assertEqual("148", self.tcl.eval("dict get $result median"))

    def test_neighbor_requires_reset_above_its_own_threshold(self):
        self.tcl.eval("""
            set disturb_delta_uS 5
            set base [dict create]
            for {set c 0} {$c < 32} {incr c} { dict set base $c {150 150 150 150 150} }
            set values [dict replace $base 4 {160 160 160 160 160} 7 {155 155 155 155 150} 8 {154 154 154 154 154}]
        """)
        self.assertEqual("7", self.tcl.eval("hybrid_danger_candidates 0 $values $base 4 {}"))
        self.tcl.eval("set read_batches {{149 149 149 149 149}}")
        result = self.tcl.eval("hybrid_recover_danger_cell 0 7 1 post1 1 {150 150 150 150 150} {155 155 155 155 155}")
        self.assertEqual("reset:pwm:1:2.5", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} passed"))


if __name__ == "__main__":
    unittest.main()
