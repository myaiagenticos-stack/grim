// Grim Files 🦀📁 Direct Rust file control. No Goose. No shell.
// list/find/rename/move/copy/trash/mkdir/info/open — milliseconds.
// Fix Round B: protected targets blocked even as the target itself
// (.ssh/.config/grim/browser-profile), friendly first-segment paths
// (desktop/x == ~/desktop/x), rename beside source, recursive
// verified folder copy, open exists-check, honest exit codes.
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn home() -> PathBuf {
    match env::var("HOME") {
        Ok(h) if h.starts_with('/') && h.len() > 1 => PathBuf::from(h),
        _ => PathBuf::from("/nonexistent-grim-home"),
    }
}
fn normalize(path: &Path) -> PathBuf {
    // lexical .. / . resolution so mkdir cannot escape via non-existent parts
    let mut out = PathBuf::new();
    for c in path.components() {
        use std::path::Component::*;
        match c {
            ParentDir => { out.pop(); }
            CurDir => {}
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Friendly first segment (case-insensitive) -> real folder under HOME.
/// Mirrors hands/files_hands.py FRIENDLY_DIRS.
fn friendly(first: &str) -> Option<&'static str> {
    match first.to_lowercase().as_str() {
        "desktop" => Some("Desktop"),
        "downloads" | "download" => Some("Downloads"),
        "documents" | "docs" => Some("Documents"),
        "pictures" | "photos" | "picture" => Some("Pictures"),
        "screenshots" | "screenshot" => Some("Pictures/Screenshots"),
        "music" | "songs" => Some("Music"),
        "videos" | "movies" | "video" => Some("Videos"),
        "home" => Some(""),
        "trash" => Some(".local/share/Trash/files"),
        _ => None,
    }
}

fn map_friendly(parts: &[&str]) -> PathBuf {
    if parts.is_empty() { return home(); }
    match friendly(parts[0]) {
        Some(mapped) => {
            let base = if mapped.is_empty() { home() } else { home().join(mapped) };
            parts[1..].iter().fold(base, |p, s| p.join(s))
        }
        None => parts.iter().fold(home(), |p, s| p.join(s)),
    }
}

fn expand(p: &str) -> PathBuf {
    let p = p.trim().trim_matches('"').trim_matches('\'').trim();
    if p.is_empty() || p == "~" || p == "." { return home(); }
    if let Some(rest) = p.strip_prefix("~/") {
        let parts: Vec<&str> = rest.split('/')
            .filter(|s| !s.is_empty() && *s != ".").collect();
        return normalize(&map_friendly(&parts));
    }
    let path = PathBuf::from(p);
    if path.is_absolute() {
        let cand = normalize(&path);
        let h = normalize(&home());
        if let Ok(rel) = cand.strip_prefix(&h) {
            let parts: Vec<String> = rel.components()
                .map(|c| c.as_os_str().to_string_lossy().to_string()).collect();
            if !parts.is_empty() {
                let refs: Vec<&str> = parts.iter().map(|s| s.as_str()).collect();
                let mapped = normalize(&map_friendly(&refs));
                // Exact existing path wins; else friendly mapping wins
                // (/home/mirza/desktop/new.txt -> ~/Desktop/new.txt).
                if mapped != cand && cand.symlink_metadata().is_err() {
                    return mapped;
                }
            }
        }
        cand
    } else {
        let parts: Vec<&str> = p.split('/')
            .filter(|s| !s.is_empty() && *s != ".").collect();
        normalize(&map_friendly(&parts))
    }
}

/// Resolve as much as exists (symlinked ancestors) + lexical rest,
/// so a not-yet-existing path through a symlink cannot escape home.
fn resolve_lexical(path: &Path) -> PathBuf {
    let lexical = normalize(path);
    let mut ancestor = lexical.as_path();
    let mut rest: Vec<String> = vec![];
    loop {
        if let Ok(canon) = ancestor.canonicalize() {
            let mut out = canon;
            for part in rest.iter().rev() { out.push(part); }
            return normalize(&out);
        }
        match ancestor.file_name() {
            Some(name) => {
                rest.push(name.to_string_lossy().to_string());
                ancestor = ancestor.parent().unwrap_or(Path::new("/"));
            }
            None => return lexical,
        }
    }
}

fn rel_parts(path: &Path) -> Option<Vec<String>> {
    let h = home().canonicalize().unwrap_or_else(|_| normalize(&home()));
    let rel = path.strip_prefix(&h).ok()?;
    Some(rel.components()
        .map(|c| c.as_os_str().to_string_lossy().to_string()).collect())
}

fn is_protected_rel(parts: &[String]) -> bool {
    parts.first().map(|x| x.as_str()) == Some(".ssh")
        || parts.starts_with(&[".config".to_string(), "grim".to_string()])
        || parts.starts_with(&[".local".to_string(), "share".to_string(),
                                "grim".to_string(), "browser-profile".to_string()])
}

/// Safety: only inside HOME, never protected, never home itself for
/// destructive ops. Follows symlinks (canonicalize).
fn guard(path: &Path, destructive: bool) -> Result<PathBuf, String> {
    let canon = resolve_lexical(path);
    let h = home().canonicalize().unwrap_or_else(|_| home());
    if !canon.starts_with(&h) {
        return Err(format!("BLOCKED: outside home: {}", canon.display()));
    }
    if destructive && canon == h {
        return Err("BLOCKED: cannot touch home folder itself".into());
    }
    if let Some(parts) = rel_parts(&canon) {
        if is_protected_rel(&parts) {
            return Err("BLOCKED: protected path".into());
        }
    }
    Ok(canon)
}

/// Lstat guard for operating on a symlink ITSELF (trash/rename/info):
/// parent must resolve inside home/outside protected, and the target
/// itself must not be a protected path (.ssh, .config/grim,
/// browser-profile — the exact hole where trashing ~/.ssh moved it).
/// The link target is not followed.
fn guard_lstat(path: &Path) -> Result<PathBuf, String> {
    let lexical = normalize(path);
    let h = home().canonicalize().unwrap_or_else(|_| normalize(&home()));
    if lexical == h || lexical == normalize(&home()) {
        return Err("BLOCKED: cannot touch home folder itself".into());
    }
    let parent = lexical.parent().unwrap_or(&h).to_path_buf();
    let parent_real = resolve_lexical(&parent);
    if !parent_real.starts_with(&h) {
        return Err(format!("BLOCKED: outside home: {}", lexical.display()));
    }
    let resolved = parent_real.join(lexical.file_name().unwrap_or_default());
    if let Some(parts) = rel_parts(&resolved) {
        if is_protected_rel(&parts) {
            return Err("BLOCKED: protected path".into());
        }
    }
    // Lexical protected check (parent may be home itself).
    let lex_home = normalize(&home());
    if let Ok(rel) = lexical.strip_prefix(&lex_home) {
        let parts: Vec<String> = rel.components()
            .map(|c| c.as_os_str().to_string_lossy().to_string()).collect();
        if is_protected_rel(&parts) {
            return Err("BLOCKED: protected path".into());
        }
    }
    Ok(lexical)
}

fn human_size(n: u64) -> String {
    if n < 1024 { format!("{n} B") }
    else if n < 1_048_576 { format!("{:.1} KB", n as f64 / 1024.0) }
    else if n < 1_073_741_824 { format!("{:.1} MB", n as f64 / 1_048_576.0) }
    else { format!("{:.2} GB", n as f64 / 1_073_741_824.0) }
}

fn list(dir: &Path) -> Result<String, String> {
    let mut rows = vec![];
    match fs::read_dir(dir) {
        Ok(entries) => {
            for e in entries.flatten() {
                let p = e.path();
                let meta = e.metadata().ok();
                let (icon, size) = if p.is_dir() && !p.is_symlink() { ("📁", String::new()) }
                    else { ("📄", human_size(meta.map(|m| m.len()).unwrap_or(0))) };
                rows.push(format!("{icon} {} {}", e.file_name().to_string_lossy(), size));
            }
        }
        Err(e) => return Err(format!("ERROR: cannot list {}: {e}", dir.display())),
    }
    rows.sort();
    Ok(format!("{} ({} items)\n{}", dir.display(), rows.len(),
            rows.into_iter().take(100).collect::<Vec<_>>().join("\n")))
}

fn find(dir: &Path, needle: &str, depth: usize, out: &mut Vec<String>) {
    if depth == 0 || out.len() >= 50 { return; }
    if let Ok(entries) = fs::read_dir(dir) {
        for e in entries.flatten() {
            let p = e.path();
            // Never surface protected paths in find results.
            if let Some(parts) = rel_parts(&normalize(&p)) {
                if is_protected_rel(&parts) { continue; }
            }
            let name = e.file_name().to_string_lossy().to_lowercase();
            if name.contains(&needle.to_lowercase()) {
                out.push(p.display().to_string());
            }
            let is_link = e.file_type().map(|t| t.is_symlink()).unwrap_or(false);
            if p.is_dir() && !is_link && !name.starts_with('.') {
                find(&p, needle, depth - 1, out);
            }
        }
    }
}

/// Destination: friendly/existing dir -> inside it; bare new name on
/// rename/move -> BESIDE source (extension kept if omitted).
fn dest_path(src: &Path, dst_raw: &str, beside: bool) -> PathBuf {
    let raw = dst_raw.trim();
    if beside && !raw.contains('/') && friendly(raw).is_none() {
        let mut name = raw.to_string();
        let src_name = src.file_name().unwrap_or_default().to_string_lossy();
        let src_ext = Path::new(src_name.as_ref()).extension()
            .map(|e| e.to_string_lossy().to_string());
        if let Some(ext) = src_ext {
            let src_is_dir = src.symlink_metadata()
                .map(|m| m.is_dir()).unwrap_or(false);
            if Path::new(&name).extension().is_none() && !src_is_dir {
                name = format!("{name}.{ext}");
            }
        }
        return src.parent().unwrap_or(&home()).join(name);
    }
    let dst = expand(raw);
    if dst.is_dir() || friendly(raw.trim_end_matches('/')).is_some() {
        dst.join(src.file_name().unwrap_or_default())
    } else { dst }
}

fn trash(path: &Path) -> Result<String, String> {
    let trash_dir = home().join(".local/share/Trash/files");
    let info_dir = home().join(".local/share/Trash/info");
    fs::create_dir_all(&trash_dir).map_err(|e| e.to_string())?;
    fs::create_dir_all(&info_dir).map_err(|e| e.to_string())?;
    let name = path.file_name().ok_or("no filename")?.to_string_lossy().to_string();
    let mut dest = trash_dir.join(&name);
    let mut i = 1;
    while dest.symlink_metadata().is_ok() {
        dest = trash_dir.join(format!("{name}.{i}"));
        i += 1;
    }
    fs::rename(path, &dest).map_err(|e| e.to_string())?;
    if dest.symlink_metadata().is_err() || path.symlink_metadata().is_ok() {
        return Err(format!("ERROR: trash verification failed: {} -> {}",
                           path.display(), dest.display()));
    }
    let info = info_dir.join(format!("{}.trashinfo",
        dest.file_name().unwrap_or_default().to_string_lossy()));
    let _ = fs::write(&info, format!("[Trash Info]\nPath={}\n", path.display()));
    Ok(format!("🗑️ Trashed (recoverable): {} -> {}", path.display(), dest.display()))
}

/// Recursive folder copy, no overwrite, symlinks recreated as links
/// (never followed out of home), every file size-verified.
/// Returns file count.
fn copy_recursive(src: &Path, dst: &Path) -> Result<usize, String> {
    let meta = src.symlink_metadata().map_err(|e| e.to_string())?;
    if meta.file_type().is_symlink() {
        #[cfg(unix)]
        {
            let target = fs::read_link(src).map_err(|e| e.to_string())?;
            std::os::unix::fs::symlink(&target, dst).map_err(|e| e.to_string())?;
        }
        #[cfg(not(unix))]
        return Err("ERROR: symlink copy unsupported".into());
        if dst.symlink_metadata().is_err() {
            return Err(format!("ERROR: copy verification failed: {}", dst.display()));
        }
        return Ok(1);
    }
    if meta.is_dir() {
        fs::create_dir(dst).map_err(|e| e.to_string())?;
        let mut count = 0;
        for entry in fs::read_dir(src).map_err(|e| e.to_string())? {
            let entry = entry.map_err(|e| e.to_string())?;
            count += copy_recursive(&entry.path(), &dst.join(entry.file_name()))?;
        }
        if !dst.is_dir() {
            return Err(format!("ERROR: copy verification failed: {}", dst.display()));
        }
        return Ok(count);
    }
    let n = fs::copy(src, dst).map_err(|e| e.to_string())?;
    let dst_len = fs::metadata(dst).map(|m| m.len()).unwrap_or(u64::MAX);
    if dst_len != meta.len() || n != meta.len() {
        return Err(format!("ERROR: copy verification failed (size): {} -> {}",
                           src.display(), dst.display()));
    }
    Ok(1)
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let cmd = args.first().map(|s| s.as_str()).unwrap_or("");
    let a = args.get(1).map(|s| s.as_str()).unwrap_or("");
    let b = args.get(2).map(|s| s.as_str()).unwrap_or("");
    let out: Result<String, String> = (|| {
        match cmd {
            "list" => list(&guard(&expand(if a.is_empty() { "home" } else { a }), false)?),
            "find" => {
                if a.trim().is_empty() { return Err("ERROR: find needs a name".into()); }
                let mut hits = vec![];
                find(&home(), a, 4, &mut hits);
                Ok(if hits.is_empty() { format!("No file matching '{a}'") }
                   else { hits.join("\n") })
            }
            "info" => {
                let p = guard_lstat(&expand(a))?;
                let m = p.symlink_metadata()
                    .map_err(|_| format!("ERROR: not found: {}", p.display()))?;
                if m.file_type().is_symlink() {
                    let dest = fs::read_link(&p)
                        .map(|d| d.display().to_string())
                        .unwrap_or_else(|_| "?".into());
                    Ok(format!("🔗 symlink {} -> {} {}", p.display(), dest,
                               human_size(m.len())))
                } else {
                    Ok(format!("{} {} {}", if p.is_dir() { "📁" } else { "📄" },
                               p.display(), human_size(m.len())))
                }
            }
            "rename" | "move" => {
                if b.trim().is_empty() { return Err("ERROR: destination required".into()); }
                let src = guard_lstat(&expand(a))?;
                if src.symlink_metadata().is_err() {
                    return Err(format!("ERROR: not found: {}", src.display()));
                }
                let dst = dest_path(&src, b, true);
                guard_lstat(&dst)?;
                if normalize(&dst) == normalize(&src) {
                    return Err(format!("ERROR: source and destination are the same: {}", src.display()));
                }
                if dst.symlink_metadata().is_ok() {
                    return Err(format!("ERROR: destination exists: {}", dst.display()));
                }
                if let Some(parent) = dst.parent() {
                    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
                }
                fs::rename(&src, &dst).map_err(|e| e.to_string())?;
                if dst.symlink_metadata().is_err() || src.symlink_metadata().is_ok() {
                    return Err(format!("ERROR: {cmd} verification failed: {} -> {}",
                                       src.display(), dst.display()));
                }
                Ok(format!("✅ {} -> {} (verified)", src.display(), dst.display()))
            }
            "copy" => {
                if b.trim().is_empty() { return Err("ERROR: destination required".into()); }
                let src = guard(&expand(a), false)?;
                if src.symlink_metadata().is_err() {
                    return Err(format!("ERROR: not found: {}", src.display()));
                }
                let dst = dest_path(&src, b, false);
                guard_lstat(&dst)?;
                if normalize(&dst) == normalize(&src) {
                    return Err(format!("ERROR: source and destination are the same: {}", src.display()));
                }
                if src.is_dir() && normalize(&dst).starts_with(normalize(&src)) {
                    return Err(format!("ERROR: cannot copy a folder into itself: {} -> {}",
                                       src.display(), dst.display()));
                }
                if dst.symlink_metadata().is_ok() {
                    return Err(format!("ERROR: destination exists: {}", dst.display()));
                }
                if let Some(parent) = dst.parent() {
                    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
                }
                let count = copy_recursive(&src, &dst)?;
                Ok(format!("✅ Copied {} -> {} (verified {count} item(s))",
                           src.display(), dst.display()))
            }
            "trash" | "delete" => {
                // Protected TARGET itself blocked (.ssh, .config/grim,
                // browser-profile); symlink itself trashable (lstat).
                let raw = guard_lstat(&expand(a))?;
                if raw.symlink_metadata().is_err() {
                    return Err(format!("ERROR: not found: {}", raw.display()));
                }
                trash(&raw)
            }
            "mkdir" => {
                let p = normalize(&expand(a));
                guard(&p, true)?;
                if p.is_dir() {
                    return Ok(format!("📁 Folder already exists: {}", p.display()));
                }
                if p.symlink_metadata().is_ok() {
                    return Err(format!("ERROR: {} exists and is not a folder", p.display()));
                }
                fs::create_dir_all(&p).map_err(|e| e.to_string())?;
                if !p.is_dir() {
                    return Err(format!("ERROR: mkdir verification failed: {}", p.display()));
                }
                Ok(format!("📁 Created {}", p.display()))
            }
            "open" => {
                let p = guard(&expand(a), false)?;
                if p.symlink_metadata().is_err() {
                    return Err(format!("ERROR: not found: {}", p.display()));
                }
                Command::new("xdg-open").arg(&p)
                    .env("DISPLAY", env::var("DISPLAY").unwrap_or_else(|_| ":0".into()))
                    .spawn().map_err(|e| format!("ERROR: xdg-open failed: {e}"))?;
                Ok(format!("Opened {}", p.display()))
            }
            _ => Err("Usage: grim-files list|find|info|rename|move|copy|trash|mkdir|open <path> [dest]".into()),
        }
    })();
    match out {
        Ok(s) => println!("{s}"),
        Err(e) => { println!("{e}"); std::process::exit(1); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn expand_names() {
        assert!(expand("downloads").ends_with("Downloads"));
        assert!(expand("~/x.txt").ends_with("x.txt"));
    }
    #[test]
    fn expand_friendly_first_segment() {
        assert!(expand("desktop/x.txt").ends_with("Desktop/x.txt"));
        assert!(expand("~/desktop/x.txt").ends_with("Desktop/x.txt"));
        assert!(expand("DESKTOP/x.txt").ends_with("Desktop/x.txt"));
        assert!(expand("screenshots/a.png").ends_with("Pictures/Screenshots/a.png"));
        assert!(expand("trash").ends_with(".local/share/Trash/files"));
        assert!(expand("documents/y").ends_with("Documents/y"));
    }
    #[test]
    fn guard_blocks_system_and_protected_target() {
        assert!(guard(Path::new("/etc/passwd"), false).is_err());
        assert!(guard(&home(), true).is_err());
        assert!(guard_lstat(&home().join(".ssh")).is_err());
        assert!(guard_lstat(&home().join(".config/grim")).is_err());
        assert!(guard_lstat(&home().join(".local/share/grim/browser-profile")).is_err());
        assert!(guard_lstat(&home().join("Desktop/link")).is_ok());
    }
    #[test]
    fn rename_beside_source() {
        let src = home().join("Desktop/old.txt");
        assert!(dest_path(&src, "new", true).ends_with("Desktop/new.txt"));
        assert!(dest_path(&src, "new.md", true).ends_with("Desktop/new.md"));
        assert!(dest_path(&src, "downloads", true).ends_with("Downloads/old.txt"));
    }
    #[test]
    fn sizes() {
        assert_eq!(human_size(500), "500 B");
        assert_eq!(human_size(2048), "2.0 KB");
    }
}
