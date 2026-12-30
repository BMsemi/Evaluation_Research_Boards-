import tkinter
from pathlib import Path
import unittest

from model import CYCLE_PROFILES, plan, validate

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "controller/runtime"



class FormingTests(unittest.TestCase):
    def setUp(self):
        self.tcl = tkinter.Tcl()
        self.source = (RUNTIME / "hybrid_gui.tcl").read_text(encoding="utf-8")
        self.tcl.eval((RUNTIME / "cycle_danger.tcl").read_text(encoding="utf-8"))
        start = self.source.index("proc hybrid_median5 ")
        end = self.source.index("if {$cycle_enabled}", start)
        self.tcl.eval(self.source[start:end])
        self.tcl.eval((RUNTIME / "forming.tcl").read_text(encoding="utf-8"))
        self.tcl.eval("""
            set setv 3.0
            set setwl 1.8
            set events {}
            set calls {}
            set neighbor_reads {}
            set final_row [dict create 31 64]
            set final_row_cells {}
            set requested_mode form
            set reset_wl_sequence {2.5 2.7 3.0 3.0 3.0 3.0 3.0 3.0 3.0 3.0}
            set last_wb_shunt [dict create baseline_clip 0 active_clip 0]
            set forming_shunt $last_wb_shunt
            set recovery_shunt $last_wb_shunt
            rename hybrid_wb_pwm hardware_wb_pwm
            rename puts original_puts
            proc puts {line} { lappend ::events $line }
            proc cancel_check {} {}
            proc hold_cpu {args} {}
            proc clock_profile {args} {}
            proc sense_profile {args} {}
            proc hybrid_form_neighbor_reads {r c stage} {
                lassign {100 150 100} row_value column_value second_row_value
                if {$stage ne "form_pre" && [llength $::neighbor_reads]} {
                    lassign [lindex $::neighbor_reads 0] row_value column_value second_row_value
                    if {$second_row_value eq ""} { set second_row_value 100 }
                    set ::neighbor_reads [lrange $::neighbor_reads 1 end]
                }
                set values [dict create {2 31} [lrepeat 5 $column_value]]
                for {set nc 0} {$nc < 32} {incr nc} {
                    if {$nc != $c} { dict set values [list $r $nc] [lrepeat 5 100] }
                }
                dict set values {0 9} [lrepeat 5 $row_value]
                dict set values {0 10} [lrepeat 5 $second_row_value]
                return $values
            }
            proc hybrid_wb_pwm {r c op tag pulse {wl {}} {pwm {}}} {
                if {$op eq "reset"} {
                    if {$wl ne ""} { error "PWM RESET derives WL from the pulse index" }
                    set wl [lindex $::reset_wl_sequence [expr {$pulse - 1}]]
                }
                if {$pwm eq ""} { set pwm [expr {$op eq "set" ? 0x10 : 0xF0}] }
                if {$op eq "reset"} { set ::last_wb_shunt $::recovery_shunt }
                if {$tag eq "1form"} { set ::last_wb_shunt $::forming_shunt }
                lappend ::calls [list $r $c $op $wl [format 0x%02X $pwm]]
            }
            rename hybrid_scan_pulse hardware_scan_pulse
            proc hybrid_scan_pulse {r c op tag pulse wl} {
                lappend ::calls [list $r $c $op $wl scan]
            }
            proc hybrid_read5 {r c stage} {
                if {[regexp {_cleanup_final_c([0-9]+)$} $stage -> nc]} {
                    lappend ::final_row_cells $nc
                    if {[dict exists $::final_row $nc]} { return [lrepeat 5 [dict get $::final_row $nc]] }
                    return [lrepeat 5 100]
                }
                if {![llength $::readings]} { error "Unexpected verification read" }
                set values [lindex $::readings 0]
                set ::readings [lrange $::readings 1 end]
                if {$values eq "invalid"} { error "Invalid scan verification" }
                return $values
            }
            proc hybrid_sense_read5 {r c stage} { return [hybrid_read5 $r $c $stage] }
        """)

    def run_form(self, readings, neighbor_reads=()):
        self.tcl.setvar("readings", tuple(tuple(row) for row in readings))
        self.tcl.setvar("neighbor_reads", tuple(tuple(row) for row in neighbor_reads))
        self.tcl.eval("hybrid_form 0 31")
        return self.tcl.eval("lindex $events end")

    def test_pass_is_strictly_greater_than_fifty_and_stops_the_pulses(self):
        outcome = self.run_form([[40] * 5, [90] * 5, [91, 91, 91, 91, 90]])
        self.assertIn("outcome=formed pulses=2", outcome)
        self.assertIn("delta_uS=51.000000", outcome)
        self.assertEqual("{0 31 set 0.44 scan} {0 31 set 1.09 scan}", self.tcl.eval("set calls"))

    def test_ineligible_when_any_initial_read_reaches_fifty(self):
        outcome = self.run_form([[38, 39, 39, 40, 50]])
        self.assertIn("outcome=ineligible pulses=0", outcome)
        self.assertEqual("", self.tcl.eval("set calls"))

    def test_column_only_disturbance_stops_further_pulses(self):
        outcome = self.run_form([[10] * 5, [25] * 5], [(100, 155)])
        self.assertIn("outcome=neighbor_disturbance pulses=1", outcome)
        self.assertIn("FORM_NEIGHBOR r2/c31", self.tcl.eval("set events"))
        self.assertEqual("1", self.tcl.eval("llength $calls"))

    def test_column_drift_allows_one_row_cleanup_pass_then_stops(self):
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [105] * 5, [100] * 5],
            [(105, 155), (106, 150)],
        )
        self.assertIn("outcome=neighbor_disturbance pulses=1", outcome)
        self.assertIn("recovery_rounds=1", outcome)
        self.assertEqual("{0 31 set 0.44 scan} {0 9 reset 2.5 0xF0}", self.tcl.eval("set calls"))
        self.assertEqual("{106 150}", self.tcl.eval("set neighbor_reads"))

    def test_column_cleanup_continues_after_valid_miss_and_scans_every_row_cell(self):
        self.tcl.eval("dict set final_row 9 106")
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5] + [[106] * 5] * 11 + [[94] * 5, [100] * 5],
            [(106, 155, 94)],
        )
        self.assertIn("outcome=neighbor_disturbance pulses=1", outcome)
        self.assertIn("recovery_rounds=1", outcome)
        self.assertEqual("13", self.tcl.eval("llength $calls"))
        self.assertEqual("0 10 set 0.44 0x10", self.tcl.eval("lindex $calls end"))
        self.assertEqual(" ".join(map(str, range(32))), self.tcl.eval("set final_row_cells"))
        events = self.tcl.eval("set events")
        self.assertIn("FORM_ROW_FINAL r0/c9 status=disturbed initial_uS=100.000000 final_uS=106.000000", events)
        self.assertIn("FORM_ROW_FINAL r0/c10 status=recovered initial_uS=100.000000 final_uS=100.000000", events)

    def test_column_cleanup_reports_rebound_and_in_band_target_miss(self):
        self.tcl.eval("dict set final_row 9 106; dict set final_row 10 99")
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [100] * 5, [94] * 5, [100] * 5],
            [(106, 155, 94)],
        )
        self.assertIn("outcome=neighbor_disturbance pulses=1", outcome)
        self.assertIn("FORM_ROW_FINAL r0/c9 status=disturbed", self.tcl.eval("set events"))
        self.assertIn("FORM_ROW_FINAL r0/c10 status=within_band", self.tcl.eval("set events"))
        self.assertEqual("3", self.tcl.eval("llength $calls"))

    def test_column_cleanup_stops_on_new_clipping(self):
        self.tcl.eval("set recovery_shunt [dict create baseline_clip 0 active_clip 1]")
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [100] * 5, [64] * 5], [(106, 155, 94)],
        )
        self.assertIn("outcome=neighbor_recovery_failed pulses=1", outcome)
        self.assertEqual("2", self.tcl.eval("llength $calls"))
        self.assertEqual("", self.tcl.eval("set final_row_cells"))

    def test_column_drift_with_no_recovery_budget_stops_immediately(self):
        self.tcl.eval("set danger_max_row_corrections 0")
        outcome = self.run_form([[10] * 5, [65] * 5], [(105, 155)])
        self.assertIn("outcome=neighbor_disturbance pulses=1", outcome)
        self.assertIn("recovery_rounds=0", outcome)
        self.assertEqual("{0 31 set 0.44 scan}", self.tcl.eval("set calls"))

    def test_upward_row_drift_is_reset_before_resuming_the_same_ramp(self):
        outcome = self.run_form(
            [[10] * 5, [62] * 5, [105] * 5, [100] * 5, [46] * 5, [64] * 5],
            [(105, 150), (100, 150), (100, 150)],
        )
        self.assertIn("outcome=formed pulses=2", outcome)
        self.assertIn("recovery_rounds=1", outcome)
        self.assertIn("delta_uS=54.000000", outcome)
        self.assertEqual(
            "{0 31 set 0.44 scan} {0 9 reset 2.5 0xF0} {0 31 set 1.09 scan}",
            self.tcl.eval("set calls"),
        )

    def test_downward_row_drift_is_set_and_formed_cell_is_not_pulsed_again(self):
        outcome = self.run_form(
            [[10] * 5, [59] * 5, [95] * 5, [100] * 5, [63] * 5],
            [(95, 150), (100, 150)],
        )
        self.assertIn("outcome=formed pulses=1", outcome)
        self.assertEqual("{0 31 set 0.44 scan} {0 9 set 0.44 0x10}", self.tcl.eval("set calls"))

    def test_recovery_drift_uses_the_immutable_neighbor_baseline(self):
        outcome = self.run_form(
            [[10] * 5, [30] * 5, [62] * 5, [106] * 5, [100] * 5, [63] * 5],
            [(103, 150), (106, 150), (100, 150)],
        )
        self.assertIn("outcome=formed pulses=2", outcome)
        self.assertIn("operation=reset round=1 target_uS=100", self.tcl.eval("set events"))

    def test_recovery_wrong_way_disallows_further_forming(self):
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [111] * 5, [111] * 5, [64] * 5],
            [(106, 150)],
        )
        self.assertIn("outcome=neighbor_recovery_failed pulses=1", outcome)
        self.assertEqual("{0 31 set 0.44 scan} {0 9 reset 2.5 0xF0}", self.tcl.eval("set calls"))

    def test_recovery_sweeps_stop_at_the_job_limit(self):
        self.tcl.eval("set danger_max_row_corrections 1")
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [100] * 5, [64] * 5],
            [(106, 150), (106, 150)],
        )
        self.assertIn("outcome=neighbor_recovery_limit pulses=1", outcome)
        self.assertEqual("2", self.tcl.eval("llength $calls"))

    def test_recovery_falls_back_to_scan_after_one_pwm_pulse(self):
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [106] * 5, [100] * 5, [64] * 5],
            [(106, 150), (100, 150)],
        )
        self.assertIn("outcome=formed pulses=1", outcome)
        self.assertEqual("{0 9 reset 2.5 0xF0} {0 9 reset 2.5 scan}", self.tcl.eval("lrange $calls 1 end"))

    def test_existing_clip_uses_valid_scans_to_confirm_or_fall_back(self):
        self.tcl.eval("set recovery_shunt [dict create baseline_clip 1 active_clip 1]")
        for after_pwm in (100, 106):
            with self.subTest(after_pwm=after_pwm):
                self.tcl.eval("set calls {}; set last_wb_shunt [dict create baseline_clip 0 active_clip 0]")
                # The optional scan RESET returns the neighbor to its original median.
                verification = [[after_pwm] * 5] + ([[100] * 5] if after_pwm == 106 else [])
                outcome = self.run_form(
                    [[10] * 5, [65] * 5, [106] * 5] + verification + [[64] * 5],
                    [(106, 150), (100, 150)],
                )
                self.assertIn("outcome=formed pulses=1", outcome)
                calls = "{0 9 reset 2.5 0xF0}"
                if after_pwm == 106:
                    calls += " {0 9 reset 2.5 scan}"
                self.assertEqual(calls, self.tcl.eval("lrange $calls 1 end"))

    def test_new_recovery_clip_hard_stops_even_if_the_low_voltage_reads_pass(self):
        self.tcl.eval("set recovery_shunt [dict create baseline_clip 0 active_clip 1]")
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5, [100] * 5, [64] * 5], [(106, 150)],
        )
        self.assertIn("outcome=neighbor_recovery_failed pulses=1", outcome)
        self.assertIn("baseline_clip=0 active_clip=1", self.tcl.eval("set events"))
        self.assertEqual("{0 9 reset 2.5 0xF0}", self.tcl.eval("lrange $calls 1 end"))

    def test_invalid_scan_verification_stops_without_a_fallback_pulse(self):
        self.tcl.eval("set recovery_shunt [dict create baseline_clip 1 active_clip 1]")
        with self.assertRaisesRegex(tkinter.TclError, "Invalid scan verification"):
            self.run_form([[10] * 5, [65] * 5, [106] * 5, ["invalid"]], [(106, 150)])
        self.assertEqual("{0 9 reset 2.5 0xF0}", self.tcl.eval("lrange $calls 1 end"))

    def test_recovery_scan_stops_at_ten_pulses(self):
        outcome = self.run_form(
            [[10] * 5, [65] * 5, [106] * 5] + [[106] * 5] * 11 + [[64] * 5], [(106, 150)],
        )
        self.assertIn("outcome=neighbor_recovery_failed pulses=1", outcome)
        self.assertEqual("12", self.tcl.eval("llength $calls"))
        self.assertEqual("0 9 reset 3.0 scan", self.tcl.eval("lindex $calls end"))

    def test_pwm_fallback_uses_the_full_bounded_sequence(self):
        outcome = self.run_form([[10] * 5] + [[25] * 5] * 6)
        self.assertIn("outcome=pulse_limit pulses=6", outcome)
        self.assertIn("pwm_pulses=3 scan_pulses=3", outcome)
        self.assertEqual(
            "{0 31 set 0.44 scan} {0 31 set 1.09 scan} {0 31 set 1.75 scan} "
            "{0 31 set 1.8 0x10} {0 31 set 1.8 0x20} {0 31 set 1.8 0x30}",
            self.tcl.eval("set calls"),
        )

    def test_pass_on_last_scan_pulse_skips_pwm_fallback(self):
        outcome = self.run_form([[10] * 5] + [[25] * 5] * 2 + [[65] * 5])
        self.assertIn("outcome=formed pulses=3", outcome)
        self.assertIn("pwm_pulses=0 scan_pulses=3", outcome)
        self.assertEqual("0 31 set 1.75 scan", self.tcl.eval("lindex $calls end"))

    def test_pwm_fallback_recovers_row_drift_before_resuming(self):
        outcome = self.run_form(
            [[10] * 5] + [[25] * 5] * 3 + [[62] * 5, [105] * 5, [100] * 5, [46] * 5, [64] * 5],
            [(100, 150)] * 3 + [(105, 150), (100, 150), (100, 150)],
        )
        self.assertIn("outcome=formed pulses=5", outcome)
        self.assertIn("recovery_rounds=1 pwm_pulses=2 scan_pulses=3", outcome)
        self.assertEqual(
            "{0 31 set 1.8 0x10} {0 9 reset 2.5 0xF0} {0 31 set 1.8 0x20}",
            self.tcl.eval("lrange $calls 3 end"),
        )

    def test_pwm_fallback_stops_on_selected_cell_clipping(self):
        self.tcl.eval("set forming_shunt [dict create baseline_clip 0 active_clip 1]")
        outcome = self.run_form([[10] * 5] + [[25] * 5] * 3 + [[65] * 5])
        self.assertIn("outcome=clipped pulses=4", outcome)
        self.assertIn("pwm_pulses=1 scan_pulses=3", outcome)

    def test_unconfirmed_crossing_stops_forming(self):
        outcome = self.run_form([[10] * 5, [20, 20, 20, 20, 61], [25] * 5])
        self.assertIn("outcome=unconfirmed pulses=1", outcome)

    def test_scan_forming_and_neighbor_recovery_use_separate_vcc(self):
        self.tcl.eval("""
            set form_enabled 1
            set set_program_v 2.2
            set hold 2400
            set scan_captures {}
            proc hold_cpu {args} {}
            proc scan_profile {args} {}
            proc hybrid_claim {args} {}
            proc power_mask_value {args} {}
            proc dac {ch voltage} { set ::scan_dac($ch) $voltage }
            proc scan_capture {r c op hold args} {
                lappend ::scan_captures [list $r $c $op $hold $::scan_dac(2) $::scan_dac(3)]
            }
            hardware_scan_pulse 0 31 set 1form 3 1.75
            hardware_scan_pulse 0 9 set 1form_p4_r1_c9 2 1.09
        """)
        self.assertEqual(
            "{0 31 1 2400 3.0 1.75} {0 9 1 2400 2.2 1.09}",
            self.tcl.eval("set scan_captures"),
        )
        self.tcl.eval("""
            set scan_reset_v 3.0
            set scan_reset_vcc 3.0
            set restored 0
            proc scan_profile {args} { incr ::restored }
            proc scan_capture {r c op hold label emit allow_program_clip} {
                if {!$allow_program_clip} { error "ADC clipping on a current-sense channel" }
            }
        """)
        with self.assertRaisesRegex(tkinter.TclError, "ADC clipping"):
            self.tcl.eval("hardware_scan_pulse 0 9 reset 1form_p4_r1_c9 1 2.5")
        self.assertEqual("1", self.tcl.eval("set restored"))

    def test_api_and_tcl_preflight_agree_on_the_selected_cell_profile(self):
        request = validate({"mode": "form", "row": 0, "col": 31})
        self.assertEqual((3.0, 1.8), (request["set_v"], request["set_wl"]))
        self.assertEqual(3.0, plan(request)["forming_profile"]["scan_set_v"])
        self.assertEqual(6, plan(request)["forming_pulses_max"])
        self.assertEqual(3, plan(request)["forming_pwm_pulses_max"])
        self.assertEqual(3, plan(request)["forming_scan_pulses_max"])
        self.assertIn("then scan SET, then PWM SET", plan(request)["program_order"])
        self.assertEqual(6 + 31 * 4 * 20, plan(request)["program_operations_max"])
        self.assertEqual(50, plan(request)["forming_profile"]["unformed_threshold_uS"])
        self.assertEqual(["0x10", "0x20", "0x30"], plan(request)["forming_profile"]["pwm_codes"])
        with self.assertRaisesRegex(ValueError, "single|one"):
            validate({"mode": "form", "cycles": 2})
        with self.assertRaisesRegex(ValueError, "voltage profile is fixed"):
            validate({"mode": "form", "set_v": 3.1})
        preflight = self.source[self.source.index("if {$argc != 10}"):self.source.index("set package_root ")]
        preflight = preflight.replace("source [file join $runtime_dir cycle_danger.tcl]", "")
        self.assertEqual((3.0, 3.0), (request["reset_v"], request["reset_wl"]))
        self.assertEqual([f"cycle_state{i}" for i in range(1, 7)], list(CYCLE_PROFILES))
        self.tcl.setvar("argv", ("form", 0, 31, 3.0, 1.8, 3.0, 3.0, 2400, 1, "0" * 32))
        self.tcl.eval("set argc [llength $argv]")
        self.tcl.eval(preflight)
        self.assertEqual("form", self.tcl.eval("set requested_action"))
        self.tcl.eval("lset argv 5 3.3")
        with self.assertRaisesRegex(tkinter.TclError, "Form requires one operation"):
            self.tcl.eval(preflight)
        self.assertIn('<option value="form">Form</option>', (ROOT / "gui/index.html").read_text(encoding="utf-8"))

    def test_pwm_form_and_recovery_use_separate_rails(self):
        self.tcl.eval("""
            set form_enabled 1
            set row 0
            set col 31
            set set_program_v 2.2
            set pwm_reset_v 3.0
            set captures {}
            proc hold_cpu {args} {}
            proc clock_profile {args} {}
            proc scan_profile {args} {}
            proc hybrid_claim {args} {}
            proc phase_p_profile {op vcc wl held} {
                lappend ::captures [list $op $vcc $wl]
            }
            proc wb_capture {r c op pwm args} {
                lappend ::captures [list $r $c [format 0x%02X $pwm]]
            }
            hardware_wb_pwm 0 31 set 1form 2 1.8 0x20
            hardware_wb_pwm 0 9 set 1form_p2_r1_c9 1 0.44
            hardware_wb_pwm 0 9 reset 1form_p2_r1_c9 2
        """)
        self.assertEqual(
            "{set 3.0 1.8} {0 31 0x20} {set 2.2 0.44} {0 9 0x10} {reset 3.0 2.7} {0 9 0xF0}",
            self.tcl.eval("set captures"),
        )
        with self.assertRaisesRegex(tkinter.TclError, "Invalid Form PWM step"):
            self.tcl.eval("hardware_wb_pwm 0 9 set 1form 2 1.8 0x20")
        self.tcl.eval("hardware_wb_pwm 0 31 set 1form 3 1.8 0x30")
        self.assertEqual("0 31 0x30", self.tcl.eval("lindex $captures end"))
        with self.assertRaisesRegex(tkinter.TclError, "Invalid Form PWM step"):
            self.tcl.eval("hardware_wb_pwm 0 31 set 1form 4 1.8 0x40")
