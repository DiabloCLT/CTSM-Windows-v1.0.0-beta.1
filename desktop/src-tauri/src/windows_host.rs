use std::{
    ffi::OsStr,
    fs,
    io::{self, BufRead, BufReader, Read, Write},
    os::windows::{ffi::OsStrExt, fs::MetadataExt},
    path::Path,
    process::{ChildStdin, ChildStdout},
    sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender},
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Storage::FileSystem::{MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH},
    UI::{
        Shell::ShellExecuteW,
        WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, SW_SHOWNORMAL},
    },
};

use super::MAX_RESPONSE;

type WriteJob = (Vec<u8>, SyncSender<io::Result<()>>);

pub struct Pipes {
    input: SyncSender<WriteJob>,
    output: Receiver<io::Result<serde_json::Value>>,
}

impl Pipes {
    pub fn new(mut input: ChildStdin, output: ChildStdout) -> Self {
        let (writer, jobs) = mpsc::sync_channel::<WriteJob>(1);
        std::thread::spawn(move || {
            while let Ok((payload, done)) = jobs.recv() {
                if done.send(input.write_all(&payload)).is_err() {
                    break;
                }
            }
        });
        let (frames, reader) = mpsc::sync_channel(1);
        std::thread::spawn(move || {
            let mut output = BufReader::new(output);
            loop {
                let mut frame = Vec::new();
                let result = (&mut output)
                    .take((MAX_RESPONSE + 1) as u64)
                    .read_until(b'\n', &mut frame)
                    .and_then(|_| {
                        if frame.len() > MAX_RESPONSE {
                            return Err(io::ErrorKind::InvalidData.into());
                        }
                        if !frame.ends_with(b"\n") {
                            return Err(io::ErrorKind::UnexpectedEof.into());
                        }
                        serde_json::from_slice(&frame).map_err(io::Error::other)
                    });
                let failed = result.is_err();
                if frames.send(result).is_err() || failed {
                    break;
                }
            }
        });
        Self {
            input: writer,
            output: reader,
        }
    }

    pub fn write(&self, payload: &[u8]) -> io::Result<()> {
        let (done, result) = mpsc::sync_channel(1);
        self.input
            .try_send((payload.to_vec(), done))
            .map_err(|_| io::ErrorKind::BrokenPipe)?;
        receive(&result, Some(Instant::now() + Duration::from_secs(5)))
    }

    pub fn read(&self, deadline: Option<Instant>) -> io::Result<serde_json::Value> {
        receive(&self.output, deadline)
    }
}

fn receive<T>(receiver: &Receiver<io::Result<T>>, deadline: Option<Instant>) -> io::Result<T> {
    match deadline {
        Some(end) => receiver
            .recv_timeout(end.saturating_duration_since(Instant::now()))
            .map_err(|err| match err {
                RecvTimeoutError::Timeout => io::ErrorKind::TimedOut,
                RecvTimeoutError::Disconnected => io::ErrorKind::BrokenPipe,
            })?,
        None => receiver.recv().map_err(|_| io::ErrorKind::BrokenPipe)?,
    }
}

fn wide(value: &OsStr) -> Vec<u16> {
    value.encode_wide().chain(std::iter::once(0)).collect()
}

pub fn commit(file: &Path, destination: &Path, replace: bool) -> io::Result<()> {
    let source = wide(file.as_os_str());
    let target = wide(destination.as_os_str());
    let flags = MOVEFILE_WRITE_THROUGH
        | if replace {
            MOVEFILE_REPLACE_EXISTING
        } else {
            0
        };
    if unsafe { MoveFileExW(source.as_ptr(), target.as_ptr(), flags) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub fn open_link(url: &str) -> io::Result<()> {
    let url = wide(OsStr::new(url));
    let result = unsafe {
        ShellExecuteW(
            std::ptr::null_mut(),
            std::ptr::null(),
            url.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            SW_SHOWNORMAL,
        )
    };
    if result as isize <= 32 {
        return Err(io::Error::other(
            "Não foi possível abrir o link no navegador.",
        ));
    }
    Ok(())
}

pub fn show_error(message: &str) {
    let message = wide(OsStr::new(message));
    let title = wide(OsStr::new("CT Server Manager"));
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            message.as_ptr(),
            title.as_ptr(),
            MB_ICONERROR,
        )
    };
}

pub fn remember(base: &Path, root: &Path) -> io::Result<()> {
    let data = base.join("data");
    prepare_directory(&data)?;
    let stored = root.strip_prefix(base).unwrap_or(root);
    let text = serde_json::to_string(stored).map_err(io::Error::other)?;
    super::write_export(&data.join("selected-server.json"), &text, true)
}

pub fn prepare_directory(path: &Path) -> io::Result<()> {
    match fs::create_dir(path) {
        Ok(()) => Ok(()),
        Err(err) if err.kind() == io::ErrorKind::AlreadyExists => {
            let attrs = fs::symlink_metadata(path)?;
            if attrs.is_dir() && attrs.file_attributes() & 0x400 == 0 {
                Ok(())
            } else {
                Err(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "Diretório de dados portátil inválido.",
                ))
            }
        }
        Err(err) => Err(err),
    }
}
