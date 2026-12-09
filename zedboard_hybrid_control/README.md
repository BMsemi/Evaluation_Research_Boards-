# ZedBoard X1 Evaluation Board Control

This package contains the FPGA code, Caravel firmware, controller, and GUI for
operating the X1 evaluation board with a ZedBoard.

Supported GUI operations:

- Read cell
- Read column
- Read full array
- SET
- RESET
- Cycle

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

Programming settings:

- PWM SET code: `0x10`
- PWM RESET code: `0xF0`
- Scan pulse length: 2400 clocks
- SET confirmation: 200 µS or higher
- Five readings are used for state verification

The controller does not permit voltages above the values shown in the table.

## Operation procedure

### Read

All cell and array reads use the shared scan-debug `VCC_SET`/`WL_SET` lines
at 0.4/2.5 V. The same profile is used after SET and RESET.

### SET

1. Read the selected cell.
2. Apply WB PWM SET at WL 0.44, 1.09, then 1.75 V.
3. Read after every PWM step and stop when SET is confirmed.
4. If all three PWM steps fail, repeat the same three WL levels using scan SET.
5. Read after every scan SET step and stop when SET is confirmed.

### RESET

1. Read the selected cell.
2. Apply WB PWM RESET.
3. Read the cell again.
4. If RESET is not confirmed, apply one scan RESET pulse with DAC2/SL at
   3.0 V, DAC3/WL at 2.5 V, and `OP_SET=0`.
5. Read the cell again and report the result.

### Cycle

The controller performs the complete SET procedure followed by the complete
RESET procedure.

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
