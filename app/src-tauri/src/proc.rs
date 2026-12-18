//! Lancer et arrêter des processus sans fenêtre de console ni orphelins.

use std::io::{BufRead, BufReader, Read};
use std::process::{Command, Stdio};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Pas de fenêtre de console sous Windows.
pub fn quiet(mut cmd: Command) -> Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd
}

/// Sous Linux, le processus et ses enfants (p2pd, averagers) partagent un groupe
/// qu'on peut tuer d'un coup : sinon un kill laisse p2pd orphelin.
pub fn own_group(cmd: &mut Command) {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
}

pub fn kill_tree(pid: u32) {
    #[cfg(unix)]
    unsafe {
        libc::kill(-(pid as i32), libc::SIGKILL);
    }
    #[cfg(windows)]
    {
        let _ = quiet(Command::new("taskkill")).args(["/PID", &pid.to_string(), "/T", "/F"]).output();
    }
}

/// Lance une commande et passe chaque ligne de sortie (stdout et stderr) à `on_line`.
/// uv écrit sa progression sur stderr, parfois avec des retours chariot.
pub fn run_streaming(mut cmd: Command, mut on_line: impl FnMut(&str)) -> Result<(), String> {
    let program = format!("{:?}", cmd.get_program());
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped()).stdin(Stdio::null());
    let mut child = quiet(cmd).spawn().map_err(|e| format!("{program} introuvable : {e}"))?;
    let stdout = child.stdout.take().unwrap();
    let stderr = child.stderr.take().unwrap();
    let (tx, rx) = std::sync::mpsc::channel::<String>();
    let tx2 = tx.clone();
    let t1 = std::thread::spawn(move || pump(stdout, tx));
    let t2 = std::thread::spawn(move || pump(stderr, tx2));
    let mut tail = Vec::new();
    for line in rx {
        on_line(&line);
        tail.push(line);
        if tail.len() > 12 {
            tail.remove(0);
        }
    }
    let _ = (t1.join(), t2.join());
    let status = child.wait().map_err(|e| e.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("{program} a échoué ({status})\n{}", tail.join("\n")))
    }
}

fn pump(stream: impl Read, tx: std::sync::mpsc::Sender<String>) {
    let mut reader = BufReader::new(stream);
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match reader.read_until(b'\n', &mut buf) {
            Ok(0) | Err(_) => break,
            Ok(_) => {
                let text = decode(&buf);
                for part in text.split('\r') {
                    let part = part.trim();
                    if !part.is_empty() && tx.send(part.to_string()).is_err() {
                        return;
                    }
                }
            }
        }
    }
}

/// wsl.exe répond en UTF-16LE, le reste en UTF-8.
pub fn decode(bytes: &[u8]) -> String {
    let looks_utf16 = bytes.len() >= 2 && bytes.iter().skip(1).step_by(2).filter(|b| **b == 0).count() * 2 >= bytes.len() / 2;
    if looks_utf16 {
        let units: Vec<u16> = bytes.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
        String::from_utf16_lossy(&units).replace('\u{feff}', "")
    } else {
        String::from_utf8_lossy(bytes).into_owned()
    }
}

#[cfg(test)]
mod tests {
    use super::decode;

    #[test]
    fn decodes_wsl_utf16() {
        let bytes: Vec<u8> = "SparksLyse\r\n".encode_utf16().flat_map(|u| u.to_le_bytes()).collect();
        assert_eq!(decode(&bytes), "SparksLyse\r\n");
        assert_eq!(decode("Prêt".as_bytes()), "Prêt");
    }
}
