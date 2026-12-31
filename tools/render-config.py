#!/usr/bin/env python3
"""按当前目录把 serve-config.template.json 渲染成 strata-serve.json。

模板里只有 ${ROOT} / ${STRATA_HOME} / ${WSL_*} 占位符，不带任何机器路径。
启动脚本在起服务前调用本脚本：配置缺失、目录换过位置（记在 logs/config-root.json），
或带 --force 时重新生成；否则保留现有配置，页面里改过的设置不会丢。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parent.parent


def win_root() -> str:
    s = ROOT.as_posix()
    if os.name == "nt":
        return s
    m = re.match(r"^/mnt/([A-Za-z])/(.*)$", s)
    if m:
        return f"{m.group(1).upper()}:/{m.group(2)}"
    return s


def strata_home(root: str) -> str:
    return ntpath.normpath(ntpath.join(root.replace("/", "\\"), "..", "..")).replace("\\", "/")


def wsl_root(root: str) -> str:
    if len(root) > 2 and root[1] == ":":
        return f"/mnt/{root[0].lower()}/{root[3:]}"
    return root


def _wsl_exe() -> str | None:
    exe = shutil.which("wsl.exe")
    if exe:
        return exe
    cand = r"C:\Windows\System32\wsl.exe"
    return cand if os.path.exists(cand) else None


def _decode(raw: bytes) -> str:
    if b"\x00" in raw:
        try:
            raw = raw.decode("utf-16-le").encode("utf-8")
        except UnicodeError:
            pass
    return raw.replace(b"\x00", b"").decode("utf-8", errors="replace").strip()


def _wsl_out(exe: str, args: list[str]) -> str:
    try:
        p = subprocess.run([exe, *args], capture_output=True, timeout=15)
        return _decode(p.stdout) if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def wsl_distro() -> str:
    env = os.environ.get("WSL_DISTRO_NAME")
    if env:
        return env
    exe = _wsl_exe()
    if exe:
        lines = [ln.strip() for ln in _wsl_out(exe, ["-l", "-q"]).splitlines() if ln.strip()]
        if lines:
            return lines[0]
    return "Ubuntu"


def exec_roots(distro: str) -> str:
    env = os.environ.get("STRATA_EXEC_ROOTS")
    if env:
        return env
    home = ""
    exe = _wsl_exe()
    if exe:
        home = _wsl_out(exe, ["-d", distro, "-e", "sh", "-c", 'printf %s "$HOME"'])
    if not home:
        if os.name == "nt":
            user = (os.environ.get("USERNAME") or "").lower()
            home = f"/home/{user}" if user else "/home"
        else:
            home = os.path.expanduser("~")
    return "/mnt"


def build_tokens() -> dict[str, str]:
    root = win_root()
    distro = wsl_distro()
    return {
        "ROOT": root,
        "STRATA_HOME": strata_home(root),
        "WSL_ROOT": wsl_root(root),
        "WSL_DISTRO": distro,
        "WSL_EXEC_ROOTS": exec_roots(distro),
    }


def render(text: str, tokens: dict[str, str]) -> str:
    out = text
    for key, value in tokens.items():
        out = out.replace("${" + key + "}", value)
    left = re.findall(r"\$\{[A-Za-z0-9_]+\}", out)
    if left:
        raise SystemExit(f"[render-config] unknown placeholder: {', '.join(sorted(set(left)))}")
    json.loads(out)  # must stay valid JSON
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="regenerate even when the marker matches")
    a = ap.parse_args()

    template = ROOT / "serve-config.template.json"
    target = ROOT / "strata-serve.json"
    marker = ROOT / "logs" / "config-root.json"
    if not template.exists():
        print(f"[render-config] template not found: {template}", file=sys.stderr)
        return 1

    tokens = build_tokens()
    stamp = {
        "root": tokens["ROOT"],
        "template_sha256": hashlib.sha256(template.read_bytes()).hexdigest(),
    }

    regen = a.force or not target.exists()
    if not regen and marker.exists():
        try:
            old = json.loads(marker.read_text(encoding="utf-8"))
            regen = old.get("root") != stamp["root"] or old.get("template_sha256") != stamp["template_sha256"]
        except (OSError, ValueError):
            regen = True
    elif not regen:
        try:
            cfg = json.loads(target.read_text(encoding="utf-8-sig"))
            exe = str(cfg.get("exe") or "")
            regen = not (os.path.isabs(exe) and os.path.exists(exe))
        except (OSError, ValueError):
            regen = True

    if regen:
        text = render(template.read_text(encoding="utf-8"), tokens)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(stamp, indent=1), encoding="utf-8")
        print(f"[render-config] wrote {target.name} for {tokens['ROOT']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
