# ZedBoard X1 Evaluation Board Control

This package contains the FPGA code, Caravel firmware, controller, and GUI for
operating the X1 evaluation board with a ZedBoard.

Supported GUI operations:

- Read cell
- Read column
- Read full array
- SET
- RESET
- Form
- Cycle States 1–6

## Package contents

| Folder | Contents |
|---|---|
| `fpga/` | FPGA RTL, constraints, build script, and prebuilt bitstream |
| `firmware/` | Caravel firmware source, build files, flashing tool, and prebuilt image |
| `controller/` | Vivado Tcl hardware controller |
| `gui/` | Local browser GUI and server |
| `host/` | Setup, verification, and result-export tools |
| `tests/` | Offline software tests and FPGA rail regression |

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

All cycle states use 0.3 V VCC and 2.5 V WL for scan verification. SET uses
2.2 V VCC and WL steps of 0.44, 1.09, and 1.75 V. PWM and scan RESET both use
2.7 V VCC and 2.5 V WL. The clocks and DAC routing follow the table above.

| Cycle state | SET target | RESET target | Neighbor increase during SET |
|---|---:|---:|---:|
| 1 | +5 µS | −5 µS | +2 µS |
| 2 | +10 µS | −10 µS | +4 µS |
| 3 | +15 µS | −15 µS | +5 µS |
| 4 | +20 µS | −20 µS | +5 µS |
| 5 | +25 µS | −25 µS | +5 µS |
| 6 | +30 µS | −30 µS | +5 µS |

PWM SET uses code `0x10` and PWM RESET uses `0xF0`. Scan pulses use 2400 clocks.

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
3. Use up to 10 PWM pulses and then up to 10 scan pulses as needed. Both
   use WL steps of 0.44, 1.09, and 1.75 V, then hold at 1.75 V. Five
   scan reads verify each pulse. Stop when SET is confirmed.
4. Scan the row before and after SET. RESET neighbors with a verified
   rise of at least 5 µS from their own original median.
5. A confirmed wrong-way move of at least 5 µS triggers reverse SET
   recovery. It uses the remaining pulse budget and checks the row after
   each pulse. Verified upward movement ends recovery. The GUI reports
   direction recovery and the 200 µS target separately.

### RESET

1. Read the selected cell.
2. Use that first pre-RESET median to set the target and check the 102 µS
   safety floor. If the first median is at or below the floor, report the cell
   as already protected and do not apply a pulse.
3. Use up to 10 PWM RESET pulses and then up to 10 scan RESET pulses as
   needed. Take five scan reads after each pulse. Stop on the target or
   a confirmed wrong-way move of at least 5 µS.
4. If the pulse budget runs out, the controller can accept a verified
   drop of at least 10 µS from the initial median. Verification applies
   to the selected cell.

### Form

1. Select **Form**, enter a row and column, and run. All five initial scan
   reads must be below 50 µS for the controller to start pulsing.
2. Form uses up to three scan SET pulses at 3.0 V VCC and 0.44, 1.09, then
   1.75 V WL. If the target is still unmet, Form uses up to three PWM SET
   pulses at 3.0 V VCC and 1.8 V WL, with codes `0x10`, `0x20`, and
   `0x30`. Form verifies after each pulse at 0.3 V VCC and
   2.5 V WL, and stops once four of five reads exceed the original
   selected-cell median by more than 50 µS and the neighbor checks pass.
3. The controller monitors the selected row and column. Confirmed row drift
   of 5 µS or more from a neighbor's original median triggers the opposite
   operation. Recovery SET uses 2.2 V VCC and WL steps of 0.44, 1.09, and
   1.75 V. Recovery RESET uses 3.0 V VCC and WL steps of 2.5, 2.7, and 3.0 V
   in both PWM and scan. After one PWM RESET pulse, five low-voltage scans
   verify the neighbor. If valid scans still put the neighbor above its
   recovery target, the controller switches directly to scan RESET. A
   clipped PWM baseline alone allows scan verification. New clipping or
   invalid scan feedback stops the run.
4. The controller rescans the neighbors and verifies the selected cell after
   recovery. It resumes the pulse sequence if the selected cell is still below
   target and the neighbors are clear. On column drift, it allows one cleanup
   pass on the identified row neighbors within the remaining recovery budget,
   then stops Form. Recovery failure or exhaustion also stops Form. Recovery
   is limited to four rounds per Form operation. Each neighbor can receive
   one PWM RESET and up to 10 scan
   RESET pulses, or up to 10 PWM and 10 scan SET pulses, per round.

### Cycle States 1–6

1. Select a cell, cycle state, and cycle count. Each cycle runs RESET first and then SET.
2. Each phase uses up to 10 PWM pulses followed by up to 10 scan pulses. Five scan reads
   verify each pulse, and four must meet the target for the phase to pass.
3. Before and after SET, the controller scans all 32 cells in the row. It RESETs disturbed
   neighbors toward their own pre-SET medians and verifies the row again.
4. After a confirmed reverse SET, recovery uses the remaining PWM pulses and then the
   remaining scan pulses. It checks the row after each pulse and stops on verified upward
   movement. The GUI reports direction recovery and the SET target separately.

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
