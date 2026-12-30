# Form a single eligible cell and correct verified disturbance in its row.
proc hybrid_form_neighbor_reads {r c stage} {
    set readings [dict create]
    for {set i 0} {$i < 32} {incr i} {
        if {$i != $c} {
            dict set readings [list $r $i] [hybrid_read5 $r $i "${stage}_r${r}_c${i}"]
        }
        if {$i != $r} {
            dict set readings [list $i $c] [hybrid_read5 $i $c "${stage}_r${i}_c${c}"]
        }
    }
    return $readings
}

proc hybrid_form_recovery_operation {values reference limit} {
    if {[hybrid_vote_ge $values [expr {$reference + $limit}]]} { return reset }
    if {[hybrid_vote_le $values [expr {$reference - $limit}]]} { return set }
    return ""
}

proc hybrid_form_verify_cleanup_row {r c stage references candidates limit} {
    set row_values [hybrid_read_row5 $r "${stage}_cleanup_final"]
    dict for {nc values} $row_values {
        if {$nc == $c} { continue }
        set reference [hybrid_median5 [dict get $references [list $r $nc]]]
        set status clear
        if {[hybrid_form_recovery_operation $values $reference $limit] ne ""} {
            set status disturbed
        } elseif {[dict exists $candidates $nc]} {
            lassign [dict get $candidates $nc] reference operation
            set vote [expr {$operation eq "reset" ? "hybrid_vote_le" : "hybrid_vote_ge"}]
            set status [expr {[$vote $values $reference] ? "recovered" : "within_band"}]
        }
        puts [format "EVENT FORM_ROW_FINAL r%d/c%d status=%s initial_uS=%.6f final_uS=%.6f" \
            $r $nc $status $reference [hybrid_median5 $values]]
    }
    flush stdout
    return [dict get $row_values $c]
}

# Keep the original references across all forming pulses and recovery sweeps.
# Column drift stops Form after at most one cleanup pass on the selected row.
proc hybrid_form_guard {r c pulse references rounds} {
    global danger_max_row_corrections
    set disturb_delta_uS 5.0
    for {set sweep 0} {1} {incr sweep} {
        set stage "form_p${pulse}_sweep${sweep}"
        set neighbors [hybrid_form_neighbor_reads $r $c $stage]
        set candidates [dict create]
        set column_disturbed 0
        dict for {cell values} $neighbors {
            set reference [hybrid_median5 [dict get $references $cell]]
            set operation [hybrid_form_recovery_operation $values $reference $disturb_delta_uS]
            if {$operation eq ""} { continue }
            lassign $cell nr nc
            puts [format "EVENT FORM_NEIGHBOR r%d/c%d initial_uS=%.6f measured_uS=%.6f" $nr $nc $reference [hybrid_median5 $values]]
            if {$nr == $r} {
                dict set candidates $nc [list $reference $operation]
            } else {
                set column_disturbed 1
            }
        }
        flush stdout
        if {$column_disturbed &&
            ([dict size $candidates] == 0 || $rounds >= $danger_max_row_corrections)} {
            set selected [hybrid_form_verify_cleanup_row $r $c $stage $references $candidates $disturb_delta_uS]
            return [list neighbor_disturbance $rounds $selected]
        }
        if {[dict size $candidates] == 0} { return [list safe $rounds] }
        if {$rounds >= $danger_max_row_corrections} {
            return [list neighbor_recovery_limit $rounds]
        }
        incr rounds
        foreach nc [dict keys $candidates] {
            lassign [dict get $candidates $nc] reference
            # Fresh reads account for any corrections earlier in this sweep.
            set values [hybrid_read5 $r $nc "${stage}_confirm_c${nc}"]
            set operation [hybrid_form_recovery_operation $values $reference $disturb_delta_uS]
            if {$operation eq ""} { continue }
            dict set candidates $nc [list $reference $operation]
            puts "EVENT FORM_RECOVERY begin r$r/c$nc operation=$operation round=$rounds target_uS=$reference"; flush stdout
            set tag "1form_p${pulse}_r${rounds}_c${nc}"
            set recovery [hybrid_cycle_program $r $nc $operation $tag $values $reference]
            set passed [dict get $recovery passed]
            puts "EVENT FORM_RECOVERY result r$r/c$nc operation=$operation round=$rounds passed=$passed median_uS=[dict get $recovery median] pwm_pulses=[dict get $recovery pwm_pulses] scan_pulses=[dict get $recovery scan_pulses]"; flush stdout
            if {!$passed && (!$column_disturbed || [dict get $recovery clipped] || [dict get $recovery wrong_way])} {
                return [list neighbor_recovery_failed $rounds]
            }
        }
        # The column finding stays latched even if all row corrections pass.
        if {$column_disturbed} {
            set selected [hybrid_form_verify_cleanup_row $r $c $stage $references $candidates $disturb_delta_uS]
            return [list neighbor_disturbance $rounds $selected]
        }
    }
}

proc hybrid_form {r c} {
    global setv setwl last_wb_shunt
    set unformed_threshold_uS 50.0
    set pwm_limit 3
    set scan_limit 3
    set scan_wl_steps {0.44 1.09 1.75}
    puts "EVENT FORM_BEGIN r$r/c$c VCC=$setv V PWM_WL=$setwl V sequence=scan_then_pwm scan_limit=$scan_limit pwm_limit=$pwm_limit initial_limit_uS=$unformed_threshold_uS target_increase_uS=50"
    flush stdout
    set values [hybrid_sense_read5 $r $c form_initial_read]
    set initial [hybrid_median5 $values]
    set target [expr {$initial + 50.0}]
    set pulses 0
    set pwm_pulses 0
    set scan_pulses 0
    set recovery_rounds 0
    set outcome ineligible
    if {[lindex [lsort -real $values] end] < $unformed_threshold_uS} {
        set references [hybrid_form_neighbor_reads $r $c form_pre]
        set outcome pulse_limit
        while {$pulses < $pwm_limit + $scan_limit} {
            cancel_check
            incr pulses
            if {$scan_pulses < $scan_limit} {
                set transport scan
                set wl [lindex $scan_wl_steps [expr {min($scan_pulses, [llength $scan_wl_steps] - 1)}]]
                incr scan_pulses
                hybrid_scan_pulse $r $c set 1form $scan_pulses $wl
                set transport_pulse $scan_pulses
            } else {
                set transport pwm
                if {$pwm_pulses == 0} {
                    puts "EVENT FORM_FALLBACK r$r/c$c remaining_pwm=$pwm_limit"; flush stdout
                }
                incr pwm_pulses
                set pwm_code [expr {0x10 * $pwm_pulses}]
                hybrid_wb_pwm $r $c set 1form $pwm_pulses $setwl $pwm_code
                set transport_pulse $pwm_pulses
            }
            set values [hybrid_sense_read5 $r $c "form_after_${transport}_set_${transport_pulse}_read"]
            if {$transport eq "pwm" &&
                ([dict get $last_wb_shunt baseline_clip] || [dict get $last_wb_shunt active_clip])} {
                set outcome clipped
                break
            }
            if {[lindex [lsort -real $values] end] > 120.0} {
                set outcome ceiling
                break
            }
            lassign [hybrid_form_guard $r $c $pulses $references $recovery_rounds] guard updated_rounds selected
            if {$selected ne ""} {
                set values $selected
            } elseif {$updated_rounds > $recovery_rounds} {
                set values [hybrid_sense_read5 $r $c "form_after_recovery_${pulses}_read"]
            }
            set recovery_rounds $updated_rounds
            if {[lindex [lsort -real $values] end] > 120.0} {
                set outcome ceiling
                break
            }
            if {$guard ne "safe"} {
                set outcome $guard
                break
            }
            # A transient crossing gets a read-only confirmation. If recovery
            # moved the selected cell below target, continue the same sequence.
            if {[lindex [lsort -real $values] end] > $target} {
                if {![hybrid_vote_gt $values $target]} {
                    set values [hybrid_read5 $r $c "form_confirm_${pulses}_read"]
                    if {[lindex [lsort -real $values] end] > 120.0} {
                        set outcome ceiling
                        break
                    }
                }
                set outcome [expr {[hybrid_vote_gt $values $target] ? "formed" : "unconfirmed"}]
                break
            }
        }
    }
    set final [hybrid_median5 $values]
    puts [format "EVENT FORM_RESULT outcome=%s pulses=%d initial_uS=%.6f final_uS=%.6f delta_uS=%.6f recovery_rounds=%d pwm_pulses=%d scan_pulses=%d" \
        $outcome $pulses $initial $final [expr {$final - $initial}] $recovery_rounds $pwm_pulses $scan_pulses]
    flush stdout
}
