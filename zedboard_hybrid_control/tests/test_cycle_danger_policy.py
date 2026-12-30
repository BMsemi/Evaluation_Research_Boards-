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
        first = self.controller.index("proc hybrid_set ")
        last = self.controller.index("if {$cycle_enabled}", first)
        self.tcl.eval(self.controller[first:last])
        self.tcl.eval("""
            set reset_wl_sequence [lrepeat 10 2.5]
            set safety_floor_uS 102.0
            set already_set_threshold_uS 200.0
            set disturb_delta_uS 5.0
            set calls {}
            set read_batches {}
            proc cancel_check {} {}
            proc hybrid_wb_pwm {r c operation tag pulse {wl {}}} {
                if {[info exists ::requested_mode] && $::requested_mode in {set reset} && $operation eq "reset"} {
                    if {$wl ne ""} { error "PWM RESET derives WL from the pulse index" }
                    set wl [lindex $::reset_wl_sequence [expr {$pulse - 1}]]
                }
                lappend ::calls "$operation:pwm:$pulse:$wl"
            }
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
            standalone_set = plan(validate({"mode": "set"}))
            standalone_reset = plan(validate({"mode": "reset"}))
            self.assertEqual(5.0, standalone_set["cycle_danger_zone"]["neighbor_set_delta_uS"])
            self.assertTrue(standalone_set["standalone_guardrails"]["set_reverse_recovery"])
            self.assertFalse(standalone_reset["cycle_danger_zone"]["enabled"])
            self.assertFalse(standalone_reset["standalone_guardrails"]["set_reverse_recovery"])
            self.assertEqual(20, standalone_set["program_operations_max"])
            self.assertEqual(20, standalone_reset["program_operations_max"])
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
        self.tcl.eval("set requested_mode cycle_state1; set read_batches {{139 139 139 139 140}}")
        result = self.tcl.eval("hybrid_cycle_program 0 31 reset 1 {170 170 170 170 170} 140")
        self.assertEqual("reset:pwm:1:2.5", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} passed"))

    def test_standalone_set_preserves_target_and_recovers_a_disturbed_neighbor(self):
        self.tcl.eval("""
            set requested_mode set
            set read_batches {{204 204 204 204 204} {150 150 150 150 150}}
            proc hybrid_read_row5 {r stage} {
                set values [dict create]
                for {set c 0} {$c < 32} {incr c} { dict set values $c [lrepeat 5 150] }
                if {$stage ne "cy1_danger_pre_baseline"} { dict set values 31 [lrepeat 5 204] }
                if {$stage eq "cy1_danger_post1_sweep1"} { dict set values 7 [lrepeat 5 156] }
                return $values
            }
            set result [hybrid_set 0 31 1 [lrepeat 5 150]]
        """)
        self.assertEqual("set:pwm:1:0.44 reset:pwm:1:2.5", self.tcl.eval("set calls"))
        self.assertEqual("200.0", self.tcl.eval("dict get $result target"))
        self.assertEqual("1", self.tcl.eval("dict get $result passed"))
        self.tcl.eval("set calls {}; set result [hybrid_set 0 31 1 [lrepeat 5 200]]")
        self.assertEqual("", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval("dict get $result already_set"))

    def test_standalone_set_recovers_direction_within_its_budget(self):
        self.tcl.eval("""
            set requested_mode set
            set read_batches {{144 144 144 144 144} {143 143 143 143 143} {148 148 148 148 148}}
            set stages {}
            proc hybrid_read_row5 {r stage} { return [dict create 31 [lrepeat 5 150]] }
            proc hybrid_clear_danger_zone {r c tag stage row_baseline recovered} {
                lappend ::stages $stage
                return [dict create row_values [dict create $c $::last_values] scans 1 recovery_operations 0 recovery_pwm_pulses 0 recovery_scan_pulses 0 recovered_cols {}]
            }
            set result [hybrid_set 0 31 1 [lrepeat 5 150]]
        """)
        self.assertEqual("set:pwm:1:0.44 set:pwm:2:0.44", self.tcl.eval("set calls"))
        self.assertEqual("post1 setrecovery1_pwmp2", self.tcl.eval("set stages"))
        self.assertEqual("1", self.tcl.eval("dict get $result wrong_way"))
        self.assertEqual("0", self.tcl.eval("dict get $result passed"))

    def test_standalone_reset_preserves_safety_floor_and_stops_wrong_way(self):
        self.tcl.eval("""
            set requested_mode reset
            set protected [hybrid_reset 0 31 1 [lrepeat 5 102] 102]
        """)
        self.assertEqual("1", self.tcl.eval("dict get $protected protected"))
        self.assertEqual("", self.tcl.eval("set calls"))
        self.tcl.eval("""
            set read_batches {{177 177 177 177 177} {176 176 176 176 176}}
            set result [hybrid_reset 0 31 1 [lrepeat 5 170] 170]
        """)
        self.assertEqual("reset:pwm:1:2.5", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval("dict get $result wrong_way"))
        self.assertEqual("0", self.tcl.eval("dict get $result passed"))

    def test_standalone_reset_preserves_minimum_drop_and_exhausted_acceptance(self):
        self.tcl.eval("""
            set requested_mode reset
            set read_batches {{101 101 101 101 101} {96 96 96 96 96}}
            set result [hybrid_reset 0 31 1 [lrepeat 5 106] 106]
        """)
        self.assertEqual("reset:pwm:1:2.5 reset:pwm:2:2.5", self.tcl.eval("set calls"))
        self.assertEqual("1", self.tcl.eval("dict get $result passed"))
        self.tcl.eval("""
            set read_batches [lrepeat 20 [lrepeat 5 155]]
            set result [hybrid_reset 0 31 1 [lrepeat 5 170] 170]
        """)
        self.assertEqual("10 10 1", self.tcl.eval(
            "list [dict get $result pwm_pulses] [dict get $result scan_pulses] [dict get $result passed]",
        ))

    def test_set_confirms_reversal_before_recovery(self):
        self.tcl.eval("set requested_mode cycle_state1; set read_batches {{144 144 144 144 150} {143 143 143 144 144}}")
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
