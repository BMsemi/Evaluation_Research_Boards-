# Pulse-and-verify guardrails shared by standalone and cycle operations.
set cycle_thresholds {
    cycle_state1 {5.0 2.0}
    cycle_state2 {10.0 4.0}
    cycle_state3 {15.0 5.0}
    cycle_state4 {20.0 5.0}
    cycle_state5 {25.0 5.0}
    cycle_state6 {30.0 5.0}
}

set pwm_pulses_per_operation 10
set scan_pulses_per_operation 10
set danger_max_row_corrections 4
set danger_max_set_rounds 4

proc hybrid_target_passes {vote values target max_median} {
    return [expr {[$vote $values $target] && ($max_median eq "" || [hybrid_median5 $values] <= $max_median)}]
}

proc hybrid_cycle_program {r c operation cycle_tag values target {pwm_pulses 0} {scan_pulses 0} {phase_start_median {}} {max_median {}}} {
    global pwm_pulses_per_operation scan_pulses_per_operation reset_wl_sequence last_wb_shunt requested_mode
    set form_recovery [string match "1form_*" $cycle_tag]
    set form_reset [expr {$form_recovery && $operation eq "reset"}]
    set standalone [expr {[info exists requested_mode] && $requested_mode in {set reset}}]
    set backstep_log_uS 2.0
    set wrong_way_trip_uS 5.0
    if {$operation eq "set"} {
        set vote hybrid_vote_ge
        set reverse_vote hybrid_vote_le
        set direction 1
        set wl_sequence {0.44 1.09 1.75 1.75 1.75 1.75 1.75 1.75 1.75 1.75}
    } else {
        set vote hybrid_vote_le
        set reverse_vote hybrid_vote_ge
        set direction -1
        set wl_sequence $reset_wl_sequence
    }
    set initial_median [hybrid_median5 $values]
    if {$phase_start_median eq ""} { set phase_start_median $initial_median }
    set passed [hybrid_target_passes $vote $values $target $max_median]
    set wrong_way 0
    set clipped 0
    set pwm_passed 0
    foreach transport {pwm scan} {
        if {$passed || $wrong_way || $clipped} { break }
        upvar 0 ${transport}_pulses count
        set limit [set ${transport}_pulses_per_operation]
        if {$form_reset} {
            if {$transport eq "pwm"} {
                set limit 1
            } else {
                set median [hybrid_median5 $values]
                if {$median <= $target} {
                    puts "EVENT FORM_RECOVERY inconclusive r$r/c$c target_uS=$target median_uS=$median"; flush stdout
                    break
                }
                puts "EVENT FORM_RECOVERY_SCAN_FALLBACK r$r/c$c target_uS=$target median_uS=$median"; flush stdout
            }
        }
        while {$count < $limit && !$passed && !$wrong_way} {
            cancel_check
            set wl [lindex $wl_sequence $count]
            incr count
            if {$transport eq "pwm"} {
                # The PWM RESET helper derives WL from the pulse index.
                if {$form_reset || ($standalone && $operation eq "reset")} {
                    hybrid_wb_pwm $r $c $operation $cycle_tag $count
                } else {
                    hybrid_wb_pwm $r $c $operation $cycle_tag $count $wl
                }
            } else {
                hybrid_scan_pulse $r $c $operation $cycle_tag $count $wl
            }
            set previous $values
            set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_after_${transport}_${operation}_${count}_sense"]
            if {$form_recovery && $transport eq "pwm"} {
                set baseline_clip [dict get $last_wb_shunt baseline_clip]
                set active_clip [dict get $last_wb_shunt active_clip]
                set new_clip [expr {!$baseline_clip && $active_clip}]
                if {$new_clip || (!$form_reset && $baseline_clip)} {
                    set clipped 1
                    puts "EVENT FORM_RECOVERY clipped r$r/c$c operation=$operation pulse=$count baseline_clip=$baseline_clip active_clip=$active_clip"; flush stdout
                    break
                }
                if {$baseline_clip} {
                    puts "EVENT FORM_RECOVERY baseline_clipped r$r/c$c relying_on_scan_verification=1"; flush stdout
                }
            }
            set passed [hybrid_target_passes $vote $values $target $max_median]
            if {$passed} {
                if {$transport eq "pwm"} { set pwm_passed 1 }
                break
            }
            set previous_median [hybrid_median5 $previous]
            set reference $previous_median
            set median [hybrid_median5 $values]
            set step_back [expr {$direction * ($previous_median - $median)}]
            set net_back [expr {$direction * ($phase_start_median - $median)}]
            if {$step_back >= $wrong_way_trip_uS || $net_back >= $wrong_way_trip_uS} {
                # Confirm against the reference that first indicated the larger reversal.
                set reference [expr {$step_back >= $net_back ? $previous_median : $phase_start_median}]
                set threshold [expr {$reference - $direction * $wrong_way_trip_uS}]
                set values [hybrid_sense_read5 $r $c "cy${cycle_tag}_confirm_wrong_way_${transport}_${operation}_${count}_sense"]
                set passed [hybrid_target_passes $vote $values $target $max_median]
                if {$passed && $transport eq "pwm"} { set pwm_passed 1 }
                set wrong_way [expr {!$passed && [$reverse_vote $values $threshold]}]
                puts "EVENT reversal check r$r/c$c operation=$operation transport=$transport pulse=$count reference=${reference}uS threshold=${threshold}uS observed=${median}uS recheck=[hybrid_median5 $values]uS confirmed=$wrong_way"; flush stdout
            } elseif {$step_back >= $backstep_log_uS} {
                puts "EVENT tolerated backstep r$r/c$c operation=$operation transport=$transport pulse=$count step=[format %.3f $step_back]uS net=[format %.3f $net_back]uS"; flush stdout
            }
            if {$wrong_way && !$form_recovery} {
                regexp {^[0-9]+} $cycle_tag cycle_number
                puts "EVENT WRONG_WAY Cycle $cycle_number, [string toupper $operation] r$r/c$c, [string toupper $transport] pulse $count, [format %.3f $reference] to [format %.3f [hybrid_median5 $values]] uS"; flush stdout
            }
        }
    }
    set median [hybrid_median5 $values]
    set delta [expr {abs($initial_median - $target)}]
    puts "EVENT [string toupper $operation] result: passed=$passed PWM_passed=$pwm_passed pwm_pulses=$pwm_pulses scan_pulses=$scan_pulses initial_median=[format %.6f $initial_median]uS delta_target=[format %.6f $delta]uS median=[format %.6f $median]uS target=[format %.6f $target]uS wrong_way=$wrong_way"; flush stdout
    return [dict create passed $passed wrong_way $wrong_way pwm_pulses $pwm_pulses scan_pulses $scan_pulses median $median values $values]
}

# Read every cell in one physical row with the same five-read scan/sense vote
# used by the normal SET and RESET decisions.  Keeping the complete five-value
# set allows danger decisions and recovery anchors to remain auditable.
proc hybrid_read_row5 {r stage} {
    hold_cpu
    clock_profile 2
    sense_profile 1
    set row_values [dict create]
    puts "EVENT DANGER row scan begin row=$r stage=$stage cells=32"; flush stdout
    for {set c 0} {$c < 32} {incr c} {
        cancel_check
        set values [hybrid_read5 $r $c "${stage}_c${c}"]
        dict set row_values $c $values
    }
    puts "EVENT DANGER row scan complete row=$r stage=$stage cells=32"; flush stdout
    return $row_values
}


# Compare non-selected cells with their immutable pre-SET references.
proc hybrid_danger_candidates {r row_values row_baseline selected_col recovered_cols} {
    global disturb_delta_uS
    set candidates {}
    for {set c 0} {$c < 32} {incr c} {
        if {$c == $selected_col} { continue }
        set values [dict get $row_values $c]
        set initial_median [hybrid_median5 [dict get $row_baseline $c]]
        set threshold [expr {$initial_median + $disturb_delta_uS}]
        set crossed [hybrid_vote_ge $values $threshold]
        set rebound [expr {[dict exists $recovered_cols $c] && ![hybrid_vote_le $values $initial_median]}]
        if {$crossed || $rebound} {
            lappend candidates $c
            set reason [expr {$crossed ? "disturbed" : "rebound"}]
            puts "EVENT DANGER detected r$r/c$c operation=set reason=$reason initial_median=[format %.6f $initial_median]uS disturbance_threshold=[format %.6f $threshold]uS median=[format %.6f [hybrid_median5 $values]]uS"; flush stdout
        }
    }
    return $candidates
}

# Neighbor RESET uses the cycle pulse budget and wrong-way verification.
proc hybrid_recover_danger_cell {r c cycle_tag stage correction_round initial_values current_values} {
    set target [hybrid_median5 $initial_values]
    set recovery_tag "${cycle_tag}d${stage}r${correction_round}c${c}a1"
    puts "EVENT DANGER recovery RESET r$r/c$c source_operation=set recovery_initial=[format %.6f [hybrid_median5 $current_values]]uS recovery_target=[format %.6f $target]uS"; flush stdout
    set result [hybrid_cycle_program $r $c reset $recovery_tag $current_values $target]
    if {![dict get $result passed]} {
        set reason [expr {[dict get $result wrong_way] ? "wrong-way move" : "10 PWM + 10 scan limit"}]
        error "Disturbance recovery stopped for r$r/c$c: $reason; neighbor remains outside its recovery target"
    }
    return [dict merge $result [dict create attempts 1]]
}

proc hybrid_clear_danger_zone {r selected_col cycle_tag stage row_baseline {recovered_cols {}}} {
    global danger_max_row_corrections disturb_delta_uS
    set recovery_operations 0
    set recovery_pwm_pulses 0
    set recovery_scan_pulses 0
    set scans 0
    for {set correction_round 1} {$correction_round <= $danger_max_row_corrections} {incr correction_round} {
        incr scans
        set row_values [hybrid_read_row5 $r "cy${cycle_tag}_danger_${stage}_sweep${correction_round}"]
        set candidates [hybrid_danger_candidates $r $row_values $row_baseline $selected_col $recovered_cols]
        if {[llength $candidates] == 0} {
            puts "EVENT DANGER row safe row=$r selected_col=$selected_col operation=set stage=$stage scans=$scans recovery_operations=$recovery_operations disturbance_threshold=initial+[format %.6f $disturb_delta_uS]uS"; flush stdout
            return [dict create safe 1 row_values $row_values scans $scans recovery_operations $recovery_operations recovery_pwm_pulses $recovery_pwm_pulses recovery_scan_pulses $recovery_scan_pulses recovered_cols $recovered_cols]
        }
        foreach danger_col $candidates {
            dict set recovered_cols $danger_col 1
            set recovery [hybrid_recover_danger_cell $r $danger_col $cycle_tag $stage $correction_round [dict get $row_baseline $danger_col] [dict get $row_values $danger_col]]
            incr recovery_operations [dict get $recovery attempts]
            incr recovery_pwm_pulses [dict get $recovery pwm_pulses]
            incr recovery_scan_pulses [dict get $recovery scan_pulses]
        }
    }

    # One last read-only verification is allowed after the final correction;
    # no extra programming occurs beyond the configured bounds.
    incr scans
    set row_values [hybrid_read_row5 $r "cy${cycle_tag}_danger_${stage}_verify"]
    set candidates [hybrid_danger_candidates $r $row_values $row_baseline $selected_col $recovered_cols]
    if {[llength $candidates] != 0} {
        error "Disturbance row recovery exhausted for row $r during SET; unsafe non-selected columns: [join $candidates ,]"
    }
    puts "EVENT DANGER row safe row=$r selected_col=$selected_col operation=set stage=$stage scans=$scans recovery_operations=$recovery_operations"; flush stdout
    return [dict create safe 1 row_values $row_values scans $scans recovery_operations $recovery_operations recovery_pwm_pulses $recovery_pwm_pulses recovery_scan_pulses $recovery_scan_pulses recovered_cols $recovered_cols]
}

# Finish the remaining PWM SET pulses before falling back to scan SET.
# Keep the WL from the confirmed reversal and recheck the original row
# references after each recovery pulse.
proc hybrid_recover_reverse_set {r c cycle_index set_round target set_result row_baseline guard} {
    global pwm_pulses_per_operation scan_pulses_per_operation
    set transports [expr {[dict get $set_result scan_pulses] > 0 ? {scan} : {pwm scan}}]
    set start_transport [lindex $transports 0]
    set start_pulse [dict get $set_result "${start_transport}_pulses"]
    set wl_step [expr {min($start_pulse, 3)}]
    set wl [lindex {0.44 1.09 1.75} [expr {$wl_step - 1}]]
    set pulse_tag "${cycle_index}sr${set_round}w${wl_step}"
    set selected_values [dict get $guard row_values $c]
    set low_values $selected_values
    set passed [hybrid_vote_ge $selected_values $target]
    set rose 0
    set extra_pulses 0
    set last_transport $start_transport
    set pwm_left [expr {$pwm_pulses_per_operation - [dict get $set_result pwm_pulses]}]
    set scan_left [expr {$scan_pulses_per_operation - [dict get $set_result scan_pulses]}]
    puts "EVENT SET_RECOVERY_BEGIN r$r/c$c transport=[string toupper $start_transport] remaining_pwm=$pwm_left remaining_scan=$scan_left target=[format %.3f $target]uS wl=$wl"; flush stdout
    foreach transport $transports {
        if {$rose || $passed} { break }
        set pulse_key "${transport}_pulses"
        set pulse [dict get $set_result $pulse_key]
        set limit [set ${transport}_pulses_per_operation]
        if {$transport ne $start_transport && $pulse < $limit} {
            puts "EVENT SET_RECOVERY_FALLBACK r$r/c$c transport=SCAN remaining_pulses=[expr {$limit - $pulse}] wl=$wl"; flush stdout
        }
        while {$pulse < $limit && !$rose && !$passed} {
            cancel_check
            incr pulse
            incr extra_pulses
            set last_transport $transport
            if {$transport eq "pwm"} {
                hybrid_wb_pwm $r $c set $pulse_tag $pulse $wl
            } else {
                hybrid_scan_pulse $r $c set $pulse_tag $pulse $wl
            }
            set after [hybrid_sense_read5 $r $c "cy${pulse_tag}_after_${transport}_set_${pulse}_sense"]
            set post [hybrid_clear_danger_zone $r $c $cycle_index "setrecovery${set_round}_${transport}p${pulse}" $row_baseline [dict get $guard recovered_cols]]
            foreach key {scans recovery_operations recovery_pwm_pulses recovery_scan_pulses} {
                dict incr guard $key [dict get $post $key]
            }
            dict set guard row_values [dict get $post row_values]
            dict set guard recovered_cols [dict get $post recovered_cols]
            set selected_values [dict get $guard row_values $c]
            set median [hybrid_median5 $selected_values]
            set low_high [lindex [lsort -real $low_values] end]
            # A neighbor RESET can affect the selected-cell read. Require a
            # clean postcheck and two upward votes beyond the low read batch.
            set rose [expr {[dict get $post recovery_operations] == 0 &&
                [hybrid_vote_gt $after $low_high] && [hybrid_vote_gt $selected_values $low_high]}]
            set passed [hybrid_vote_ge $selected_values $target]
            puts "EVENT SET_RECOVERY_PULSE r$r/c$c transport=$transport pulse=$pulse wl=$wl low_max=[format %.3f $low_high]uS immediate=[format %.3f [hybrid_median5 $after]]uS row_median=[format %.3f $median]uS rebound=$rose target_passed=$passed"; flush stdout
            if {$median < [hybrid_median5 $low_values]} { set low_values $selected_values }
        }
        dict set set_result $pulse_key $pulse
    }
    if {$rose} {
        set outcome direction_restored
    } elseif {$passed} {
        set outcome target_reached
    } elseif {$extra_pulses == 0} {
        set outcome no_pulses
    } else {
        set outcome no_rebound
    }
    set median [hybrid_median5 $selected_values]
    puts "EVENT SET_RECOVERY_RESULT Cycle $cycle_index, SET r$r/c$c, outcome=$outcome transport=[string toupper $last_transport] wl=$wl extra_pulses=$extra_pulses final=[format %.3f $median]uS target=[format %.3f $target]uS target_passed=$passed"; flush stdout
    return [list [dict replace $set_result passed $passed values $selected_values median $median] $guard]
}


# Keep the operation's SET target and original row references through recovery.
proc hybrid_guarded_set {r c cycle_index baseline_values {target {}}} {
    global danger_max_set_rounds set_delta_target_uS disturb_delta_uS
    global pwm_pulses_per_operation scan_pulses_per_operation
    set selected_initial_median [hybrid_median5 $baseline_values]
    if {$target eq ""} { set target [expr {$selected_initial_median + $set_delta_target_uS}] }
    puts "EVENT DANGER SET guard begin r$r/c$c initial_median=[format %.6f $selected_initial_median]uS set_target=[format %.6f $target]uS neighbor_disturbance_rule=neighbor_initial+[format %.6f $disturb_delta_uS]uS"; flush stdout
    set row_baseline [hybrid_read_row5 $r "cy${cycle_index}_danger_pre_baseline"]
    set selected_values [dict get $row_baseline $c]
    set phase_start [hybrid_median5 $selected_values]
    set recovered_cols {}
    set pwm 0
    set scan 0
    set row_scans 1
    set danger_resets 0
    for {set round 1} {$round <= $danger_max_set_rounds} {incr round} {
        set result [hybrid_cycle_program $r $c set "${cycle_index}g${round}" $selected_values $target $pwm $scan $phase_start]
        set guard [hybrid_clear_danger_zone $r $c $cycle_index "post$round" $row_baseline $recovered_cols]
        set reversed [dict get $result wrong_way]
        if {$reversed} {
            lassign [hybrid_recover_reverse_set $r $c $cycle_index $round $target $result $row_baseline $guard] result guard
        }
        set pwm [dict get $result pwm_pulses]
        set scan [dict get $result scan_pulses]
        set recovered_cols [dict get $guard recovered_cols]
        set selected_values [dict get $guard row_values $c]
        set corrected [dict get $guard recovery_operations]
        incr row_scans [dict get $guard scans]
        incr danger_resets $corrected
        set passed [hybrid_vote_ge $selected_values $target]
        set exhausted [expr {$pwm == $pwm_pulses_per_operation && $scan == $scan_pulses_per_operation}]
        if {$passed || $reversed || $exhausted || $corrected == 0} {
            set median [hybrid_median5 $selected_values]
            puts "EVENT DANGER SET guard complete r$r/c$c set_rounds=$round row_scans=$row_scans danger_resets=$danger_resets final_median=[format %.6f $median]uS target_passed=$passed"; flush stdout
            return [dict replace $result passed $passed values $selected_values median $median]
        }
    }
    error "Danger-zone SET guard exhausted for r$r/c$c after $danger_max_set_rounds selected-cell SET rounds"
}
