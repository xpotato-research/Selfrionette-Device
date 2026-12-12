"""Negative controls and deliberate ambiguity. Synthetic and file-only."""

import json
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from io import BytesIO, StringIO
from unittest.mock import patch

from assay import Shadow, plan_digest, read_run, report, validate_plan, verify_cues
from smoke import demo


def fake(split="test", lost=(), unknown=False, wrap=False):
    plan = demo(split)
    count = 161
    meta = {
        "schema": "srn-intent/v1",
        "kind": "start",
        "origin": "synthetic",
        "hardware_acceptance": False,
        "frames": count,
        "max_gap_ms": 100,
        "on_counts": [1] * 7,
        "off_counts": [0.5] * 7,
        "wire_to_axis": [[i, (i + 1) % 7] for i in range(7)],
        "device": {
            "device_id": "test",
            "source_sha": "a" * 40,
            "firmware_version": "mock",
            "generation": 1,
            "assembly_revision": 1,
            "known_mask": 127,
            "negative_mask": 0,
            "tare_epoch": 1,
            "tare_valid": True,
        },
        "profile": {
            "assembly_revision": 1,
            "method": "diagonal",
            "revision": 1,
            "record": "mock",
            "config_revision": 1,
        },
    }
    rows = [meta]
    for n in range(count):
        if n in lost:
            continue
        ms = n * 50
        q = [0.0] * 7
        q[0] = 0.2 if 1000 <= ms < 6000 else 0.0
        q[1] = 0.2 if 1000 <= ms < 4000 or 5000 <= ms < 7000 else 0.0
        est = [x * 10 for x in q]
        if unknown and ms == 3500:
            q[5] = None
        ori = [100 + int(est[(i + 1) % 7]) for i in range(7)]
        w = {
            "session": 1 if split == "develop" else 2,
            "sequence": (n - (10 if wrap else 0)) % 2**32,
            "timestamp_ms": (ms - (250 if wrap else 0)) % 2**32,
            "tare_epoch": 1,
            "generation": 1,
            "raw": [1000 + x for x in ori],
            "oriented": ori,
            "flags": [1] * 7,
        }
        out = {
            "command": q,
            "active": [v != 0 for v in q],
            "unsupported_direction": [v is None for v in q],
            "span_exceeded": [False] * 7,
        }
        rows.append(
            {
                "kind": "sample",
                "wire": w,
                "age_ms": 1,
                "host_received_us": 1000 * ms,
                "output": out,
                "estimated_axis_counts": est,
            }
        )
    rows.append({"kind": "end", "frames": count})
    return plan, rows


def material(p, rows):
    return read_run(p, BytesIO(b"".join(json.dumps(v).encode() + b"\n" for v in rows)))


class Assay(unittest.TestCase):
    def test_onset_budget_requires_all_axes_and_no_late_loss(self):
        p, r = fake()
        a = report(material(p, r))
        # A is correct immediately, but B leaks throughout the first ramp.
        self.assertEqual(a["phases"][1]["baseline"]["first_target_ms"], 0)
        self.assertIsNone(a["event_comparison"]["baseline"]["onsets_ms"][0])
        self.assertIn("max_onset_ms", a["event_comparison"]["baseline"]["unresolved"])
        # Both are then requested: a correct single frame followed by a dropout is insufficient.
        for n in range(61, 80):
            r[n + 1]["output"] = deepcopy(r[1]["output"])
            r[n + 1]["estimated_axis_counts"] = [0.0] * 7
        a = report(material(p, r))
        self.assertEqual(a["phases"][3]["baseline"]["first_target_ms"], 0)
        self.assertIsNone(a["event_comparison"]["baseline"]["onsets_ms"][1])

    def test_same_schedule_with_explicit_training_holdouts(self):
        dev = material(*fake("develop"))
        test = material(*fake())
        for key, value in (
            ("kind", "ramp"),
            ("ms", 1200),
            ("cue", "別指示"),
            ("target", [0.25] + [0] * 6),
            ("train", False),
        ):
            other = deepcopy(dev)
            other["plan"]["phases"][2][key] = value
            with self.assertRaisesRegex(ValueError, "matched plan"):
                report(test, other)
        for data in (dev, test):
            for phase in data["plan"]["phases"]:
                if phase["kind"] == "partial" or phase["target"][1]:
                    phase["train"] = False
        a = report(test, dev)
        self.assertEqual([x["axis"] for x in a["limits"]], [0])
        self.assertGreater(
            a["phases"][3]["candidate"]["withheld_by_reason"]["untrained"], 0
        )
        test["plan"]["phases"][1]["train"] = 1
        with self.assertRaises(ValueError):
            validate_plan(test["plan"])

    def test_oriented_counts_must_share_one_signed_tare(self):
        p, rows = fake()
        rows[0]["device"]["negative_mask"] = 1
        with self.assertRaisesRegex(ValueError, "raw/oriented"):
            material(p, rows)
        for r in rows[1:-1]:
            r["wire"]["oriented"][0] *= -1
        material(p, rows)
        rows[110]["wire"]["oriented"][1] += 1
        with self.assertRaisesRegex(ValueError, "raw/oriented"):
            material(p, rows)

    def test_events_budget_is_planned_not_fitted_or_permission(self):
        p, rows = fake()
        # This schedule is separable; see the leakage/latency counterexample above.
        for row in rows[21:61]:
            row["estimated_axis_counts"][1] = row["output"]["command"][1] = 0.0
            row["output"]["active"][1] = False
        b = {
            "false_episodes_per_rest_minute": 0,
            "miss_fraction": 0,
            "withheld_fraction": 0,
            "release_failure_fraction": 0,
            "retained_drop_fraction": 0,
            "chord_error_fraction": 0,
            "max_onset_ms": 49,
            "max_release_ms": 100,
        }
        old = plan_digest(p)
        p["budget"] = b
        self.assertNotEqual(plan_digest(p), old)
        a = report(material(p, rows))
        e = a["event_comparison"]["candidate"]
        self.assertEqual(e["rest_observed_ms"], 950)
        self.assertEqual(e["chords"], 2)
        self.assertEqual(e["partial"], 2)
        self.assertEqual(e["releases_ms"], [0, 0, 0])
        self.assertIn("max_onset_ms", e["over_budget"])
        self.assertFalse(a["hardware_acceptance"])
        with self.assertRaises(ValueError):
            report(material(p, rows), material(*fake("develop")))
        with self.assertRaises(ValueError):
            validate_plan({**p, "budget": {**b, "miss_fraction": 1.1}})

    def test_unresolved_is_not_a_zero_delay_and_missing_intent_is_counted(self):
        r = report(material(*fake()), material(*fake("develop")))
        e = r["event_comparison"]["candidate"]
        self.assertIsNone(e["over_budget"])
        self.assertIsNone(e["observed"]["max_onset_ms"])
        self.assertIn("max_onset_ms", e["unresolved"])
        self.assertGreater(e["observed"]["miss_fraction"], 0)
        self.assertGreater(e["observed"]["withheld_fraction"], 0)

    def test_guide_archives_exact_stream_and_rejects_delayed_delivery(self):
        p, rows = fake()
        raw = b"".join(json.dumps(r).encode() + b"\n" for r in rows)
        archive = BytesIO()
        with (
            patch(
                "assay.time.monotonic_ns",
                side_effect=[n * 50_000_000 for n in range(161)],
            ),
            redirect_stderr(StringIO()) as stderr,
        ):
            run = read_run(p, BytesIO(raw), archive)
        self.assertEqual(archive.getvalue(), raw)
        self.assertIn(p["phases"][4]["cue"], stderr.getvalue())
        self.assertEqual(len(run["cues"]), len(p["phases"]) + 1)
        with (
            patch("assay.time.monotonic_ns", side_effect=[0, 301_000_000]),
            redirect_stderr(StringIO()),
            self.assertRaisesRegex(ValueError, "buffered or delayed"),
        ):
            read_run(p, BytesIO(raw), BytesIO())

    def test_sensor_changes_keep_wire_order_and_rest_drift_visible(self):
        p, rows = fake(wrap=True)
        for r in rows[141:161]:
            r["wire"]["oriented"][2] += 1
            r["wire"]["raw"][2] += 1
        scores = report(material(p, rows))
        self.assertEqual(scores["observed_gap_max_ms"], 50)
        self.assertEqual(scores["wire_to_axis"][6], [6, 0])
        observed = scores["phases"][4]["sensor_counts"]
        self.assertEqual(observed["prefilter_median_axis"], [2] + [0] * 6)
        self.assertEqual(
            observed["oriented_change_from_first_rest_wire"], [0] * 6 + [2]
        )
        last = scores["phases"][-1]["sensor_counts"]
        self.assertEqual(last["oriented_change_from_first_rest_wire"][2], 1)
        self.assertEqual(last["raw_range_wire"][2], 0)

    def test_cues_bind_to_actual_frames_including_the_stop(self):
        rec = material(*fake(wrap=True))
        receipt = {
            "plan_sha256": plan_digest(rec["plan"]),
            "run_sha256": rec["sha256"],
            "cues": [{**c, "host_drift_ms": 0.125} for c in rec["cues"]],
        }
        self.assertEqual(receipt["cues"][-1]["observed_device_ms"], 8000)
        verify_cues(rec, receipt)
        for key, alt in (
            ("host_drift_ms", 251),
            ("scheduled_index", 0),
            ("sequence", 0),
            ("observed_device_ms", 7999),
        ):
            alt_rec = deepcopy(receipt)
            alt_rec["cues"][-1][key] = alt
            with self.assertRaisesRegex(ValueError, "cue timing"):
                verify_cues(rec, alt_rec)
        for k in ("plan_sha256", "run_sha256"):
            with self.assertRaisesRegex(ValueError, "cue record"):
                verify_cues(rec, {**receipt, k: "bad"})

    def test_confirmation_trades_missed_short_holds_for_spike_rejection(self):
        # These are two interpretations of one waveform, not two different signals.
        # A sub-window hold can never be reliably separated from an equally long spike.
        p, rows = fake()
        for hz in (20, 40, 80):
            for duration in (25, 50, 75, 200):
                gate = Shadow(rows[0], p, None)
                admissions = []
                for k in range(hz):
                    t_ms = k * 1000 // hz
                    sample = rows[21 if t_ms < duration else 1]
                    y, _ = gate.step(sample, t_ms)
                    if y[0]:
                        admissions.append(t_ms)
                self.assertEqual(
                    admissions[0] if admissions else None, 50 if duration > 50 else None
                )

    def test_ambiguous_spill_and_intent_share_identical_waveforms(self):
        a = material(*fake("develop"))
        b = material(*fake())
        r = report(b, a)
        # B at 2 is both incidental and intended. Abstention costs real chord recall.
        self.assertTrue(any(v["overlap"] and v["axis"] == 1 for v in r["limits"]))
        inc = r["phases"][2]
        self.assertEqual(inc["baseline"]["cross_contact_frames"], 20)
        self.assertEqual(inc["candidate"]["cross_contact_frames"], 0)
        self.assertEqual(inc["candidate"]["abstain_frames"], 20)
        self.assertIsNone(inc["candidate"]["stable_all_ms"])
        c = r["phases"][3]
        self.assertEqual(c["baseline"]["settled_chord_errors"], 0)
        self.assertEqual(c["candidate"]["settled_chord_errors"], 15)
        self.assertEqual(c["candidate"]["withheld_by_reason"]["overlap"], 20)
        self.assertEqual(r["phases"][4]["candidate"]["retained_change"][0], 0)
        self.assertFalse(r["hardware_acceptance"])
        self.assertFalse(r["auto_apply"])

    def test_no_masking_static_hold_or_winner_take_all(self):
        p, rows = fake()
        gate = Shadow(rows[0], p, None)
        s = rows[21]
        self.assertEqual(gate.step(s, 0)[0][:2], [None, None])
        for t in range(50, 120001, 50):
            self.assertEqual(gate.step(s, t)[0][:2], [0.2, 0.2])
        self.assertEqual(gate.step(rows[81], 120050)[0][:2], [0.2, 0])
        self.assertEqual(gate.step(rows[141], 120100)[0][:2], [0, 0])

    def test_untrained_and_unsupported_are_not_calibrated_reverse(self):
        r = report(material(*fake(unknown=True)))
        self.assertEqual(r["phases"][3]["unsupported_frames"], 1)
        self.assertEqual(r["phases"][3]["candidate"]["settled_chord_errors"], 1)
        a, b = fake("develop", unknown=True)
        with self.assertRaises(ValueError):
            report(material(*fake()), material(a, b))
        p, rows = fake()
        s = Shadow(rows[0], p, {})
        self.assertEqual(s.step(rows[21], 0)[1][0], "untrained")

    def test_sign_reversal_and_instantaneous_impulse_with_filter_tail(self):
        p, rows = fake()
        g = Shadow(rows[0], p, None)
        s = rows[21]
        self.assertIsNone(g.step(s, 0)[0][0])
        s["estimated_axis_counts"][0] = 0.0
        # Filtered command still above threshold at 50/100 ms but raw estimate is back to zero.
        for t in (50, 100):
            self.assertEqual(g.step(s, t)[1][0], "instant_not_supported")
        s["estimated_axis_counts"][0] = 2
        self.assertIsNone(g.step(s, 150)[0][0])
        self.assertEqual(g.step(s, 200)[0][0], 0.2)
        s["estimated_axis_counts"][0] = -2
        s["output"]["command"][0] = -0.2
        self.assertIsNone(g.step(s, 250)[0][0])
        self.assertEqual(g.step(s, 300)[0][0], -0.2)
        s["output"]["span_exceeded"][0] = True
        self.assertEqual(g.step(s, 350)[1][0], "unsupported_or_span")

    def test_bad_frames_invalidate_run_including_tail(self):
        for bad in [
            {"raw": [None] * 7},
            {"raw": [8388607] * 7},
            {"flags": [8] * 7},
            {"session": 3},
            {"sequence": 22},
            {"tare_epoch": 3},
            {"generation": 3},
            {"timestamp_ms": 20001},
        ]:
            p, r = fake()
            r[-2]["wire"].update(bad)
            with self.assertRaises(ValueError):
                material(p, r)
        for bad in [
            {"age_ms": 251},
            {"output": None},
            {"host_received_us": 0},
            {"estimated_axis_counts": [float("nan")] * 7},
        ]:
            p, r = fake()
            r[43].update(bad)
            with self.assertRaises(ValueError):
                material(p, r)
        p, r = fake()
        for cut in (r[:-1], r + [r[-1]], r[:25] + r[26:]):
            with self.assertRaises(ValueError):
                material(p, cut)
        with self.assertRaisesRegex(ValueError, "discontinuity"):
            material(*fake(lost=[21]))
        self.assertEqual(material(*fake(wrap=True))["unscored_tail"], 1)

    def test_development_must_be_separate_and_bound(self):
        dev = material(*fake("develop"))
        test = material(*fake())
        for k in ("session", "sha256"):
            x = deepcopy(dev)
            x[k] = test[k]
            with self.assertRaises(ValueError):
                report(test, x)
        for k, v in (
            ("context", "wrong"),
            ("source", "fixture"),
            ("mount", test["plan"]["mount"]),
            ("split", "test"),
            ("contacts", list("ABCDEFG")),
        ):
            x = deepcopy(dev)
            x["plan"][k] = v
            with self.assertRaises(ValueError):
                report(test, x)
        for k, v in (
            ("origin", "recorded"),
            ("max_gap_ms", 23),
            ("on_counts", [2] * 7),
        ):
            x = deepcopy(dev)
            x["meta"][k] = v
            with self.assertRaises(ValueError):
                report(test, x)

    def test_partial_requires_one_release_and_constant_instruction(self):
        for target in ([0.1, 0], [0, 0], [0.2, 0.3], [0, 0, 0.2]):
            p = demo("test")
            p["phases"][4]["target"] = target + [0] * (7 - len(target))
            with self.assertRaises(ValueError):
                validate_plan(p)
        x = report(material(*fake()))["phases"]
        self.assertEqual(x[4]["candidate"]["released_axis_stable_ms"][1], 0)
        self.assertEqual(x[4]["candidate"]["retained_drop_frames"], 0)
        self.assertEqual(x[6]["candidate"]["released_axis_stable_ms"][0], 0)

    def test_late_recurrence_cannot_be_reported_as_fast_release(self):
        p, r = fake()
        for n in [80, 97, 98]:
            r[n + 1]["output"] = r[76]["output"]
            r[n + 1]["estimated_axis_counts"] = r[76]["estimated_axis_counts"]
        r[90]["output"] = r[10]["output"]
        r[90]["estimated_axis_counts"] = r[10]["estimated_axis_counts"]
        x = report(material(p, r))["phases"][4]
        self.assertEqual(x["baseline"]["off_or_wrong_episodes"], 2)
        self.assertIsNone(x["baseline"]["released_axis_stable_ms"][1])
        self.assertEqual(x["baseline"]["retained_drop_frames"], 1)
        self.assertGreater(x["candidate"]["retained_drop_frames"], 1)


if __name__ == "__main__":
    unittest.main()
