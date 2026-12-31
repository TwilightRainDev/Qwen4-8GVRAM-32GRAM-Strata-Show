import json, os, re, sys, time, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
LOG = os.environ.get("STRATA_LOG", str(ROOT / "logs/engine.log"))
URL = os.environ.get("STRATA_URL", "http://127.0.0.1:18210/v1/chat/completions")
PROMPT=("请生成一个 JSON 数组，包含 20 个虚构的中文员工档案，每个对象字段为："
        '{"id":数字,"name":"中文姓名","department":"部门","email":"邮箱","hired_at":"YYYY-MM-DD",'
        '"salary":数字,"skills":["技能1","技能2","技能3"],"active":布尔值}。'
        "只输出 JSON 数组本身，不要解释，不要 Markdown 代码块。")
n=int(sys.argv[1]) if len(sys.argv)>1 else 3
for i in range(1,n+1):
    sz=os.path.getsize(LOG)
    body=json.dumps({"model":"strata","messages":[{"role":"user","content":PROMPT}],"max_tokens":1500,
        "temperature":0,"enable_thinking":False,"chat_template_kwargs":{"enable_thinking":False},"stream":True}).encode()
    req=urllib.request.Request(URL,data=body,headers={"Content-Type":"application/json"})
    t0=time.perf_counter(); ttft=None; out=[]
    with urllib.request.urlopen(req,timeout=300) as r:
        for raw in r:
            line=raw.decode("utf-8","replace").strip()
            if line.startswith("data:"):
                d=line[5:].strip()
                if d=="[DONE]": break
                try:
                    j=json.loads(d); c=j["choices"][0].get("delta",{}).get("content")
                    if c:
                        if ttft is None: ttft=time.perf_counter()-t0
                        out.append(c)
                except Exception: pass
    dt=time.perf_counter()-t0; text="".join(out)
    ok=False; cnt=None
    try:
        arr=json.loads(text); ok=isinstance(arr,list); cnt=len(arr)
    except Exception as e:
        ok=False; err=str(e)[:80]
    time.sleep(0.4)
    with open(LOG,"rb") as f:
        f.seek(sz); blk=f.read().decode("utf-8","replace")
    gen=next((l for l in blk.splitlines() if "generated in" in l),"")
    hit=next((l for l in reversed(blk.splitlines()) if "expert cache hit rate" in l),"")
    m=re.search(r"(\d+) generated in (\d+) ms \(([\d.]+) tok/s\), drafts accepted (\d+) of (\d+)",gen)
    h=re.search(r"hit rate: ([\d.]+)%",hit); p=re.search(r"\(([\d.]+)% of all",hit)
    print(f"run{i}: wall={dt:.2f}s ttft={ttft:.2f}s gen={m.group(1) if m else '?'} "
          f"{m.group(3) if m else '?'} tok/s drafts={m.group(4)}/{m.group(5)} "
          f"acc={int(m.group(4))/int(m.group(5))*100:.1f}% hit={h.group(1) if h else '?'}% pcie={p.group(1) if p else '?'}% "
          f"json={'OK' if ok else 'BAD'} items={cnt}")
    if not ok:
        print("  text head:", text[:160].replace("\n"," "), "| tail:", text[-120:].replace("\n"," "))
