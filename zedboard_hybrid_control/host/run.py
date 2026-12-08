"""Local customer launcher for the November-18 X1 five-cycle protocol.

No hardware access occurs on import, --help, verify, or export. Hardware commands
are explicit, one-shot jobs; a screen can never become a programming run.
"""

from pathlib import Path
import argparse, datetime, hashlib, json, os, re, shutil, statistics, subprocess, sys, uuid

PACKAGE = Path(__file__).resolve().parents[1]


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_json(p, data):
    """Flush state to disk before a hardware command can use it."""
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def path(value):
    p = Path(value).expanduser()
    return (p if p.is_absolute() else PACKAGE / p).resolve()


def tcl_string(value):
    """Quote a literal Tcl string; paths/config values cannot inject commands."""
    s = str(value).replace("\\", "/")
    if any(c in s for c in "\n\r\0"):
        raise ValueError("Newline/NUL in configuration")
    for c in ("\\", '"', "$", "[", "]"):
        s = s.replace(c, "\\" + c)
    return '"' + s + '"'


def verify():
    manifest = json.loads((PACKAGE / "release_manifest.json").read_text())
    for name, digest in manifest["sha256"].items():
        p = (PACKAGE / name).resolve()
        if not p.is_relative_to(PACKAGE) or not p.is_file() or sha(p) != digest:
            raise RuntimeError("Release file missing or modified: " + name)
    print("PACKAGE_HASHES_PASS", len(manifest["sha256"]), "files")
    return manifest


def configuration(filename, hardware=False):
    c = json.loads(path(filename).read_text())
    if hardware:
        if not c.get("physical_checks") or not all(
            v is True for v in c["physical_checks"].values()
        ):
            raise RuntimeError(
                "Complete the four physical_checks in customer_config.json after checking the assembly"
            )
        required = {
            "vadj_measured_1p8V",
            "management_i2c_3p3V_rework_verified",
            "seven_external_100ohm_lvds_terminations_verified",
            "R9_R10_R11_are_56ohm_and_sense_gain_is_7",
        }
        if set(c["physical_checks"]) != required:
            raise RuntimeError("Use the supplied physical-check fields")
        for k in ["board_id", "chip_id", "jtag_target"]:
            if not c.get(k) or "REPLACE" in c[k]:
                raise RuntimeError("Configure " + k)
        if any(x in c["jtag_target"] for x in "*?[]"):
            raise RuntimeError("Select one exact JTAG target, not a wildcard")
    return c


def target_allowed(c, row, col, root):
    """Avoid reference axes and axes already marked attempted for this board/chip."""
    if row not in range(32) or col not in range(32):
        raise ValueError("Rows/columns use zero-based 0..31 coordinates")
    if (
        row == 9
        or col == 13
        or row in c["excluded_rows"]
        or col in c["excluded_columns"]
    ):
        raise RuntimeError("Target is on an excluded/history axis")
    for f in (root / "history").glob("*.json"):
        h = json.loads(f.read_text())
        if (h["board_id"], h["chip_id"]) == (c["board_id"], c["chip_id"]) and (
            h["row"] == row or h["column"] == col
        ):
            raise RuntimeError(
                "Target shares an axis with a recorded programming attempt: " + str(f)
            )


def stage(c, d, mode, row=0, col=0):
    """Create an independent session. Never modify an already executed runtime."""
    if d.exists():
        raise RuntimeError(
            "Session exists; choose a new screen directory, or use cycle/export on the existing one"
        )
    (d / "controller").mkdir(parents=True)
    shutil.copytree(PACKAGE / "controller/runtime", d / "controller/runtime")
    (d / "claims").mkdir()
    (d / "controller/runtime/runs").mkdir()
    r = d / "controller/runtime"
    s = "\n".join(
        "set " + k + " " + tcl_string(v)
        for k, v in {
            "customer_mode": mode,
            "hw_server_url": c["hw_server_url"],
            "hw_target_pattern": c["jtag_target"],
            "bitfile": PACKAGE / "fpga/prebuilt/zedboard_adc_capture.bit",
            "probes_file": PACKAGE / "fpga/prebuilt/zedboard_adc_capture.ltx",
        }.items()
    )
    (r / "customer_session.tcl").write_text(s + "\n", encoding="utf-8")
    # Voltage/PWM settings stay frozen. Only the explicitly selected cell varies.
    policy = f"""if {{$action ni {{cycling_screen cycling_run customer_idle}} || $setv!=3.0 || $setwl!=2.0 || $resetv!=2.5 || $resetwl!=2.5 || $hold!=2400 || $cycles!=5}} {{error "Frozen Nov-18 protocol mismatch"}}
set cycling_target {{{row} {col}}}
set cycling_candidates {{{{{row} {col}}}}}
set cycling_claim_dir [file normalize [file join $here .. .. claims]]
if {{$action ne "customer_idle" && [list $row $col] ne $cycling_target}} {{error "Frozen target mismatch"}}
"""
    (r / "fresh_policy.tcl").write_text(policy, encoding="utf-8")
    write_json(
        d / "session.json",
        dict(
            created_utc=now(),
            board_id=c["board_id"],
            chip_id=c["chip_id"],
            row=row,
            column=col,
            configuration=c,
            runtime_sha256={p.name: sha(p) for p in r.glob("*.tcl")},
        ),
    )


def screen_result(log, row, col):
    """Require all ten fresh samples, both medians, and the exact target."""
    values = []
    medians = []
    for line in log.read_text().splitlines():
        if not line.startswith("CYCLING_SCREEN "):
            continue
        f = dict(re.findall(r"(\w+)=([^ ]+)", line))
        if (int(f["row"]), int(f["col"])) != (row, col):
            raise RuntimeError("Wrong screen target")
        samples = list(map(float, f["values_uA"].split(",")))
        if len(samples) != 5:
            raise RuntimeError("Incomplete screen block")
        values.extend(samples)
        medians.append(statistics.median(samples))
    good = (
        len(values) == 10
        and len(medians) == 2
        and all(-0.2 <= x < 8 for x in values)
        and abs(medians[0] - medians[1]) <= 0.8
    )
    return dict(
        eligible=good,
        values_uA=values,
        medians_uA=medians,
        read_voltage_V=0.4,
        rule="All 10 samples in [-0.2,8) uA; two five-read medians differ by at most 0.8 uA",
    )


def launch(c, root, d, action, program=False):
    """Hold one bench-wide file lock and preserve a request before starting Vivado.

    If interrupted, request a controlled cancellation through Tcl's stop file.
    Never silently retry a flash, programming transaction, or entire cycle.
    """
    meta = json.loads((d / "session.json").read_text())
    r = d / "controller/runtime"
    for name, digest in meta["runtime_sha256"].items():
        if sha(r / name) != digest:
            raise RuntimeError("Session runtime modified: " + name)
    for k in ["board_id", "chip_id", "jtag_target", "hw_server_url"]:
        if meta["configuration"][k] != c[k]:
            raise RuntimeError("Configuration changed since screening: " + k)
    request = d / (action + ".request.json")
    if request.exists():
        raise RuntimeError(
            "This operation was already requested. Inspect logs; automatic replay is prohibited."
        )
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "hardware.lock"
    lockfd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    proc = None
    try:
        os.write(lockfd, ("session=" + str(d) + "\n").encode())
        os.fsync(lockfd)
        job = uuid.uuid4().hex
        if program:
            target_allowed(c, meta["row"], meta["column"], root)
            # Mark the attempt before launch, including incomplete/failed jobs.
            write_json(
                root / "history" / f"{job}.json",
                dict(
                    board_id=c["board_id"],
                    chip_id=c["chip_id"],
                    row=meta["row"],
                    column=meta["column"],
                    run=str(d),
                    status="programming_requested",
                    started_utc=now(),
                ),
            )
        args = (
            []
            if action == "initialize"
            else [
                action,
                str(meta["row"]),
                str(meta["column"]),
                "3.0",
                "2.0",
                "2.5",
                "2.5",
                "2400",
                "5",
                job,
            ]
        )
        write_json(
            request,
            dict(
                jobid=job,
                action=action,
                args=args,
                started_utc=now(),
                programming_requested=program,
            ),
        )
        write_json(d / "active_job.json", dict(jobid=job, action=action))
        cmd = [
            c["vivado"],
            "-mode",
            "batch",
            "-nojournal",
            "-notrace",
            "-log",
            str(d / (action + ".vivado.log")),
            "-source",
            str(r / "customer_entry.tcl"),
        ]
        if args:
            cmd += ["-tclargs", *args]
        print(
            "Starting",
            action,
            "for",
            c["board_id"],
            c["chip_id"],
            "log:",
            d / (action + ".console.log"),
            flush=True,
        )
        with (d / (action + ".console.log")).open("x", encoding="utf-8") as f:
            proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=d)
            try:
                code = proc.wait()
            except KeyboardInterrupt:
                (r / "runs" / f"{job}.stop").write_text("Operator requested stop\n")
                print(
                    "Cancellation requested; waiting for rail restoration. Do not start another process.",
                    flush=True,
                )
                code = proc.wait(timeout=90)
        log = d / (action + ".console.log")
        content = log.read_text(errors="replace")
        marker = (
            "CUSTOMER_INITIALIZE_COMPLETE"
            if action == "initialize"
            else "JOB_COMPLETE " + action
        )
        passed = code == 0 and marker in content and "RESTORE_FAILED" not in content
        write_json(
            d / (action + ".receipt.json"),
            dict(
                returncode=code,
                completed_utc=now(),
                log_sha256=sha(log),
                completed=passed,
            ),
        )
        if not passed:
            raise RuntimeError(
                "Operation incomplete/failed. Preserve this directory and inspect the log; do not replay it."
            )
        print("COMPLETE", action, flush=True)
        return log
    finally:
        os.close(lockfd)
        if proc is None or proc.poll() is not None:
            lock.unlink()
        else:
            print(
                "Vivado may still be active. hardware.lock retained; use the documented recovery procedure.",
                flush=True,
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default="customer_config.json")
    sub = p.add_subparsers(dest="command", required=True)
    for command in ["verify", "targets", "initialize", "idle"]:
        sub.add_parser(command)
    s = sub.add_parser("screen")
    s.add_argument("--row", type=int, required=True)
    s.add_argument("--column", type=int, required=True)
    s.add_argument("--run", required=True)
    for command in ["cycle", "export", "stop"]:
        q = sub.add_parser(command)
        q.add_argument("--run", required=True)
    a = p.parse_args()
    if a.command == "export":
        from export_results import export

        export(path(a.run))
        return
    if a.command == "stop":
        d = path(a.run)
        active = json.loads((d / "active_job.json").read_text())
        (d / "controller/runtime/runs" / f"{active['jobid']}.stop").write_text(
            "Operator requested stop\n"
        )
        print("Stop requested. Wait for restoration/completion in the console log.")
        return
    verify()
    if a.command == "verify":
        return
    c = configuration(a.config, hardware=a.command != "targets")
    root = path(c["output_root"])
    if a.command == "targets":
        subprocess.run(
            [
                c["vivado"],
                "-mode",
                "batch",
                "-nojournal",
                "-nolog",
                "-notrace",
                "-source",
                str(PACKAGE / "controller/runtime/list_targets.tcl"),
                "-tclargs",
                c["hw_server_url"],
            ],
            check=True,
        )
        return
    if a.command in ["initialize", "idle"]:
        d = root / (
            a.command
            + "_"
            + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            + "_"
            + uuid.uuid4().hex[:6]
        )
        stage(c, d, "initialize" if a.command == "initialize" else "experiment")
        launch(
            c, root, d, "initialize" if a.command == "initialize" else "customer_idle"
        )
        return
    d = path(a.run)
    if not d.is_relative_to(root):
        raise RuntimeError("--run must be inside configured output_root")
    if a.command == "screen":
        target_allowed(c, a.row, a.column, root)
        stage(c, d, "experiment", a.row, a.column)
        log = launch(c, root, d, "cycling_screen")
        result = screen_result(log, a.row, a.column)
        write_json(d / "screen_result.json", result)
        print(json.dumps(result, indent=2))
        return
    if not json.loads((d / "screen_result.json").read_text())["eligible"]:
        raise RuntimeError("Screen failed; choose another unused eligible target")
    # The full-row initial stability/eligibility check runs again inside Tcl immediately before SET.
    launch(c, root, d, "cycling_run", program=True)
    from export_results import export

    export(d)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
