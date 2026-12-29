# ZedBoard chip-2 FPGA runtime controller used by the local GUI and AI runner.
#
# Public GUI operations include read/set/reset/form/column/array plus six
# cycle states. The hidden
# sense operation is read-only and is available for diagnostic AI runs.
# Programming is
# internally ordered as scan-read -> WB PWM -> scan-read -> bounded scan
# fallback -> scan-read.  The GUI does not expose the transport choice.
# Every cycle is deliberately RESET first and SET second.  This leaves the
# requested cycle endpoint in SET while preserving a comparable five-read
# verification record after each programming direction.
#
# Standalone operations use these fixed rails:
#   SCAN READ:  DAC2 VCC_SET=0.4 V, DAC3 WL_SET=2.5 V; all other operation rails=0 V
#   PWM SET:    DAC2 VCC_SET=2.0 V, DAC3 WL_SET=0.44/1.09/1.75 V; others=0 V
#   SCAN SET:   DAC2 VCC_SET=2.0 V, DAC3 WL_SET=0.44/1.09/1.75 V; others=0 V
#   PWM RESET:  DAC5 VCC_RESET=2.5 V, DAC4 WL_RESET=2.5 V; others=0 V
#   SCAN RESET: DAC2 SL/VCC_SET=3.0 V, DAC3 WL_SET=2.5 V, OP_SET=0; others=0 V
# All cycle states use read 0.3/2.5 V, SET VCC 2.2 V with the same WL steps,
# and PWM/scan RESET at 2.7 V VCC and 2.5 V WL.
# Established PWM codes are SET=0x10 and RESET=0xF0.
# After every job, standby writes 0 V only to DAC2 VCC_SET, DAC3 WL_SET,
# DAC4 WL_RESET, DAC5 VCC_RESET, and DAC14 VDDA1. Other DACs are untouched.

if {$argc != 10} { error "Expected: mode row col setV setWL resetV resetWL hold cycles jobID" }
lassign $argv requested_action row col setv setwl resetv resetwl hold cycles jobid
set requested_mode $requested_action
set runtime_dir [file dirname [file normalize [info script]]]
source [file join $runtime_dir cycle_danger.tcl]
set cycle_enabled [dict exists $cycle_thresholds $requested_mode]
set form_enabled [expr {$requested_mode eq "form"}]
if {!$cycle_enabled && $requested_mode ni {check read sense column array set reset form}} {
    error "Unsupported ZedBoard operation: $requested_mode"
}
foreach v [list $row $col] {
    if {![string is integer -strict $v] || $v < 0 || $v > 31} { error "Cell outside 32x32" }
}
if {$cycle_enabled} {
    if {$setv != 2.2 || $setwl != 1.75 || $resetv != 2.7 || $resetwl != 2.5} {
        error "$requested_mode requires SET 2.2/1.75 V and RESET 2.7/2.5 V"
    }
    set requested_action cycle
    set cycle_profile [string range $requested_mode 6 end]
} elseif {$form_enabled} {
    if {$setv != 3.0 || $setwl != 1.8 || $resetv != 3.0 || $resetwl != 3.0 || $cycles ne "1"} {
        error "Form requires one operation at SET VCC 3.0 V, PWM WL 1.8 V, and recovery RESET 3.0/3.0 V maximum"
    }
} else {
    if {$setv != 2.0 || $setwl != 1.75 || $resetv != 2.5 || $resetwl != 2.5} {
        error "Hybrid GUI rails require SET VCC 2.0 V / WL max 1.75 V and RESET 2.5/2.5 V"
    }
    set cycle_profile standalone
}
if {![string is integer -strict $hold] || $hold != 2400 ||
    ![string is integer -strict $cycles] || $cycles < 1 || $cycles > 10 ||
    ![regexp {^[a-f0-9]{32}$} $jobid]} { error "Invalid pulse, cycle count or job ID" }

set package_root [file normalize [file join $runtime_dir .. ..]]
set hw_server_url [expr {[info exists ::env(SENSEEVAL_HW_SERVER)] ? $::env(SENSEEVAL_HW_SERVER) : "localhost:3121"}]
set hw_target_pattern [expr {[info exists ::env(SENSEEVAL_HW_TARGET)] ? $::env(SENSEEVAL_HW_TARGET) : "localhost:3121/xilinx_tcf/Digilent/210248650893"}]
set hw_target_frequency 1000000
set hw_part xc7z020
set probes_file [file join $package_root fpga prebuilt zedboard_adc_capture.ltx]
set fmc_mux_address 0x74
set fmc_mux_value 0x04
set fmc_mux_bypass 1

# Load the validated v2 controller procedures but not its frozen five-cycle
# main.  The generated frozen-policy include is replaced by this wrapper's
# exact operation/rail checks above.
set controller_path [file join $runtime_dir control_fresh.tcl]
set fh [open $controller_path r]
set controller_source [read $fh]
close $fh
regsub -line {^set here .*$} $controller_source "set here {$runtime_dir}" controller_source
set frozen_allow {if {$action ni {cycling_screen cycling_run customer_idle}} {error "Only frozen cycling operations allowed"}}
set gui_allow {if {$action ni {check read sense column array set reset cycle form}} {error "Only hybrid GUI operations allowed"}}
set controller_source [string map [list $frozen_allow $gui_allow] $controller_source]
set policy_line {source [file join $here fresh_policy.tcl]}
set controller_source [string map [list $policy_line {# Fixed GUI policy validated by wrapper.}] $controller_source]
set marker {source [file join $here cycling.tcl]}
set marker_index [string first $marker $controller_source]
if {$marker_index < 0} { error "Controller cycling-main marker not found" }
lset argv 0 $requested_action
set action $requested_action
uplevel #0 [string range $controller_source 0 [expr {$marker_index - 1}]]

set gui_run_dir [file join $package_root runs]
file mkdir $gui_run_dir
set stopfile [file join $gui_run_dir "$jobid.stop"]
set restoring 0
set safety_floor_uS 102.0
set already_set_threshold_uS 200.0
set read_voltage_v [expr {$cycle_enabled || $form_enabled ? 0.3 : 0.4}]
set set_program_v $setv
set pwm_reset_v $resetv
set scan_reset_v [expr {$cycle_enabled ? $resetv : 3.0}]
set reset_wl_sequence [lrepeat 10 $resetwl]
if {$form_enabled} {
    # Forming uses the configured SET VCC. Neighbor SET uses the cycle profile.
    set set_program_v 2.2
    set reset_wl_sequence {2.5 2.7 3.0 3.0 3.0 3.0 3.0 3.0 3.0 3.0}
    source [file join $runtime_dir forming.tcl]
}

# Scan-debug READ, SET, and RESET share DAC2 VCC_SET and DAC3 WL_SET.  This
# fixed, non-programming read profile is used for initial reads and every
# post-pulse verification so displayed conductance values are comparable.
rename scan_profile base_scan_profile
proc scan_profile {{cpu_already_held 0}} {
    global read_voltage_v
    if {$cpu_already_held ni {0 1}} { error "Invalid CPU-held flag" }
    if {!$cpu_already_held} { hold_cpu }
    foreach {ch value} [list 0 0 1 0 2 $read_voltage_v 3 2.5 4 0 5 0 6 0 9 0.9 10 0.9 11 0.6 12 1.6 13 1.0 14 3.0] {
        dac $ch $value
    }
    power_mask_value 0x01D0
    puts "DAC_PROFILE hybrid_read d0=0 d1=0 d2=$read_voltage_v d3=2.5 d4=0 d5=0 d6=0 d14_vdda1=3.0 mask=0x01D0"; flush stdout
}

# Read-only diagnostic profile for the SET/R10 sense path.  No scan or WB
# programming command is issued; the outer cleanup restores the same
# low-voltage scan-read profile.
proc sense_profile {{cpu_already_held 0}} {
    global read_voltage_v
    if {$cpu_already_held ni {0 1}} { error "Invalid CPU-held flag" }
    if {!$cpu_already_held} { hold_cpu }
    foreach {ch value} [list 0 0 1 0 2 $read_voltage_v 3 2.5 4 0 5 0 6 0 9 0.9 10 0.9 11 0.6 12 1.6 13 1.0 14 3.0] {
        dac $ch $value
    }
    power_mask_value 0x01D0
    puts "DAC_PROFILE sense_read d0=0 d1=0 d2=$read_voltage_v d3=2.5 d4=0 d5=0 d6=0 d14_vdda1=3.0 mask=0x01D0"; flush stdout
}

proc hybrid_median5 {values} { return [lindex [lsort -real $values] 2] }
proc hybrid_vote_ge {values threshold} {
    set count 0
    foreach value $values { if {$value >= $threshold} { incr count } }
    return [expr {$count >= 4 && [hybrid_median5 $values] >= $threshold}]
}
proc hybrid_vote_gt {values threshold} {
    set count 0
    foreach value $values { if {$value > $threshold} { incr count } }
    return [expr {$count >= 4 && [hybrid_median5 $values] > $threshold}]
}
proc hybrid_vote_le {values threshold} {
    set count 0
    foreach value $values { if {$value <= $threshold} { incr count } }
    return [expr {$count >= 4 && [hybrid_median5 $values] <= $threshold}]
}
proc hybrid_read_once {r c label} {
    global hold read_voltage_v
    lassign [ramp_read $r $c $label] pair current_uA
    emit_scan $r $c $label $hold $pair
    return [expr {$current_uA / $read_voltage_v}]
}
proc hybrid_read5 {r c stage} {
    global read_voltage_v
    set values {}
    for {set k 1} {$k <= 5} {incr k} {
        cancel_check
        lappend values [hybrid_read_once $r $c "${stage}_${k}"]
    }
    set median [hybrid_median5 $values]
    puts "EVENT $stage median=[format %.6f $median]uS read_v=$read_voltage_v"; flush stdout
    return $values
}
proc hybrid_sense_read5 {r c stage} {
    hold_cpu
    clock_profile 2
    sense_profile 1
    return [hybrid_read5 $r $c $stage]
}
proc hybrid_claim {r c transport operation cycle_index pulse_index} {
    global gui_run_dir jobid
    set label "r${r}_c${c}_${transport}_${operation}_cy${cycle_index}_p${pulse_index}"
    set path [file join $gui_run_dir "${jobid}_${label}.claim"]
    set fh [open $path {WRONLY CREAT EXCL}]
    puts $fh "job=$jobid label=$label time_ms=[clock milliseconds]"
    flush $fh
    close $fh
    puts "EVENT pulse claimed $label"; flush stdout
}

proc hybrid_wb_pwm {r c operation cycle_index {pulse_index 1} {set_wl {}} {form_pwm {}}} {
    global set_program_v pwm_reset_v reset_wl_sequence
    set pwm [expr {$operation eq "set" ? 0x10 : 0xF0}]
    if {$form_pwm ne ""} {
        global form_enabled row col setv setwl
        if {!$form_enabled || $operation ne "set" || $r != $row || $c != $col ||
            $cycle_index ne "1form" || $set_wl != $setwl || $pulse_index < 1 ||
            $pulse_index > 50 || $form_pwm != min(0xF0, 0x10 * $pulse_index)} {
            error "Invalid Form PWM step"
        }
        set pwm $form_pwm
        set vcc $setv
        set wl $setwl
    } elseif {$operation eq "set"} {
        if {$set_wl ni {0.44 1.09 1.75}} { error "Invalid PWM SET WL step" }
        set vcc $set_program_v
        set wl $set_wl
    } elseif {$operation eq "reset"} {
        if {$pulse_index < 1 || $pulse_index > 10 || $set_wl ne {}} { error "Invalid PWM RESET step" }
        set vcc $pwm_reset_v
        set wl [lindex $reset_wl_sequence [expr {$pulse_index-1}]]
    } else {
        error "Invalid PWM programming operation"
    }
    hold_cpu 1
    clock_profile 10
    phase_p_profile $operation $vcc $wl 1
    hybrid_claim $r $c wb_pwm $operation $cycle_index $pulse_index
    puts "EVENT PWM [string toupper $operation] begin r$r/c$c pwm=[format 0x%02X $pwm] VCC=$vcc V WL=$wl V"; flush stdout
    wb_capture $r $c $operation $pwm 0
    puts "EVENT PWM [string toupper $operation] complete r$r/c$c"; flush stdout
    hold_cpu
    clock_profile 2
    scan_profile 1
}

proc hybrid_scan_pulse {r c operation cycle_index pulse_index wl} {
    global hold set_program_v scan_reset_v reset_wl_sequence form_enabled setv
    hold_cpu
    if {$operation eq "set"} {
        if {$wl ni {0.44 1.09 1.75}} { error "Invalid scan SET WL step" }
        set vcc $set_program_v
        if {[info exists form_enabled] && $form_enabled && $cycle_index eq "1form"} {
            set vcc $setv
        }
        foreach {ch value} [list 0 0 1 0 2 $vcc 3 $wl 4 0 5 0 6 0 14 3.0] { dac $ch $value }
        power_mask_value 0x01F3
        set opbit 1
        set pulse_label set_pulse
    } elseif {$operation eq "reset"} {
        if {$pulse_index < 1 || $pulse_index > 10 || $wl ni $reset_wl_sequence} { error "Invalid scan RESET step" }
        foreach {ch value} [list 0 0 1 0 2 $scan_reset_v 3 $wl 4 0 5 0 6 0 14 3.0] { dac $ch $value }
        power_mask_value 0x01F3
        set opbit 0
        set pulse_label reset_pulse
        set vcc $scan_reset_v
    } else {
        error "Invalid scan programming operation"
    }
    hybrid_claim $r $c scan $operation $cycle_index $pulse_index
    puts "EVENT SCAN [string toupper $operation] begin r$r/c$c VCC=$vcc V WL=$wl V hold=$hold"; flush stdout
    # Vivado 2022.2 embeds Tcl 8.5, which does not provide Tcl 8.6's
    # try/finally command.  Preserve the pulse error while always returning the
    # board to the scan-read profile.
    # Form recovery RESET starts from valid scans. A clipped programming
    # frame on the R9/R10/R11 channels must halt recovery.
    set allow_program_clip [expr {!($operation eq "reset" && [string match "1form_*" $cycle_index])}]
    set pulse_outcome [catch {
        scan_capture $r $c $opbit $hold $pulse_label 1 $allow_program_clip
    } pulse_message pulse_options]
    set restore_outcome [catch {
        hold_cpu
        scan_profile 1
    } restore_message restore_options]
    if {$pulse_outcome} { return -options $pulse_options $pulse_message }
    if {$restore_outcome} { return -options $restore_options $restore_message }
    puts "EVENT SCAN [string toupper $operation] complete r$r/c$c"; flush stdout
}

proc hybrid_set {r c cycle_index baseline_values} {
    global already_set_threshold_uS
    set source_median [hybrid_median5 $baseline_values]
    set target $already_set_threshold_uS
    # SET eligibility is decided only from the first pre-SET five-read state.
    # Later reads verify this fixed target; they never become a new baseline.
    if {[hybrid_vote_ge $baseline_values $target]} {
        puts "EVENT SET already confirmed r$r/c$c median=[format %.6f $source_median]uS threshold=[format %.6f $target]uS; programming skipped"; flush stdout
        return [dict create passed 1 already_set 1 protected 1 pwm_passed 0 pwm_pulses 0 scan_pulses 0 median $source_median target $target values $baseline_values]
    }
    set values $baseline_values
    set pwm_pulses 0
    set pwm_passed 0
    foreach wl {0.44 1.09 1.75} {
        incr pwm_pulses
        hybrid_wb_pwm $r $c set $cycle_index $pwm_pulses $wl
        set values [hybrid_sense_read5 $r $c "cy${cycle_index}_after_pwm_set_${pwm_pulses}_sense"]
        set pwm_passed [hybrid_vote_ge $values $target]
        if {$pwm_passed} { break }
    }
    set scan_pulses 0
    if {!$pwm_passed} {
        foreach wl {0.44 1.09 1.75} {
            incr scan_pulses
            hybrid_scan_pulse $r $c set $cycle_index $scan_pulses $wl
            set values [hybrid_sense_read5 $r $c "cy${cycle_index}_after_scan_set_${scan_pulses}_sense"]
            if {[hybrid_vote_ge $values $target]} { break }
        }
    }
    set median [hybrid_median5 $values]
    set passed [hybrid_vote_ge $values $target]
    puts "EVENT SET result: passed=$passed PWM_passed=$pwm_passed pwm_pulses=$pwm_pulses scan_pulses=$scan_pulses median=[format %.6f $median]uS target=[format %.6f $target]uS initial_set_guard=1"; flush stdout
    return [dict create passed $passed already_set 0 protected 0 pwm_passed $pwm_passed pwm_pulses $pwm_pulses scan_pulses $scan_pulses median $median target $target values $values]
}

proc hybrid_reset {r c cycle_index baseline_values anchor_uS} {
    global safety_floor_uS
    set source_median [hybrid_median5 $baseline_values]
    set target [expr {max($safety_floor_uS, $source_median - 20.0)}]
    set accept [expr {max($safety_floor_uS, $source_median - 10.0)}]
    # The safety floor is an eligibility guard on the first pre-RESET state,
    # not a lower bound on successful post-pulse readings.  Never pulse a cell
    # that is already at or below the floor.
    if {$source_median <= $safety_floor_uS} {
        puts "EVENT RESET already protected r$r/c$c initial_median=[format %.6f $source_median]uS safety_floor=[format %.6f $safety_floor_uS]uS; programming skipped"; flush stdout
        return [dict create passed 1 already_reset 1 protected 1 pwm_passed 0 pwm_pulses 0 scan_pulses 0 median $source_median target $target accept $accept values $baseline_values]
    }
    hybrid_wb_pwm $r $c reset $cycle_index
    set values [hybrid_sense_read5 $r $c "cy${cycle_index}_after_pwm_reset_sense"]
    set median [hybrid_median5 $values]
    set pwm_passed [expr {[hybrid_vote_le $values $target] && ($anchor_uS-$median) >= 10.0}]
    set scan_pulses 0
    if {!$pwm_passed} {
        set scan_pulses 1
        hybrid_scan_pulse $r $c reset $cycle_index 1 2.5
        set values [hybrid_sense_read5 $r $c "cy${cycle_index}_after_scan_reset_1_sense"]
        set median [hybrid_median5 $values]
    }
    set target_passed [expr {[hybrid_vote_le $values $target] && ($anchor_uS-$median) >= 10.0}]
    set accept_passed [expr {!$target_passed && $scan_pulses == 1 && [hybrid_vote_le $values $accept] && ($anchor_uS-$median) >= 10.0}]
    set passed [expr {$target_passed || $accept_passed}]
    puts "EVENT RESET result: passed=$passed PWM_passed=$pwm_passed scan_pulses=$scan_pulses median=[format %.6f $median]uS target=[format %.6f $target]uS accept=[format %.6f $accept]uS initial_safety_pass=1"; flush stdout
    return [dict create passed $passed already_reset 0 protected 0 pwm_passed $pwm_passed pwm_pulses 1 scan_pulses $scan_pulses median $median target $target accept $accept values $values]
}

if {$cycle_enabled} {
    lassign [dict get $cycle_thresholds $requested_mode] set_delta_target_uS disturb_delta_uS
    puts "EVENT cycle profile=$cycle_profile requested_mode=$requested_mode selected_delta_uS=$set_delta_target_uS disturb_delta_uS=$disturb_delta_uS read_v=$read_voltage_v set_v=$set_program_v pwm_reset_v=$pwm_reset_v scan_reset_v=$scan_reset_v reset_wl_max=$resetwl"; flush stdout
}

set outcome [catch {
    lassign [status_read] h0 h1
    if {([expr 0x$h1] >> 224) != 0x53435232} { error "Full-control FPGA signature mismatch" }
    puts "CONTROL_STATUS $h0 $h1"; flush stdout
    if {$requested_action ne "check"} {
        if {(([expr 0x$h0] >> 36) & 1) != 1} { error "ADC not healthy; initialize the bench first" }
        hold_cpu
        clock_profile 2
        scan_profile 1
        switch $requested_action {
            read {
                hybrid_read5 $row $col read
            }
            sense {
                sense_profile 1
                hybrid_read5 $row $col sense_read
            }
            column {
                for {set r 0} {$r < 32} {incr r} {
                    hybrid_read_once $r $col column_read
                    puts "EVENT column read completed [expr {$r+1}]/32 r$r/c$col"; flush stdout
                }
            }
            array {
                set completed 0
                for {set r 0} {$r < 32} {incr r} {
                    for {set c 0} {$c < 32} {incr c} {
                        hybrid_read_once $r $c array_read
                        incr completed
                        puts "EVENT array read completed $completed/1024 r$r/c$c"; flush stdout
                    }
                }
            }
            set {
                set baseline [hybrid_sense_read5 $row $col initial_state_sense]
                hybrid_set $row $col 1 $baseline
            }
            reset {
                set baseline [hybrid_sense_read5 $row $col initial_state_sense]
                hybrid_reset $row $col 1 $baseline [hybrid_median5 $baseline]
            }
            form {
                hybrid_form $row $col
            }
            cycle {
                for {set cycle_index 1} {$cycle_index <= $cycles} {incr cycle_index} {
                    set baseline [hybrid_sense_read5 $row $col "cy${cycle_index}_initial_state_sense"]
                    set reset_target [expr {[hybrid_median5 $baseline] - $set_delta_target_uS}]
                    set reset_result [hybrid_cycle_program $row $col reset $cycle_index $baseline $reset_target]
                    set set_result [hybrid_guarded_set $row $col $cycle_index [dict get $reset_result values]]
                    puts "EVENT cycle $cycle_index/$cycles complete reset_passed=[dict get $reset_result passed] set_passed=[dict get $set_result passed] reset_median=[format %.6f [dict get $reset_result median]]uS set_median=[format %.6f [dict get $set_result median]]uS"; flush stdout
                }
            }
        }
    }
} message options]

set cleanup 0
if {$requested_action ne "check"} {
    set restoring 1
    set cleanup [catch { hold_cpu; clock_profile 2; standby_profile 1 } cleanup_message]
    if {$cleanup} { puts "RESTORE_FAILED $cleanup_message"; flush stdout }
}
catch {close_i2c_bridge}
if {$outcome} { return -options $options $message }
if {$cleanup} { error "Read-profile restoration failed: $cleanup_message" }
puts "JOB_COMPLETE $requested_mode"; flush stdout
exit
