//! Offline raw ADC diagnostics. No transport, profile, timeouts, or motion interface.
use crate::CliError;
use selfrionette_core::CHANNEL_COUNT;
use selfrionette_core::protocol_v3::{
    ADC_MAX, ADC_MIN, FLAG_FRESH, FLAG_HELD, FLAG_REJECTED, FLAG_SATURATED, FLAG_TIMEOUT, Frame,
    MAX_FRAME_BYTES, Sample, parse_line,
};
use serde::Serialize;
use serde_json::{Value, json};
use std::io::{self, BufRead, Read, Write};

const MAX_FRAMES: usize = 48_000;

#[derive(Default, Serialize)]
struct Channel {
    missing: usize,
    fresh_only: usize,
    held: usize,
    timeout: usize,
    saturated: usize,
    rejected: usize,
    raw_min: Option<i32>,
    raw_max: Option<i32>,
    raw_at_min_rail: usize,
    raw_at_max_rail: usize,
    longest_equal_fresh_frames: usize,
    longest_equal_fresh_ms: u64,
    max_fresh_step: Option<Step>,
    single_frame_returns: usize,
    sign_bit_returns: usize,
    bit16_returns: usize,
    returns_with_other_changes: usize,
    largest_return: Option<Pulse>,
    oriented_pairs: usize,
    positive_polarity_mismatches: usize,
    negative_polarity_mismatches: usize,
    #[serde(skip)]
    previous_oriented: Option<i32>,
    #[serde(skip)]
    previous: Option<i32>,
    #[serde(skip)]
    older: Option<i32>,
    #[serde(skip)]
    run_frames: usize,
    #[serde(skip)]
    run_ms: u64,
}

#[derive(Serialize)]
struct Step {
    sequence: u32,
    interval_ms: u32,
    before: i32,
    after: i32,
    delta: i32,
    xor24: u32,
}

#[derive(Serialize)]
struct Pulse {
    peak_sequence: u32,
    before_and_after: i32,
    peak: i32,
    xor24: u32,
    // One bit per other wire. No evidence across a sequence gap or bad sample.
    other_usable_mask: u8,
    other_changed_mask: u8,
}

fn xor24(a: i32, b: i32) -> u32 {
    ((a ^ b) as u32) & 0xff_ffff
}

fn summarize_return(i: usize, samples: [&Sample; 3], baseline: i32, peak: i32) -> Pulse {
    let mut event = Pulse {
        peak_sequence: samples[1].sequence,
        before_and_after: baseline,
        peak,
        xor24: xor24(baseline, peak),
        other_usable_mask: 0,
        other_changed_mask: 0,
    };
    for j in 0..CHANNEL_COUNT {
        if i != j
            && samples
                .iter()
                .all(|s| s.flags[j] == FLAG_FRESH && s.raw[j].is_some())
        {
            event.other_usable_mask |= 1 << j;
            if samples[0].raw[j] != samples[1].raw[j] || samples[1].raw[j] != samples[2].raw[j] {
                event.other_changed_mask |= 1 << j;
            }
        }
    }
    event
}

impl Channel {
    fn add(
        &mut self,
        sample: &Sample,
        i: usize,
        continuous: bool,
        dt: u32,
        pair: Option<(&Sample, &Sample)>,
    ) {
        let raw = sample.raw[i];
        let flags = sample.flags[i];
        self.held += usize::from(flags & FLAG_HELD != 0);
        self.timeout += usize::from(flags & FLAG_TIMEOUT != 0);
        self.saturated += usize::from(flags & FLAG_SATURATED != 0);
        self.rejected += usize::from(flags & FLAG_REJECTED != 0);
        if let Some(v) = raw {
            self.raw_at_min_rail += usize::from(v == ADC_MIN);
            self.raw_at_max_rail += usize::from(v == ADC_MAX);
            self.raw_min = Some(self.raw_min.map_or(v, |x| x.min(v)));
            self.raw_max = Some(self.raw_max.map_or(v, |x| x.max(v)));
        } else {
            self.missing += 1;
        }
        let fresh = raw.filter(|_| flags == FLAG_FRESH);
        if !continuous || fresh.is_none() {
            self.previous = None;
            self.older = None;
            self.previous_oriented = None;
        }
        let Some(v) = fresh else { return };
        let oriented = sample.oriented[i].filter(|_| sample.tare_valid);
        self.fresh_only += 1;
        if self.previous == Some(v) {
            self.run_frames += 1;
            self.run_ms += u64::from(dt);
        } else {
            self.run_frames = 1;
            self.run_ms = 0;
        }
        self.longest_equal_fresh_frames = self.longest_equal_fresh_frames.max(self.run_frames);
        self.longest_equal_fresh_ms = self.longest_equal_fresh_ms.max(self.run_ms);
        if let Some(before) = self.previous {
            let delta = v - before; // signed 24-bit endpoints fit in i32 even after subtraction
            if let Some((old, new)) = self.previous_oriented.zip(oriented) {
                self.oriented_pairs += 1;
                self.positive_polarity_mismatches += usize::from(new - old != delta);
                self.negative_polarity_mismatches += usize::from(new - old != -delta);
            }
            if let Some((a, b)) = pair.filter(|_| delta != 0 && self.older == Some(v)) {
                let event = summarize_return(i, [a, b, sample], v, before);
                self.single_frame_returns += 1;
                self.sign_bit_returns += usize::from(event.xor24 == 0x80_0000);
                self.bit16_returns += usize::from(event.xor24 == 0x01_0000);
                self.returns_with_other_changes += usize::from(event.other_changed_mask != 0);
                if self
                    .largest_return
                    .as_ref()
                    .is_none_or(|p| delta.abs() > (p.peak - p.before_and_after).abs())
                {
                    self.largest_return = Some(event);
                }
            }
            if self
                .max_fresh_step
                .as_ref()
                .is_none_or(|s| delta.abs() > s.delta.abs())
            {
                self.max_fresh_step = Some(Step {
                    sequence: sample.sequence,
                    interval_ms: dt,
                    before,
                    after: v,
                    delta,
                    xor24: xor24(before, v),
                });
            }
        }
        self.older = self.previous;
        self.previous = Some(v);
        self.previous_oriented = oriented;
    }
}

pub(super) fn replay(mut input: impl BufRead) -> Result<Value, String> {
    let mut last: Option<Sample> = None;
    let mut earlier: Option<Sample> = None;
    let mut channels: [Channel; CHANNEL_COUNT] = Default::default();
    let (mut frames, mut gaps, mut max_dt, mut all_fresh, mut oriented) =
        (0, 0_u64, None::<u32>, 0, 0);
    let mut line = String::new();
    loop {
        line.clear();
        let n = Read::by_ref(&mut input)
            .take((MAX_FRAME_BYTES + 2) as u64)
            .read_line(&mut line)
            .map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        if frames >= MAX_FRAMES || !line.ends_with('\n') {
            return Err("overlong, incomplete or too many sample3 records".into());
        }
        let body = line.strip_suffix("\r\n").unwrap_or(&line[..n - 1]);
        if body.contains('\r') {
            return Err("unexpected CR".into());
        }
        let Frame::Sample(sample) =
            parse_line(body).map_err(|e| format!("frame {}: {e}", frames + 1))?
        else {
            return Err(format!("frame {} is not sample3", frames + 1));
        };
        let (continuous, dt) = if let Some(p) = &last {
            let delta = sample.sequence.wrapping_sub(p.sequence);
            let dt = sample.device_ms.wrapping_sub(p.device_ms);
            if sample.session != p.session
                || sample.generation != p.generation
                || sample.tare_valid != p.tare_valid
                || sample.tare_epoch != p.tare_epoch
                || !(1..1_u32 << 31).contains(&delta)
                || !(1..1_u32 << 31).contains(&dt)
            {
                return Err(format!(
                    "context changed or non-monotonic at frame {}",
                    frames + 1
                ));
            }
            gaps += u64::from(delta - 1);
            max_dt = Some(max_dt.map_or(dt, |old| old.max(dt)));
            (delta == 1, dt)
        } else {
            (false, 0)
        };
        frames += 1;
        for (i, c) in channels.iter_mut().enumerate() {
            c.add(
                &sample,
                i,
                continuous,
                dt,
                earlier.as_ref().zip(last.as_ref()),
            );
        }
        if sample.flags.iter().all(|&f| f == FLAG_FRESH) && sample.raw.iter().all(Option::is_some) {
            all_fresh += 1;
            oriented +=
                usize::from(sample.tare_valid && sample.oriented.iter().all(Option::is_some));
        }
        earlier = last.replace(sample);
    }
    let last = last.ok_or("empty sample3 log")?;
    Ok(json!({
        "schema":"srn-quality/v1", "hardware_acceptance":false, "auto_apply":false,
        "session":last.session, "generation":last.generation,"tare_epoch":last.tare_epoch,
        "tare_valid":last.tare_valid,"frames":frames, "sequence_gaps":gaps,
        "max_device_interval_ms":max_dt, "all_fresh_raw":all_fresh,
        "all_fresh_oriented":oriented, "wire":channels
    }))
}

pub fn run(args: &[String]) -> Result<(), CliError> {
    if !args.is_empty() {
        return Err(CliError::Usage(
            "quality-replay takes only sample3 lines on stdin".into(),
        ));
    }
    let report = replay(io::stdin().lock()).map_err(CliError::Failure)?;
    writeln!(io::stdout().lock(), "{report}").map_err(|e| CliError::Failure(e.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample(n: u32, t: u32, raw: &str, f: u8) -> String {
        format!("sample3,7,{n},{t},0,1,0,{raw},2,3,4,5,6,7,?,?,?,?,?,?,?,{f},1,1,1,1,1,1\r\n")
    }
    #[test]
    fn separates_equal_fresh_counts_missing_held_and_returning_impulses() {
        let data = sample(1, 0, "?", 2)
            + &sample(2, 50, "2", 1)
            + &sample(3, 100, "65538", 1)
            + &sample(4, 150, "2", 1)
            + &sample(5, 200, "2", 10)
            + &sample(6, 250, "2", 1)
            + &sample(7, 300, "-8388608", 5)
            + &sample(8, 350, "2", 17);
        let report = replay(data.as_bytes()).unwrap();
        let c = &report["wire"][0];
        assert_eq!(report["all_fresh_raw"], 4);
        assert_eq!(report["all_fresh_oriented"], 0);
        assert_eq!(c["single_frame_returns"], 1);
        assert_eq!(c["bit16_returns"], 1);
        assert_eq!(c["sign_bit_returns"], 0);
        assert_eq!(c["largest_return"]["other_changed_mask"], 0);
        assert_eq!(c["largest_return"]["other_usable_mask"], 126);
        assert_eq!(c["oriented_pairs"], 0);
        assert_eq!(c["raw_at_min_rail"], 1);
        assert_eq!(c["max_fresh_step"]["delta"], 65536);
        assert_eq!(c["longest_equal_fresh_frames"], 1);
        assert_eq!(c["missing"], 1);
        assert_eq!(c["timeout"], 2);
        assert_eq!(c["held"], 1);
        assert_eq!(c["saturated"], 1);
        assert_eq!(c["rejected"], 1);
        assert_eq!(c["raw_min"], -8388608);
        assert_eq!(report["wire"][6]["longest_equal_fresh_ms"], 350);
        assert_eq!(report["hardware_acceptance"], false);
    }
    #[test]
    fn distinguish_bit_flip_from_equal_size_carry_and_separate_neighbour_coverage() {
        let a = sample(1, 10, "65535", 1);
        let b = sample(2, 20, "131071", 1)
            .replace(",2,3,4,5,6,7,", ",9,3,4,5,6,7,")
            .replace("?,1,1,1,1,1,1,1", "?,1,1,8,1,1,1,1");
        let data = a
            + &b
            + &sample(3, 30, "65535", 1)
            + &sample(4, 40, "65536", 1)
            + &sample(5, 50, "131072", 1)
            + &sample(6, 60, "65536", 1);
        let report = replay(data.as_bytes()).unwrap();
        let c = &report["wire"][0];
        assert_eq!(c["single_frame_returns"], 2);
        assert_eq!(c["bit16_returns"], 1);
        assert_eq!(c["returns_with_other_changes"], 1);
        assert_eq!(c["largest_return"]["peak_sequence"], 2);
        assert_eq!(c["largest_return"]["other_usable_mask"], 122);
        assert_eq!(c["largest_return"]["other_changed_mask"], 2);
    }
    #[test]
    fn orientation_is_a_delta_test_not_a_guess_at_polarity_or_zero() {
        let make = |n: u32, r: i32, o: &str| {
            format!("sample3,7,{n},{n},1,1,1,{r},2,3,4,5,6,7,{o},2,3,4,5,6,7,1,1,1,1,1,1,1\n")
        };
        let data = make(1, 5, "-4")
            + &make(2, 9, "-8")
            + &make(3, 8, "?")
            + &make(4, 2, "1")
            + &make(5, 9, "6");
        let out = replay(data.as_bytes()).unwrap();
        let c = &out["wire"][0];
        assert_eq!(c["oriented_pairs"], 2);
        assert_eq!(c["positive_polarity_mismatches"], 2);
        assert_eq!(c["negative_polarity_mismatches"], 1);
        assert_eq!(out["wire"][1]["oriented_pairs"], 4);
    }
    #[test]
    fn wrap_ok_but_do_not_compare_across_sequence_gaps() {
        let data = sample(5, u32::MAX - 5, "-10", 1) + &sample(7, 3, "100", 1);
        let report = replay(data.as_bytes()).unwrap();
        assert_eq!(report["sequence_gaps"], 1);
        assert_eq!(report["max_device_interval_ms"], 9);
        assert_eq!(report["wire"][0]["max_fresh_step"], Value::Null);
    }
    #[test]
    fn no_result_for_truncation_mixed_context_or_reverse_clock() {
        let a = sample(1, 3, "12", 1);
        let b = sample(2, 6, "12", 1);
        for s in [
            String::new(),
            a.trim_end().to_owned(),
            a.clone() + &a,
            a.clone() + &b.replace("sample3,7,", "sample3,6,"),
            a.clone() + &sample(2, 2, "10", 1),
            a.clone() + &"x".repeat(2000) + "\n",
            a + "hello\n",
        ] {
            assert!(replay(s.as_bytes()).is_err());
        }
        assert!(matches!(run(&["--port".into()]), Err(CliError::Usage(_))));
    }
}
