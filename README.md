# X1 Evaluation Board — ZedBoard Control

This repository contains the FPGA, Caravel firmware, controller, and GUI for
operating the X1 evaluation board with a ZedBoard.

The supported GUI operations are Read, Read Column, Read Array, SET, RESET,
and Cycle.

## Requirements

- ZedBoard XC7Z020 with the X1 FMC evaluation board
- FMC VADJ set and measured at 1.8 V
- R9, R10, and R11 fitted as 56 Ω
- ZedBoard JTAG/PROG USB connected to the Windows computer
- FT232H connected to the Linux computer used for firmware flashing
- Python 3.10 or newer
- AMD Vivado with Zynq-7000 device and cable support

Power must be off while inserting or removing the FMC board or chip.

## 1. Download and verify

Open PowerShell:

```powershell
git clone https://github.com/BMsemi/Evaluation_Research_Boards-.git
cd Evaluation_Research_Boards-\zedboard_hybrid_control
python host/run.py verify
Copy-Item customer_config.example.json customer_config.json
notepad customer_config.json
```

In `customer_config.json`:

1. Set the correct Vivado path.
2. Enter the board and chip identifiers.
3. Set each physical check to `true` only after checking the hardware.
4. Keep the supplied excluded rows and columns.

## 2. Connect to the ZedBoard

Start the Vivado Hardware Server and leave it running. For example:

```powershell
& 'C:\Xilinx\Vivado\2022.2\bin\hw_server.bat' -s tcp::3121
```

In a second PowerShell window, find the exact JTAG target:

```powershell
python host/run.py targets
```

Copy the reported `JTAG_TARGET` value into `jtag_target` in
`customer_config.json`.

## 3. Program the FPGA and initialize the board

The FPGA must be programmed before starting the GUI:

```powershell
python host/run.py initialize
```

This command loads the supplied ZedBoard bitstream and initializes the clock
generator, DAC, and ADC. Continue only after the console reports:

```text
FPGA_PROGRAMMED
CUSTOMER_INITIALIZE_COMPLETE
COMPLETE initialize
```

## 4. Flash the Caravel firmware

On the Linux computer connected to the FT232H:

```bash
git clone https://github.com/BMsemi/Evaluation_Research_Boards-.git
cd Evaluation_Research_Boards-/zedboard_hybrid_control
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r firmware/requirements.txt
python firmware/flash_caravel.py identify
python firmware/flash_caravel.py flash --evidence firmware/evidence/first_load
python firmware/flash_caravel.py release
```

Continue only after `CARAVEL_SCAN_FLASH_VERIFIED` is reported.

## 5. Launch the GUI

Return to the Windows PowerShell window in `zedboard_hybrid_control`:

```powershell
powershell -ExecutionPolicy Bypass -File gui/start_gui.ps1
```

Open the following address in a browser:

```text
http://127.0.0.1:8765/
```

## 6. Use the GUI

1. Click **Check bench** and confirm that the FPGA, ADC, and clock are ready.
2. Select an operation.
3. Enter the row and column from 0 to 31.
4. Keep **Dry run** enabled to test the GUI without operating the hardware.
5. Disable **Dry run** only when the connected board is ready.
6. Click **Start** and wait for the operation to complete.

| Operation | Action |
|---|---|
| Read | Reads the selected cell using scan mode |
| Read Column | Reads all 32 cells in the selected column |
| Read Array | Reads the complete 32 × 32 array |
| SET | Tries WB PWM SET at all three WL levels with verification, then repeats the same bounded scan SET grid if required |
| RESET | Uses WB PWM RESET, verifies the cell, then uses bounded scan RESET if required |
| Cycle | Performs SET followed by RESET for the selected cell |

Do not start another command while an operation is running. Use **Stop** only
when an active operation must be cancelled, and wait for rail restoration.

## Operating limits

| Operation | Rail pair | VCC | WL | Clock |
|---|---|---:|---:|---:|
| Scan Read / state verification | VCC_SET / WL_SET | 0.4 V | 2.5 V | 2 MHz |
| WB PWM SET | VCC_SET / WL_SET | 2.0 V | 0.44, 1.09, then 1.75 V | 10 MHz |
| Scan SET | VCC_SET / WL_SET | 2.0 V | 0.44, 1.09, then 1.75 V | 2 MHz |
| WB PWM RESET | VCC_RESET / WL_RESET | 2.5 V | 2.5 V | 10 MHz |
| Scan RESET (`OP_SET=0`) | DAC2 SL/VCC_SET / DAC3 WL_SET | 3.0 V | 2.5 V | 2 MHz |

The controller enforces these limits. Scan-debug READ, SET, and RESET use only
the shared VCC_SET/WL_SET lines. Every initial and post-pulse state read uses
the same non-disturbing 0.4 V scan-sense profile.

## Finish safely

After completing the experiment, close the GUI and switch the operation rails
off:

```powershell
python host/run.py idle
```

Results are stored under `zedboard_hybrid_control/runs/`. Additional package
details are available in
[`zedboard_hybrid_control/README.md`](zedboard_hybrid_control/README.md).
