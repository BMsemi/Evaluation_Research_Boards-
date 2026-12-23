# Cycle-only disturbance protection for the ZedBoard hybrid controller.
#
# This file deliberately does not replace the existing standalone SET or RESET
# procedures. It is sourced by hybrid_gui.tcl and is used only by the CYCLE
# action so customer read/set/reset behavior remains unchanged.

set cycle_set_delta_target_uS 5.0
set cycle_reset_delta_target_uS 5.0
set cycle_danger_delta_uS 2.0
set cycle_pwm_pulses_per_operation 10
set cycle_scan_pulses_per_operation 10
set cycle_danger_max_row_corrections 4
set cycle_danger_max_recovery_attempts_per_cell 10
set cycle_danger_max_set_rounds 4

proc cycle_danger_configure {profile} {
    global cycle_set_delta_target_uS cycle_reset_delta_target_uS cycle_danger_delta_uS
    if {$profile in {standalone state1}} {
        set cycle_set_delta_target_uS 5.0
        set cycle_reset_delta_target_uS 5.0
        set cycle_danger_delta_uS 2.0
    } elseif {$profile eq "state2"} {
        set cycle_set_delta_target_uS 10.0
        set cycle_reset_delta_target_uS 10.0
        set cycle_danger_delta_uS 4.0
    } else {
        error "Unknown cycle profile"
    }
}

proc cycle_danger_set_once {r c cycle_tag baseline_values} {
    global cycle_set_delta_target_uS cycle_pwm_pulses_per_operation cycle_scan_pulses_per_operation
    set source_median [hybrid_median5 $baseline_values]
    set target [expr {$source_median + $cycle_set_delta_target_uS}]
    set values $baseline_values
    set pwm_pulses 0
    set pwm_passed 0

    # Traverse all three validated SET WL levels, then remain at the existing
    # 1.75 V ceiling. The cycle path always exhausts its configured pulses.
    foreach wl {0.44 1.09 1.75 1.75 1.75 1.75 1.75 1.75 1.75 1.75} {
        incr pwm_pulses
        hybrid_wb_pwm $r $c set $cycle_tag $pwm_pulses $wl
        set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_after_pwm_set_${pwm_pulses}_sense"]
        set pwm_passed [hybrid_vote_ge $values $target]
    }

    set scan_pulses 0
    foreach wl {0.44 1.09 1.75 1.75 1.75 1.75 1.75 1.75 1.75 1.75} {
        incr scan_pulses
        hybrid_scan_pulse $r $c set $cycle_tag $scan_pulses $wl
        set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_after_scan_set_${scan_pulses}_sense"]
    }
    if {$pwm_pulses != $cycle_pwm_pulses_per_operation ||
        $scan_pulses != $cycle_scan_pulses_per_operation} {
        error "Cycle SET pulse-count policy mismatch"
    }

    set median [hybrid_median5 $values]
    set passed [hybrid_vote_ge $values $target]
    puts "EVENT CYCLE SET result: passed=$passed PWM_passed=$pwm_passed pwm_pulses=$pwm_pulses scan_pulses=$scan_pulses initial_median=[format %.6f $source_median]uS delta_target=[format %.6f $cycle_set_delta_target_uS]uS median=[format %.6f $median]uS target=[format %.6f $target]uS"; flush stdout
    return [dict create passed $passed pwm_passed $pwm_passed pwm_pulses $pwm_pulses scan_pulses $scan_pulses initial_median $source_median delta_target $cycle_set_delta_target_uS median $median target $target values $values]
}

proc cycle_danger_reset_once {r c cycle_tag baseline_values} {
    global cycle_reset_delta_target_uS cycle_pwm_pulses_per_operation cycle_scan_pulses_per_operation reset_wl_sequence
    set source_median [hybrid_median5 $baseline_values]
    set target [expr {$source_median - $cycle_reset_delta_target_uS}]
    set values $baseline_values
    set pwm_pulses 0
    set pwm_passed 0

    # Keep the released package's RESET voltages unchanged while exhausting
    # ten PWM and ten scan pulses in the cycle-only path.
    for {set pulse 1} {$pulse <= $cycle_pwm_pulses_per_operation} {incr pulse} {
        incr pwm_pulses
        hybrid_wb_pwm $r $c reset $cycle_tag $pwm_pulses
        set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_after_pwm_reset_${pwm_pulses}_sense"]
        set pwm_passed [hybrid_vote_le $values $target]
    }

    set scan_pulses 0
    for {set pulse 1} {$pulse <= $cycle_scan_pulses_per_operation} {incr pulse} {
        incr scan_pulses
        set wl [lindex $reset_wl_sequence [expr {$scan_pulses-1}]]
        hybrid_scan_pulse $r $c reset $cycle_tag $scan_pulses $wl
        set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_after_scan_reset_${scan_pulses}_sense"]
    }
    if {$pwm_pulses != $cycle_pwm_pulses_per_operation ||
        $scan_pulses != $cycle_scan_pulses_per_operation} {
        error "Cycle RESET pulse-count policy mismatch"
    }

    set median [hybrid_median5 $values]
    set passed [hybrid_vote_le $values $target]
    puts "EVENT CYCLE RESET result: passed=$passed PWM_passed=$pwm_passed pwm_pulses=$pwm_pulses scan_pulses=$scan_pulses initial_median=[format %.6f $source_median]uS delta_target=[format %.6f $cycle_reset_delta_target_uS]uS median=[format %.6f $median]uS target=[format %.6f $target]uS"; flush stdout
    return [dict create passed $passed pwm_passed $pwm_passed pwm_pulses $pwm_pulses scan_pulses $scan_pulses initial_median $source_median delta_target $cycle_reset_delta_target_uS median $median target $target values $values]
}

proc cycle_danger_read_row5 {r stage} {
    hold_cpu
    clock_profile 2
    sense_profile 1
    set row_values [dict create]
    puts "EVENT DANGER row scan begin row=$r stage=$stage cells=32"; flush stdout
    for {set c 0} {$c < 32} {incr c} {
        cancel_check
        dict set row_values $c [hybrid_read5 $r $c "${stage}_c${c}"]
    }
    puts "EVENT DANGER row scan complete row=$r stage=$stage cells=32"; flush stdout
    return $row_values
}

proc cycle_danger_candidates {r row_values row_baseline selected_col recovered_cols} {
    global cycle_danger_delta_uS
    set candidates {}
    for {set c 0} {$c < 32} {incr c} {
        if {$c == $selected_col} { continue }
        set values [dict get $row_values $c]
        set initial_values [dict get $row_baseline $c]
        set initial_median [hybrid_median5 $initial_values]
        set threshold [expr {$initial_median + $cycle_danger_delta_uS}]
        set crossed [hybrid_vote_ge $values $threshold]
        set recovery_rebound [expr {[dict exists $recovered_cols $c] && ![hybrid_vote_le $values $initial_median]}]
        if {$crossed || $recovery_rebound} {
            lappend candidates $c
            set reason [expr {$crossed ? "disturbed" : "rebound"}]
            puts "EVENT DANGER detected r$r/c$c operation=set direction=upward reason=$reason initial_median=[format %.6f $initial_median]uS disturbance_threshold=[format %.6f $threshold]uS median=[format %.6f [hybrid_median5 $values]]uS recovery_operation=RESET recovery_target=[format %.6f $initial_median]uS"; flush stdout
        }
    }
    return $candidates
}

proc cycle_danger_recover_cell {r c cycle_tag stage correction_round initial_values current_values} {
    global cycle_danger_max_recovery_attempts_per_cell
    set initial_median [hybrid_median5 $initial_values]
    set values $current_values
    set pwm_pulses 0
    set scan_pulses 0

    for {set attempt 1} {$attempt <= $cycle_danger_max_recovery_attempts_per_cell} {incr attempt} {
        if {[hybrid_vote_le $values $initial_median]} {
            return [dict create passed 1 attempts [expr {$attempt-1}] pwm_pulses $pwm_pulses scan_pulses $scan_pulses values $values median [hybrid_median5 $values]]
        }
        set recovery_tag "${cycle_tag}d${stage}r${correction_round}c${c}a${attempt}"
        puts "EVENT DANGER recovery RESET r$r/c$c source_operation=set attempt=$attempt/$cycle_danger_max_recovery_attempts_per_cell recovery_initial=[format %.6f [hybrid_median5 $values]]uS recovery_target=[format %.6f $initial_median]uS"; flush stdout
        set result [cycle_danger_reset_once $r $c $recovery_tag $values]
        incr pwm_pulses [dict get $result pwm_pulses]
        incr scan_pulses [dict get $result scan_pulses]
        set values [dict get $result values]
    }

    set median [hybrid_median5 $values]
    if {![hybrid_vote_le $values $initial_median]} {
        error "Disturbance recovery exhausted for r$r/c$c: median=[format %.6f $median] uS remains above initial reference [format %.6f $initial_median] uS"
    }
    return [dict create passed 1 attempts $cycle_danger_max_recovery_attempts_per_cell pwm_pulses $pwm_pulses scan_pulses $scan_pulses values $values median $median]
}

proc cycle_danger_clear_row {r selected_col cycle_tag stage row_baseline {recovered_cols {}}} {
    global cycle_danger_max_row_corrections cycle_danger_delta_uS
    set recovery_operations 0
    set recovery_pwm_pulses 0
    set recovery_scan_pulses 0
    set scans 0

    for {set correction_round 1} {$correction_round <= $cycle_danger_max_row_corrections} {incr correction_round} {
        incr scans
        set row_values [cycle_danger_read_row5 $r "cy${cycle_tag}_danger_${stage}_sweep${correction_round}"]
        set candidates [cycle_danger_candidates $r $row_values $row_baseline $selected_col $recovered_cols]
        if {[llength $candidates] == 0} {
            puts "EVENT DANGER row safe row=$r selected_col=$selected_col operation=set stage=$stage scans=$scans recovery_operations=$recovery_operations disturbance_threshold=initial+[format %.6f $cycle_danger_delta_uS]uS"; flush stdout
            return [dict create safe 1 row_values $row_values scans $scans recovery_operations $recovery_operations recovery_pwm_pulses $recovery_pwm_pulses recovery_scan_pulses $recovery_scan_pulses recovered_cols $recovered_cols]
        }
        foreach danger_col $candidates {
            dict set recovered_cols $danger_col 1
            set recovery [cycle_danger_recover_cell $r $danger_col $cycle_tag $stage $correction_round [dict get $row_baseline $danger_col] [dict get $row_values $danger_col]]
            incr recovery_operations [dict get $recovery attempts]
            incr recovery_pwm_pulses [dict get $recovery pwm_pulses]
            incr recovery_scan_pulses [dict get $recovery scan_pulses]
        }
    }

    incr scans
    set row_values [cycle_danger_read_row5 $r "cy${cycle_tag}_danger_${stage}_verify"]
    set candidates [cycle_danger_candidates $r $row_values $row_baseline $selected_col $recovered_cols]
    if {[llength $candidates] != 0} {
        error "Disturbance row recovery exhausted for row $r; unsafe non-selected columns: [join $candidates ,]"
    }
    puts "EVENT DANGER row safe row=$r selected_col=$selected_col operation=set stage=$stage scans=$scans recovery_operations=$recovery_operations"; flush stdout
    return [dict create safe 1 row_values $row_values scans $scans recovery_operations $recovery_operations recovery_pwm_pulses $recovery_pwm_pulses recovery_scan_pulses $recovery_scan_pulses recovered_cols $recovered_cols]
}

proc cycle_danger_guarded_set {r c cycle_index baseline_values} {
    global cycle_danger_max_set_rounds cycle_set_delta_target_uS cycle_danger_delta_uS
    set selected_initial_median [hybrid_median5 $baseline_values]
    set selected_target [expr {$selected_initial_median + $cycle_set_delta_target_uS}]
    puts "EVENT DANGER SET guard begin r$r/c$c initial_median=[format %.6f $selected_initial_median]uS set_target=[format %.6f $selected_target]uS neighbor_disturbance_rule=neighbor_initial+[format %.6f $cycle_danger_delta_uS]uS"; flush stdout

    # One immutable five-read reference is captured for every row cell
    # immediately before the selected-cell SET pulses.
    set row_baseline [cycle_danger_read_row5 $r "cy${cycle_index}_danger_pre_baseline"]
    set recovered_cols [dict create]
    set row_scans 1
    set recovery_operations 0
    set recovery_pwm_pulses 0
    set recovery_scan_pulses 0
    set total_set_pwm_pulses 0
    set total_set_scan_pulses 0

    for {set set_round 1} {$set_round <= $cycle_danger_max_set_rounds} {incr set_round} {
        set set_result [cycle_danger_set_once $r $c "${cycle_index}g${set_round}" $baseline_values]
        incr total_set_pwm_pulses [dict get $set_result pwm_pulses]
        incr total_set_scan_pulses [dict get $set_result scan_pulses]
        set post_guard [cycle_danger_clear_row $r $c $cycle_index "post${set_round}" $row_baseline $recovered_cols]
        set recovered_cols [dict get $post_guard recovered_cols]
        incr row_scans [dict get $post_guard scans]
        set corrected [dict get $post_guard recovery_operations]
        incr recovery_operations $corrected
        incr recovery_pwm_pulses [dict get $post_guard recovery_pwm_pulses]
        incr recovery_scan_pulses [dict get $post_guard recovery_scan_pulses]
        set selected_values [dict get [dict get $post_guard row_values] $c]
        set selected_still_set [hybrid_vote_ge $selected_values $selected_target]

        if {$corrected == 0} {
            dict set set_result values $selected_values
            dict set set_result median [hybrid_median5 $selected_values]
            dict set set_result passed $selected_still_set
            dict set set_result pwm_pulses $total_set_pwm_pulses
            dict set set_result scan_pulses $total_set_scan_pulses
            dict set set_result danger_safe 1
            dict set set_result danger_delta_from_initial $cycle_danger_delta_uS
            dict set set_result danger_set_rounds $set_round
            dict set set_result danger_scans $row_scans
            dict set set_result danger_reset_operations $recovery_operations
            dict set set_result danger_reset_pwm_pulses $recovery_pwm_pulses
            dict set set_result danger_reset_scan_pulses $recovery_scan_pulses
            puts "EVENT DANGER SET guard complete r$r/c$c passed=$selected_still_set set_rounds=$set_round row_scans=$row_scans danger_resets=$recovery_operations final_median=[format %.6f [dict get $set_result median]]uS"; flush stdout
            return $set_result
        }

        puts "EVENT DANGER SET retry r$r/c$c next_round=[expr {$set_round+1}] reason=row_recovered corrected_cells=$corrected selected_median=[format %.6f [hybrid_median5 $selected_values]]uS fixed_target=[format %.6f $selected_target]uS"; flush stdout
    }
    error "Danger-zone SET guard exhausted for r$r/c$c after $cycle_danger_max_set_rounds selected-cell SET rounds"
}
