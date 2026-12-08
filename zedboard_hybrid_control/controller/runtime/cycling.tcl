# Dedicated 0.4-V protocol. No hardware access occurs while sourcing this file.
# Direct scan op1 uses the same scan packet/RESET/READY/SHIFT/HOLD FSM as op8,
# but allows an explicit 0.4-V restoration before any state-verification read.
rename command cycling_original_command
set cycling_dac [dict create]
set cycling_scan_pulse 0
set cycling_pulse_permission 0
# Check the exact 0.4-V DAC codes before every scan read. This prevents reading at a leftover programming voltage.
proc cycling_read_profile_require {} {
 foreach {ch code} {0 5243 1 32768 2 0 3 0 4 0 5 0 6 0 9 11796 10 11796 11 7864 12 20972 13 13107 mask 464} {
  if {![dict exists $::cycling_dac $ch] || [dict get $::cycling_dac $ch]!=$code} {
   error "0.4-V read profile not established: DAC $ch"
  }
 }
}
# Central opcode gate: scan/WB programming needs a single-use claim, and automatic 0.5-V ramp paths are rejected.
proc command {op payload {timeout 6000}} {
 # Prohibit hidden FPGA ramp/read paths that force 0.5 V.
 if {$op ni {1 2 3 4 5 14}} {error "Operation excluded from 0.4-V cycling: $op"}
 if {$op==2 && ($payload>>48)==0x2AD && (($payload>>46)&3)==0} {
  error "Hardcoded 0.5-V scan profile prohibited"
 }
 if {$op==14 || ($op==1 && !$::cycling_scan_pulse)} {cycling_read_profile_require}
 if {$op==3 || ($op==1 && $::cycling_scan_pulse)} {
  if {!$::cycling_pulse_permission || $::action ne "cycling_run"} {error "Programming claim missing"}
  set ::cycling_pulse_permission 0
 }
 set result [cycling_original_command $op $payload $timeout]
 if {$op==2} {
  if {($payload>>48)==0x2AD} {
   # WB profiles are not read profiles; require full explicit restoration.
   set ::cycling_dac [dict create]
  } else {
   set address [expr {($payload>>16)&255}];set code [expr {$payload&65535}]
   if {$address==9} {dict set ::cycling_dac mask $code} else {dict set ::cycling_dac [expr {$address-16}] $code}
   puts "CYCLING_DAC_WRITE address=$address code=$code";flush stdout
  }
 }
 return $result
}
# Scan-only READ profile. All SET and RESET rails are explicitly zero.
proc scan_profile {{cpu_already_held 0}} {
 if {$cpu_already_held ni {0 1}} {error "Invalid CPU-held flag"}
 if {!$cpu_already_held} {hold_cpu}
 foreach {ch value} {0 0.4 1 2.5 2 0 3 0 4 0 5 0 6 0 9 0.9 10 0.9 11 0.6 12 1.6 13 1.0} {dac $ch $value}
 power_mask_value 0x01D0
 cycling_read_profile_require
 puts "DAC_PROFILE cycling_read read_v=0.4 d0=0.4 d1=2.5 d2=0 d3=0 d4=0 d5=0 d6=0 mask=0x01D0";flush stdout
}
proc cycling_target_require {r c} {
 if {[list $r $c] ne $::cycling_target} {error "Frozen cycling target mismatch"}
}
# Write a durable exclusive claim BEFORE sending a programming command. Never delete claims to rerun an interrupted cycle.
proc cycling_claim {label} {
 cancel_check
 if {$::action ne "cycling_run" || ![regexp {^c[1-5]_(wb_(set|reset)|scan_set_[1-3]|scan_reset_1)$} $label]} {error "Unapproved pulse label"}
 set f [open [file join $::cycling_claim_dir "$label.claimed"] {WRONLY CREAT EXCL}]
 puts $f "job=$::jobid target=$::cycling_target label=$label time_ms=[clock milliseconds]";flush $f;close $f
 puts "CYCLING_PULSE_CLAIM label=$label target=$::cycling_target time_ms=[clock milliseconds]";flush stdout
 set ::cycling_pulse_permission 1
}
# Acquire five target samples plus rotating auxiliary references through the checked FPGA bulk transport.
proc cycling_reads {r c label} {
 cycling_read_profile_require
 set b [bulk_scan_block $r $c pre 0 2400 $label "aux_$label" 0]
 return [dict get $b target_currents]
}
# Read 32 row cells + 31 other column cells (63 unique), then fixed r9/c13. Each cell has five target samples.
proc cycling_cross {r c label} {
 cycling_read_profile_require
 set result [dict create]
 puts "CYCLING_CROSS_BEGIN label=$label target_row=$r target_col=$c cells=63 repeats=5 read_v=0.4 time_ms=[clock milliseconds]";flush stdout
 set points {}
 for {set j 0} {$j<32} {incr j} {lappend points [list $r $j]}
 for {set j 0} {$j<32} {incr j} {if {$j!=$r} {lappend points [list $j $c]}}
 foreach point $points {
  lassign $point rr cc
  set v [cycling_reads $rr $cc "cross_${label}_r${rr}_c${cc}"]
  set m [sample_median $v];dict set result "$rr,$cc" $m
  puts "CYCLING_CROSS_CELL label=$label row=$rr col=$cc median_uA=$m read_v=0.4";flush stdout
 }
 set v [cycling_reads 9 13 "fixed_$label"]
 dict set result fixed [sample_median $v]
 puts "CYCLING_CROSS_END label=$label cells=63 time_ms=[clock milliseconds]";flush stdout
 return $result
}
# Preserve phase/cumulative reference changes. Exclude the target from the 62 neighbour-reference count.
proc cycling_drift {r c label before after} {
 set maxv 0.0;set failed 0
 dict for {key a} $before {
  set b [dict get $after $key];set delta [expr {$b-$a}]
  set target [expr {$key eq "$r,$c"}]
  puts "CYCLING_DRIFT label=$label cell=$key target=$target before_uA=$a after_uA=$b delta_uA=$delta limit_uA=10.0"
  if {!$target && $key ne "fixed"} {
   set maxv [expr {max($maxv,abs($delta))}]
   if {abs($delta)>10} {incr failed}
  }
 }
 puts "CYCLING_DRIFT_SUMMARY label=$label non_target_count=62 above_limit=$failed max_abs_uA=$maxv fixed_delta_uA=[expr {[dict get $after fixed]-[dict get $before fixed]}]";flush stdout
 return $failed
}
# A passing median alone is insufficient: at least four of five samples must meet the state threshold.
proc cycling_state {op values} {
 if {[llength $values]!=5} {error "Exactly five state reads required"}
 set count 0
 foreach x $values {
  if {($op eq "set" && $x>=28.0) || ($op eq "reset" && $x<=27.40504432)} {incr count}
 }
 return [expr {$count>=4}]
}
# Reject out-of-range pre-program current. These ceilings are protocol limits, not current-compliance circuits.
proc cycling_entry {values {operation set}} {
 if {[llength $values]!=5} {error "Missing entry reads"}
 if {$operation ni {set reset}} {error "Invalid entry operation"}
 # RESET retains the prior protocol's 80-uA measured-current ceiling. The initial
 # 64-uA limit extrapolated conductance between read biases without calibration.
 # SET remains capped at 64 uA; no voltage, PWM or pulse-count limit is raised.
 set ceiling [expr {$operation eq "reset" ? 80.0 : 64.0}]
 foreach x $values {if {$x< -1 || $x>$ceiling} {error "Current outside $operation cycling entry range (-1..$ceiling uA at 0.4 V)"}}
}
# Report state attainment, >=4-uA directional change, and SET overshoot separately.
proc cycling_metric {label op before after} {
 set a [sample_median $before];set b [sample_median $after];set d [expr {$b-$a}]
 set met [cycling_state $op $after]
 set directional [expr {$op eq "set" ? $d>=4.0 : $d<=-4.0}]
 set overshoot [expr {$op eq "set" && [lindex [lsort -real $after] end]>48.0}]
 puts "CYCLING_ATTEMPT label=$label operation=$op pre_uA=$a post_uA=$b delta_uA=$d state_met=$met directional=$directional response=[expr {$met && $directional}] set_window_exceeded=$overshoot read_v=0.4";flush stdout
 return $met
}
# One logical WB transaction: fresh target read, 10-MHz PWM programming, restore 0.4 V, then fresh target read.
proc cycling_wb {r c op cycle} {
 cycling_target_require $r $c
 set label "c${cycle}_wb_$op"
 set before [cycling_reads $r $c "${label}_pre"]
 cycling_entry $before $op
 set pwm [expr {$op eq "set" ? 16 : 240}]
 set v 2.5
 set wl [expr {$op eq "set" ? 2.0 : 2.5}]
 hold_cpu 1;clock_profile 10;phase_p_profile $op $v $wl 1
 cycling_claim $label
 puts "CYCLING_PULSE_BEGIN label=$label mode=WB operation=$op voltage=$v wl=$wl pwm=$pwm time_ms=[clock milliseconds]";flush stdout
 wb_capture $r $c $op $pwm 1
 puts "CYCLING_PULSE_END label=$label time_ms=[clock milliseconds]";flush stdout
 hold_cpu;clock_profile 2;scan_profile 1
 set b [bulk_scan_block $r $c post 0 2400 "${label}_post" "aux_${label}_post" 1]
 set after [dict get $b target_currents]
 set s $::last_wb_shunt
 set clip [expr {[dict get $s baseline_clip] || [dict get $s active_clip]}]
 set confirmed [expr {[dict get $s sustained_any] && !$clip}]
 puts "CYCLING_WB_ANALOG label=$label confirmed=$confirmed clipped=$clip";flush stdout
 cycling_metric $label $op $before $after
 if {$clip} {error "WB pulse observation clipped; preserved postreads, no blind retry"}
 return $after
}
# Bounded scan fallback only: SET uses at most three WL steps; RESET uses one 2.5-V pulse. No unbounded ramp.
proc cycling_scan {r c op cycle index v wl} {
 cycling_target_require $r $c
 if {($op eq "set" && ($v!=2.0 || $index<1 || $index>3 || $wl!=[lindex {0.44 1.09 1.75} [expr {$index-1}]])) || ($op eq "reset" && ($v!=2.5 || $wl!=2.5 || $index!=1))} {error "Scan fallback settings mismatch"}
 set label "c${cycle}_scan_${op}_$index"
 set before [cycling_reads $r $c "${label}_pre"]
 cycling_entry $before $op
 hold_cpu
 if {$op eq "set"} {
  foreach {ch value} [list 0 0 1 0 2 $v 3 $wl 4 0 5 0 6 0] {dac $ch $value}
  power_mask_value 0x01F3
 } else {
  foreach {ch value} [list 0 0 1 0 2 0 3 0 4 $wl 5 $v 6 0] {dac $ch $value}
  power_mask_value 0x01CF
 }
 cycling_claim $label
 puts "CYCLING_PULSE_BEGIN label=$label mode=scan operation=$op voltage=$v wl=$wl hold=2400 clock_mhz=2 time_ms=[clock milliseconds]";flush stdout
 set ::cycling_scan_pulse 1
 # Vivado 2022.2 uses Tcl 8.5, so use catch-based cleanup instead of the Tcl
 # 8.6 try/finally command. Preserve the original pulse error after restoring
 # the read profile.
 set pulse_outcome [catch {
  set pair [scan_capture $r $c [expr {$op eq "set"}] 2400 $label 0 1]
 } pulse_message pulse_options]
 set ::cycling_scan_pulse 0
 set restore_outcome [catch {hold_cpu;scan_profile 1} restore_message restore_options]
 if {$pulse_outcome} {return -options $pulse_options $pulse_message}
 if {$restore_outcome} {return -options $restore_options $restore_message}
 lassign $pair h0 h1
 set a [expr 0x$h0];set b [expr 0x$h1]
 set packet [expr {(($op eq "set")<<15)|($r<<10)|($c<<5)|$r}]
 if {($b>>224)!=0x53435232 || !(($a>>9)&1) || ($a&1280) || (($a>>16)&65535)!=$packet} {error "Scan pulse receipt/address invalid"}
 set clip [expr {($a>>37)&1}]
 puts "CYCLING_SCAN_PULSE_RAW label=$label h0=$h0 h1=$h1 clipped=$clip"
 puts "CYCLING_PULSE_END label=$label time_ms=[clock milliseconds]";flush stdout
 set after [cycling_reads $r $c "${label}_post"]
 cycling_metric $label $op $before $after
 if {$clip} {error "Scan programming trace clipped; preserved postreads, no further pulses"}
 return $after
}
# Read-only initial screen: two five-sample blocks per selected target. Eligibility is checked by the Python launcher.
proc cycling_screen {} {
 foreach point $::cycling_candidates {
  lassign $point r c
  for {set n 1} {$n<=2} {incr n} {
   set v [cycling_reads $r $c "screen_${n}_r${r}_c${c}"]
   puts "CYCLING_SCREEN row=$r col=$c pass=$n values_uA=[join $v ,] median_uA=[sample_median $v] read_v=0.4";flush stdout
  }
 }
}
# Five attempts on the SAME cell. Each cycle saves full spatial windows before SET, after SET/fallback, and after RESET/fallback.
proc cycling_run {r c {start_cycle 1}} {
 cycling_target_require $r $c
 if {$start_cycle!=1} {error "Only new five-cycle jobs allowed; no implicit resume"}
 if {$start_cycle==1} {set initial [cycling_cross $r $c initial_stability]} else {set baseline $::resume_before}
 for {set cycle $start_cycle} {$cycle<=5} {incr cycle} {
  puts "CYCLING_CYCLE_BEGIN cycle=$cycle row=$r col=$c read_v=0.4 time_ms=[clock milliseconds]";flush stdout
  set before [cycling_cross $r $c "c${cycle}_before"]
  if {$cycle==1} {
   if {abs([dict get $before "$r,$c"]-[dict get $initial "$r,$c"])>0.8 || [dict get $before "$r,$c"]>=8.0 || [dict get $initial "$r,$c"]>=8.0 || [dict get $before "$r,$c"]< -0.2 || [dict get $initial "$r,$c"]< -0.2} {error "New target unstable or outside low-current starting range; no programming"}
   cycling_drift $r $c initial_no_pulse $initial $before
   set baseline $before
  }
  set s [cycling_wb $r $c set $cycle];set scan_set_count 0
  if {![cycling_state set $s]} {
   foreach wl {0.44 1.09 1.75} {
    incr scan_set_count
    set s [cycling_scan $r $c set $cycle $scan_set_count 2.0 $wl]
    if {[cycling_state set $s]} {break}
   }
  }
  set set_met [cycling_state set $s]
  set after_set [cycling_cross $r $c "c${cycle}_after_set"]
  set set_spatial_met [expr {[dict get $after_set "$r,$c"]>=28.0}]
  set set_met [expr {$set_met && $set_spatial_met}]
  cycling_drift $r $c "c${cycle}_set" $before $after_set
  set scan_reset_count 0
  # A failed SET is retained; do not call a low-state read a successful RESET.
  # Continue the next bounded cycle under the user's failed-cell preference.
  if {!$set_met || !$set_spatial_met} {
   puts "CYCLING_RESET_SKIPPED cycle=$cycle reason=SET_unconfirmed";flush stdout
   set q $s;set reset_met 0;set after_reset [cycling_cross $r $c "c${cycle}_after_reset"]
  } else {
   set q [cycling_wb $r $c reset $cycle]
   if {![cycling_state reset $q]} {
    set q [cycling_scan $r $c reset $cycle 1 2.5 2.5];set scan_reset_count 1
   }
   set reset_met [cycling_state reset $q]
   set after_reset [cycling_cross $r $c "c${cycle}_after_reset"]
   if {[dict get $after_reset "$r,$c"]>27.40504432} {set reset_met 0}
   cycling_drift $r $c "c${cycle}_reset" $after_set $after_reset
  }
  set drift_fail [cycling_drift $r $c "c${cycle}_whole" $before $after_reset]
  set cumulative_fail [cycling_drift $r $c "c${cycle}_cumulative" $baseline $after_reset]
  puts "CYCLING_CYCLE_COMPLETE cycle=$cycle row=$r col=$c before_uA=[dict get $before "$r,$c"] set_uA=[sample_median $s] reset_uA=[sample_median $q] set_confirmed=$set_met reset_confirmed=$reset_met scan_set_pulses=$scan_set_count scan_reset_pulses=$scan_reset_count cycle_reference_failures=$drift_fail cumulative_reference_failures=$cumulative_fail read_v=0.4";flush stdout
 }
 puts "CYCLING_COMPLETE cycles=5 row=$r col=$c read_v=0.4";flush stdout
}
