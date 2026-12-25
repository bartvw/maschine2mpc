#!/usr/bin/env python3
"""Make project-template.json.gz, the empty project xpj.py fills in.

    python3 make_template.py "NYC Kit.xpj"

Takes a one-kit project that is known to load and removes its kit.
"""
import copy
import gzip
import json
import sys
from pathlib import Path

HEADER = "ACVS\n3.7.1.34\nSerialisableProjectData\njson\nOSX\n"


def main():
    text = gzip.decompress(Path(sys.argv[1]).read_bytes()).decode()
    if not text.startswith(HEADER):
        sys.exit("unexpected project version")
    data = json.loads(text[len(HEADER):])
    project = data["data"]
    track = project["tracks"][0]
    instruments = track["program"]["drum"]["instruments"]
    empty = next(i for i in instruments if not any(x["sampleName"] for x in i["layersv"]))
    for i, old in enumerate(instruments):
        if any(x["sampleName"] for x in old["layersv"]):
            instruments[i] = copy.deepcopy(empty)
    project["samples"], track["samples"] = [], []
    for sequence in project["sequences"]:
        for clips in sequence["value"]["trackClipMaps"]:
            for clip in clips:
                clip["key"] = clip["value"]["name"] = ""
    track["name"] = track["program"]["name"] = ""
    blob = (HEADER + json.dumps(data, separators=(",", ":"))).encode()
    out = Path(__file__).with_name("project-template.json.gz")
    out.write_bytes(gzip.compress(blob, 9, mtime=0))
    print(out, len(blob))


if __name__ == "__main__":
    main()
