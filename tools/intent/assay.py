"""File-only diagnostic for 'selfrionettectl input --intent-log'. Never sends commands."""

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from statistics import median

AXES = range(7)
MAX_BYTES = 64 * 1024**2
MAX_LINE = 16384
MAX_SAMPLES = 48000

EVENT_LIMITS = (
    "miss_fraction",
    "withheld_fraction",
    "release_failure_fraction",
    "chord_error_fraction",
    "retained_drop_fraction",
)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def strict(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate key")
        return result

    return json.loads(
        raw, object_pairs_hook=unique, parse_constant=lambda x: require(False, x)
    )


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def integer(value, hi=2**32 - 1):
    return type(value) is int and 0 <= value <= hi


def tag(s):
    return (
        isinstance(s, str) and s == s.strip() and s.isprintable() and 0 < len(s) <= 128
    )


def vector(v, valid):
    return isinstance(v, list) and len(v) == 7 and all(valid(x) for x in v)


def direction(x):
    return (x > 0) - (x < 0)


def validate_plan(p):
    require(
        set(p) - {"budget"}
        == {
            "schema",
            "context",
            "mount",
            "source",
            "split",
            "contacts",
            "confirm_ms",
            "settle_ms",
            "phases",
        },
        "invalid plan fields",
    )
    require(
        p["schema"] == "srn-plan/v1" and p["split"] in ("develop", "test"),
        "plan version or split",
    )
    if "budget" in p:
        b = p["budget"]
        require(
            isinstance(b, dict)
            and set(b)
            == set(EVENT_LIMITS)
            | {"false_episodes_per_rest_minute", "max_onset_ms", "max_release_ms"}
            and all(number(b[k]) and b[k] >= 0 for k in b)
            and all(b[k] <= 1 for k in EVENT_LIMITS),
            "predeclared limits",
        )
    require(
        p["source"] in ("fixture", "worn") and tag(p["context"]) and tag(p["mount"]),
        "context",
    )
    require(vector(p["contacts"], tag), "need 7 verified logical-axis contact tags")
    for name in ("confirm_ms", "settle_ms"):
        require(integer(p[name], 60000) and p[name], name)
    phases = p["phases"]
    require(
        1 <= len(phases) <= 256
        and phases[0]["kind"] == "rest"
        and phases[-1]["kind"] in ("rest", "release"),
        "phase endpoints",
    )
    previous = [0] * 7
    for phase in phases:
        require(
            set(phase) - {"train"} == {"cue", "kind", "target", "ms"}
            and tag(phase["cue"])
            and type(phase.get("train", True)) is bool,
            "phase fields or cue",
        )
        require(
            integer(phase["ms"], 60000) and phase["ms"] > p["settle_ms"], "phase length"
        )
        t = phase["target"]
        require(vector(t, lambda v: number(v) and abs(v) <= 1), "logical effort signs")
        kind = phase["kind"]
        active = {i for i in AXES if t[i]}
        prior = {i for i in AXES if previous[i]}
        valid = {
            "rest": not active and not prior,
            "ramp": bool(active),
            "hold": bool(active),
            "partial": len(prior) >= 2
            and len(prior - active) == 1
            and bool(active)
            and active < prior
            and all(t[i] == previous[i] for i in active),
            "release": not active and bool(prior),
        }
        require(valid.get(kind), "inconsistent target for phase: " + str(kind))
        previous = t
    return p


def header(h):
    require(
        h["schema"] == "srn-intent/v1"
        and h["kind"] == "start"
        and h["origin"] in ("synthetic", "recorded")
        and h["hardware_acceptance"] is False,
        "schema",
    )
    require(integer(h["frames"], MAX_SAMPLES) and h["frames"], "frame bound")
    require(integer(h["max_gap_ms"], 2**31 - 1) and h["max_gap_ms"], "gap")
    require(
        all(vector(h[k], number) for k in ("on_counts", "off_counts"))
        and all(0 < v < w for v, w in zip(h["off_counts"], h["on_counts"])),
        "inactive thresholds",
    )
    m = h["wire_to_axis"]
    require(
        vector(
            m,
            lambda x: (
                isinstance(x, list) and len(x) == 2 and all(integer(i, 6) for i in x)
            ),
        )
        and all(sorted(z) == list(AXES) for z in zip(*m)),
        "axis permutation",
    )
    d, r = h["device"], h["profile"]
    require(
        d["tare_valid"] is True
        and d["known_mask"] == 127
        and integer(d["negative_mask"], 127)
        and tag(d["device_id"])
        and tag(d["source_sha"])
        and tag(d["firmware_version"])
        and all(
            integer(d[k]) for k in ("generation", "tare_epoch", "assembly_revision")
        ),
        "unconfirmed device",
    )
    require(
        r["method"] in ("diagonal", "coupled")
        and r["assembly_revision"] == d["assembly_revision"]
        and integer(r["revision"])
        and integer(r["config_revision"])
        and tag(r["record"]),
        "unconfirmed calibration",
    )


def check(row, h, last):
    x = row["wire"]
    d = h["device"]
    require(
        row["kind"] == "sample"
        and integer(row["host_received_us"], 2**64 - 1)
        and integer(row["age_ms"], 250),
        "missing or stale",
    )
    require(
        all(
            integer(x[k])
            for k in ("session", "sequence", "generation", "tare_epoch", "timestamp_ms")
        )
        and x["session"]
        and x["generation"] == d["generation"]
        and x["tare_epoch"] == d["tare_epoch"]
        and vector(x["flags"], lambda a: type(a) is int and a == 1),
        "epoch or wire quality",
    )
    require(
        vector(x["raw"], lambda a: type(a) is int and -8388608 < a < 8388607)
        and vector(x["oriented"], lambda a: type(a) is int and abs(a) <= 16777215),
        "ADC bounds",
    )
    # Do not accept a polarity or tare discontinuity disguised as a weak press.
    for i, (raw, orient) in enumerate(zip(x["raw"], x["oriented"])):
        sign = -1 if d["negative_mask"] & (1 << i) else 1
        zero = raw - sign * orient
        require(
            -8388608 <= zero <= 8388607
            and (
                last is None
                or zero == last["wire"]["raw"][i] - sign * last["wire"]["oriented"][i]
            ),
            "raw/oriented polarity or tare inconsistency",
        )
    if last is not None:
        l = last["wire"]
        dt = (x["timestamp_ms"] - l["timestamp_ms"]) % 2**32
        require(
            x["session"] == l["session"]
            and x["sequence"] == (l["sequence"] + 1) % 2**32
            and row["host_received_us"] >= last["host_received_us"]
            and 0 < dt <= h["max_gap_ms"],
            "session, sequence or timing discontinuity",
        )
    else:
        dt = 0
    o = row["output"]
    require(
        o is not None
        and vector(row["estimated_axis_counts"], number)
        and vector(o["command"], lambda v: v is None or (number(v) and abs(v) <= 1))
        and all(
            vector(o[k], lambda v: type(v) is bool)
            for k in ("active", "span_exceeded", "unsupported_direction")
        ),
        "missing or malformed output",
    )
    for i, q in enumerate(o["command"]):
        require(
            o["unsupported_direction"][i] == (q is None) and o["active"][i] == (q != 0),
            "unsupported direction or gate mismatch",
        )
    return dt


def plan_digest(p):
    return hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()


def read_run(p, src, archive=None):
    """Archive before validating so an interrupted or rejected capture remains auditable."""
    validate_plan(p)
    total = n = elapsed = boundary = observed_gap = 0
    digest = hashlib.sha256()
    phases = p["phases"]
    sections = [[] for _ in phases]
    h = last = end = None
    host_start = None
    lag = 0.0
    cues = []
    k = -1
    for raw in iter(lambda: src.readline(MAX_LINE + 1), b""):
        total += len(raw)
        require(
            total <= MAX_BYTES and len(raw) <= MAX_LINE and raw.endswith(b"\n"),
            "line or log bound",
        )
        if archive is not None:
            archive.write(raw)
        digest.update(raw)
        row = strict(raw)
        require(not end, "data after trailer")
        if h is None:
            h = row
            header(h)
            continue
        if row["kind"] == "end":
            require(
                integer(row["frames"]) and row["frames"] == n == h["frames"],
                "truncated run",
            )
            end = True
            continue
        n += 1
        require(n <= h["frames"], "too many samples")
        dt = check(row, h, last)
        observed_gap = max(observed_gap, dt)
        elapsed += dt
        if archive is not None:
            now = time.monotonic_ns()
            if host_start is None:
                host_start = now
            lag = (now - host_start) / 1e6 - elapsed
            require(
                abs(lag) <= 250, "cue stream buffered or delayed; start a fresh run"
            )
        last = row
        if elapsed >= boundary:
            k += 1
            require(k <= len(phases), "internal phase count")
            if k == len(phases):
                boundary = math.inf
                msg = "終了。力を抜いてください。"
            else:
                require(elapsed < boundary + phases[k]["ms"], "skipped cue")
                boundary += phases[k]["ms"]
                msg = phases[k]["cue"]
            cues.append(
                {
                    "scheduled_index": k,
                    "observed_device_ms": elapsed,
                    "host_drift_ms": round(lag, 3) if archive is not None else None,
                    "sequence": row["wire"]["sequence"],
                }
            )
            if archive is not None:
                print(f"{elapsed:6d} ms  {msg}", file=sys.stderr, flush=True)
        if k < len(phases):
            start = boundary - phases[k]["ms"]
            sections[k].append((elapsed - start, row))
    require(
        end and k == len(phases) and all(len(x) >= 2 for x in sections),
        "full cue duration and end marker required; retain incomplete log",
    )
    return {
        "plan": p,
        "meta": h,
        "segments": sections,
        "sha256": digest.hexdigest(),
        "session": last["wire"]["session"],
        "cues": cues,
        "unscored_tail": n - sum(map(len, sections)),
        "observed_gap_max_ms": observed_gap,
    }


def verify_cues(run, receipt):
    """Check the plan and every emitted prompt against the immutable stream, including stop."""
    cues = receipt["cues"]
    require(
        receipt["run_sha256"] == run["sha256"]
        and receipt["plan_sha256"] == plan_digest(run["plan"])
        and isinstance(cues, list)
        and len(cues) == len(run["cues"]),
        "cue record mismatch",
    )
    for got, expected in zip(cues, run["cues"]):
        require(
            set(got) == set(expected)
            and number(got["host_drift_ms"])
            and abs(got["host_drift_ms"]) <= 250
            and all(
                integer(got[k]) and got[k] == expected[k]
                for k in ("scheduled_index", "observed_device_ms", "sequence")
            ),
            "cue timing or sequence mismatch",
        )


def profile(run):
    """Train on separate settled windows only. Never cancel a weaker axis by dominance."""
    p = run["plan"]
    require(p["split"] == "develop", "need development run")
    off, on = {}, {}
    for ph, section in zip(p["phases"], run["segments"]):
        if ph["kind"] == "ramp" or not ph.get("train", True):
            continue
        for ms, row in section:
            if ms < p["settle_ms"]:
                continue
            out = row["output"]
            require(
                not any(out["span_exceeded"]) and not any(out["unsupported_direction"]),
                "ineligible training sample",
            )
            for i, counts in enumerate(row["estimated_axis_counts"]):
                wanted = direction(ph["target"][i])
                if wanted:
                    key = (i, wanted)
                    on[key] = min(on.get(key, math.inf), wanted * counts)
                else:
                    for s in (-1, 1):
                        key = (i, s)
                        off[key] = max(off.get(key, 0.0), s * counts)
    return {k: (v, off[k]) for k, v in on.items() if k in off}


class Shadow:
    """Causal diagnostic only. Has no interface to apply commands, re-zero, or fit online."""

    def __init__(self, h, p, limits):
        self.start = [None] * 7
        self.sign = [0] * 7
        self.admitted = [False] * 7
        self.confirm = p["confirm_ms"]
        self.activation = h["on_counts"]
        self.release = h["off_counts"]
        self.bounds = limits

    def step(self, row, now):
        output, reasons = [], []
        for i, (q, instant) in enumerate(
            zip(row["output"]["command"], row["estimated_axis_counts"])
        ):
            s = direction(q) if q is not None else 0
            evidence = s * instant
            if self.sign[i] != s:
                self.start[i] = None
                self.admitted[i] = False
                self.sign[i] = s
            reason = None
            floor = self.release[i] if self.admitted[i] else self.activation[i]
            if q is None or row["output"]["span_exceeded"][i]:
                reason = "unsupported_or_span"
            elif not s:
                reason = "inactive"
            elif evidence <= floor:
                reason = "instant_not_supported"
            elif self.bounds is not None:
                if (i, s) not in self.bounds:
                    reason = "untrained"
                else:
                    lo, hi = self.bounds[i, s]
                    if evidence <= hi:
                        reason = "overlap" if lo <= hi else "within_observed_leak"
            if reason:
                self.start[i] = None
                self.admitted[i] = False
            elif self.start[i] is None:
                self.start[i] = now
                reason = "pending"
            elif now - self.start[i] < self.confirm:
                reason = "pending"
            else:
                self.admitted[i] = True
            output.append(q if not reason else 0.0 if reason == "inactive" else None)
            reasons.append(reason)
        return output, reasons


def stable(times, ok, duration):
    last_bad = max((i for i, v in enumerate(ok) if not v), default=-1)
    start = last_bad + 1
    if start >= len(times) or times[-1] - times[start] < duration:
        return None
    return times[start]


def metrics(ph, prev, group, rows, settle, previous_median=None):
    t = [direction(v) for v in ph["target"]]
    was = [direction(v) for v in prev]
    active = {i for i in AXES if t[i]}
    leaving = [i for i in AXES if was[i] and not t[i]]
    retained = [i for i in AXES if t[i] and t[i] == was[i]]
    contacts = {group[i] for i in active}
    times = [tm for tm, _, _ in rows]
    vectors = [[direction(x) if x is not None else None for x in v] for _, v, _ in rows]
    settled = [v for v, tm in zip(vectors, times) if tm >= settle]
    require(settled, "no observations after planned settling time")

    def bad(v):
        return [i for i in AXES if not t[i] and v[i] not in (None, 0)]

    def anywrong(v):
        return any(v[i] not in (None, 0, t[i]) for i in active)

    intended = [all(v[i] == t[i] for i in active) for v in vectors]
    incorrect = [bool(bad(v)) or anywrong(v) for v in vectors]
    # No imputation: magnitude comparison requires complete observations on both windows.
    centres = []
    for i in AXES:
        q = [v[i] for tm, v, _ in rows if tm >= settle]
        centres.append(median(q) if None not in q else None)
    changes = {
        i: (
            centres[i] - previous_median[i]
            if previous_median
            and previous_median[i] is not None
            and centres[i] is not None
            else None
        )
        for i in retained
    }
    return {
        "settled_median_command": centres,
        "retained_change": changes,
        "frames": len(rows),
        "settled_frames": len(settled),
        "off_or_wrong_frames": sum(incorrect),
        "wrong_sign_frames": sum(map(anywrong, vectors)),
        "off_or_wrong_episodes": sum(
            b and (i == 0 or not incorrect[i - 1]) for i, b in enumerate(incorrect)
        ),
        "cross_contact_frames": sum(
            any(group[i] not in contacts for i in bad(v)) for v in vectors
        )
        if active
        else None,
        "same_contact_other_axis_frames": sum(
            any(group[i] in contacts for i in bad(v)) for v in vectors
        )
        if active
        else None,
        "settled_miss_frames": sum(any(v[i] != t[i] for i in active) for v in settled),
        "settled_chord_errors": sum(v != t for v in settled)
        if len(active) >= 2
        else None,
        "retained_drop_frames": sum(
            any(v[i] != t[i] for i in retained) for v in vectors
        )
        if retained
        else None,
        "abstain_frames": sum(None in v for v in vectors),
        "settled_abstain_frames": sum(None in v for v in settled),
        "settled_intended_abstain_frames": sum(
            any(v[i] is None for i in active) for v in settled
        ),
        "first_target_ms": next((tm for tm, ok in zip(times, intended) if ok), None)
        if active
        else None,
        "stable_all_ms": stable(times, [v == t for v in vectors], settle),
        "released_axis_stable_ms": {
            i: stable(times, [v[i] == 0 for v in vectors], settle) for i in leaving
        },
        "absent_or_extra_by_axis": [sum(v[i] != t[i] for v in vectors) for i in AXES],
        "peak_extra_by_axis": [
            max((abs(v[i]) for _, v, _ in rows if v[i] is not None), default=None)
            if not t[i]
            else None
            for i in AXES
        ],
        "withheld_by_reason": {
            r: sum(reasons.count(r) for _, _, reasons in rows)
            for r in sorted(
                {j for _, _, reasons in rows for j in reasons if j and j != "inactive"}
            )
        },
    }


def sensor_summary(segment, settle, initial=None):
    """Report ADC, tare-oriented and pre-filter observations separately, without re-zeroing."""
    samples = [r for t, r in segment if t >= settle]
    require(samples, "no observations after planned settling time")
    wires = [r["wire"] for r in samples]

    def med(field):
        return [median(w[field][i] for w in wires) for i in AXES]

    oriented = med("oriented")
    estimate = [median(r["estimated_axis_counts"][i] for r in samples) for i in AXES]
    return {
        "raw_median_wire": med("raw"),
        "raw_range_wire": [
            max(w["raw"][i] for w in wires) - min(w["raw"][i] for w in wires)
            for i in AXES
        ],
        "oriented_median_wire": oriented,
        "oriented_change_from_first_rest_wire": [
            a - b
            for a, b in zip(oriented, initial if initial is not None else oriented)
        ],
        "prefilter_median_axis": estimate,
        "prefilter_peak_abs_axis": [
            max(abs(r["estimated_axis_counts"][i]) for _, r in segment) for i in AXES
        ],
    }


def events(phases, method, budget):
    """Score instructions and releases, not nominally independent time samples."""

    def fraction(failed):
        return sum(failed) / len(failed) if failed else None

    rests = [p for p in phases if p["label"]["kind"] == "rest"]
    rest_ms = sum(p["observed_ms"] for p in rests)
    wrong = sum(p[method]["off_or_wrong_episodes"] for p in rests)
    holds = [p[method] for p in phases if p["label"]["kind"] in ("hold", "partial")]
    chords = [r for r in holds if r["settled_chord_errors"] is not None]
    retained = [p[method] for p in phases if p["label"]["kind"] == "partial"]
    releases = [
        v for p in phases for v in p[method]["released_axis_stable_ms"].values()
    ]
    onsets = []
    prior = [0] * 7
    for phase in phases:
        t = list(map(direction, phase["label"]["target"]))
        if any(a and a != b for a, b in zip(t, prior)):
            onsets.append(phase[method]["stable_all_ms"])
        prior = t

    def worst(values):
        return max(values) if values and None not in values else None

    values = {
        "false_episodes_per_rest_minute": 60000 * wrong / rest_ms if rest_ms else None,
        "miss_fraction": fraction([h["settled_miss_frames"] > 0 for h in holds]),
        "withheld_fraction": fraction(
            [h["settled_intended_abstain_frames"] > 0 for h in holds]
        ),
        "release_failure_fraction": fraction([v is None for v in releases]),
        "chord_error_fraction": fraction(
            [h["settled_chord_errors"] > 0 for h in chords]
        ),
        "retained_drop_fraction": fraction(
            [h["retained_drop_frames"] > 0 for h in retained]
        ),
        "max_onset_ms": worst(onsets),
        "max_release_ms": worst(releases),
    }
    return {
        "rest_observed_ms": rest_ms,
        "rest_false_episodes": wrong,
        "rest_withheld_frames": sum(p[method]["abstain_frames"] for p in rests),
        "any_hold_withheld_fraction": fraction(
            [h["settled_abstain_frames"] > 0 for h in holds]
        ),
        "holds": len(holds),
        "chords": len(chords),
        "partial": len(retained),
        "onsets_ms": onsets,
        "releases_ms": releases,
        "observed": values,
        "over_budget": [k for k, v in values.items() if v is not None and v > budget[k]]
        if budget
        else None,
        "unresolved": [k for k, v in values.items() if v is None],
    }


def report(run, development=None):
    p, h = run["plan"], run["meta"]
    require(p["split"] == "test", "evaluation must be held out")
    limits = None
    if development:
        m = development["meta"]
        require(
            all(
                p[k] == development["plan"][k]
                for k in (
                    "context",
                    "source",
                    "contacts",
                    "confirm_ms",
                    "settle_ms",
                    "phases",
                )
            )
            and p.get("budget") == development["plan"].get("budget")
            and p["mount"] != development["plan"]["mount"]
            and run["session"] != development["session"]
            and run["sha256"] != development["sha256"],
            "independent remount, session and matched plan required",
        )
        require(
            all(
                h[k] == m[k]
                for k in (
                    "profile",
                    "origin",
                    "wire_to_axis",
                    "on_counts",
                    "off_counts",
                    "max_gap_ms",
                )
            )
            and all(
                h["device"][k] == m["device"][k]
                for k in h["device"]
                if k != "tare_epoch"
            )
            and set(h["device"]) == set(m["device"]),
            "context or device changed",
        )
        limits = profile(development)
    candidate = Shadow(h, p, limits)
    phases = []
    initial = None
    previous = [0] * 7
    start = 0
    for ph, seg in zip(p["phases"], run["segments"]):
        before, after = [], []
        for ms, row in seg:
            before.append((ms, row["output"]["command"], []))
            q, why = candidate.step(row, start + ms)
            after.append((ms, q, why))

        def summary(rows, method, phase=ph, prior=previous):
            return metrics(
                phase,
                prior,
                p["contacts"],
                rows,
                p["settle_ms"],
                phases[-1][method]["settled_median_command"] if phases else None,
            )

        observed = sensor_summary(seg, p["settle_ms"], initial)
        if initial is None:
            initial = observed["oriented_median_wire"]
        phases.append(
            {
                "label": ph,
                "observed_ms": seg[-1][0] - seg[0][0],
                "sensor_counts": observed,
                "baseline": summary(before, "baseline"),
                "candidate": summary(after, "candidate"),
                "span_exceeded_frames": sum(
                    any(r["output"]["span_exceeded"]) for _, r in seg
                ),
                "unsupported_frames": sum(
                    any(r["output"]["unsupported_direction"]) for _, r in seg
                ),
            }
        )
        previous = ph["target"]
        start += ph["ms"]
    return {
        "schema": "srn-intent-report/v1",
        "origin": h["origin"],
        "source": p["source"],
        "contacts_by_axis": p["contacts"],
        "wire_to_axis": h["wire_to_axis"],
        "observed_gap_max_ms": run["observed_gap_max_ms"],
        "hardware_acceptance": False,
        "auto_apply": False,
        "run_sha256": run["sha256"],
        "plan_sha256": plan_digest(p),
        "development_plan_sha256": plan_digest(development["plan"])
        if development
        else None,
        "unscored_tail": run["unscored_tail"],
        "development_sha256": development["sha256"] if development else None,
        "limits": [
            {
                "axis": i,
                "sign": s,
                "min_intended": lo,
                "max_other": hi,
                "overlap": lo <= hi,
            }
            for (i, s), (lo, hi) in sorted((limits or {}).items())
        ],
        "phase_clock": "scheduled_device_ms_not_human_response_time",
        "budget": p.get("budget"),
        "event_comparison": {
            method: events(phases, method, p.get("budget"))
            for method in ("baseline", "candidate")
        },
        "phases": phases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "guide", "score"))
    parser.add_argument("plan", type=Path)
    parser.add_argument("record", type=Path, nargs="?")
    parser.add_argument("--development", nargs=2, type=Path, metavar=("PLAN", "RECORD"))
    args = parser.parse_args()

    def plan(path):
        require(
            path.is_file()
            and not path.is_symlink()
            and path.stat().st_size <= 128 * 1024,
            "invalid plan file",
        )
        return validate_plan(strict(path.read_bytes()))

    def load(path, record):
        require(record.is_file() and not record.is_symlink(), "invalid recording file")
        with record.open("rb") as f:
            result = read_run(plan(path), f)
        if result["meta"]["origin"] == "recorded":
            sidecar = Path(str(record) + ".cues.json")
            require(
                sidecar.is_file()
                and not sidecar.is_symlink()
                and sidecar.stat().st_size < 128 * 1024,
                "companion cue record required",
            )
            verify_cues(result, strict(sidecar.read_bytes()))
        return result

    if args.action == "check":
        require(not args.development and not args.record, "expected check PLAN")
        p = plan(args.plan)
        print(
            json.dumps(
                {
                    "plan_sha256": plan_digest(p),
                    "split": p["split"],
                    "source": p["source"],
                    "duration_ms": sum(ph["ms"] for ph in p["phases"]),
                    "phases": len(p["phases"]),
                    "hardware_acceptance": False,
                }
            )
        )
        return
    require(args.record is not None, "capture or score requires a recording path")
    if args.action == "guide":
        require(not args.development, "do not fit while capturing")
        p = plan(args.plan)
        sidecar = Path(str(args.record) + ".cues.json")
        require(not sidecar.exists(), "cue file already exists")
        with args.record.open("xb") as archive:
            run = read_run(p, sys.stdin.buffer, archive)
        with sidecar.open("x", encoding="utf-8") as f:
            json.dump(
                {
                    "plan_sha256": plan_digest(p),
                    "run_sha256": run["sha256"],
                    "cues": run["cues"],
                },
                f,
            )
        print("収録完了", run["sha256"], file=sys.stderr)
    else:
        run = load(args.plan, args.record)
        dev = load(*args.development) if args.development else None
        print(
            json.dumps(report(run, dev), ensure_ascii=False, indent=2, allow_nan=False)
        )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        IndexError,
        RecursionError,
    ) as exc:
        sys.exit("判定保留 / intent evidence rejected: " + str(exc))
