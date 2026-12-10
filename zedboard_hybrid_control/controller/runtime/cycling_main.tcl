# Standby is deliberately narrower than a read or programming profile.
# standby_profile writes only DAC2/3/4/5/14 and preserves every other DAC.
proc customer_standby {} { standby_profile }
lassign [status_read] h0 h1
set startup_receipt [expr 0x$h1]
if {($startup_receipt>>224)!=0x53435232} {
 if {($startup_receipt>>224)!=0x44504631 || ($startup_receipt&3)!=0 || (($startup_receipt>>22)&1) || !(($startup_receipt>>23)&1)} {error "Unexpected FPGA startup signature"}
 hold_cpu
 lassign [status_read] h0 h1
 if {([expr 0x$h1]>>224)!=0x53435232} {error "FPGA startup signature recovery failed"}
}
puts "CONTROL_STATUS $h0 $h1";flush stdout
set outcome [catch {
 hold_cpu
 if {$action ne "customer_idle" && (([expr 0x$h0]>>36)&1)!=1} {error "ADC unhealthy; no programming"}
 clock_profile 2
 if {$action eq "customer_idle"} {
  customer_standby
 } elseif {$action eq "cycling_screen"} {
  scan_profile 1
  cycling_screen
 } elseif {$action eq "cycling_run"} {
  scan_profile 1
  cycling_run $row $col
 } else {error "Invalid cycling action"}
} message options]
set restoring 1
set cleanup [catch {hold_cpu;clock_profile 2;standby_profile 1} cleanup_message]
if {$cleanup} {puts "RESTORE_FAILED $cleanup_message";flush stdout}
close_i2c_bridge
if {$outcome} {error $message}
if {$cleanup} {error "Requested final rail profile restoration failed: $cleanup_message"}
puts "JOB_COMPLETE $action";flush stdout
exit
