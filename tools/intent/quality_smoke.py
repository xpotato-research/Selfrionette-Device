"""Native replacement sensors -> actual Managed loop -> real Rust parser; never open a port."""

import json
import subprocess
import sys
from pathlib import Path

from assay import require


def run(cli, executables):
    cli = str(Path(cli).resolve(strict=True))
    reports = {}
    require(len(executables) == 3, "expected native tests for 20/40/80 Hz respectively")
    for hz, binary in zip((20, 40, 80), executables):
        for state in ("tared", "untared"):
            wire = subprocess.run(
                [str(Path(binary).resolve(strict=True)), "--" + state],
                capture_output=True,
                timeout=15,
                check=True,
            ).stdout
            data = json.loads(
                subprocess.run(
                    [cli, "quality-replay"],
                    input=wire,
                    capture_output=True,
                    timeout=15,
                    check=True,
                ).stdout
            )
            c = data["wire"]
            require(
                len(c) == 7 and data["frames"] == 16 and data["sequence_gaps"] == 0,
                "incomplete",
            )
            require(
                data["max_device_interval_ms"] == (1000 + hz - 1) // hz, "wrong cadence"
            )
            require(
                data["tare_valid"] == (state == "tared")
                and data["all_fresh_raw"] == 7
                and data["all_fresh_oriented"] == (7 if state == "tared" else 0),
                "quality or tare leaked",
            )
            for ch, delta in [(1, -8388608), (2, 65536)]:
                step = c[ch]["max_fresh_step"]
                require(
                    c[ch]["fresh_only"] == 16
                    and c[ch]["single_frame_returns"] == 1
                    and c[ch]["largest_return"]["xor24"] == abs(delta)
                    and c[ch]["largest_return"]["other_changed_mask"] == 0
                    and c[ch]["sign_bit_returns"] == int(ch == 1)
                    and c[ch]["bit16_returns"] == int(ch == 2)
                    and c[ch]["oriented_pairs"] == (15 if state == "tared" else 0)
                    and c[ch]["positive_polarity_mismatches"] == 0
                    and step["xor24"] == abs(delta)
                    and step["delta"] == delta,
                    "in-range excursion lost",
                )
            require(
                c[3]["saturated"] == 2
                and c[3]["raw_at_min_rail"] == 1
                and c[3]["raw_at_max_rail"] == 1
                and c[3]["fresh_only"] == 14
                and c[3]["raw_min"] == -8388608
                and c[3]["raw_max"] == 8388607,
                "ADC rails",
            )
            require(
                c[4]["held"] == 6 and c[4]["timeout"] == {20: 6, 40: 5, 80: 3}[hz],
                "held vs timeout",
            )
            require(
                c[5]["missing"] == 1
                and c[5]["rejected"] == 1
                and c[6]["longest_equal_fresh_frames"] == 16,
                "missing vs rejected vs equal fresh",
            )
            require(
                data["hardware_acceptance"] is False and data["auto_apply"] is False,
                "unexpected authority",
            )
            reports[f"{hz}-{state}"] = data
    return reports


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], sys.argv[2:]), indent=2, allow_nan=False))
