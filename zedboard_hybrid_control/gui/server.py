"""Loopback-only GUI/API. Jobs use the same validated hardware runner."""
import argparse
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from ssh_transport import CONNECT_TIMEOUT_SECONDS, MAX_CONNECT_ATTEMPTS, RemoteRun

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from model import CYCLE_PROFILES, FORMING_PROFILE, DEFAULTS, MODES, now, validate, plan, decode_scan, decode_wb, decode_trace
HERE=Path(__file__).resolve().parent
TARGET="zedboard"
LOCAL_ZEDBOARD=True
DEPLOY_ROOT=ROOT
DEPLOYMENT_FILE=DEPLOY_ROOT/"evidence/deployment.json"
CONTROL_SCRIPT=Path(os.environ.get(
    "SENSEEVAL_CONTROL_SCRIPT", ROOT/"controller"/"runtime"/"hybrid_gui.tcl"))
LOCAL_VIVADO=os.environ.get("SENSEEVAL_VIVADO", "C:/Xilinx/Vivado/2022.2/bin/vivado.bat")
LOCK=threading.RLock()
STATE={"busy":False,"job":None,"history":[],"jobs":[],"message":"Check connection to begin."}
HEATMAP={}
API_REVISION="zedboard-hybrid-pwm-scan-v15-forming-cleanup-verification"

def cache_heatmap(result):
    if result.get("kind")!="scan" or result.get("clipped") or result.get("operation","").endswith("_pulse"):
        return
    channels=result.get("channels",[])
    if len(channels)<3 or channels[2].get("clipped") or not isinstance(channels[2].get("delta_current_ua"),(int,float)):
        return
    HEATMAP[f'{result["row"]}_{result["col"]}']={
        "row":result["row"],"col":result["col"],"job_id":result.get("job_id"),
        "time":result.get("time"),"operation":result.get("operation"),
        "current_ua":channels[2]["delta_current_ua"],
        "read_voltage_v":result.get("read_voltage_v",0.4)}

def deployment_file():
    return DEPLOYMENT_FILE

def update_message(message):
    with LOCK: STATE["message"]=message

def require_recovery(job, reason):
    job["requires_recovery"]=True
    state=deployment()
    state.update(ready=False,reason=reason,recovery_job=job["id"])
    deployment_file().write_text(json.dumps(state,indent=2))

def deployment():
    p=deployment_file()
    if not p.exists(): return {"ready":False,"reason":"Full-control image is being built and verified."}
    data=json.loads(p.read_text())
    for name,digest in data.get("hashes",{}).items():
        path=DEPLOY_ROOT/name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            return {"ready":False,"reason":"Deployment files differ from recorded hardware image."}
    return data

def save_result(job,result):
    if result.get("kind")=="scan":
        mode=job.get("parameters",{}).get("mode")
        profile=FORMING_PROFILE if mode=="form" else CYCLE_PROFILES.get(mode)
        result.setdefault("read_voltage_v",profile["read_v"] if profile else 0.4)
    result["job_id"]=job["id"]
    with LOCK:
        job["results"].append(result)
        STATE["history"].append(result)
        cache_heatmap(result)
        STATE["message"]=(f'MAC output c{result["col"]}: {result["nominal_current_dot_ua"]:.6f} µA·input'
            if result["kind"]=="mac" else f'{result["kind"].upper()} r{result["row"]}/c{result["col"]}: {result["operation"]}')
    with (ROOT/"runs"/f'{job["id"]}.jsonl').open("a",encoding="utf-8") as f:
        f.write(json.dumps(result)+"\n")

def worker(job):
    p=job["parameters"]; ident=job["id"]
    args=[p[k] for k in ("mode","row","col","set_v","set_wl","reset_v","reset_wl","hold","cycles")]+[ident]
    cmd=[LOCAL_VIVADO,"-mode","batch","-source",str(CONTROL_SCRIPT),
        "-log",str(ROOT/"evidence"/f"{ident}.log"),
        "-journal",str(ROOT/"evidence"/f"{ident}.jou"),
        "-tclargs",*map(str,args)]
    wb={}; errors=[]; complete=False
    try:
        with (ROOT/"runs"/f"{ident}.log").open("w",encoding="utf-8") as log:
            remote=RemoteRun(cmd,job,log,update_message)
            for line in remote:
                if line.startswith(("ERROR:", "RESTORE_FAILED", "Disturbance recovery stopped", "Known KC705 JTAG cable not found",
                                    "Controller timeout", "Controller fault", "ADC not healthy")):
                    errors.append(line.strip())
                if line.startswith("EVENT "):
                    event=line.strip()[6:]
                    with LOCK:
                        STATE["message"]=event
                        if event.startswith("WRONG_WAY "):
                            job.setdefault("cycle_wrong_way",[]).append(event[len("WRONG_WAY "):])
                        elif event.startswith("SET_RECOVERY_RESULT "):
                            job.setdefault("cycle_set_recovery",[]).append(event[len("SET_RECOVERY_RESULT "):])
                        elif event.startswith("FORM_ROW_FINAL "):
                            _, cell, *items = event.split()
                            row, col = (int(index[1:]) for index in cell.split("/"))
                            fields = dict(item.split("=", 1) for item in items)
                            job.setdefault("forming_row_verification", []).append({
                                "row": row, "col": col, "status": fields["status"],
                                "initial_uS": float(fields["initial_uS"]),
                                "final_uS": float(fields["final_uS"]),
                            })
                        elif event.startswith("FORM_RESULT "):
                            fields=dict(field.split("=",1) for field in event.split()[1:])
                            job["forming_result"]={
                                "outcome":fields["outcome"], "pulses":int(fields["pulses"]),
                                "pwm_pulses":int(fields.get("pwm_pulses",fields["pulses"])),
                                "scan_pulses":int(fields.get("scan_pulses",0)),
                                "recovery_rounds":int(fields["recovery_rounds"]),
                                **{key:float(fields[key]) for key in ("initial_uS","final_uS","delta_uS")},
                            }
                if line.startswith("CONTROL_STATUS "):
                    _,h0,h1=line.split(); a,b=int(h0,16),int(h1,16)
                    if b>>224!=0x53435232: raise ValueError("Wrong control image")
                    with LOCK: job["status"]={"adc_healthy":bool(a&(1<<36)),
                        "interface_enabled":bool(a&(1<<32)),"clock_present":bool(a&(1<<35)),
                        "cpu_reset_released":bool(a&(1<<34))}
                if line.startswith("CELL_RESULT "):
                    _,r,c,label,hold,h0,h1=line.split()
                    save_result(job,decode_scan(h0,h1,int(r),int(c),label,int(hold)))
                if line.startswith("RAMP_POINT "):
                    _,r,c,op,step,mv,mw,current=line.split()
                    r,c,step,mv,mw=int(r),int(c),int(step),int(mv),int(mw)
                    current=float(current)
                    packet=(r<<10)|(c<<5)|r
                    channels=[]
                    for index,path in enumerate(("READ / R9","RESET / R11","SET / R10","AUX4","AUX5")):
                        channels.append({"channel":index+1,"path":path,"baseline_code":None,
                            "active_code":None,"clipped":False,"adc_diff_mv":None,
                            "delta_adc_mv":None,"estimated_current_ua":None,
                            "delta_current_ua":current if index==2 else None})
                    save_result(job,{"kind":"scan","time":now(),"row":r,"col":c,
                        "operation":f"after_{op}__s{step}_v{mv}_wl{mw}",
                        "packet":f"0x{packet:04X}","baseline_samples":None,"active_samples":None,
                        "channels":channels,"calibrated":False,"nominal_gain":7,
                        "shunt_ohms":56,"clipped":False,"compact_ramp_point":True})
                if line.startswith("MAC_METADATA "):
                    _,rows,cols,program=line.split()
                    job["mac"]={"rows":int(rows),"cols":int(cols),"program_matrix":bool(int(program))}
                if line.startswith("MAC_RESUME "):
                    _,program_start=line.split()
                    job.setdefault("mac",{})["program_start"]=int(program_start)
                if line.startswith("MAC_PROGRAM_RESULT "):
                    _,r,c,op,met,current=line.split()
                    with LOCK:
                        mac=job.setdefault("mac",{})
                        mac["program_attempts"]=mac.get("program_attempts",0)+1
                        if not int(met):
                            mac.setdefault("program_failures",[]).append({
                                "row":int(r),"col":int(c),"operation":op,
                                "last_current_ua":float(current)})
                if line.startswith("ARRAY_PROGRESS "):
                    _,completed,failures,r,c=line.split()
                    with LOCK:
                        job["array_progress"]={"completed":int(completed),"failures":int(failures),
                            "row":int(r),"col":int(c)}
                        STATE["message"]=(f'FPGA array scheduler: {completed} cells complete; '
                            f'{failures} failed; active r{r}/c{c}')
                if line.startswith("ARRAY_PROGRAM_DETAIL "):
                    _,r,c,op,pulses,met,clipped,current=line.split()
                    r,c,pulses,met,clipped=int(r),int(c),int(pulses),bool(int(met)),bool(int(clipped))
                    current=float(current); packet=(r<<10)|(c<<5)|r
                    channels=[]
                    for index,path in enumerate(("READ / R9","RESET / R11","SET / R10","AUX4","AUX5")):
                        channels.append({"channel":index+1,"path":path,"baseline_code":None,
                            "active_code":None,"clipped":False,"adc_diff_mv":None,
                            "delta_adc_mv":None,"estimated_current_ua":None,
                            "delta_current_ua":current if index==2 else None})
                    save_result(job,{"kind":"scan","time":now(),"row":r,"col":c,
                        "operation":f"array_{op}_{'met' if met else 'limit'}__p{pulses}",
                        "packet":f"0x{packet:04X}","baseline_samples":None,"active_samples":None,
                        "channels":channels,"calibrated":False,"nominal_gain":7,"shunt_ohms":56,
                        "clipped":False,"program_pulse_clipped":clipped,"target_met":met,
                        "fpga_array_scheduler":True})
                if line.startswith("ARRAY_PROGRAM_SUMMARY "):
                    _,op,completed,failures,pulses=line.split()
                    with LOCK:
                        job["array_program"]={"operation":op,"completed":int(completed),
                            "failures":int(failures),"total_pulses":int(pulses)}
                if line.startswith("MAC_PROGRAM_SUMMARY "):
                    _,attempts,failures=line.split()
                    with LOCK:
                        job.setdefault("mac",{}).update(
                            program_attempts=int(attempts),program_failure_count=int(failures))
                if line.startswith("MAC_RESULT "):
                    _,col,raw,scale=line.split()
                    raw,scale=int(raw),int(scale)
                    save_result(job,{"kind":"mac","time":now(),"row":-1,"col":int(col),
                        "operation":"scan_mac","raw_accumulator":raw,"scale":scale,
                        "nominal_current_dot_ua":raw/scale/2048/392*1e6,
                        "input_format":"signed int8","accumulator_bits":56,"calibrated":False,
                        "note":"FPGA accumulation of serial selected-cell ADC3 measurements; not a simultaneous analog crossbar read."})
                if line.startswith("MAC_COMPLETE "):
                    _,rows,cols,active=line.split()
                    job.setdefault("mac",{}).update(rows=int(rows),cols=int(cols),active_cell_reads=int(active),complete=True)
                if line.startswith("WB_WORD "):
                    _,r,c,op,idx,packet,h0,h1=line.split()
                    wb[int(idx)]=(h0,h1); wb_meta=(int(r),int(c),op,int(packet,16))
                if line.startswith("WB_COMPLETE "):
                    save_result(job,decode_wb(wb,*wb_meta)); wb={}
                if line.startswith("TRACE_CHUNK "):
                    _,index,h1=line.split()
                    result=job["results"][-1]
                    if result["kind"]!="scan": raise ValueError("Trace without scan capture")
                    count,points=decode_trace(h1,int(index),[c["baseline_code"] for c in result["channels"][:3]])
                    with LOCK:
                        trace=result.setdefault("trace",[])
                        if len(trace)!=int(index): raise ValueError("ADC trace gap or duplicate")
                        trace.extend(points); result["trace_expected"]=count
                    if len(trace)==count:
                        (ROOT/"runs"/f"{ident}_trace.json").write_text(json.dumps({
                            "row":result["row"],"col":result["col"],"operation":result["operation"],
                            "adc_rate_hz":10000000,"trace":trace},indent=2))
                if line.startswith("JOB_COMPLETE "): complete=True
            code=remote.returncode
            if code == 255:
                job["remote_execution"]="not_started" if remote.prelaunch_failure or remote.cancelled_before_launch else "uncertain"
                if job["remote_execution"]=="uncertain" and not complete and p["mode"]!="check":
                    require_recovery(job,"SSH disconnected without confirmed cleanup; inspect the previous run before another operation.")
            if code or errors: raise RuntimeError("; ".join(errors[-3:]) or remote.failure_message())
            if not complete and p["mode"]!="check": raise RuntimeError("Missing completion/restoration confirmation")
        with LOCK: job["state"]="completed"; STATE["message"]="Completed; five-rail standby applied and CPU held." if p["mode"]!="check" else "Connection checked."
    except Exception as exc:
        with LOCK:
            job["state"]="cancelled" if job.get("cancel_requested") else "failed"
            job["error"]=str(exc); STATE["message"]=str(exc)
        # If decoding failed while Vivado is still running, request the same
        # controller abort used by the GUI, then drain its restoration path.
        process=remote.process if "remote" in locals() else None
        if process is not None and process.poll() is None:
            try: request_cancel(ident)
            except Exception as cancel_error: job["error"]+=f"; cancellation delivery failed: {cancel_error}"
            try: process.communicate(timeout=90)
            except subprocess.TimeoutExpired:
                job["error"]+="; remote cleanup unconfirmed—check hardware before another command"
                require_recovery(job,"Previous remote operation did not confirm cleanup; reinitialize before running.")
    finally:
        with LOCK:
            job["finished"]=now(); STATE["busy"]=False
        (ROOT/"runs"/f"{ident}.json").write_text(json.dumps(job,indent=2),encoding="utf-8")

def request_cancel(ident):
    # UUID is generated by the server, never inserted from unchecked HTTP input.
    uuid.UUID(hex=ident)
    (ROOT/"runs"/f"{ident}.stop").write_text("stop\n")

class Handler(BaseHTTPRequestHandler):
    def reply(self,code,data,kind="application/json"):
        raw=json.dumps(data).encode() if kind=="application/json" else data
        self.send_response(code); self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(raw))); self.send_header("Cache-Control","no-store")
        self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        assets={"/":"index.html","/app.js":"app.js","/styles.css":"styles.css"}
        if self.path in assets:
            f=HERE/assets[self.path]
            return self.reply(200,f.read_bytes(),{".html":"text/html; charset=utf-8",".js":"text/javascript",".css":"text/css"}[f.suffix])
        if self.path=="/api/status":
            with LOCK:
                state={**STATE,"history":STATE["history"][-4096:],"jobs":STATE["jobs"][-50:]}
                # Active results are already in history; don't duplicate large arrays.
                if state["job"]: state["job"]={k:v for k,v in state["job"].items() if k!="results"}|{"result_count":len(state["job"]["results"])}
                state["jobs"]=[{k:v for k,v in j.items() if k!="results"}|{"result_count":len(j["results"])} for j in state["jobs"]]
                return self.reply(200,state|{"deployment":deployment(),"defaults":DEFAULTS,"modes":MODES,
                    "api_revision":API_REVISION,"target":TARGET,"transport":{"kind":"local","connect_timeout_seconds":CONNECT_TIMEOUT_SECONDS,
                    "max_connect_attempts":MAX_CONNECT_ATTEMPTS,"retry_only_before_remote_execution":True}})
        if self.path=="/api/heatmap.json":
            with LOCK: return self.reply(200,{"cells":list(HEATMAP.values())})
        if self.path.startswith("/api/run-log/"):
            ident=self.path.removeprefix("/api/run-log/")
            try:
                if uuid.UUID(hex=ident).hex!=ident: raise ValueError("Invalid job ID")
            except ValueError:
                return self.reply(400,{"error":"Invalid job ID"})
            path=ROOT/"runs"/f"{ident}.log"
            if not path.exists(): return self.reply(404,{"error":"Run log not found"})
            return self.reply(200,path.read_bytes()[-32768:],"text/plain; charset=utf-8")
        if self.path=="/api/export.csv":
            buf=io.StringIO(); writer=csv.writer(buf)
            writer.writerow(["utc","job","kind","operation","row","col","path","active_code","delta_current_uA_nominal","wb_words","calibrated"])
            with LOCK: rows=list(STATE["history"])
            for row in rows:
                if row["kind"]=="scan":
                    for c in row["channels"][:3]:
                        writer.writerow([row["time"],row["job_id"],"scan",row["operation"],row["row"],row["col"],c["path"],c["active_code"],c["delta_current_ua"],"",False])
                elif row["kind"]=="wb": writer.writerow([row["time"],row["job_id"],"wb",row["operation"],row["row"],row["col"],"","",""," ".join(row["words"]),False])
                else: writer.writerow([row["time"],row["job_id"],"mac",row["operation"],"",row["col"],"FPGA accumulator","",row["nominal_current_dot_ua"],row["raw_accumulator"],False])
            return self.reply(200,buf.getvalue().encode(),"text/csv; charset=utf-8")
        if self.path=="/api/trace.csv":
            buf=io.StringIO(); writer=csv.writer(buf)
            writer.writerow(["row","col","time_us","phase","adc1_read_code","adc2_reset_code","adc3_set_code",
                             "read_delta_uA_nominal","reset_delta_uA_nominal","set_delta_uA_nominal"])
            with LOCK: row=next((r for r in reversed(STATE["history"]) if r.get("trace")),None)
            if row:
                for p in row["trace"]:
                    writer.writerow([row["row"],row["col"],p["time_us"],p["phase"],*p["codes"],*p["delta_current_ua"]])
            return self.reply(200,buf.getvalue().encode(),"text/csv; charset=utf-8")
        self.reply(404,{"error":"Not found"})
    def do_POST(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"):
            return self.reply(403,{"error":"Local host required"})
        if self.headers.get("Origin") not in (None,f'http://{self.headers.get("Host")}'):
            return self.reply(403,{"error":"Cross-origin request refused"})
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<65536: raise ValueError("Invalid request length")
            body=json.loads(self.rfile.read(n))
            if self.path=="/api/cancel":
                with LOCK:
                    job=STATE["job"]
                    if not STATE["busy"] or not job: raise ValueError("No active job")
                    job["cancel_requested"]=True
                request_cancel(job["id"])
                return self.reply(202,{"message":"Cancellation requested; waiting for rail restoration."})
            if self.path!="/api/run": return self.reply(404,{"error":"Not found"})
            p=validate(body)
            if p["dry_run"]: return self.reply(200,{"dry_run":True,"parameters":p,"plan":plan(p)})
            with LOCK:
                if STATE["busy"]: return self.reply(409,{"error":"A hardware job is running"})
                if p["mode"]!="check" and not deployment().get("ready"):
                    return self.reply(409,{"error":deployment().get("reason","Hardware deployment pending")})
                job={"id":uuid.uuid4().hex,"parameters":p,"state":"running","started":now(),"api_revision":API_REVISION,"results":[]}
                if p["mode"]=="scan_mac":
                    rows=len(p["weight_matrix"]); cols=len(p["weight_matrix"][0])
                    text=f'{rows} {cols} {int(p["program_matrix"])} {p["program_start"]}\n'
                    text+=' '.join(map(str,p["input_vector"]))+'\n'
                    text+='\n'.join(' '.join(map(str,row)) for row in p["weight_matrix"])+'\n'
                    (ROOT/"runs"/f'{job["id"]}.mac.txt').write_text(text,encoding="ascii")
                STATE.update(busy=True,job=job,message=f'Starting {p["mode"]}'); STATE["jobs"].append(job)
            threading.Thread(target=worker,args=(job,),daemon=True).start()
            self.reply(202,{"job_id":job["id"]})
        except (ValueError,TypeError,RuntimeError) as exc: self.reply(400,{"error":str(exc)})
    def log_message(self,*args): pass

if __name__=="__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("--port",type=int,default=8771); args=parser.parse_args()
    for path in sorted((ROOT/"runs").glob("*.json")):
        try:
            job=json.loads(path.read_text())
            if "parameters" not in job: continue
            STATE["jobs"].append(job); STATE["history"].extend(job.get("results",[]))
            for result in job.get("results",[]): cache_heatmap(result)
        except (ValueError,KeyError): pass
    print(f"SenseEval control: http://127.0.0.1:{args.port}",flush=True)
    ThreadingHTTPServer(("127.0.0.1",args.port),Handler).serve_forever()
