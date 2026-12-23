import sys
import tkinter
import unittest
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1]
POLICY = PACKAGE / "controller" / "runtime" / "cycle_danger.tcl"
CONTROLLER = PACKAGE / "controller" / "runtime" / "hybrid_gui.tcl"


def row_dict(default=150.0, overrides=None):
    overrides = overrides or {}
    parts = []
    for col in range(32):
        value = overrides.get(col, default)
        parts.extend((str(col), "{" + " ".join([str(value)] * 5) + "}"))
    return "dict create " + " ".join(parts)


def load_policy(interp):
    interp.eval(
        """
        proc hybrid_median5 {values} { return [lindex [lsort -real $values] 2] }
        proc hybrid_vote_ge {values threshold} {
            set count 0
            foreach value $values { if {$value >= $threshold} { incr count } }
            return [expr {$count >= 4 && [hybrid_median5 $values] >= $threshold}]
        }
        proc hybrid_vote_le {values threshold} {
            set count 0
            foreach value $values { if {$value <= $threshold} { incr count } }
            return [expr {$count >= 4 && [hybrid_median5 $values] <= $threshold}]
        }
        """
    )
    interp.eval("set reset_wl_sequence {2.5 2.5 2.5 2.5 2.5 2.5 2.5 2.5 2.5 2.5}")
    interp.call("source", str(POLICY))


class CycleDangerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tcl = tkinter.Tcl()
        load_policy(self.tcl)

    def test_policy_is_complete_and_cycle_only(self):
        self.assertEqual(1, self.tcl.call("info", "complete", POLICY.read_text()))
        self.assertEqual("5.0", self.tcl.eval("set cycle_set_delta_target_uS"))
        self.assertEqual("5.0", self.tcl.eval("set cycle_reset_delta_target_uS"))
        self.assertEqual("2.0", self.tcl.eval("set cycle_danger_delta_uS"))
        controller = CONTROLLER.read_text()
        self.assertIn("cycle_danger_reset_once", controller)
        self.assertIn("cycle_danger_guarded_set", controller)
        standalone_set = controller[controller.index("            set {"):controller.index("            reset {")]
        standalone_reset = controller[controller.index("            reset {"):controller.index("            cycle {")]
        self.assertIn("hybrid_set $row $col", standalone_set)
        self.assertIn("hybrid_reset $row $col", standalone_reset)

    def test_cycle_set_exhausts_ten_pwm_and_ten_scan_pulses(self):
        self.tcl.eval(
            """
            set calls {}
            proc hybrid_wb_pwm {r c operation tag pulse wl} { lappend ::calls "wb:$wl" }
            proc hybrid_scan_pulse {r c operation tag pulse wl} { lappend ::calls "scan:$wl" }
            proc hybrid_sense_read5 {r c stage} { return {161 161 161 161 161} }
            """
        )
        result = self.tcl.eval("cycle_danger_set_once 0 30 1 {150 150 150 150 150}")
        calls = self.tcl.eval("set calls").split()
        self.assertEqual(20, len(calls))
        self.assertEqual(["wb:0.44", "wb:1.09", "wb:1.75"], calls[:3])
        self.assertEqual(["scan:0.44", "scan:1.09", "scan:1.75"], calls[10:13])
        self.assertEqual("10", self.tcl.eval(f"dict get {{{result}}} pwm_pulses"))
        self.assertEqual("10", self.tcl.eval(f"dict get {{{result}}} scan_pulses"))
        self.assertEqual("155.0", self.tcl.eval(f"dict get {{{result}}} target"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} passed"))

    def test_cycle_reset_exhausts_ten_pwm_and_ten_scan_pulses(self):
        self.tcl.eval(
            """
            set calls {}
            proc hybrid_wb_pwm {r c operation tag pulse args} { lappend ::calls wb }
            proc hybrid_scan_pulse {r c operation tag pulse wl} { lappend ::calls scan }
            proc hybrid_sense_read5 {r c stage} { return {239 239 239 239 239} }
            """
        )
        result = self.tcl.eval("cycle_danger_reset_once 0 30 1 {250 250 250 250 250}")
        self.assertEqual(20, len(self.tcl.eval("set calls").split()))
        self.assertEqual("10", self.tcl.eval(f"dict get {{{result}}} pwm_pulses"))
        self.assertEqual("10", self.tcl.eval(f"dict get {{{result}}} scan_pulses"))
        self.assertEqual("245.0", self.tcl.eval(f"dict get {{{result}}} target"))
        self.assertEqual("1", self.tcl.eval(f"dict get {{{result}}} passed"))

    def test_two_us_neighbor_threshold_excludes_selected_cell(self):
        self.tcl.eval(f"set baseline [{row_dict()}]")
        self.tcl.eval(f"set values [{row_dict(overrides={4: 250.0, 7: 152.0, 8: 151.9})}]")
        candidates = self.tcl.eval(
            "cycle_danger_candidates 0 $values $baseline 4 [dict create]"
        ).split()
        self.assertEqual(["7"], candidates)

    def test_recovery_can_continue_beyond_three_attempts(self):
        self.tcl.eval(
            """
            set recovery_calls 0
            proc cycle_danger_reset_once {r c tag values} {
                incr ::recovery_calls
                set next [expr {$::recovery_calls < 7 ? 160 : 149}]
                set values [list $next $next $next $next $next]
                return [dict create passed 0 pwm_pulses 10 scan_pulses 10 values $values median $next]
            }
            """
        )
        result = self.tcl.eval(
            "cycle_danger_recover_cell 0 7 1 post 1 {150 150 150 150 150} {160 160 160 160 160}"
        )
        self.assertEqual("7", self.tcl.eval("set recovery_calls"))
        self.assertEqual("7", self.tcl.eval(f"dict get {{{result}}} attempts"))
        self.assertEqual("70", self.tcl.eval(f"dict get {{{result}}} pwm_pulses"))
        self.assertEqual("70", self.tcl.eval(f"dict get {{{result}}} scan_pulses"))

    def test_model_exposes_cycle_policy_without_changing_standalone_plan(self):
        sys.path.insert(0, str(PACKAGE))
        try:
            from model import DEFAULTS, plan, validate
            set_plan = plan(DEFAULTS | {"mode": "set"})
            state1_plan = plan(validate({"mode": "cycle_state1", "cycles": 2}))
            state2_plan = plan(validate({"mode": "cycle_state2", "cycles": 2}))
        finally:
            sys.path.pop(0)
        self.assertEqual(4, set_plan["program_operations_max"])
        self.assertFalse(set_plan["cycle_danger_zone"]["enabled"])
        self.assertEqual(80, state1_plan["program_operations_max"])
        self.assertEqual(2.0, state1_plan["cycle_danger_zone"]["neighbor_set_delta_uS"])
        self.assertEqual(5.0, state1_plan["cycle_danger_zone"]["selected_set_delta_uS"])
        self.assertEqual(4.0, state2_plan["cycle_danger_zone"]["neighbor_set_delta_uS"])
        self.assertEqual(10.0, state2_plan["cycle_danger_zone"]["selected_set_delta_uS"])

    def test_profile_switch_updates_thresholds(self):
        self.tcl.eval("cycle_danger_configure state2")
        self.assertEqual("10.0", self.tcl.eval("set cycle_set_delta_target_uS"))
        self.assertEqual("10.0", self.tcl.eval("set cycle_reset_delta_target_uS"))
        self.assertEqual("4.0", self.tcl.eval("set cycle_danger_delta_uS"))


if __name__ == "__main__":
    unittest.main()
