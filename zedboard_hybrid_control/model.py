"""Current PCB measurements and strict, shell-safe operation parameters."""
import math
from datetime import datetime, timezone

PATHS = ["READ / R9", "RESET / R11", "SET / R10", "ADC4", "ADC5"]
DEFAULTS = dict(mode="read", row=0, col=0, set_v=2.0, set_wl=1.75,
                reset_v=2.5, reset_wl=2.5, hold=2400, cycles=1, dry_run=True,
                weight_matrix=[[1, 0], [0, 1]], input_vector=[1, 1],
                program_matrix=False, program_start=0)
CYCLE_RAILS = {
    "set_v": 2.2, "set_wl": 1.75, "reset_v": 2.7, "reset_wl": 2.5,
    "read_v": 0.3, "set_wl_sequence": [0.44, 1.09, 1.75],
    "pwm_reset_v": 2.7, "scan_reset_v": 2.7, "reset_wl_sequence": [2.5],
}
CYCLE_PROFILES = {
    "cycle_state1": {
        **CYCLE_RAILS,
        "label": "Cycle state1",
        "selected_delta_uS": 5.0, "disturb_delta_uS": 2.0,
    },
    "cycle_state2": {
        **CYCLE_RAILS,
        "label": "Cycle state2",
        "selected_delta_uS": 10.0, "disturb_delta_uS": 4.0,
    },
    "cycle_state3": {
        **CYCLE_RAILS,
        "label": "Cycle state3",
        "selected_delta_uS": 15.0, "disturb_delta_uS": 5.0,
    },
    "cycle_state4": {
        **CYCLE_RAILS,
        "label": "Cycle state4",
        "selected_delta_uS": 20.0, "disturb_delta_uS": 5.0,
    },
    "cycle_state5": {
        **CYCLE_RAILS,
        "label": "Cycle state5",
        "selected_delta_uS": 25.0, "disturb_delta_uS": 5.0,
    },
    "cycle_state6": {
        **CYCLE_RAILS,
        "label": "Cycle state6",
        "selected_delta_uS": 30.0, "disturb_delta_uS": 5.0,
    },
}
FORMING_PROFILE = {
    "set_v": 3.0, "set_wl": 1.8, "reset_v": 3.0, "reset_wl": 3.0, "read_v": 0.3,
    "unformed_threshold_uS": 50.0, "target_increase_uS": 50.0,
    "neighbor_limit_uS": 5.0, "absolute_ceiling_uS": 120.0,
    "pwm_codes": ["0x10", "0x20", "0x30"],
    "scan_pulse_limit": 3, "scan_set_v": 3.0, "scan_set_wl_sequence": [0.44, 1.09, 1.75],
    "max_recovery_rounds": 4, "recovery_pwm_limit": 10, "recovery_scan_limit": 10,
    "recovery_reset_pwm_limit": 1,
    "recovery_set_v": 2.2, "recovery_set_wl_sequence": [0.44, 1.09, 1.75],
    "recovery_reset_wl_sequence": [2.5, 2.7, 3.0],
}
MODES = ["read", "set", "reset", "form", *CYCLE_PROFILES, "column", "array", "check"]

def now():
    return datetime.now(timezone.utc).isoformat()

def validate(data):
    if not isinstance(data, dict) or set(data)-set(DEFAULTS):
        raise ValueError("Unknown request fields")
    mode = data.get("mode", DEFAULTS["mode"])
    profile = FORMING_PROFILE if mode == "form" else CYCLE_PROFILES.get(mode, DEFAULTS)
    rails = ("set_v", "set_wl", "reset_v", "reset_wl")
    p = DEFAULTS | {key: profile[key] for key in rails} | data
    if p["mode"] not in MODES:
        raise ValueError("Unknown operation")
    for key, lo, hi in [("row",0,31),("col",0,31),("hold",20,12000),("cycles",1,10)]:
        if type(p[key]) is not int or not lo <= p[key] <= hi:
            raise ValueError(f"{key} must be an integer from {lo} to {hi}")
    for key in ("set_v", "set_wl", "reset_v", "reset_wl"):
        if type(p[key]) not in (int,float) or not math.isfinite(p[key]) or not 0 <= p[key] <= 3.3:
            raise ValueError(f"{key} must be 0–3.3 V")
    if mode == "form" and p["cycles"] != 1:
        raise ValueError("Form requires one selected-cell operation")
    if any(p[key] != profile[key] for key in rails):
        label = CYCLE_PROFILES.get(p["mode"], {"label": "Hybrid operation"})["label"]
        raise ValueError(f"{label} voltage profile is fixed")
    if p["hold"] != 2400:
        raise ValueError("Hybrid programming pulse length is fixed at 2400 clocks (1.2 ms)")
    if type(p["dry_run"]) is not bool:
        raise ValueError("dry_run must be boolean")
    if type(p["program_matrix"]) is not bool:
        raise ValueError("program_matrix must be boolean")
    if type(p["program_start"]) is not int or p["program_start"] < 0:
        raise ValueError("program_start must be a non-negative integer")
    matrix, vector = p["weight_matrix"], p["input_vector"]
    if p["mode"] == "scan_mac":
        if not isinstance(matrix, list) or not 1 <= len(matrix) <= 32:
            raise ValueError("weight_matrix must contain 1–32 rows")
        if not all(isinstance(row, list) for row in matrix):
            raise ValueError("weight_matrix rows must be arrays")
        cols = len(matrix[0]) if matrix else 0
        if not 1 <= cols <= 32 or any(len(row) != cols for row in matrix):
            raise ValueError("weight_matrix must be rectangular with 1–32 columns")
        if any(type(weight) is not int or weight not in (0, 1) for row in matrix for weight in row):
            raise ValueError("weight_matrix supports binary weights 0/1")
        if not isinstance(vector, list) or len(vector) != len(matrix):
            raise ValueError("input_vector length must equal weight_matrix rows")
        if any(type(value) is not int or not -128 <= value <= 127 for value in vector):
            raise ValueError("input_vector values must be signed 8-bit integers")
        if p["program_start"] > len(matrix)*cols:
            raise ValueError("program_start exceeds the matrix cell count")
    return p

def plan(p):
    m=p["mode"]
    cycle_profile=CYCLE_PROFILES.get(m)
    if m == "form":
        profile = FORMING_PROFILE
        pwm_limit = len(profile["pwm_codes"])
        scan_limit = profile["scan_pulse_limit"]
        forming_limit = pwm_limit + scan_limit
        recovery_limit = 31 * profile["max_recovery_rounds"] * (
            profile["recovery_pwm_limit"] + profile["recovery_scan_limit"])
        return {"cells": 1, "test_cell": f'r{p["row"]}/c{p["col"]}',
                "program_operations_max": forming_limit + recovery_limit,
                "forming_pulses_max": forming_limit, "recovery_pulses_max": recovery_limit,
                "forming_pwm_pulses_max": pwm_limit, "forming_scan_pulses_max": scan_limit,
                "forming_profile": profile, "read_v": profile["read_v"], "read_wl": 2.5,
                "program_order": "Scan prescreen, then scan SET, then PWM SET if needed. Verify the selected cell and neighbors after each pulse.",
                "eligibility_rule": "All five initial scans must be below 50 uS",
                "success_rule": "At least four of five selected-cell scans must be more than 50 uS above the initial median after row recovery",
                "neighbor_rule": "Correct verified row drift of at least 5 uS from its original median with the opposite operation, then rescan. On column drift, allow one cleanup pass on identified row neighbors within the remaining budget, then stop Form. Stop if recovery is exhausted.",
                "note": "Plan only. No hardware access or synthetic measurements."}
    if m in ("array_set", "array_reset"):
        reset=m=="array_reset"
        return {"cells":1024,"program_operations":1024,
                "fpga_owned_scheduler":True,"reset_sweeps_per_failed_cell":3 if reset else 0,
                "reset_hold_ms":[1.2,2.4,6.0] if reset else [],
                "verification_reads":10,
                "target_current_ua":34.2563054 if reset else 35.0,
                "voltage_ceiling_v":3.0,
                "note":"Plan only; no hardware access or synthetic measurements."}
    if m == "scan_mac":
        rows, cols = len(p["weight_matrix"]), len(p["weight_matrix"][0])
        return {"cells": rows*cols, "matrix_shape": [rows, cols],
                "program_operations": rows*cols-p["program_start"] if p["program_matrix"] else 0,
                "program_start": p["program_start"],
                "fpga_mac_operations": sum(value != 0 for value in p["input_vector"])*cols,
                "input_format": "signed int8", "weight_format": "binary HRS/LRS",
                "accumulation": "signed 56-bit ZCU106 fabric accumulator per column",
                "array_access": "serial selected-cell scan; not simultaneous analog crossbar read",
                "note": "Plan only; no hardware access or synthetic measurements."}
    n=1024 if m=="array" else 32 if m=="column" else 1
    standalone = m in ("set", "reset")
    max_pulses=(20 if standalone else 40*p["cycles"] if cycle_profile else 0)
    selected_delta=cycle_profile["selected_delta_uS"] if cycle_profile else None
    disturb_delta=cycle_profile["disturb_delta_uS"] if cycle_profile else 5.0 if m=="set" else None
    read_voltage=cycle_profile["read_v"] if cycle_profile else 0.4
    return {"cells":n, "program_operations_max":max_pulses,
            "test_cell":f'r{p["row"]}/c{p["col"]}',
            "clock_mhz":10 if m.startswith("wb_") else 2,
            "vdda1_v":3.0,"vccd2_v":1.8,"fmc_vadj_v":1.8,
            "pulse_ms":p["hold"]/2000,
            "cycle_profile":cycle_profile["label"] if cycle_profile else None,
            "read_profile":f"scan only on shared SET rails: VCC_SET {read_voltage:g} V, WL_SET 2.5 V; all other operation rails 0 V",
            "program_order":("RESET then SET, with up to ten PWM pulses followed by up to ten scan pulses per direction. "
                "Verify each pulse with five scan reads. A verified wrong-way move during SET can trigger bounded recovery."
                if cycle_profile else "Initial scan, then up to 10 PWM pulses and 10 scan pulses if needed. Verify after each pulse and stop on the target or a confirmed wrong-way move."
                if standalone else "initial 2-MHz sense read; skip SET if already confirmed; otherwise WB PWM SET at WL 0.44/1.09/1.75 V with verification and early stop; repeat the same scan SET grid only if all PWM levels fail"),
            **({"standalone_guardrails": {
                "verification_reads_per_pulse": 5, "wrong_way_trip_uS": 5.0,
                "wrong_way_confirmation_reads": 5,
                "set_reverse_recovery": m=="set",
                "policy": ("SET target 200 µS. Check row drift before and after SET. After confirmed reversal, use remaining SET pulses to restore upward movement."
                           if m=="set" else "Skip RESET at an initial median of 102 µS or below. Keep the initial target and exhausted-budget acceptance threshold. Confirmed wrong-way movement stops RESET.")
                }} if standalone else {}),
            **({"cycle_wrong_way_rule":"Tolerate backsteps below 5 uS and log them from 2 uS per pulse. "
                "A reversal of at least 5 uS from the pre-pulse or phase-start median pauses pulsing. "
                "At least four of five fresh scan reads must confirm the reversal against the same reference.",
                "cycle_set_recovery":{"trigger":"Confirmed SET reversal",
                    "pulse_budget":"Use remaining PWM SET pulses, then remaining scan SET pulses, at the same SET VCC and WL. Each transport keeps its original ten-pulse limit.",
                    "row_check":"Scan row before continuation and after each pulse using its pre-SET references",
                    "selected_cell_reset":False,
                    "verification_rule":"At least four of five immediate scans and four of five selected-cell reads in the row recheck must exceed the highest sample in the lowest prior verified row batch.",
                    "pass_rule":"Verified upward movement passes recovery immediately.",
                    "set_target_rule":f"The original SET target of initial median plus {selected_delta:g} uS is tracked separately.",
                    "stop_rule":"Stop on verified upward movement, the original SET target, the pulse limit, or a row guard failure."}}
                if cycle_profile else {}),
            "decision_policy":(f"cycle only: selected RESET/SET pass at initial -/+{selected_delta:g} µS; a non-selected row cell at pre-SET median +{disturb_delta:g} µS is RESET to its immutable pre-SET reference before selected-cell SET is retried" if cycle_profile else "five-read median/vote; SET confirmed at >=200 µS; RESET baseline -20 µS; exhausted RESET accepts baseline -10 µS"),
            "cycle_danger_zone":({"enabled":True,"set_only":True,
                "selected_set_delta_uS":selected_delta,"selected_reset_delta_uS":selected_delta,
                "neighbor_set_delta_uS":disturb_delta,"selected_cell_excluded":True,
                "max_row_corrections":4,"max_recovery_pwm_pulses_per_cell":10,"max_recovery_scan_pulses_per_cell":10,
                "max_selected_set_rounds":4} if cycle_profile or m=="set" else {"enabled":False}),
            "note":"Plan only; no hardware access or synthetic measurements."}

def decode_scan(h0,h1,row,col,label,hold):
    a,b=int(h0,16),int(h1,16)
    if b>>224 != 0x53435232 or not a&(1<<9) or a&(1<<10) or a&(1<<8):
        raise ValueError("Invalid or failed FPGA capture")
    packet=(int(label=="set_pulse")<<15)|(row<<10)|(col<<5)|row
    if (a>>16)&65535 != packet:
        raise ValueError("FPGA cell/operation differs from request")
    nb,na=(a>>64)&65535,(a>>80)&65535
    # Clock-domain snapshots can differ by a few samples at window boundaries.
    # ZedBoard scales the Kintex controller's 200 MHz POST_CYCLES=128 to
    # 50 MHz POST_CYCLES=32, preserving time and yielding ~160 ADC samples.
    if not 120<=nb<=200 or not max(1,hold*5-40)<=na<=hold*5+40:
        raise ValueError(f"Invalid ADC window: {nb}/{na} samples for {hold} clocks")
    channels=[]
    for i in range(5):
        base=((a>>(96+32*i))&0xffffffff)/nb
        active=((b>>(32*i))&0xffffffff)/na
        clipped=bool(a&(1<<(39+i)))
        if not 0<=base<=4095 or not 0<=active<=4095:
            raise ValueError("ADC sum outside 12-bit range")
        v=(active-2048)/2048
        delta=(active-base)/2048
        channels.append(dict(channel=i+1,path=PATHS[i],baseline_code=base,active_code=active,
            clipped=clipped,adc_diff_mv=v*1000,delta_adc_mv=delta*1000,
            estimated_current_ua=v/(7*56)*1e6 if i<3 and not clipped else None,
            delta_current_ua=delta/(7*56)*1e6 if i<3 and not clipped else None))
    return dict(kind="scan",time=now(),row=row,col=col,operation=label,packet=f"0x{packet:04X}",
                baseline_samples=nb,active_samples=na,channels=channels,calibrated=False,
                nominal_gain=7,shunt_ohms=56,clipped=bool(a&(1<<37)),raw0=h0,raw1=h1)

def decode_wb(words,row,col,op,packet):
    if len(words)!=15 or sorted(words)!=list(range(15)):
        raise ValueError("Incomplete Wishbone result bank")
    values=[]
    for i in range(15):
        h0,h1=words[i]; a,b=int(h0,16),int(h1,16)
        if b>>224!=0x53435232 or not a&(1<<38) or a&(1<<10):
            raise ValueError("Invalid Wishbone FPGA status")
        if ((b>>40)&0x7fff)!=0x7fff or not b&(1<<55) or b&(1<<56):
            raise ValueError("Wishbone mask/echo/protocol check failed")
        if ((b>>64)&0xffffffff)!=packet or ((b>>32)&255)!=0x80+i or ((b>>128)&15)!=i:
            raise ValueError("Wishbone echo/tag/index mismatch")
        values.append(b&0xffffffff)
    matching=[v for v in values if v and (v>>14)&31==col]
    selected=next(iter(matching),0)
    return dict(kind="wb",time=now(),row=row,col=col,operation=op,packet=f"0x{packet:08X}",
        words=[f"0x{v:08X}" for v in values],selected=f"0x{selected:08X}",
        nonzero=any(values),matching_column=bool(matching),coarse=(selected>>8)&63,
        fine=selected&255,extra=selected>>19,transport_verified=True,
        cell_state_verified=False,calibrated=False,
        note="TDC counts are not calibrated conductance. A command echo alone is not a cell-state check.")

def decode_trace(h1,index,baseline):
    b=int(h1,16); count=(b>>192)&511
    if b>>224!=0x54524332 or ((b>>201)&255)!=index or not 3<=count<=256:
        raise ValueError("Invalid measured trace header")
    result=[]
    for k in range(min(3,count-index)):
        word=(b>>(64*k))&((1<<64)-1)
        codes=[(word>>(12*i))&4095 for i in range(3)]
        phase=word>>56
        result.append(dict(index=index+k,time_us=((word>>36)&0xfffff)/10,
            phase=phase,codes=codes,
            delta_current_ua=[(code-baseline[i])/2048/392*1e6 for i,code in enumerate(codes)]))
    return count,result
