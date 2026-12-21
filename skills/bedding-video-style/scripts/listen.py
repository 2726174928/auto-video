"""Verify an actual mix before reporting voice, backing and phrase listening cues."""
import argparse
import json
from pathlib import Path

from arrange import digest, read
from mixcheck import add_options
from rhythm import screen_audition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("voice", "music", "mix", "output"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--fade-in", type=float, required=True)
    parser.add_argument("--fade-out", type=float, required=True)
    parser.add_argument("--speech", type=Path, help="Phrase manifest bound to this exact mix")
    add_options(parser)
    options = vars(parser.parse_args())
    output, speech = options.pop("output"), options.pop("speech")
    if output.exists():
        raise FileExistsError(output)
    fades = options.pop("fade_in"), options.pop("fade_out")
    if speech:
        manifest_hash = digest(speech)
        manifest = read(speech)
        options["expected_hashes"] = {"mix": manifest["audio_sha256"]}
        options["phrases"] = manifest["phrases"]
    report = screen_audition(fades=fades, **options)
    if speech:
        if manifest_hash != digest(speech):
            raise ValueError("Speech manifest changed during analysis")
        report["speech_sha256"] = manifest_hash
    with output.open("x", encoding="utf8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(report["review"], ensure_ascii=False))


if __name__ == "__main__":
    main()
