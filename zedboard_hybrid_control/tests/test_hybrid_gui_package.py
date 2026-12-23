import sys
import tkinter
import unittest
from pathlib import Path


PACKAGE = Path(__file__).resolve().parents[1]
CONTROLLER = PACKAGE / "controller" / "runtime" / "hybrid_gui.tcl"


class HybridGuiPackageTests(unittest.TestCase):
    def test_controller_is_complete_tcl(self):
        interp = tkinter.Tcl()
        self.assertEqual(1, interp.call("info", "complete", CONTROLLER.read_text()))

    def test_controller_has_no_machine_specific_source_path(self):
        text = CONTROLLER.read_text()
        self.assertIn("[file dirname [file normalize [info script]]]", text)
        self.assertNotIn("C:/Users/", text)

    def test_gui_uses_packaged_controller(self):
        text = (PACKAGE / "gui" / "server.py").read_text()
        self.assertIn('ROOT/"controller"/"runtime"/"hybrid_gui.tcl"', text)
        self.assertNotIn("remote_zedboard_array_control.tcl", text)
        self.assertNotIn("C:/Users/", text)
        self.assertNotIn("HostKeyAlias", text)

    def test_trace_keeps_complete_hybrid_cycle_and_both_pulse_transports(self):
        text = (PACKAGE / "gui" / "app.js").read_text()
        self.assertIn('r.kind === "wb" && ["set","reset"].includes(r.operation)', text)
        self.assertIn('transport:pulse?"scan":null', text)
        self.assertIn('transport:"wb"', text)
        self.assertIn('return pulses.slice(-512)', text)
        self.assertNotIn('?-512:-80', text)
        self.assertIn('SET ${setPulses} pulse', text)
        self.assertIn('RESET ${resetPulses} pulse', text)

    def test_fixed_hybrid_policy(self):
        text = CONTROLLER.read_text()
        self.assertIn("PWM SET:    DAC2 VCC_SET=2.0 V, DAC3 WL_SET=0.44/1.09/1.75 V", text)
        self.assertIn("SCAN SET:   DAC2 VCC_SET=2.0 V, DAC3 WL_SET=0.44/1.09/1.75 V", text)
        self.assertIn("PWM RESET:  DAC5 VCC_RESET=2.5 V, DAC4 WL_RESET=2.5 V", text)
        self.assertIn("SCAN RESET: DAC2 SL/VCC_SET=3.0 V, DAC3 WL_SET=2.5 V, OP_SET=0", text)
        self.assertIn("set pwm [expr {$operation eq \"set\" ? 0x10 : 0xF0}]", text)
        self.assertGreaterEqual(text.count("foreach wl {0.44 1.09 1.75}"), 2)
        self.assertIn("pwm_pulses", text)
        self.assertIn(
            "DAC_PROFILE hybrid_read d0=0 d1=0 d2=$read_voltage_v d3=2.5 "
            "d4=0 d5=0 d6=0 d14_vdda1=3.0",
            text,
        )
        self.assertNotIn(
            "DAC_PROFILE hybrid_read d0=0.4 d1=2.5", text
        )
        self.assertIn(
            "foreach {ch value} [list 0 0 1 0 2 $scan_reset_v 3 $wl 4 0 5 0 6 0 14 3.0] { dac $ch $value }\n"
            "        power_mask_value 0x01F3",
            text,
        )
        self.assertGreaterEqual(text.count("14 3.0"), 4)
        self.assertIn("clock_profile 10", text)
        self.assertIn("clock_profile 2", text)
        self.assertIn("SET eligibility is decided only from the first pre-SET", text)
        self.assertIn("initial_set_guard=1", text)
        self.assertIn("already_set 1 protected 1", text)
        self.assertIn("if {$source_median <= $safety_floor_uS}", text)
        self.assertIn("EVENT RESET already protected", text)
        self.assertNotIn("!$below_floor", text)
        self.assertIn("initial_safety_pass=1", text)

    def test_gui_replaces_cycle_with_two_states(self):
        html = (PACKAGE / "gui" / "index.html").read_text()
        self.assertNotIn('option value="cycle"', html)
        self.assertIn('option value="cycle_state1">Cycle state1', html)
        self.assertIn('option value="cycle_state2">Cycle state2', html)

    def test_cycle_order_is_reset_then_set(self):
        text = CONTROLLER.read_text()
        cycle = text[text.index("            cycle {"):]
        reset_call = cycle.index("set reset_result [cycle_danger_reset_once")
        set_call = cycle.index("set set_result [cycle_danger_guarded_set")
        self.assertLess(reset_call, set_call)
        self.assertIn("reset_median=", cycle)
        self.assertIn("set_median=", cycle)

    def test_cycle_state_is_normalized_before_imported_runtime_reparses_argv(self):
        text = CONTROLLER.read_text()
        self.assertLess(text.index("lset argv 0 $requested_action"),
                        text.index("uplevel #0"))

    def test_model_accepts_documented_defaults(self):
        sys.path.insert(0, str(PACKAGE))
        try:
            from model import DEFAULTS, validate
            result = validate(dict(DEFAULTS))
        finally:
            sys.path.pop(0)
        self.assertEqual("read", result["mode"])
        self.assertEqual((2.0, 1.75), (result["set_v"], result["set_wl"]))
        self.assertEqual((2.5, 2.5), (result["reset_v"], result["reset_wl"]))

    def test_model_locks_each_cycle_voltage_profile(self):
        sys.path.insert(0, str(PACKAGE))
        try:
            from model import validate
            state1 = validate({"mode": "cycle_state1"})
            state2 = validate({"mode": "cycle_state2"})
        finally:
            sys.path.pop(0)
        self.assertEqual((2.0, 1.75, 2.5, 2.5),
                         tuple(state1[key] for key in ("set_v", "set_wl", "reset_v", "reset_wl")))
        self.assertEqual((2.2, 1.75, 3.3, 3.0),
                         tuple(state2[key] for key in ("set_v", "set_wl", "reset_v", "reset_wl")))

    def test_gui_launcher_uses_customer_configuration(self):
        text = (PACKAGE / "gui" / "start_gui.ps1").read_text()
        self.assertIn('"customer_config.json"', text)
        self.assertIn("ConvertFrom-Json", text)
        self.assertIn("$config.vivado", text)
        self.assertIn("$config.jtag_target", text)


if __name__ == "__main__":
    unittest.main()
