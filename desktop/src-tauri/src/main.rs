#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use serde_json::Value;
use std::{
    env, fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex, RwLock,
    },
    time::{Duration, Instant},
};
#[cfg(unix)]
use std::{os::fd::{AsRawFd, RawFd}, os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
          process::{ChildStdin, ChildStdout}};
#[cfg(windows)]
use std::os::windows::{fs::{MetadataExt, OpenOptionsExt}, process::CommandExt};

#[cfg(windows)]
mod windows_host;

use tauri::State;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

#[cfg(unix)]
use fs::canonicalize;
#[cfg(windows)]
use dunce::canonicalize;

struct Config {
    repo: PathBuf,
    python: PathBuf,
    root: Mutex<PathBuf>,
}

impl Config {
    fn command(&self) -> Result<Command, String> {
        let root = self.root.lock().map_err(error)?;
        if !root.is_dir() || (cfg!(windows) && !root.join("server.jar").is_file()) {
            return Err("Selecione a pasta do servidor Minecraft.".into());
        }
        let mut command = Command::new(&self.python);
        #[cfg(unix)]
        command.current_dir(&self.repo)
            .args(["-I", "-u", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from ctsm.bridge_boot import main; sys.exit(main())"])
            .arg(&self.repo)
            .arg(&*root);
        #[cfg(windows)]
        command.current_dir(self.repo.join("backend"))
            .args(["-I", "-X", "utf8", "-u", "-m", "ctsm.bridge_boot"])
            .arg(&*root)
            .creation_flags(0x08000000);
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());
        Ok(command)
    }
}

#[cfg(unix)]
fn bridge_log(message: &str) {
    static LOG_GATE: Mutex<()> = Mutex::new(());
    eprintln!("{message}");
    if cfg!(test) {
        return;
    }
    let _guard = LOG_GATE.lock().ok();
    let Some(base) = env::var_os("XDG_STATE_HOME")
        .map(PathBuf::from)
        .or_else(|| env::var_os("HOME").map(|home| PathBuf::from(home).join(".local/state")))
    else {
        return;
    };
    let directory = base.join("ct-server-manager");
    let _ = fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&directory);
    let Ok(metadata) = fs::symlink_metadata(&directory) else {
        return;
    };
    if !metadata.is_dir()
        || metadata.mode() & 0o077 != 0
        || metadata.uid() != unsafe { libc::geteuid() }
    {
        return;
    }
    let Ok(mut log) = fs::OpenOptions::new()
        .write(true)
        .append(true)
        .create(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(directory.join("bridge-host.log"))
    else {
        return;
    };
    let Ok(metadata) = log.metadata() else { return };
    if !metadata.is_file()
        || metadata.mode() & 0o077 != 0
        || metadata.nlink() != 1
        || metadata.uid() != unsafe { libc::geteuid() }
    {
        return;
    }
    if metadata.len() >= 128_000 && log.set_len(0).is_err() {
        return;
    }
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let _ = writeln!(log, "{timestamp} {message}");
}

#[cfg(windows)]
fn bridge_log(message: &str) {
    eprintln!("{message}");
}

const MAX_REQUEST: usize = 4_000_000;
const MAX_RESPONSE: usize = 32_000_000;

#[cfg(unix)]
fn nonblocking(fd: RawFd) -> io::Result<()> {
    // The original flags remain in place on both pipe ends.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 || unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(unix)]
fn wait_pipe(fd: RawFd, events: i16, deadline: Option<Instant>) -> io::Result<()> {
    let mut pipe = libc::pollfd {
        fd,
        events,
        revents: 0,
    };
    loop {
        let milliseconds = match deadline {
            Some(limit) => {
                let remaining = limit.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    return Err(io::ErrorKind::TimedOut.into());
                }
                remaining.as_millis().clamp(1, i32::MAX as u128) as i32
            }
            None => -1,
        };
        match unsafe { libc::poll(&mut pipe, 1, milliseconds) } {
            0 => return Err(io::ErrorKind::TimedOut.into()),
            ready if ready > 0 => return Ok(()),
            _ => {
                let err = io::Error::last_os_error();
                if err.kind() != io::ErrorKind::Interrupted {
                    return Err(err);
                }
            }
        }
    }
}

struct Worker {
    child: Child,
    #[cfg(unix)]
    input: ChildStdin,
    #[cfg(unix)]
    output: ChildStdout,
    #[cfg(windows)]
    pipes: windows_host::Pipes,
}

impl Worker {
    fn start(config: &Config, mode: &str) -> Result<Self, String> {
        let mut worker = Self::spawn(&mut config.command()?.arg(mode)).map_err(error)?;
        let greeting = worker.read_frame(Some(Instant::now() + Duration::from_secs(5)))
            .map_err(|err| {
                bridge_log(&format!("bridge mode={mode} phase=handshake kind={:?}", err.kind()));
                "A ponte Python encerrou durante a inicialização. Consulte bridge-poller.log ou bridge-actions.log.".to_owned()
            })?;
        if greeting["ready"]["protocol"] != 1
            || greeting["ready"]["version"] != env!("CARGO_PKG_VERSION")
        {
            return Err(if greeting.get("boot_error").is_some() {
                "Falha ao carregar a ponte Python. Consulte os logs da ponte no diretório de estado."
            } else {
                "A ponte Python e o aplicativo têm versões incompatíveis. Use os arquivos da mesma distribuição."
            }.into());
        }
        Ok(worker)
    }

    #[cfg(unix)]
    fn spawn(command: &mut Command) -> io::Result<Self> {
        let mut child = command.spawn()?;
        let mut parts = || {
            let input = child.stdin.take().ok_or(io::ErrorKind::BrokenPipe)?;
            let output = child.stdout.take().ok_or(io::ErrorKind::BrokenPipe)?;
            nonblocking(input.as_raw_fd())?;
            nonblocking(output.as_raw_fd())?;
            Ok((input, output))
        };
        match parts() {
            Ok((input, output)) => Ok(Self {
                child,
                input,
                output,
            }),
            Err(err) => {
                let _ = child.kill();
                let _ = child.wait();
                Err(err)
            }
        }
    }

    #[cfg(unix)]
    fn call(&mut self, mut payload: &[u8], timeout: Option<Duration>) -> io::Result<Value> {
        let until = Instant::now() + Duration::from_secs(5);
        while !payload.is_empty() {
            wait_pipe(self.input.as_raw_fd(), libc::POLLOUT, Some(until))?;
            match self.input.write(payload) {
                Ok(0) => return Err(io::ErrorKind::BrokenPipe.into()),
                Ok(written) => payload = &payload[written..],
                Err(err)
                    if matches!(
                        err.kind(),
                        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                    ) =>
                {
                    ()
                }
                Err(err) => return Err(err),
            }
        }
        self.read_frame(timeout.map(|duration| Instant::now() + duration))
    }

    #[cfg(unix)]
    fn read_frame(&mut self, deadline: Option<Instant>) -> io::Result<Value> {
        let mut result = Vec::new();
        let mut buffer = [0; 8192];
        loop {
            wait_pipe(self.output.as_raw_fd(), libc::POLLIN, deadline)?;
            match self.output.read(&mut buffer) {
                Ok(0) => return Err(io::ErrorKind::UnexpectedEof.into()),
                Ok(count) => {
                    result.extend_from_slice(&buffer[..count]);
                    if result.len() > MAX_RESPONSE {
                        return Err(io::ErrorKind::InvalidData.into());
                    }
                    if result.ends_with(b"\n") {
                        return serde_json::from_slice(&result).map_err(io::Error::other);
                    }
                }
                Err(err)
                    if matches!(
                        err.kind(),
                        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                    ) =>
                {
                    ()
                }
                Err(err) => return Err(err),
            }
        }
    }

    #[cfg(windows)]
    fn spawn(command: &mut Command) -> io::Result<Self> {
        let mut child = command.spawn()?;
        if let (Some(input), Some(output)) = (child.stdin.take(), child.stdout.take()) {
            return Ok(Self { child, pipes: windows_host::Pipes::new(input, output) });
        }
        let _ = child.kill();
        let _ = child.wait();
        Err(io::ErrorKind::BrokenPipe.into())
    }

    #[cfg(windows)]
    fn call(&mut self, payload: &[u8], timeout: Option<Duration>) -> io::Result<Value> {
        self.pipes.write(payload)?;
        self.read_frame(timeout.map(|duration| Instant::now() + duration))
    }

    #[cfg(windows)]
    fn read_frame(&mut self, deadline: Option<Instant>) -> io::Result<Value> {
        self.pipes.read(deadline)
    }

}

impl Drop for Worker {
    fn drop(&mut self) {
        // This child is a UI bridge worker. Java and the supervisor have separate lifetimes.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct Bridge {
    selection: RwLock<()>,
    config: Config,
    poller: Mutex<Option<Worker>>,
    queries: Mutex<Option<Worker>>,
    changes: Mutex<Option<Worker>>,
    imports: Mutex<ImportGrants>,
}

#[derive(Default)]
struct ImportGrants {
    world: Option<PathBuf>,
    datapack: Option<PathBuf>,
}

fn consume_import(grant: &mut Option<PathBuf>, path: &Path) -> Result<PathBuf, String> {
    if grant.as_deref() != Some(path) {
        return Err("Selecione a origem no diálogo.".into());
    }
    grant
        .take()
        .ok_or_else(|| "Selecione a origem no diálogo.".into())
}

#[tauri::command]
async fn pick_import(
    window: tauri::WebviewWindow,
    state: State<'_, Arc<Bridge>>,
    kind: String,
) -> Result<Option<String>, String> {
    let bridge = Arc::clone(state.inner());
    tauri::async_runtime::spawn_blocking(move || {
        let _selection = bridge.selection.read().map_err(error)?;
        let dialog = window.dialog().file().set_parent(&window);
        let path = match kind.as_str() {
            "world_folder" => dialog.blocking_pick_folder(),
            "world_zip" => dialog
                .add_filter("Mundo ZIP", &["zip"])
                .blocking_pick_file(),
            "datapack" => dialog
                .add_filter("Datapack ZIP", &["zip"])
                .blocking_pick_file(),
            _ => return Err("Tipo de importação inválido.".into()),
        };
        let path = path
            .map(|path| canonicalize(path.into_path().map_err(error)?).map_err(error))
            .transpose()?;
        let display = path
            .as_ref()
            .map(|path| path.to_str().map(str::to_owned).ok_or("Caminho inválido."))
            .transpose()?;
        let mut imports = bridge.imports.lock().map_err(error)?;
        if kind == "datapack" {
            imports.datapack = path;
        } else {
            imports.world = path;
        }
        Ok(display)
    })
    .await
    .map_err(error)?
}

fn error(err: impl std::fmt::Display) -> String {
    err.to_string()
}

fn result(response: Value) -> Result<Value, String> {
    if let Some(message) = response.get("error").and_then(Value::as_str) {
        return Err(message.to_owned());
    }
    response
        .get("result")
        .cloned()
        .ok_or_else(|| "Resposta Python inválida.".into())
}

fn allowed_action(action: &str) -> bool {
    matches!(
        action,
        "poll"
            | "start"
            | "stop"
            | "restart"
            | "start_agent"
            | "stop_agent"
            | "command"
            | "inspect_player"
            | "players"
            | "player_action"
            | "inventory"
            | "mod_count"
            | "mod_artwork"
            | "mod_toggle"
            | "mod_remove"
            | "mod_search"
            | "mod_versions"
            | "mod_update"
            | "mod_install"
            | "worlds"
            | "world_select"
            | "world_import"
            | "world_reset"
            | "datapacks"
            | "datapack_add"
            | "datapack_remove"
            | "backups"
            | "backup"
            | "backup_verify"
            | "backup_restore"
            | "integrations"
            | "chunky_configure"
            | "chunky_action"
            | "voxy_save"
            | "voxy_clear"
            | "settings"
            | "settings_save"
            | "settings_reset"
            | "preferences"
            | "preferences_save"
            | "preferences_reset"
            | "schedules"
            | "schedule_edit"
            | "activity"
            | "profiles"
            | "profile_rename"
    )
}

fn bridge_call(bridge: &Bridge, action: &str, data: Value) -> Result<Value, String> {
    let readonly = matches!(
        action,
        "players"
            | "inventory"
            | "mod_count"
            | "mod_artwork"
            | "mod_search"
            | "mod_versions"
            | "mod_update"
            | "worlds"
            | "datapacks"
            | "backups"
            | "integrations"
            | "settings"
            | "preferences"
            | "schedules"
            | "activity"
            | "profiles"
            | "profile_preview"
            | "profile_export_data"
            | "profile_resolve"
    );
    let (lane, mode, timeout, payload) = if action == "poll" {
        (
            &bridge.poller,
            "--poller",
            Some(Duration::from_secs(12)),
            data,
        )
    } else {
        let payload = serde_json::json!({ "action": action, "data": data });
        if readonly {
            (
                &bridge.queries,
                "--actions",
                Some(Duration::from_secs(30)),
                payload,
            )
        } else {
            let supervisor_only = matches!(
                action,
                "start"
                    | "stop"
                    | "restart"
                    | "start_agent"
                    | "stop_agent"
                    | "command"
                    | "player_action"
                    | "inspect_player"
                    | "backup"
                    | "chunky_configure"
                    | "chunky_action"
            );
            // The supervisor owns its actions. Direct file mutations must finish or roll back.
            let timeout = supervisor_only.then_some(Duration::from_secs(12));
            (&bridge.changes, "--actions", timeout, payload)
        }
    };
    let mut worker = if readonly {
        lane.lock().map_err(error)?
    } else {
        lane.try_lock()
            .map_err(|_| "O serviço ainda está processando outra solicitação.")?
    };
    let mut exchange = |retry| -> Result<Result<Value, io::ErrorKind>, String> {
        let mut request = payload.clone();
        if retry && action == "poll" {
            request["bridge_recovery"] = Value::Bool(true);
        }
        let mut bytes = serde_json::to_vec(&request).map_err(error)?;
        bytes.push(b'\n');
        if bytes.len() > MAX_REQUEST {
            return Err("Solicitação ao serviço Python excede o limite.".into());
        }
        if worker.is_none() {
            *worker = Some(Worker::start(&bridge.config, mode)?);
        }
        match worker.as_mut().unwrap().call(&bytes, timeout) {
            Ok(response) => {
                if response.get("result").is_none() && !response["error"].is_string() {
                    bridge_log(&format!(
                        "bridge mode={mode} phase=exchange invalid_envelope"
                    ));
                    *worker = None;
                    return Ok(Err(io::ErrorKind::InvalidData));
                }
                Ok(Ok(response))
            }
            Err(err) => {
                let status = worker
                    .as_mut()
                    .and_then(|process| process.child.try_wait().ok().flatten());
                bridge_log(&format!(
                    "bridge mode={mode} phase=exchange kind={:?} exit={status:?}",
                    err.kind()
                ));
                *worker = None;
                Ok(Err(err.kind()))
            }
        }
    };
    let mut response = exchange(false)?;
    if (readonly || action == "poll")
        && response
            .as_ref()
            .is_err_and(|kind| *kind != io::ErrorKind::TimedOut)
    {
        response = exchange(true)?;
    }
    match response {
        Ok(response) => result(response),
        Err(io::ErrorKind::TimedOut) => Err("Tempo limite aguardando a ponte Python.".into()),
        Err(_) if readonly || action == "poll" => {
            Err("A conexão com a ponte Python falhou. Consulte os logs da ponte.".into())
        }
        Err(_) => Err(
            "A resposta da operação foi interrompida. Confira o estado antes de tentar novamente."
                .into(),
        ),
    }
}

#[tauri::command]
async fn call(
    app: tauri::AppHandle,
    state: State<'_, Arc<Bridge>>,
    action: String,
    mut data: Value,
) -> Result<Value, String> {
    if !allowed_action(&action) {
        return Err("Operação desconhecida.".into());
    }
    let bridge = Arc::clone(state.inner());
    tauri::async_runtime::spawn_blocking(move || {
        let _selection = bridge.selection.read().map_err(error)?;
        if matches!(action.as_str(), "world_import" | "datapack_add") {
            let path = data["source"]
                .as_str()
                .ok_or("Selecione a origem no diálogo.")?;
            let mut imports = bridge.imports.lock().map_err(error)?;
            let grant = if action == "datapack_add" {
                &mut imports.datapack
            } else {
                &mut imports.world
            };
            let path = consume_import(grant, Path::new(path))?;
            if canonicalize(&path).map_err(error)? != path {
                return Err("A origem selecionada mudou.".into());
            }
        }
        if action == "restart" {
            if !app
                .dialog()
                .message("Reiniciar o Minecraft agora? Jogadores conectados serão desconectados.")
                .title("Confirmar reinicialização")
                .buttons(MessageDialogButtons::OkCancel)
                .blocking_show()
            {
                return Err("Reinicialização cancelada.".into());
            }
            data = serde_json::json!({"confirmed": true});
        }
        if action == "settings_save" {
            let old = bridge_call(&bridge, "settings", Value::Null)?;
            for (kind, label) in [("java", "Java"), ("playit", "Playit")] {
                let value = data["config"][kind]
                    .as_str()
                    .ok_or("Executável inválido.")?;
                if value.len() > 4096 || value.chars().any(char::is_control) {
                    return Err("Executável inválido.".into());
                }
                if data["config"][kind] != old["panel"][kind]
                    && !app
                        .dialog()
                        .message(format!(
                            "Autorizar este executável para iniciar {label}?\n\n{value}"
                        ))
                        .title("Confirmar executável")
                        .buttons(MessageDialogButtons::OkCancel)
                        .blocking_show()
                {
                    return Err("Alteração do executável cancelada.".into());
                }
            }
        }
        bridge_call(&bridge, &action, data)
    })
    .await
    .map_err(error)?
}

fn write_export(path: &Path, text: &str, replace: bool) -> std::io::Result<()> {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let parent = canonicalize(path.parent().ok_or(std::io::ErrorKind::InvalidInput)?)?;
    let destination = parent.join(path.file_name().ok_or(std::io::ErrorKind::InvalidInput)?);
    let stage = loop {
        let candidate = parent.join(format!(
            ".ctsm-export-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        builder.mode(0o700);
        match builder.create(&candidate) {
            Ok(()) => break candidate,
            Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(err) => return Err(err),
        }
    };
    let file = stage.join("console");
    let written = (|| {
        {
            let mut options = fs::OpenOptions::new();
            options.write(true).create_new(true);
            #[cfg(unix)]
            options.mode(0o600);
            let mut output = options.open(&file)?;
            output.write_all(text.as_bytes())?;
            output.sync_all()?;
        }
        #[cfg(windows)]
        return windows_host::commit(&file, &destination, replace);
        #[cfg(unix)]
        if replace {
            fs::rename(&file, destination)
        } else {
            fs::hard_link(&file, destination)
        }
    })();
    let _ = fs::remove_file(file);
    let _ = fs::remove_dir(stage);
    written
}

#[tauri::command]
async fn export_console(window: tauri::WebviewWindow, text: String) -> Result<bool, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let Some(path) = window
            .dialog()
            .file()
            .set_parent(&window)
            .set_file_name("console.txt")
            .add_filter("Texto", &["txt"])
            .blocking_save_file()
        else {
            return Ok(false);
        };
        write_export(&path.into_path().map_err(error)?, &text, true).map_err(error)?;
        Ok(true)
    })
    .await
    .map_err(error)?
}

#[tauri::command]
async fn open_modrinth(project: String) -> Result<(), String> {
    if project.is_empty()
        || project.len() > 64
        || !project.bytes().all(|c| c.is_ascii_alphanumeric())
    {
        return Err("Projeto Modrinth inválido.".into());
    }
    open_web_link(format!("https://modrinth.com/mod/{project}")).await
}

#[tauri::command]
async fn open_web_link(url: String) -> Result<(), String> {
    let url = tauri::Url::parse(&url).map_err(error)?;
    if !matches!(url.scheme(), "http" | "https")
        || url.host().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
    {
        return Err("Link externo inválido.".into());
    }
    tauri::async_runtime::spawn_blocking(move || {
        #[cfg(windows)]
        return windows_host::open_link(url.as_str()).map_err(error);
        #[cfg(unix)]
        Command::new("xdg-open")
            .arg(url.as_str())
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map_err(error)?
            .success()
            .then_some(())
            .ok_or_else(|| "Não foi possível abrir o link no navegador.".into())
    })
    .await
    .map_err(error)?
}

#[tauri::command]
async fn pick_executable(window: tauri::WebviewWindow) -> Result<Option<String>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let picker = window.dialog().file().set_parent(&window);
        #[cfg(windows)]
        let picker = picker.add_filter("Executável Windows", &["exe"]);
        picker.blocking_pick_file().map(|selected| {
            selected.into_path().map_err(error).map(|path| path.to_string_lossy().into_owned())
        }).transpose()
    }).await.map_err(error)?
}

#[tauri::command]
async fn open_profile(
    app: tauri::AppHandle,
    state: State<'_, Arc<Bridge>>,
    window: tauri::WebviewWindow,
) -> Result<(), String> {
    let path = tauri::async_runtime::spawn_blocking(move || {
        window
            .dialog()
            .file()
            .set_parent(&window)
            .blocking_pick_folder()
    })
    .await
    .map_err(error)?;
    let Some(path) = path else { return Ok(()) };
    let root = canonicalize(path.into_path().map_err(error)?).map_err(error)?;
    if !root.join("server.jar").is_file() {
        return Err("Selecione uma pasta de servidor com server.jar.".into());
    }
    let current = state.config.root.lock().map_err(error)?;
    if root != *current {
        #[cfg(windows)]
        windows_host::remember(&state.config.repo, &root).map_err(error)?;
        let mut child = Command::new(env::current_exe().map_err(error)?)
            .arg(root)
            .spawn()
            .map_err(error)?;
        if !current.is_dir() || (cfg!(windows) && !current.join("server.jar").is_file()) {
            app.exit(0);
        }
        std::thread::spawn(move || {
            let _ = child.wait();
        });
    }
    Ok(())
}

#[tauri::command]
async fn manage_profile(
    state: State<'_, Arc<Bridge>>,
    window: tauri::WebviewWindow,
    operation: String,
    id: Option<String>,
) -> Result<bool, String> {
    let bridge = Arc::clone(state.inner());
    tauri::async_runtime::spawn_blocking(move || {
        let dialog = || window.dialog().file().set_parent(&window);
        if operation == "export" {
            let _selection = bridge.selection.read().map_err(error)?;
            let data = bridge_call(&bridge, "profile_export_data", Value::Null)?;
            let Some(path) = dialog().set_file_name("perfil-ctsm.json")
                .add_filter("Perfil CTSM", &["json"]).blocking_save_file() else {
                return Ok(false);
            };
            let text = serde_json::to_string_pretty(&data).map_err(error)?;
            write_export(&path.into_path().map_err(error)?, &text, false).map_err(|err| {
                if err.kind() == io::ErrorKind::AlreadyExists {
                    "Escolha um nome de arquivo que ainda não exista.".to_owned()
                } else {
                    error(err)
                }
            })?;
            return Ok(true);
        }
        let raw = if operation == "import" {
            let Some(path) = dialog().add_filter("Perfil CTSM", &["json"]).blocking_pick_file() else {
                return Ok(false);
            };
            let path = path.into_path().map_err(error)?;
            let mut options = fs::OpenOptions::new();
            options.read(true);
            #[cfg(unix)]
            options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
            #[cfg(windows)]
            options.custom_flags(0x00200000); // FILE_FLAG_OPEN_REPARSE_POINT
            let file = options.open(path).map_err(error)?;
            #[cfg(windows)]
            if file.metadata().map_err(error)?.file_attributes() & 0x400 != 0 {
                return Err("Selecione um arquivo de perfil regular.".into());
            }
            if !file.metadata().map_err(error)?.is_file() {
                return Err("Selecione um arquivo de perfil regular.".into());
            }
            let mut text = String::new();
            file.take(65_537).read_to_string(&mut text).map_err(error)?;
            if text.len() > 65_536 {
                return Err("Arquivo de perfil excede 64 KiB.".into());
            }
            let preview = {
                let _selection = bridge.selection.read().map_err(error)?;
                bridge_call(&bridge, "profile_preview", serde_json::json!({"raw": text}))?
            };
            let config = &preview["settings"];
            let summary = format!(
                "Perfil CTSM v1\n\nJVM: {}\nTelemetria: {} s\nBackups retidos: {}\nSnapshots: {} dias\nLogs: {} MiB por segmento, {} segmentos anteriores\n\nContinuar para escolher o servidor de destino?",
                config["jvm"], config["interval"], config["retention"], config["snapshot_retention"],
                config["log_mib"], config["log_segments"]
            );
            if !window.dialog().message(summary).title("Prévia da importação")
                .buttons(MessageDialogButtons::OkCancel).blocking_show() {
                return Ok(false);
            }
            Some(text)
        } else {
            None
        };
        let directory = match operation.as_str() {
            "register" | "duplicate" | "import" => {
                let Some(path) = dialog().blocking_pick_folder() else { return Ok(false) };
                Some(canonicalize(path.into_path().map_err(error)?).map_err(error)?)
            }
            "select" => None,
            _ => return Err("Operação de perfil inválida.".into()),
        };
        let _selection = bridge.selection.try_write()
            .map_err(|_| "Aguarde as operações do perfil e tente novamente.")?;
        let root = if let Some(directory) = directory {
            bridge_call(&bridge, "profile_register",
                serde_json::json!({"root": directory, "mode": operation, "raw": raw}))?
        } else {
            bridge_call(&bridge, "profile_resolve", serde_json::json!({"id": id}))?
        };
        let root = PathBuf::from(root.as_str().ok_or("Perfil inválido.")?);
        let mut current = bridge.config.root.lock().map_err(error)?;
        if *current == root {
            return Ok(false);
        }
        *bridge.poller.lock().map_err(error)? = None;
        *bridge.queries.lock().map_err(error)? = None;
        *bridge.changes.lock().map_err(error)? = None;
        *bridge.imports.lock().map_err(error)? = ImportGrants::default();
        #[cfg(windows)]
        windows_host::remember(&bridge.config.repo, &root).map_err(error)?;
        *current = root;
        Ok(true)
    }).await.map_err(error)?
}

fn run() -> Result<(), String> {
    #[cfg(windows)]
    let repo = env::current_exe().map_err(error)?.parent().ok_or("Local do CTSM inválido.")?.to_path_buf();
    #[cfg(unix)]
    let repo = env::var_os("CTSM_REPO")
        .map(PathBuf::from)
        .or_else(|| {
            env::current_exe()
                .ok()
                .and_then(|path| path.parent().map(Path::to_path_buf))
                .filter(|path| path.join("ctsm/bridge_boot.py").is_file())
        })
        .ok_or("Inicie o aplicativo pelo lançador CTSM.")?;
    let repo = canonicalize(repo).map_err(error)?;
    #[cfg(unix)]
    let python = repo.join(".venv/bin/python");
    #[cfg(windows)]
    let python = repo.join("backend/python/python.exe");
    if !python.is_file() {
        return Err("Python do CTSM ausente. Extraia todos os arquivos da distribuição.".into());
    }
    let mut args = env::args_os().skip(1);
    let first = args.next();
    let check_bridge = first.as_deref() == Some(std::ffi::OsStr::new("--check-bridge"));
    let root_arg = if check_bridge {
        Some(
            args.next()
                .ok_or("Selecione um diretório descartável para a verificação.")?,
        )
    } else {
        first
    };
    #[cfg(windows)]
    let root = root_arg.map(PathBuf::from).unwrap_or_else(|| {
        let remembered = fs::read(repo.join("data/selected-server.json")).ok()
            .and_then(|data| serde_json::from_slice::<PathBuf>(&data).ok())
            .map(|path| repo.join(path))
            .filter(|path| path.join("server.jar").is_file());
        remembered.or_else(|| {
            [repo.join("minecraft-server"), repo.clone(), repo.join("../minecraft-server")]
                .into_iter().find(|path| path.join("server.jar").is_file())
        }).unwrap_or_else(|| repo.join("minecraft-server"))
    });
    #[cfg(unix)]
    let root = root_arg.map(PathBuf::from).unwrap_or_else(|| {
        env::var_os("HOME")
            .map(PathBuf::from)
            .unwrap_or_default()
            .join("minecraft-server")
    });
    let root = canonicalize(&root).unwrap_or(root);
    if check_bridge {
        let config = Config {
            repo,
            python,
            root: Mutex::new(root),
        };
        let mut worker = Worker::start(&config, "--actions")?;
        let response = worker
            .call(
                b"{\"action\":\"preferences\",\"data\":{}}\n",
                Some(Duration::from_secs(3)),
            )
            .map_err(error)?;
        result(response)?;
        println!(
            "CT Server Manager {} | protocolo Python 1 operacional",
            env!("CARGO_PKG_VERSION")
        );
        return Ok(());
    }
    #[cfg(windows)]
    let webview_data = repo.join("data/webview");
    #[cfg(windows)]
    {
        windows_host::prepare_directory(&repo.join("data")).map_err(error)?;
        windows_host::prepare_directory(&webview_data).map_err(error)?;
        let fixed = repo.join("runtime/webview2");
        if fixed.join("msedgewebview2.exe").is_file() {
            env::set_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", fixed);
        } else {
            env::remove_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER");
        }
        env::set_var("WEBVIEW2_USER_DATA_FOLDER", &webview_data);
    }
    let builder = tauri::Builder::default()
        .setup(move |app| {
            let window = tauri::WebviewWindowBuilder::from_config(app.handle(), &app.config().app.windows[0])?;
            #[cfg(windows)]
            let window = window.data_directory(webview_data.clone());
            window.build()?;
            Ok(())
        });
    builder
        .manage(Arc::new(Bridge {
            selection: RwLock::new(()),
            config: Config {
                repo,
                python,
                root: Mutex::new(root),
            },
            poller: Mutex::new(None),
            queries: Mutex::new(None),
            changes: Mutex::new(None),
            imports: Mutex::default(),
        }))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            call,
            export_console,
            pick_import,
            open_profile,
            manage_profile,
            pick_executable,
            open_modrinth,
            open_web_link
        ])
        .run(tauri::generate_context!())
        .map_err(error)
}

fn main() {
    if let Err(message) = run() {
        eprintln!("CT Server Manager: {message}");
        #[cfg(windows)]
        if env::args_os().nth(1).as_deref() != Some(std::ffi::OsStr::new("--check-bridge")) {
            windows_host::show_error(&message);
        }
        std::process::exit(1);
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;

    #[test]
    fn worker_reuses_pipes_and_reports_disconnect() {
        let mut worker = Worker::spawn(
            Command::new("/bin/sh")
                .args([
                    "-c",
                    "read -r first; echo '{\"result\":1}'; read -r second; echo '{\"result\":2}'",
                ])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped()),
        )
        .unwrap();
        let timeout = Some(Duration::from_secs(2));
        assert_eq!(worker.call(b"first\n", timeout).unwrap()["result"], 1);
        assert_eq!(worker.call(b"second\n", timeout).unwrap()["result"], 2);
        assert!(worker.call(b"third\n", timeout).is_err());
    }

    #[test]
    fn worker_rejects_a_partial_response_before_disconnect() {
        let mut worker = Worker::spawn(
            Command::new("/bin/sh")
                .args(["-c", "read -r first; printf '{'"])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped()),
        )
        .unwrap();
        let error = worker
            .call(b"first\n", Some(Duration::from_secs(2)))
            .unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::UnexpectedEof);
    }

    #[test]
    fn worker_returns_on_timeout_without_waiting_for_the_child() {
        let mut worker = Worker::spawn(
            Command::new("/bin/sh")
                .args(["-c", "read -r first; read -r second"])
                .stdin(Stdio::piped())
                .stdout(Stdio::piped()),
        )
        .unwrap();
        let error = worker
            .call(b"first\n", Some(Duration::from_millis(50)))
            .unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::TimedOut);
    }

    #[test]
    fn read_reconnects_once_but_interrupted_mutation_is_never_replayed() {
        use std::os::unix::fs::PermissionsExt;
        let directory = env::temp_dir().join(format!(
            "ctsm-bridge-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&directory)
            .unwrap();
        let python = directory.join("fixture");
        fs::write(&python, format!(
            "#!/bin/sh\nprintf '%s\\n' '{{\"ready\":{{\"protocol\":1,\"version\":\"{}\"}}}}'\nread -r request\necho hit >> requests\nif [ ! -e once ]; then touch once; printf '{{'; exit 12; fi\nprintf '%s\\n' '{{\"result\":true}}'\n",
            env!("CARGO_PKG_VERSION")
        )).unwrap();
        fs::set_permissions(&python, fs::Permissions::from_mode(0o700)).unwrap();
        let bridge = Bridge {
            config: Config {
                repo: directory.clone(),
                python,
                root: Mutex::new(directory.clone()),
            },
            selection: RwLock::new(()),
            poller: Mutex::new(None),
            queries: Mutex::new(None),
            changes: Mutex::new(None),
            imports: Mutex::default(),
        };
        let read = bridge_call(&bridge, "inventory", Value::Null).unwrap();
        let reads = fs::read_to_string(directory.join("requests"))
            .unwrap()
            .lines()
            .count();
        fs::remove_file(directory.join("once")).unwrap();
        let mutation = bridge_call(&bridge, "profile_rename", Value::Null);
        let total = fs::read_to_string(directory.join("requests"))
            .unwrap()
            .lines()
            .count();
        drop(bridge);
        fs::remove_dir_all(directory).unwrap();
        assert_eq!(read, true);
        assert_eq!(reads, 2);
        assert!(mutation.unwrap_err().contains("Confira o estado"));
        assert_eq!(total, 3);
    }

    #[test]
    fn ipc_restricts_bridge_actions_and_consumes_exact_import_selection() {
        assert!(allowed_action("poll"));
        assert!(allowed_action("world_import"));
        assert!(allowed_action("schedule_edit"));
        assert!(allowed_action("profile_rename"));
        assert!(!allowed_action("profile_register"));
        assert!(!allowed_action("profile_resolve"));
        assert!(!allowed_action("profile_export_data"));
        assert!(!allowed_action("export_console"));
        assert!(!allowed_action("shutdown"));
        let chosen = PathBuf::from("/selected/world.zip");
        let mut grant = Some(chosen.clone());
        assert!(consume_import(&mut grant, Path::new("/other/world.zip")).is_err());
        assert_eq!(consume_import(&mut grant, &chosen).unwrap(), chosen);
        assert!(consume_import(&mut grant, &chosen).is_err());

        let capability: Value =
            serde_json::from_str(include_str!("../capabilities/main.json")).unwrap();
        assert_eq!(capability["webviews"], serde_json::json!(["main"]));
        assert!(capability.get("remote").is_none());
        assert_eq!(
            capability["permissions"],
            serde_json::json!([
                "allow-call",
                "allow-export-console",
                "allow-open-profile",
                "allow-manage-profile",
                "core:window:allow-minimize",
                "allow-open-modrinth",
                "allow-open-web-link",
                "allow-pick-import",
                "allow-pick-executable",
                "dialog:allow-message"
            ])
        );
    }

    #[test]
    fn export_replaces_the_selected_entry_without_following_links() {
        let dir = env::temp_dir().join(format!(
            "ctsm-export-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        let other = dir.join("other.txt");
        let selected = dir.join("console.txt");
        fs::write(&other, "preservado").unwrap();
        std::os::unix::fs::symlink(&other, &selected).unwrap();
        let conflict = write_export(&selected, "Perfil", false).unwrap_err();
        assert_eq!(conflict.kind(), io::ErrorKind::AlreadyExists);
        let fresh = dir.join("perfil.json");
        write_export(&fresh, "Perfil", false).unwrap();
        assert_eq!(fs::read_to_string(fresh).unwrap(), "Perfil");
        let result = write_export(&selected, "Olá", true);
        let export = fs::read_to_string(selected);
        let preserved = fs::read_to_string(other);
        let count = fs::read_dir(&dir).unwrap().count();
        fs::remove_dir_all(dir).unwrap();
        result.unwrap();
        assert_eq!(export.unwrap(), "Olá");
        assert_eq!(preserved.unwrap(), "preservado");
        assert_eq!(count, 3);
    }
}
