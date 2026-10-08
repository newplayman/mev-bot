use std::fs::File;
use std::io::{self, BufRead, BufReader};
use std::path::PathBuf;

fn main() -> anyhow::Result<()> {
    let arg = std::env::args_os().nth(1);
    let reader: Box<dyn BufRead> = match arg {
        Some(path) => Box::new(BufReader::new(File::open(PathBuf::from(path))?)),
        None => Box::new(BufReader::new(io::stdin().lock())),
    };
    for line in reader.lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let value = feed_sequential_shadow::parse_and_run_line(&line);
        println!("{}", serde_json::to_string(&value)?);
    }
    Ok(())
}
