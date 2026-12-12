"""Replay actual Rust synthetic output. No serial connection, hardware, or human data."""

import io
import json
import sys
from pathlib import Path

from assay import read_run, report, require


def demo(split):
    targets = [
        [0, 0],
        [0.2, 0],
        [0.2, 0],
        [0.2, 0.3],
        [0.2, 0],
        [0.2, 0.3],
        [0, 0.3],
        [0, 0],
    ]
    kinds = ["rest", "ramp", "hold", "hold", "partial", "hold", "partial", "release"]
    cues = [
        "休む",
        "A を少しずつ押す",
        "そのまま弱く A を維持",
        "A のまま B も押す",
        "A は変えず B だけ離す",
        "A のまま B も押す",
        "B は変えず A だけ離す",
        "両方離す",
    ]
    return {
        "schema": "srn-plan/v1",
        "context": "synthetic-only",
        "source": "worn",
        "mount": "mock-" + split,
        "split": split,
        "contacts": list("ABACBCD"),
        "confirm_ms": 50,
        "settle_ms": 250,
        "phases": [
            {"cue": c, "kind": k, "target": t + [0] * 5, "ms": 1000}
            for c, k, t in zip(cues, kinds, targets)
        ],
    }


def run(path):
    logs = {(hz, id): io.BytesIO() for hz in (20, 40, 80) for id in (1, 2)}
    with path.open("rb") as f:
        for row in f:
            if row.startswith(b"SRN "):
                _, rate, id, payload = row.split(b" ", 3)
                logs[int(rate), int(id)].write(payload)
    for f in logs.values():
        f.seek(0)
    data = {}
    for hz in (20, 40, 80):
        a = read_run(demo("develop"), logs[hz, 1])
        b = read_run(demo("test"), logs[hz, 2])
        require(
            a["meta"]["origin"] == b["meta"]["origin"] == "synthetic",
            "synthetic data only",
        )
        answer = report(b, a)
        phases = answer["phases"]
        require(
            sum(q["baseline"]["off_or_wrong_frames"] for q in phases) == 1 + hz * 2,
            "expected injected pulse + 2s persistent spill",
        )
        require(
            not any(q["candidate"]["off_or_wrong_frames"] for q in phases),
            "leak admitted",
        )
        require(
            not any(q["candidate"]["settled_miss_frames"] for q in phases),
            "intent lost",
        )
        require(
            all(phases[i]["candidate"]["settled_chord_errors"] == 0 for i in (3, 5)),
            "chord lost",
        )
        require(
            all(phases[i]["candidate"]["retained_drop_frames"] == 0 for i in (4, 6)),
            "retained axis lost",
        )
        require(
            all(phases[i]["candidate"]["first_target_ms"] == 50 for i in (1, 3, 5)),
            "delay changed",
        )
        require(
            answer["event_comparison"]["baseline"]["onsets_ms"] == [None, 0, 0]
            and answer["event_comparison"]["candidate"]["onsets_ms"] == [None, 50, 50]
            and answer["event_comparison"]["candidate"]["observed"]["max_onset_ms"]
            is None
            and answer["event_comparison"]["candidate"]["any_hold_withheld_fraction"]
            == 0.2,
            "a withheld or leaking axis was confused with stable onset",
        )
        require(
            all(
                list(phases[i]["candidate"]["released_axis_stable_ms"].values()) == [0]
                for i in (4, 6, 7)
            ),
            "release changed",
        )
        data[hz] = answer
    return data


if __name__ == "__main__":
    print(
        json.dumps(
            run(Path(sys.argv[1])), ensure_ascii=False, indent=2, allow_nan=False
        )
    )
