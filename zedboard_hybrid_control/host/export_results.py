"""Export the immutable Vivado log into plain CSV tables; never access hardware.

Current values are the controller's scan-derived measurements in microamps at
0.4 V. WB return words remain raw TDC data, not converted or calibrated current.
"""

from pathlib import Path
import collections, csv, json, re


def fields(line):
    return dict(re.findall(r"(\w+)=([^ ]+)", line))


def save(p, rows):
    if not rows:
        return
    names = list(dict.fromkeys(k for row in rows for k in row))
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=names)
        w.writeheader()
        w.writerows(rows)


def export(run):
    run = Path(run)
    log = run / "cycling_run.console.log"
    lines = log.read_text(errors="replace").splitlines()
    session = json.loads((run / "session.json").read_text())
    tr = session["row"]
    tc = session["column"]
    buckets = collections.defaultdict(list)
    window = None
    for number, line in enumerate(lines, 1):
        for prefix, bucket in [
            ("CYCLING_ATTEMPT ", "attempts"),
            ("CYCLING_CYCLE_COMPLETE ", "cycles"),
            ("CYCLING_DRIFT ", "reference_drift"),
            ("CYCLING_DRIFT_SUMMARY ", "reference_drift_summary"),
        ]:
            if line.startswith(prefix):
                buckets[bucket].append(dict(fields(line), source_line=number))
        if line.startswith("CYCLING_CROSS_BEGIN "):
            window = fields(line)["label"]
        if line.startswith("CYCLING_CROSS_CELL "):
            d = fields(line)
            assert window == d["label"]
            buckets["row_column_windows"].append(
                dict(
                    window=window,
                    row=int(d["row"]),
                    column=int(d["col"]),
                    median_uA=float(d["median_uA"]),
                    read_voltage_V=0.4,
                    target=int((int(d["row"]), int(d["col"])) == (tr, tc)),
                    source_line=number,
                )
            )
        if line.startswith("CELL_RESULT "):
            v = line.split()
            assert len(v) == 7
            buckets["raw_scan_frames"].append(
                dict(
                    row=v[1],
                    column=v[2],
                    label=v[3],
                    clocks=v[4],
                    raw_result0=v[5],
                    raw_result1=v[6],
                    source_line=number,
                )
            )
        if line.startswith("WB_WORD "):
            v = line.split()
            word = int(v[-1][-8:], 16)
            buckets["raw_WB_words"].append(
                dict(
                    row=v[1],
                    column=v[2],
                    operation=v[3],
                    word_index=v[4],
                    packet_hex=v[5],
                    raw_word_hex=f"{word:08X}",
                    zero_word=word == 0,
                    column_tag=(word >> 14) & 31 if word else "",
                    coarse_count=(word >> 8) & 63 if word else "",
                    fine_code=word & 255 if word else "",
                    independent_conversion_verified=False,
                    source_line=number,
                )
            )
    for name, rows in buckets.items():
        save(run / (name + ".csv"), rows)
    detailed = []
    for cycle in range(1, 6):
        a = [d for d in buckets["attempts"] if d["label"].startswith(f"c{cycle}_")]
        if not a:
            continue
        result = {"cycle": cycle}
        for op in ["wb_set", "scan_set", "wb_reset", "scan_reset"]:
            matching = [d for d in a if d["label"].startswith(f"c{cycle}_{op}")]
            result["before_" + op + "_uA"] = matching[0]["pre_uA"] if matching else ""
            result["after_" + op + "_uA"] = matching[-1]["post_uA"] if matching else ""
            result[op + "_attempts"] = len(matching)
        cs = [d for d in buckets["cycles"] if int(d["cycle"]) == cycle]
        result["SET_confirmed"] = cs[0]["set_confirmed"] if cs else "incomplete"
        result["RESET_confirmed"] = cs[0]["reset_confirmed"] if cs else "incomplete"
        detailed.append(result)
    save(run / "cycles_detailed.csv", detailed)
    for label in {d["window"] for d in buckets["row_column_windows"]}:
        if not re.fullmatch("[a-z0-9_]+", label):
            raise ValueError("Unexpected window label")
        records = [d for d in buckets["row_column_windows"] if d["window"] == label]
        save(run / (label + "_full_row.csv"), [d for d in records if d["row"] == tr])
        save(
            run / (label + "_full_column.csv"),
            [d for d in records if d["column"] == tc],
        )
    complete = (
        "JOB_COMPLETE cycling_run" in lines
        and len(buckets["cycles"]) == 5
        and not any(x.startswith("RESTORE_FAILED") for x in lines)
    )
    summary = dict(
        complete=complete,
        completed_cycles=len(buckets["cycles"]),
        both_states_confirmed=sum(
            d["set_confirmed"] == "1" and d["reset_confirmed"] == "1"
            for d in buckets["cycles"]
        ),
        logical_programming_attempts=len(buckets["attempts"]),
        raw_scan_frames=len(buckets["raw_scan_frames"]),
        read_voltage_V=0.4,
        reference_limit_uA=10,
        reference_phase_failures=sum(
            float(d["above_limit"]) > 0
            for d in buckets["reference_drift_summary"]
            if re.fullmatch(r"c[1-5]_(set|reset)", d["label"])
        ),
        limitations="Target-state confirmation does not override sentinel drift. WB TDC words are not calibrated currents. A failed/incomplete run must not be replayed.",
    )
    (run / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return summary
