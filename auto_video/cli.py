"""One command for the reusable video workflow."""
import argparse
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from .runtime import tool
from .plan import load_plan

def main():
    parser=argparse.ArgumentParser(prog="auto-video")
    parser.add_argument("command",choices=["doctor","inspect","rough","render","batch","validate","engines","library","ffmpeg"])
    # Let each subcommand own its flags, including --help.
    args,rest=parser.parse_known_args(sys.argv[1:2])
    rest.extend(sys.argv[2:])
    if args.command in ("rough","inspect","render","library","ffmpeg"):
        sys.argv=["auto-video "+args.command,*rest]
        module = "ffmpeg_skill" if args.command == "ffmpeg" else args.command
        return importlib.import_module("auto_video."+module).main()
    if args.command=="doctor":
        for name in ("ffmpeg","ffprobe"):
            binary=tool(name)
            result=subprocess.run([binary,"-version"],capture_output=True,text=True,check=True)
            print(result.stdout.splitlines()[0])
        return 0
    if args.command=="validate":
        p=argparse.ArgumentParser();p.add_argument("plan");a=p.parse_args(rest)
        data=load_plan(a.plan);print(json.dumps({"valid":True,"name":data["name"],"sections":len(data["sections"])},ensure_ascii=False));return 0
    if args.command=="engines":
        print((Path(__file__).parent/"engines.json").read_text(encoding="utf-8"));return 0
    p=argparse.ArgumentParser();p.add_argument("plans",nargs="+");p.add_argument("--output",default="output");p.add_argument("--phase",choices=["all","voice","render"],default="all");p.add_argument("--resume",action="store_true");a=p.parse_args(rest)
    for path in a.plans:
        data=load_plan(path);dest=Path(a.output).resolve()/data["product"]/data["name"]/"plan.json"
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists() and json.loads(dest.read_text(encoding="utf-8"))!=data: raise FileExistsError(f"Use a new version: {dest}")
        if not dest.exists(): dest.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
        cmd=[sys.executable,"-m","auto_video","render",str(dest),"--phase",a.phase]
        if a.resume:cmd.append("--resume")
        subprocess.run(cmd,check=True)
    return 0
