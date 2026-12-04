"""Check tracked publication content; report paths/categories, never secret values."""
from pathlib import Path
import argparse
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
BLOCKED=("input/","output/","assets/","cache/","verification/","models/","downloads/","apps/","research/",".venv/")
PATTERNS=[("private_key",r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
          ("token",r"\b(?:ghp_|github_pat_|sk-api-)[A-Za-z0-9_\-]{20,}"),
          ("literal_secret",r'''(?i)["'](?:api_key|access_key|password)["']\s*:\s*["'][A-Za-z0-9_.\-]{32,}["']''')]

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--tracked",action="store_true");ap.parse_args()
    names=subprocess.check_output(["git","ls-files","-z"],cwd=ROOT).decode("utf8").split("\0")
    issues=[]
    for name in filter(None,names):
        if name.startswith(BLOCKED):issues.append((name,"local_data_tracked"));continue
        path=ROOT/name
        if not path.exists():continue
        if path.stat().st_size>2*1024*1024:issues.append((name,"oversized_source"));continue
        text=path.read_text(encoding="utf8",errors="replace")
        for label,pattern in PATTERNS:
            if re.search(pattern,text):issues.append((name,label))
    for name,label in issues:print(f"{label}: {name}")
    print(f"checked {len([n for n in names if n])} tracked paths; issues={len(issues)}")
    return bool(issues)
if __name__=="__main__":sys.exit(main())
