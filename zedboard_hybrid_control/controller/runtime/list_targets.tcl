# Enumerate JTAG targets only. No target is programmed and no array rail changes.
if {$argc!=1} {error "Expected hw_server URL"}
open_hw_manager
connect_hw_server -url [lindex $argv 0] -allow_non_jtag
foreach target [get_hw_targets -quiet] {puts "JTAG_TARGET $target"}
disconnect_hw_server
close_hw_manager
exit
