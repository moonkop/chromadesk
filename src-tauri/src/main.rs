#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use serde_json::{json, Value};
use std::{
    io::Write,
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

const CREATE_NO_WINDOW: u32 = 0x08000000;
const PHOTO_EXTENSIONS: &[&str] = &[
    "dng", "cr2", "cr3", "nef", "nrw", "arw", "raf", "orf", "rw2", "pef", "srw", "raw",
    "rwl", "3fr", "iiq", "tif", "tiff", "jpg", "jpeg", "png",
];

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct EngineStatus {
    scanin: String,
    dcamprof: String,
    decoder_available: bool,
}

fn engine_dir() -> PathBuf {
    let beside_app = std::env::current_exe()
        .ok()
        .and_then(|path| path.parent().map(|parent| parent.join("engine")));
    beside_app
        .filter(|path| path.join("profile.py").is_file())
        .unwrap_or_else(|| Path::new(env!("CARGO_MANIFEST_DIR")).join("../engine"))
}

fn decoder_path(engine: &Path) -> Option<PathBuf> {
    ["runtime/python.exe", "runtime/Scripts/python.exe"]
        .into_iter()
        .map(|relative| engine.join(relative))
        .find(|path| path.is_file())
}

fn tool_path(folder: &str, file: &str) -> String {
    let document_desktop = std::env::var_os("USERPROFILE")
        .map(|profile| PathBuf::from(profile).join("Desktop").join(folder).join(file));
    document_desktop
        .filter(|path| path.is_file())
        .map(|path| path.to_string_lossy().into_owned())
        .unwrap_or_default()
}

#[tauri::command]
fn engine_status() -> EngineStatus {
    EngineStatus {
        scanin: tool_path("Argyll_V3.5.0", "bin/scanin.exe"),
        dcamprof: tool_path("dcamprof-1.0.6-win64", "dcamprof.exe"),
        decoder_available: decoder_path(&engine_dir()).is_some(),
    }
}

async fn blocking<T: Send + 'static>(
    job: impl FnOnce() -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(job)
        .await
        .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn choose_photo() -> Result<Option<PathBuf>, String> {
    blocking(|| {
        Ok(rfd::FileDialog::new()
            .set_title("打开色卡照片")
            .add_filter("RAW / TIFF / JPEG / PNG", PHOTO_EXTENSIONS)
            .pick_file())
    })
    .await
}

#[tauri::command]
async fn choose_tool(tool: String) -> Result<Option<PathBuf>, String> {
    blocking(move || {
        let file = match tool.as_str() {
            "scanin" => "scanin.exe",
            "dcamprof" => "dcamprof.exe",
            _ => return Err("未知工具。".into()),
        };
        let selected = rfd::FileDialog::new()
            .set_title(format!("定位 {file}"))
            .add_filter("Windows 可执行文件", &["exe"])
            .set_file_name(file)
            .pick_file();
        if selected.as_ref().is_some_and(|path| {
            !path.file_name()
                .is_some_and(|name| name.to_string_lossy().eq_ignore_ascii_case(file))
        }) {
            return Err(format!("请选择 {file}。"));
        }
        Ok(selected)
    })
    .await
}

#[tauri::command]
async fn choose_output(name: String, format: String) -> Result<Option<PathBuf>, String> {
    blocking(move || {
        let (label, extension) = match format.as_str() {
            "dcp" => ("DNG 相机描述文件", "dcp"),
            "icc" => ("ICC 输入描述文件", "icc"),
            _ => return Err("不支持的导出格式。".into()),
        };
        let safe_name = name
            .chars()
            .map(|ch| if ch.is_control() || r#"<>:"/\|?*"#.contains(ch) { '_' } else { ch })
            .collect::<String>();
        let safe_name = safe_name.trim_matches([' ', '.']);
        let selected = rfd::FileDialog::new()
            .set_title("保存相机校准文件")
            .add_filter(label, &[extension])
            .set_file_name(format!("{safe_name}.{extension}"))
            .save_file();
        if selected.as_ref().is_some_and(|path| {
            !path.extension().is_some_and(|ext| ext.to_string_lossy().eq_ignore_ascii_case(extension))
        }) {
            return Err(format!("请使用 .{extension} 文件扩展名。"));
        }
        Ok(selected)
    })
    .await
}

fn run_engine(action: &str, request: Value) -> Result<Value, String> {
    let engine = engine_dir();
    let python = decoder_path(&engine)
        .ok_or("找不到图像解码环境。请保留程序目录中的 engine/runtime。")?;
    let mut child = Command::new(python)
        .arg("-B")
        .arg("-X")
        .arg("utf8")
        .arg(engine.join("profile.py"))
        .arg(action)
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("无法启动图像引擎：{error}"))?;
    let mut stdin = child.stdin.take().ok_or("无法连接图像引擎")?;
    let sent = stdin.write_all(request.to_string().as_bytes());
    drop(stdin);
    let output = child.wait_with_output().map_err(|error| error.to_string())?;
    let response: Value = serde_json::from_slice(&output.stdout).map_err(|error| {
        format!(
            "图像引擎返回异常：{error}\n{}",
            String::from_utf8_lossy(&output.stderr)
        )
    })?;
    if let Some(error) = response.get("error").and_then(Value::as_str) {
        return Err(error.to_owned());
    }
    sent.map_err(|error| error.to_string())?;
    if !output.status.success() {
        return Err(format!("图像引擎异常退出：{}", output.status));
    }
    Ok(response)
}

#[tauri::command]
async fn open_photo(path: PathBuf) -> Result<Value, String> {
    blocking(move || run_engine("preview", json!({ "photo": path }))).await
}

#[tauri::command]
async fn generate_profile(request: Value) -> Result<Value, String> {
    blocking(move || run_engine("generate", request)).await
}

#[tauri::command]
async fn preview_profile(request: Value) -> Result<Value, String> {
    blocking(move || run_engine("preview-profile", request)).await
}

#[tauri::command]
fn reveal_profile(path: PathBuf) -> Result<(), String> {
    if !path.is_file() {
        return Err("找不到导出的配置文件。".into());
    }
    Command::new("explorer.exe")
        .arg("/select,")
        .arg(path)
        .spawn()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            engine_status,
            choose_photo,
            choose_tool,
            choose_output,
            open_photo,
            generate_profile,
            preview_profile,
            reveal_profile,
        ])
        .run(tauri::generate_context!())
        .expect("Could not run ChromaDesk");
}
