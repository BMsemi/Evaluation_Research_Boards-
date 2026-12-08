# Code guide and optional rebuild

## Control path

`host/run.py` creates a unique session and invokes Vivado Tcl locally. Vivado accesses VIO cores through ZedBoard JTAG. The FPGA configures the evaluation-board DAC/ADC/Si5351 and sends scan or WB commands to Caravel. The Caravel management firmware selects scan routing or receives a checked WB command; the fabricated user project performs the operation. ADC evidence returns through FPGA bulk pages with address, sequence and CRC checks.

The FT232H is used separately for management-flash/housekeeping access. It is not the path used by the Python cycling launcher. There is no required Teensy, remote SSH service, or external logic analyzer in this software path.

## Files to read first

| File | Main responsibility |
|---|---|
| `host/run.py` | Configuration, frozen per-session policy, file integrity, process lock, pre-launch history, explicit screen/cycle commands |
| `controller/runtime/customer_entry.tcl` | Select startup or experiment; exact ZedBoard part and cable configuration |
| `controller/runtime/initialize.tcl` | One FPGA load via the host helper, zero-initialized VIOs, DAC/ADC/clock startup, explicit 0.4 V correction |
| `controller/runtime/i2c_host.tcl` | VIO transport and acknowledged I2C operations; optional BIT load before VIO discovery |
| `controller/runtime/control_fresh.tcl` | Low-level DAC, scan, WB and bulk evidence decoding; only the frozen cycling actions are reachable from this package's dispatcher |
| `controller/runtime/cycling.tcl` | Read-profile enforcement, one-use programming claims, bounded fallbacks, five-cycle state/drift logic |
| `controller/runtime/cycling_main.tcl` | Startup checks, cycle dispatch and final rail restoration; separate zero-idle action |
| `firmware/gui_wb_mode.c` | Bootstrap mode selection, command checksum/handshake, WB setup/transactions, raw readback UART frames |
| `firmware/housekeeping.py` | Flash backup, sector/page commands and complete padded readback verification |
| `firmware/flash_caravel.py` | Explicit FT232H selection and customer flash/verify/release commands |
| `host/export_results.py` | Parse saved logs into CSV; no hardware access |

The C firmware's `issue_program_setup()` writes the same programming packet twice, retained from the deployed pipeline workaround. `perform_readbacks_and_stream()` reads the WB register and sends the raw words; it does not convert them to current. `scan_debug_idle()` routes the user-project scan interface and idles the CPU. FPGA RTL comments identify the packet/control, DAC, ADC and transport boundaries.

Several legacy procedures remain in `control_fresh.tcl` because they are dependencies of the tested transport. They are not a customer CLI. Do not call Tcl procedures interactively to bypass the frozen profile or claims.

## Rebuild the FPGA (optional)

Normal customer operation uses the prebuilt pair. To build from the included RTL and constraints, run full Vivado from this package folder:

```powershell
& 'C:\AMDDesignTools\2026.1\Vivado\bin\vivado.bat' -mode batch -source fpga/build_zedboard.tcl
```

The script creates the required VIO/ILA IP, synthesizes and routes for `xc7z020clg484-1`, checks setup/hold and critical DRC, and writes BIT/LTX/DCP and reports into `fpga/build_from_source`. It does not overwrite `fpga/prebuilt`. Review all timing, CDC, I/O and DRC reports. The project directory is disposable build output and `create_project -force` recreates that directory; keep custom projects elsewhere.

A new build is a new hardware revision for qualification, even with unchanged RTL. The customer launcher deliberately loads the released pair and checks release hashes; replacing files to bypass that check is not a validated deployment procedure. This package has not run a new synthesis or hardware test.

## Rebuild Caravel firmware (optional)

On Ubuntu, install a RISC-V bare-metal GCC/binutils toolchain and GNU Make, then:

```bash
cd firmware
make TOOLCHAIN_PREFIX=riscv64-unknown-elf
```

The included SDK supplies startup assembly, linker script, register definitions and support routines. The Makefile uses RV32 ILP32 (`rv32i_zicsr`), `-O0`, `__vexriscv__`, freestanding/no standard library settings. It writes ELF/BIN/HEX into `firmware/rebuilt`, preserving `prebuilt`. A toolchain version change can alter executable bytes and timing; compile success alone is not compatibility validation. The flash command is intentionally pinned to the deployed binary, not arbitrary rebuilt images.

## Provenance and integrity

- Protocol/runtime: commit `cc07d9d0f2c28808509a81695c04a6b692dcd558`, original r23/c23 runtime. The same selected-target protocol is used for r3/c30.
- FPGA: archived `Evaluation_Research_Boards-/FMC_Eval_Board/experiments/wb_pwm_forming_20261111/controller` sources and paired prebuilt artifacts.
- Firmware: source and rebuilt binary archived with the 12 November deployment, retained for the 18 November experiment. Explanatory comments were added; the executable C body was not changed.
- Customer adaptations: local configuration instead of lab-specific wrappers; one BIT load before VIO discovery; explicit startup read-rail correction to 0.4 V; standalone zero-idle command; local logging/export and history checks. The historical cycling algorithm's executable lines remain unchanged.

| Released artifact | SHA-256 |
|---|---|
| `fpga/prebuilt/zedboard_adc_capture.bit` | `5926f1f72710f043b9235044290645b33fa57135ebdfb533dcf6c3fd1f7dea31` |
| `fpga/prebuilt/zedboard_adc_capture.ltx` | `985bee207225d41bd83645e105e6c467f4c987945737cf9597933bb26ae70336` |
| `firmware/prebuilt/gui_wb_mode.bin` | `649437dc7e8c00f8b0e82057a8b928a55dc9a5b9e404d3b9bd0a751fbe976911` |

`host/run.py verify` verifies every released file. [PROVENANCE.json](PROVENANCE.json) records original source hashes and adaptations. File hashes establish file identity, not electrical correctness or measurement calibration.

Run `python -m unittest discover -s tests -v` for offline protocol/launcher/export checks. The tests mock controller actions; they never connect to either USB device.
