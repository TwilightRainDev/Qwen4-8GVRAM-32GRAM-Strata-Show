import json, os, re, socket, subprocess, sys, time, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
C = str(ROOT / "strata-serve.json")
L = str(ROOT / "logs/engine.log")
URL = "http://127.0.0.1:18210/v1/chat/completions"
PROMPT="写一段武侠小说：深秋雨夜，两位刀客在荒废的山神庙中相遇，三言两语后拔刀对决。要有环境氛围、人物神态和招式描写，语言凝练、有画面感，约600字。"
mode=sys.argv[1]  # adapt or draft
# 基线取当前的 strata-serve.json；运行前先备份自己已确认可用的配置。
base = json.loads(Path(C).read_text(encoding="utf-8"))
def variant(extra):
    j=json.loads(json.dumps(base))
    ua=list(j.get("user_args") or [])
    ua+=extra
    j["user_args"]=ua
    return json.dumps(j,ensure_ascii=False,indent=1)+"\n"
if mode=="adapt":
    A=json.dumps(base,ensure_ascii=False,indent=1)+"\n"
    B=variant(["--adapt-async","1"])
    order=["A1","B1","B2","A2"]
    expect={"A":"","B":"--adapt-async 1"}
else:
    A=json.dumps(base,ensure_ascii=False,indent=1)+"\n"
    B=variant(["--draft-conf","0.5"])
    order=["A1","B1","B2","A2"]
    expect={"A":"--draft-conf 0.35","B":"--draft-conf 0.5"}
out=[]
def ready():
    for _ in range(120):
        try:
            with urllib.request.urlopen("http://127.0.0.1:18210/v1/models",timeout=3) as r:
                if r.status==200: return
        except Exception: time.sleep(1)
    raise RuntimeError("not ready")
def restart(label):
    kind=label[0]
    open(C,"w",encoding="utf-8").write(A if kind=="A" else B)
    n=os.path.getsize(L)
    subprocess.run(["cmd.exe", "/c", str(ROOT / "launcher/stop-strata.bat")], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    subprocess.run(["cmd.exe", "/c", str(ROOT / "launcher/start-strata.bat")], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ready()
    time.sleep(1)
    with open(L,"rb") as f: f.seek(n); blk=f.read().decode("utf-8","replace")
    st=[l for l in blk.splitlines() if "engine started:" in l]
    if not st: raise RuntimeError("no startup line for "+label)
    line=st[-1]
    if mode=="adapt":
        okflag = ("--adapt-async 1" in line) if kind=="B" else ("--adapt-async" not in line)
    else:
        okflag = ("--draft-conf 0.5" in line) if kind=="B" else ("--draft-conf 0.35" in line)
    if not okflag: raise RuntimeError(f"{label} flags mismatch: {line[-300:]}")
    print(f"[{label}] ready; {('adapt-async' if mode=='adapt' else 'draft-conf')} ok", flush=True)
def run(label,i):
    body=json.dumps({"model":"strata","messages":[{"role":"user","content":PROMPT}],"max_tokens":500,"temperature":0,"enable_thinking":False,"chat_template_kwargs":{"enable_thinking":False},"stream":True}).encode()
    req=urllib.request.Request(URL,data=body,headers={"Content-Type":"application/json"})
    n=os.path.getsize(L); t0=time.perf_counter()
    with urllib.request.urlopen(req,timeout=300) as r:
        for raw in r:
            if b"[DONE]" in raw: break
    wall=time.perf_counter()-t0
    time.sleep(0.4)
    with open(L,"rb") as f: f.seek(n); blk=f.read().decode("utf-8","replace")
    gen=next((l for l in blk.splitlines() if "generated in" in l),"")
    hit=next((l for l in reversed(blk.splitlines()) if "expert cache hit rate" in l),"")
    m=re.search(r"(\d+) generated in (\d+) ms \(([\d.]+) tok/s\), drafts accepted (\d+) of (\d+)",gen)
    acc=None; sp=None; gt=None
    if m:
        gt=m.group(1); sp=float(m.group(3)); acc=int(m.group(4))/int(m.group(5))
    hm=re.search(r"hit rate: ([\d.]+)%", hit)
    print(f"{label}{i}: wall={wall:.2f}s gen={gt} {sp} tok/s acc={acc if acc is None else round(acc*100,1)}% hit={hm.group(1) if hm else '?'}%", flush=True)
    out.append({"label":label,"i":i,"wall":round(wall,3),"gen":gt,"tok_s":sp,"acc":acc,"hit":hm.group(1) if hm else None,"gen_line":gen,"hit_line":hit})
for label in order:
    restart(label)
    for i in range(1,6): run(label,i)
    time.sleep(2)
out_dir = ROOT / "bench/tmp"
out_dir.mkdir(parents=True, exist_ok=True)
with open(out_dir / f"result-{mode}.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
for kind in ("A","B"):
    vals=[o["tok_s"] for o in out if o["label"][0]==kind and o["tok_s"]]
    vals.sort()
    accs=[o["acc"] for o in out if o["label"][0]==kind and o["acc"] is not None]
    print(f"{mode} {kind}: n={len(vals)} median={vals[len(vals)//2]:.1f} min={vals[0]:.1f} max={vals[-1]:.1f} all={[round(v,1) for v in vals]}")
    print(f"{mode} {kind}: acc mean={sum(accs)/len(accs)*100:.1f}%")
