//! Opt-in, finite acquisition of Protocol 3 counts. No tare, mapping or control.
use crate::CliError;
use selfrionette_core::DeviceId;
use selfrionette_serial::{
    LineTransport, SerialPortTransport,
    app::{Command, LiveSample, LiveService},
};
use std::{
    fs::{self, File},
    io::{self, BufWriter, Write},
    path::Path,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, Instant},
};

fn frame(w: &mut impl Write, s: &LiveSample, tared: bool) -> io::Result<()> {
    write!(
        w,
        "sample3,{},{},{},{},{},{}",
        s.session,
        s.sequence,
        s.timestamp_ms,
        s.tare_epoch,
        s.generation,
        u8::from(tared)
    )?;
    for v in s.raw.into_iter().chain(s.oriented) {
        match v {
            Some(count) => write!(w, ",{count}")?,
            None => write!(w, ",?")?,
        }
    }
    for flag in s.flags {
        write!(w, ",{flag}")?;
    }
    writeln!(w)
}

fn record(
    transport: Box<dyn LineTransport + Send>,
    id: DeviceId,
    frames: usize,
    out: &Path,
    interrupted: &AtomicBool,
    raw: &mut impl Write,
    times: &mut impl Write,
) -> Result<serde_json::Value, CliError> {
    let mut service = LiveService::with_safe_metadata_probe(transport);
    let mut execute = |command| {
        service
            .execute(command, out)
            .map_err(|e| CliError::Failure(e.to_string()))
    };
    let result = (|| {
        let info = execute(Command::Connect)?
            .view
            .info
            .ok_or_else(|| CliError::Failure("missing Protocol 3 identity".into()))?;
        if info.device_id != id.to_string() {
            return Err(CliError::Failure(
                "device identity mismatch; not starting stream".into(),
            ));
        }
        if interrupted.load(Ordering::SeqCst) {
            return Err(CliError::Interrupted);
        }
        // Connect may have observed another session's still-valid tare.
        let info = execute(Command::StreamStart)?
            .view
            .info
            .ok_or_else(|| CliError::Failure("missing stream context".into()))?;
        let mut remaining = frames;
        let mut last = Instant::now();
        writeln!(times, "sequence,host_received_us,relative_backlog_ms").map_err(write_error)?;
        while remaining > 0 {
            if interrupted.load(Ordering::SeqCst) {
                return Err(CliError::Interrupted);
            }
            let reply = execute(Command::StreamTick)?;
            for event in reply.sample_events.into_iter().take(remaining) {
                let s = event.sample;
                frame(raw, &s, info.tare_valid).map_err(write_error)?;
                writeln!(
                    times,
                    "{},{},{}",
                    s.sequence, event.host_received_us, event.relative_backlog_ms
                )
                .map_err(write_error)?;
                remaining -= 1;
                last = Instant::now();
            }
            if last.elapsed() > Duration::from_secs(3) {
                return Err(CliError::Failure("no sample3 for three seconds".into()));
            }
        }
        raw.flush()
            .and_then(|_| times.flush())
            .map_err(write_error)?;
        Ok(
            serde_json::json!({"schema":"srn-quality-log/v1","device":info,"frames":frames,
               "encoding":"decoded_sample3","hardware_acceptance":false,"auto_apply":false}),
        )
    })();
    let cleanup = execute(Command::Disconnect);
    let result = result?;
    cleanup?;
    Ok(result)
}

fn write_error(e: io::Error) -> CliError {
    CliError::Failure(format!("quality-log storage: {e}"))
}

pub fn run(args: &[String]) -> Result<(), CliError> {
    let usage = || {
        CliError::Usage("quality-log requires --port PORT --id DEVICE --frames 1..48000 --out NEW_ABSOLUTE_DIR --yes-open".into())
    };
    let [p, port, i, id, n, count, o, dir, confirm] = args else {
        return Err(usage());
    };
    let out = Path::new(dir);
    if p != "--port"
        || port.trim().is_empty()
        || port.starts_with('-')
        || i != "--id"
        || n != "--frames"
        || o != "--out"
        || confirm != "--yes-open"
        || !out.is_absolute()
    {
        return Err(usage());
    }
    let id = id.parse::<DeviceId>().map_err(|_| usage())?;
    let count = count.parse::<usize>().map_err(|_| usage())?;
    if !(1..=48_000).contains(&count) {
        return Err(usage());
    }
    let interrupted = Arc::new(AtomicBool::new(false));
    let flag = interrupted.clone();
    ctrlc::set_handler(move || flag.store(true, Ordering::SeqCst))
        .map_err(|e| CliError::Failure(e.to_string()))?;
    fs::create_dir(out).map_err(write_error)?;
    let mut raw = BufWriter::new(File::create_new(out.join("samples.txt")).map_err(write_error)?);
    let mut times = BufWriter::new(File::create_new(out.join("arrival.csv")).map_err(write_error)?);
    let transport =
        SerialPortTransport::open_with_dtr(port).map_err(|e| CliError::Failure(e.to_string()))?;
    let header = record(
        Box::new(transport),
        id,
        count,
        out,
        &interrupted,
        &mut raw,
        &mut times,
    )?;
    let mut f = File::create_new(out.join("complete.json")).map_err(write_error)?;
    writeln!(f, "{header}")
        .and_then(|_| f.flush())
        .map_err(write_error)
}

#[cfg(test)]
mod tests {
    use super::*;
    use selfrionette_serial::TransportError;
    use std::{collections::VecDeque, sync::Mutex};
    const ID: &str = "srn-11111111111111111111111111111111";
    #[derive(Default)]
    struct Fake {
        replies: VecDeque<String>,
        sent: Arc<Mutex<Vec<String>>>,
        prior_tare: bool,
    }
    impl LineTransport for Fake {
        fn discard_input(&mut self) -> Result<(), TransportError> {
            self.replies.clear();
            Ok(())
        }
        fn write_line(&mut self, line: &str) -> Result<(), TransportError> {
            let fields: Vec<_> = line.trim().split(',').collect();
            self.sent.lock().unwrap().push(line.to_owned());
            match fields[0] {
                "?3"=>self.replies.push_back(format!("info3,{},0.2.0-preview.1,9994bbbc927bcd87ff33a312df6167c72da07a6b,sparkfun_promicro16,atmega32u4,16000000,{ID},1,1,127,0,7,{}",fields[1],u8::from(self.prior_tare))),
                "stream3"=>{
                    self.replies.push_back(format!("ok3,{},stream,{}",fields[1],fields[2]));
                    if fields[3]=="1" {
                        for n in 1..=3{
                            self.replies.push_back(format!("sample3,{},{n},{},7,1,0,-12,2,?,4,5,6,8388607,?,?,?,?,?,?,?,1,8,2,1,1,1,5",fields[2],n*20));
                        }
                    }
                }
                _=>panic!("unexpected management command {line}")
            }
            Ok(())
        }
        fn read_line(&mut self, _: Duration) -> Result<String, TransportError> {
            self.replies.pop_front().ok_or(TransportError::Timeout)
        }
    }
    #[test]
    fn no_profile_no_tare_log_preserves_missing_and_bad_channels_and_stops() {
        let fake = Fake::default();
        let sent = fake.sent.clone();
        let (mut raw, mut times) = (vec![], vec![]);
        let receipt = record(
            Box::new(fake),
            ID.parse().unwrap(),
            2,
            &std::env::temp_dir(),
            &AtomicBool::new(false),
            &mut raw,
            &mut times,
        )
        .unwrap();
        assert_eq!(receipt["frames"], 2);
        assert_eq!(receipt["device"]["tare_valid"], false);
        assert_eq!(String::from_utf8(times).unwrap().lines().count(), 3);
        let diagnosis = crate::quality_replay::replay(raw.as_slice()).unwrap();
        assert_eq!(diagnosis["frames"], 2);
        assert_eq!(diagnosis["wire"][0]["raw_min"], -12);
        assert_eq!(diagnosis["wire"][1]["held"], 2);
        assert_eq!(diagnosis["wire"][2]["missing"], 2);
        assert_eq!(diagnosis["wire"][6]["saturated"], 2);
        let writes = sent.lock().unwrap();
        assert_eq!(writes.len(), 3);
        assert!(
            writes[0].starts_with("?3,")
                && writes[1].ends_with(",1\n")
                && writes[2].ends_with(",0\n")
        );
    }
    #[test]
    fn reconnect_records_post_start_tare_state_without_issuing_tare() {
        let fake = Fake {
            prior_tare: true,
            ..Fake::default()
        };
        let sent = fake.sent.clone();
        let mut raw = vec![];
        let receipt = record(
            Box::new(fake),
            ID.parse().unwrap(),
            2,
            &std::env::temp_dir(),
            &AtomicBool::new(false),
            &mut raw,
            &mut vec![],
        )
        .unwrap();
        let replay = crate::quality_replay::replay(raw.as_slice()).unwrap();
        assert_eq!(receipt["device"]["tare_valid"], false);
        assert_eq!(replay["tare_valid"], false);
        assert_eq!(replay["tare_epoch"], 7);
        assert_eq!(sent.lock().unwrap().len(), 3);
    }

    #[test]
    fn wrong_identity_never_starts_and_incomplete_arguments_never_open() {
        let fake = Fake::default();
        let sent = fake.sent.clone();
        let result = record(
            Box::new(fake),
            "srn-22222222222222222222222222222222".parse().unwrap(),
            2,
            &std::env::temp_dir(),
            &AtomicBool::new(false),
            &mut vec![],
            &mut vec![],
        );
        assert!(matches!(result, Err(CliError::Failure(_))));
        assert_eq!(sent.lock().unwrap().len(), 1);
        assert!(matches!(run(&[]), Err(CliError::Usage(_))));
        let mut args = vec![
            "--port",
            "example-only",
            "--id",
            ID,
            "--frames",
            "1",
            "--out",
            "unused",
            "--no",
        ]
        .into_iter()
        .map(str::to_owned)
        .collect::<Vec<_>>();
        args[7] = std::env::temp_dir().display().to_string();
        assert!(matches!(run(&args), Err(CliError::Usage(_))));
        args[8] = "--yes-open".into();
        args[5] = "48001".into();
        assert!(matches!(run(&args), Err(CliError::Usage(_))));
    }
}
