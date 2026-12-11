fn main() {
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "call",
            "export_console",
            "pick_import",
            "pick_executable",
            "open_profile",
            "manage_profile",
            "open_modrinth",
            "open_web_link",
        ]),
    ))
    .expect("Não foi possível gerar as permissões Tauri");
}
