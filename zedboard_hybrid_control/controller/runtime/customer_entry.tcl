# Vivado entry point generated/configured by host/run.py, not by editing this file.
# Each session gets an immutable customer_session.tcl and fresh_policy.tcl.
set here [file dirname [file normalize [info script]]]
source [file join $here customer_session.tcl]
set hw_part xc7z020
set hw_target_frequency 1000000
set fmc_mux_address 0x74
set fmc_mux_value 0x04
set fmc_mux_bypass 1
if {$customer_mode eq "initialize"} {
 # Load the image before i2c_host looks for VIOs: supports an unconfigured FPGA.
 set program_before_vio $bitfile
 source [file join $here initialize.tcl]
} elseif {$customer_mode eq "experiment"} {
 # This path never reloads the FPGA or flashes Caravel.
 source [file join $here control_fresh.tcl]
} else {error "Unsupported customer mode"}
