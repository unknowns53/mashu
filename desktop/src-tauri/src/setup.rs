//! Getting Mashu onto a machine that has only this app: a checkout of the latest release, its
//! environment, and its database. Registering the MCP server and hooks with each agent is
//! left to the README, since that edits the agents' own settings.

use std::path::{Path, PathBuf};

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter};

use crate::update::{
    expand, home, latest_release, restart_backend, run, tool, update_root, venv_mashu,
    write_config, Config,
};

/// The repository this app was built from, so a fork's app installs the fork.
pub(crate) fn repository_url() -> String {
    let repository = option_env!("GITHUB_REPOSITORY").unwrap_or("unknowns53/mashu");
    format!("https://github.com/{repository}.git")
}

/// Where PostgreSQL's installers put its programs, which an app's PATH rarely holds.
fn postgres_dirs() -> Vec<PathBuf> {
    let parents: &[(&str, &str)] = if cfg!(windows) {
        &[(r"C:\Program Files\PostgreSQL", "")]
    } else {
        &[
            ("/opt/homebrew/opt", "postgresql"),
            ("/usr/local/opt", "postgresql"),
            ("/Applications/Postgres.app/Contents/Versions", ""),
        ]
    };
    let mut dirs = Vec::new();
    for (parent, prefix) in parents {
        let Ok(entries) = std::fs::read_dir(parent) else {
            continue;
        };
        let mut found: Vec<(Vec<u64>, String, PathBuf)> = entries
            .filter_map(Result::ok)
            .map(|entry| {
                (
                    entry.file_name().to_string_lossy().into_owned(),
                    entry.path(),
                )
            })
            .filter(|(name, _)| name.starts_with(prefix))
            .map(|(name, path)| (folder_version(&name), name, path.join("bin")))
            .collect();
        // The newest version first, so a version named in its folder beats an older one.
        found.sort_by(|a, b| (&b.0, &b.1).cmp(&(&a.0, &a.1)));
        dirs.extend(found.into_iter().map(|(_, _, dir)| dir));
    }
    dirs
}

/// The version a PostgreSQL folder is named for, as numbers, so that 10 comes above 9.6 and
/// postgresql@17 above postgresql@9.6; a folder that names none, such as latest, comes last.
fn folder_version(name: &str) -> Vec<u64> {
    name.split(|c: char| !c.is_ascii_digit())
        .filter_map(|part| part.parse().ok())
        .collect()
}

fn postgres_tool(name: &str) -> Option<PathBuf> {
    tool(name).or_else(|| {
        let file = if cfg!(windows) {
            format!("{name}.exe")
        } else {
            name.to_owned()
        };
        postgres_dirs()
            .into_iter()
            .map(|dir| dir.join(&file))
            .find(|path| path.is_file())
    })
}

fn default_root() -> PathBuf {
    home().unwrap_or_default().join("mashu")
}

fn is_free(root: &Path) -> bool {
    match std::fs::read_dir(root) {
        Ok(mut entries) => entries.next().is_none(),
        Err(_) => !root.exists(),
    }
}

/// Whether `root` is a clone of the repository this app installs, as an install that stopped
/// after its clone leaves it.
fn is_clone(git: &Path, root: &Path) -> bool {
    root.join(".git").exists()
        && run(git, &["remote", "get-url", "origin"], root)
            .is_ok_and(|origin| origin == repository_url())
}

/// Refuses to carry on in a clone that holds work of its own, since installing resets its main
/// to the release: only a clean main that origin/main already contains goes on.
fn check_left_clone(git: &Path, root: &Path) -> Result<(), String> {
    let changed = run(
        git,
        &["status", "--porcelain", "--untracked-files=no"],
        root,
    )?;
    let branch = run(git, &["rev-parse", "--abbrev-ref", "HEAD"], root)?;
    let pushed = run(
        git,
        &["merge-base", "--is-ancestor", "HEAD", "origin/main"],
        root,
    )
    .is_ok();
    if changed.is_empty() && branch == "main" && pushed {
        Ok(())
    } else {
        Err(format!(
            "{} is a Mashu checkout with work of its own; install into an empty folder, or use this checkout as the installed Mashu",
            root.display()
        ))
    }
}

/// The connection string the backend uses when it is not the local default, found the way
/// mashu's db.dsn() finds it: MASHU_DATABASE_URL, unless it names only the default, then the
/// file MASHU_DATABASE_URL_FILE or ~/.config/mashu/database-url names.
fn named_database() -> Option<String> {
    const DEFAULT: &str = "dbname=mashu";
    let named = std::env::var("MASHU_DATABASE_URL").unwrap_or_default();
    let named = named.trim();
    if !named.is_empty() && named != DEFAULT {
        return Some(named.to_owned());
    }
    let file = std::env::var_os("MASHU_DATABASE_URL_FILE")
        .filter(|path| !path.is_empty())
        .map(PathBuf::from)
        .or_else(|| home().map(|home| home.join(".config").join("mashu").join("database-url")))?;
    let stored = std::fs::read_to_string(file).unwrap_or_default();
    let stored = stored.trim();
    (!stored.is_empty() && stored != DEFAULT).then(|| stored.to_owned())
}

fn step(app: &AppHandle, name: &str) {
    let _ = app.emit("setup-step", name);
}

/// What installing into `path` needs, and which of it this machine has.
#[tauri::command]
pub fn setup_check(path: Option<String>) -> Value {
    let root = path
        .filter(|path| !path.trim().is_empty())
        .map(|path| expand(&path))
        .unwrap_or_else(default_root);
    let running = postgres_tool("pg_isready")
        .is_some_and(|program| run(&program, &[], &home().unwrap_or_default()).is_ok());
    let free = is_free(&root) || tool("git").is_some_and(|git| is_clone(&git, &root));
    json!({
        "path": root,
        "free": free,
        "database_named": named_database().is_some(),
        "git": tool("git").is_some(),
        "uv": tool("uv").is_some(),
        "postgres": postgres_tool("createdb").is_some(),
        "postgres_running": running,
    })
}

/// Create the database the backend connects to by default, then bring its schema up to date.
/// A database named in MASHU_DATABASE_URL or its file is not created here, since createdb
/// would make the local mashu instead; only its schema is brought up to date.
fn create_database(root: &Path) -> Result<(), String> {
    if named_database().is_none() {
        let createdb =
            postgres_tool("createdb").ok_or("createdb was not found; install PostgreSQL")?;
        if let Err(error) = run(&createdb, &["mashu"], root) {
            if !error.contains("already exists") {
                return Err(error);
            }
        }
    }
    run(&venv_mashu(root), &["admin", "migrate"], root)?;
    Ok(())
}

fn install(app: &AppHandle, root: &Path) -> Result<(), String> {
    let git = tool("git").ok_or("git was not found")?;
    let uv = tool("uv").ok_or("uv was not found")?;
    let left = !is_free(root);
    if left && !is_clone(&git, root) {
        return Err(format!("{} is not empty", root.display()));
    }
    let parent = root.parent().ok_or("choose a folder inside another one")?;
    std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    let url = repository_url();

    step(app, "clone");
    let version = latest_release(&git, parent, &url)?.ok_or("the repository has no release")?;
    if left {
        // An earlier install stopped after its clone; this one carries on from it.
        run(&git, &["fetch", "--quiet", "--tags", "origin"], root)?;
        check_left_clone(&git, root)?;
    } else {
        let target = root.to_string_lossy();
        run(&git, &["clone", "--quiet", &url, &target], parent)?;
    }
    // main stays the branch, at the release, so an update later fast-forwards it to the next one.
    run(
        &git,
        &["reset", "--quiet", "--hard", &format!("v{version}")],
        root,
    )?;

    step(app, "sync");
    run(&uv, &["sync", "--extra", "mcp"], root)?;

    step(app, "database");
    create_database(root)?;

    write_config(
        app,
        &Config {
            checkout: Some(root.canonicalize().unwrap_or(root.to_path_buf())),
        },
    )?;
    restart_backend(app)
}

/// Clone the latest release into an empty folder, sync it, and create its database. A folder an
/// earlier install left after its clone is carried on from.
#[tauri::command]
pub async fn setup_install(app: AppHandle, path: String) -> Result<(), String> {
    let root = expand(&path);
    let local = app.clone();
    tauri::async_runtime::spawn_blocking(move || install(&local, &root))
        .await
        .map_err(|error| error.to_string())?
}

/// Create the database for the checkout in use, when it is the only thing missing: the
/// checkout the app knows, else the one the backend reports running from.
#[tauri::command]
pub async fn setup_database(app: AppHandle) -> Result<(), String> {
    if named_database().is_some() {
        return Err("the backend connects to the database named in MASHU_DATABASE_URL or ~/.config/mashu/database-url; create that database, then run mashu admin migrate in the checkout".into());
    }
    let local = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let root = update_root(&local).ok_or("set where the Mashu checkout is first")?;
        create_database(&root)?;
        restart_backend(&local)
    })
    .await
    .map_err(|error| error.to_string())?
}
