# ZedBoard X1 Evaluation Board Control

This package contains the FPGA code, Caravel firmware, controller, and GUI for
operating the X1 evaluation board with a ZedBoard.

Supported GUI operations:

- Read cell
- Read column
- Read full array
- SET
- RESET
- Cycle state1
- Cycle state2

## Package contents

| Folder | Contents |
|---|---|
| `fpga/` | FPGA RTL, constraints, build script, and prebuilt bitstream |
| `firmware/` | Caravel firmware source, build files, flashing tool, and prebuilt image |
| `controller/` | Vivado Tcl hardware controller |
| `gui/` | Local browser GUI and server |
| `host/` | Setup, verification, and result-export tools |
| `tests/` | Offline software tests |

## Requirements

- ZedBoard XC7Z020
- X1 FMC evaluation board
- FMC VADJ set to 1.8 V
- R9, R10, and R11 fitted as 56 Ω
- ZedBoard JTAG/PROG USB connection
- FT232H connection for flashing the Caravel firmware
- Python 3.10 or newer
- AMD Vivado with Zynq-7000 support

Power must be off while inserting or removing the FMC board or chip.

## Applied voltages and clocks

| Operation | VCC_READ | WL_READ | VCC_SET | WL_SET | VCC_RESET | WL_RESET | Clock |
|---|---:|---:|---:|---:|---:|---:|---:|
| Read / state verification | 0 V | 0 V | 0.4 V | 2.5 V | 0 V | 0 V | 2 MHz |
| WB PWM SET | 0 V | 0 V | 2.0 V | 0.44, 1.09, then 1.75 V | 0 V | 0 V | 10 MHz |
| Scan SET | 0 V | 0 V | 2.0 V | 0.44, 1.09, or 1.75 V | 0 V | 0 V | 2 MHz |
| WB PWM RESET | 0 V | 0 V | 0 V | 0 V | 2.5 V | 2.5 V | 10 MHz |
| Scan RESET (`OP_SET=0`) | 0 V | 0 V | 3.0 V on DAC2/SL | 2.5 V | 0 V | 0 V | 2 MHz |

Cycle state2 uses read 0.3/2.5 V, SET VCC 2.2 V with the same SET WL
sequence, and PWM/scan RESET VCC 3.3 V with WL 2.5, 2.7, then 3.0 V.

Programming settings:

- PWM SET code: `0x10`
- PWM RESET code: `0xF0`
- Scan pulse length: 2400 clocks
- SET confirmation: 200 µS or higher
- Five readings are used for state verification
- Cycle-only pulse count: 10 PWM followed by 10 scan pulses per direction
- Cycle state1: selected-cell RESET/SET window 5 µS; neighbor danger +2 µS
- Cycle state2: selected-cell RESET/SET window 10 µS; neighbor danger +4 µS

The controller rejects any voltage combination outside the selected operation
or cycle-state profile.

### Standby

When no operation is running, the controller commands only these outputs to
0 V: DAC2 `VCC_SET`, DAC3 `WL_SET`, DAC4 `WL_RESET`, DAC5 `VCC_RESET`, and
DAC14 `VDDA1`. It does not write DAC0/1, DAC6, DAC9-13, DAC15 `VCCD2`, or the
power mask during standby. VDDA1 is raised to 3.0 V for an active operation
and returned to 0 V afterward.

The DAC has no readback. Controller receipts confirm transmitted commands,
not physical voltage measurements.

## Operation procedure

### Read

All cell and array reads use the shared scan-debug `VCC_SET`/`WL_SET` lines
at 0.4/2.5 V. The same profile is used after SET and RESET.

### SET

1. Read the selected cell five times and keep that first state as the SET
   reference. If at least four readings are already at or above 200 µS, report
   SET as already confirmed and do not apply a pulse.
2. Keep the SET target fixed at 200 µS; later verification reads do not create
   a new baseline.
3. Apply WB PWM SET at WL 0.44, 1.09, then 1.75 V.
4. Read after every PWM step and stop when SET is confirmed.
5. If all three PWM steps fail, repeat the same three WL levels using scan SET.
6. Read after every scan SET step and stop when SET is confirmed.

### RESET

1. Read the selected cell.
2. Use that first pre-RESET median to set the target and check the 102 µS
   safety floor. If the first median is at or below the floor, report the cell
   as already protected and do not apply a pulse.
3. Apply WB PWM RESET.
4. Read the cell again. A result below 102 µS is allowed because the safety
   floor is checked only on the first pre-RESET read.
5. If RESET is not confirmed, apply one scan RESET pulse with DAC2/SL at
   3.0 V, DAC3/WL at 2.5 V, and `OP_SET=0`.
6. Read the cell again and report the result against the original target.

### Cycle state1 and Cycle state2

The cycle operation adds row-disturbance protection without changing the
standalone SET, RESET, or read procedures:

1. Read the selected cell and exhaust 10 PWM RESET plus 10 scan RESET pulses.
   RESET passes at −5 µS for state1 or −10 µS for state2.
2. Read all 32 cells in the selected row five times immediately before SET.
   These medians remain fixed for the complete guarded SET operation.
3. Exhaust 10 PWM SET plus 10 scan SET pulses on the selected cell. SET passes
   at +5 µS for state1 or +10 µS for state2.
4. Read the complete row again. The selected cell is excluded from neighbor
   checks. A non-selected cell is in the danger zone at +2 µS for state1 or
   +4 µS for state2 relative to its own pre-SET median.
5. RESET each danger-zone cell until it returns to or below its immutable
   pre-SET median, then repeat SET on the selected cell and check the row again.

Recovery is bounded to 10 RESET attempts per disturbed cell, four row
correction scans, and four selected-cell SET rounds. Exhausting a bound fails
the job and the existing cleanup restores standby. Multi-cycle runs end in SET.

## Verify the package

Open PowerShell in this folder and run:

```powershell
python host/run.py verify
python -m unittest discover -s tests -v
```

## FPGA setup

The supplied FPGA files are:

```text
fpga/prebuilt/zedboard_adc_capture.bit
fpga/prebuilt/zedboard_adc_capture.ltx
```

To rebuild the FPGA image:

```powershell
vivado.bat -mode batch -source fpga/build_zedboard.tcl
```

Create the local configuration and find the connected JTAG target:

```powershell
Copy-Item customer_config.example.json customer_config.json
python host/run.py targets
```

Update `customer_config.json`, then initialize the board:

```powershell
python host/run.py initialize
```

## Firmware setup

On the computer connected to the FT232H:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r firmware/requirements.txt
python firmware/flash_caravel.py identify
python firmware/flash_caravel.py flash --evidence firmware/evidence/first_load
python firmware/flash_caravel.py release
```

Continue only after `CARAVEL_SCAN_FLASH_VERIFIED` is reported.

## Start the GUI

Program and initialize the FPGA before starting the GUI. The launcher reads the
Vivado path, hardware-server address, and exact JTAG target from
`customer_config.json`.

```powershell
powershell -ExecutionPolicy Bypass -File gui/start_gui.ps1
```

Open:

```text
http://127.0.0.1:8765/
```

Use **Check bench** before starting a hardware operation. Keep **Dry run**
enabled when testing the GUI without connected hardware.

## Output files

GUI results are saved under `runs/`. Vivado logs are saved under `evidence/`.
These generated files are excluded from Git.
