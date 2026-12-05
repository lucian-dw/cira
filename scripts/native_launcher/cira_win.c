/*
 * CIRA native thin-shell desktop launcher for Windows (Win32 Unicode).
 *
 * Fast path (<10 ms, 100% offline): verifies bundled payload SHA-256 stamp
 * against the local runtime venv and launches Python with CREATE_NO_WINDOW.
 * First-launch / upgrade path: shows a native Win32 progress window (suppressed
 * in --module / --smoke-test / --help modes), provisions official Astral uv +
 * Python 3.12 + CIRA into %LOCALAPPDATA%\CIRA\runtime, then starts CIRA.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>
#include <shellapi.h>
#include <shlobj.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define MAX_PATH_BUF 4096
#define MAX_CMD_BUF  32768
#define WM_SETUP_PROGRESS (WM_APP + 1)
#define WM_SETUP_DONE     (WM_APP + 2)

typedef struct {
    wchar_t exe_dir[MAX_PATH_BUF];
    wchar_t seed_dir[MAX_PATH_BUF];
    wchar_t payload_zip[MAX_PATH_BUF];
    wchar_t payload_sha[128];
    wchar_t deps_sha[128];
    wchar_t runtime_dir[MAX_PATH_BUF];
    wchar_t venv_dir[MAX_PATH_BUF];
    wchar_t venv_py[MAX_PATH_BUF];
    wchar_t src_dir[MAX_PATH_BUF];
    wchar_t log_path[MAX_PATH_BUF];
    int headless;
    HWND hwnd;
    HWND label;
    HWND progress;
    HANDLE log_file;
    int setup_ok;
    wchar_t error_msg[2048];
} LauncherState;

static int file_exists(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

static int dir_exists(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY);
}

static void ensure_dir_recursive(const wchar_t *path) {
    wchar_t buf[MAX_PATH_BUF];
    wcsncpy(buf, path, MAX_PATH_BUF - 1);
    buf[MAX_PATH_BUF - 1] = L'\0';
    for (wchar_t *p = buf; *p; p++) {
        if (*p == L'/' || *p == L'\\') {
            if (p == buf || (p == buf + 2 && buf[1] == L':')) continue;
            wchar_t saved = *p;
            *p = L'\0';
            CreateDirectoryW(buf, NULL);
            *p = saved;
        }
    }
    CreateDirectoryW(buf, NULL);
}

static int read_text_trimmed(const wchar_t *path, wchar_t *out, size_t out_cap) {
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    char raw[512];
    DWORD n = 0;
    BOOL ok = ReadFile(h, raw, sizeof(raw) - 1, &n, NULL);
    CloseHandle(h);
    if (!ok) return 0;
    raw[n] = '\0';
    while (n > 0 && (raw[n - 1] == '\r' || raw[n - 1] == '\n' || raw[n - 1] == ' ' || raw[n - 1] == '\t')) {
        raw[--n] = '\0';
    }
    int converted = MultiByteToWideChar(CP_UTF8, 0, raw, -1, out, (int)out_cap);
    return converted > 0;
}

static int write_text_atomic(const wchar_t *path, const wchar_t *text) {
    wchar_t tmp[MAX_PATH_BUF];
    _snwprintf(tmp, MAX_PATH_BUF - 1, L"%ls.tmp.%lu", path, (unsigned long)GetCurrentProcessId());
    tmp[MAX_PATH_BUF - 1] = L'\0';
    char utf8[512];
    int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, utf8, sizeof(utf8) - 2, NULL, NULL);
    if (n <= 0) return 0;
    utf8[n - 1] = '\n';
    HANDLE h = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    DWORD written = 0;
    BOOL ok = WriteFile(h, utf8, (DWORD)n, &written, NULL);
    CloseHandle(h);
    if (!ok) {
        DeleteFileW(tmp);
        return 0;
    }
    if (!MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(tmp);
        return 0;
    }
    return 1;
}

static void write_stderr_w(const wchar_t *msg) {
    char utf8[4096];
    int n = WideCharToMultiByte(CP_UTF8, 0, msg, -1, utf8, sizeof(utf8) - 2, NULL, NULL);
    if (n <= 1) return;
    utf8[n - 1] = '\n';
    HANDLE hErr = GetStdHandle(STD_ERROR_HANDLE);
    if (hErr && hErr != INVALID_HANDLE_VALUE) {
        DWORD w = 0;
        WriteFile(hErr, utf8, (DWORD)n, &w, NULL);
    }
}

static void log_line(LauncherState *st, const wchar_t *msg) {
    char utf8[4096];
    int n = WideCharToMultiByte(CP_UTF8, 0, msg, -1, utf8, sizeof(utf8) - 2, NULL, NULL);
    if (n <= 1) return;
    utf8[n - 1] = '\n';
    if (st->headless) {
        HANDLE hErr = GetStdHandle(STD_ERROR_HANDLE);
        if (hErr && hErr != INVALID_HANDLE_VALUE) {
            DWORD w = 0;
            WriteFile(hErr, "[CIRA] ", 7, &w, NULL);
            WriteFile(hErr, utf8, (DWORD)n, &w, NULL);
        }
    }
    if (st->log_file != INVALID_HANDLE_VALUE) {
        DWORD w = 0;
        WriteFile(st->log_file, utf8, (DWORD)n, &w, NULL);
    }
}

static void set_progress(LauncherState *st, int pct, const wchar_t *status) {
    log_line(st, status);
    if (st->hwnd) {
        wchar_t *copy = _wcsdup(status);
        if (!PostMessageW(st->hwnd, WM_SETUP_PROGRESS, (WPARAM)pct, (LPARAM)copy)) {
            free(copy);
        }
    }
}

static int append_str(wchar_t *dst, size_t cap, size_t *pos, const wchar_t *src) {
    size_t len = wcslen(src);
    if (*pos + len >= cap) return 0;
    wmemcpy(dst + *pos, src, len);
    *pos += len;
    dst[*pos] = L'\0';
    return 1;
}

static int append_quoted(wchar_t *dst, size_t cap, size_t *pos, const wchar_t *arg) {
    if (*pos > 0 && !append_str(dst, cap, pos, L" ")) return 0;
    int need_quotes = (*arg == L'\0');
    for (const wchar_t *p = arg; *p; p++) {
        if (*p == L' ' || *p == L'\t' || *p == L'\n' || *p == L'\v' || *p == L'"') {
            need_quotes = 1;
            break;
        }
    }
    if (!need_quotes) return append_str(dst, cap, pos, arg);
    if (!append_str(dst, cap, pos, L"\"")) return 0;
    for (const wchar_t *p = arg; *p; p++) {
        size_t bs = 0;
        while (*p == L'\\') { bs++; p++; }
        if (*p == L'\0') {
            for (size_t i = 0; i < bs * 2; i++) if (!append_str(dst, cap, pos, L"\\")) return 0;
            break;
        } else if (*p == L'"') {
            for (size_t i = 0; i < bs * 2 + 1; i++) if (!append_str(dst, cap, pos, L"\\")) return 0;
            if (!append_str(dst, cap, pos, L"\"")) return 0;
        } else {
            for (size_t i = 0; i < bs; i++) if (!append_str(dst, cap, pos, L"\\")) return 0;
            wchar_t ch[2] = { *p, L'\0' };
            if (!append_str(dst, cap, pos, ch)) return 0;
        }
    }
    return append_str(dst, cap, pos, L"\"");
}

static void propagate_system_proxy(void) {
    wchar_t existing[64];
    if (GetEnvironmentVariableW(L"HTTPS_PROXY", existing, 64) > 0 ||
        GetEnvironmentVariableW(L"https_proxy", existing, 64) > 0) {
        return;
    }
    HKEY key = NULL;
    if (RegOpenKeyExW(HKEY_CURRENT_USER,
                      L"Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings",
                      0, KEY_READ, &key) != ERROR_SUCCESS) {
        return;
    }
    DWORD enabled = 0, sz = sizeof(enabled);
    if (RegQueryValueExW(key, L"ProxyEnable", NULL, NULL, (LPBYTE)&enabled, &sz) == ERROR_SUCCESS && enabled == 1) {
        wchar_t server[512];
        DWORD ssz = sizeof(server);
        if (RegQueryValueExW(key, L"ProxyServer", NULL, NULL, (LPBYTE)server, &ssz) == ERROR_SUCCESS && server[0]) {
            wchar_t proxy_url[600] = {0};
            if (wcschr(server, L'=') == NULL) {
                if (wcsstr(server, L"://")) {
                    wcsncpy(proxy_url, server, 599);
                } else {
                    _snwprintf(proxy_url, 599, L"http://%ls", server);
                }
            } else {
                wchar_t *https = wcsstr(server, L"https=");
                wchar_t *http = wcsstr(server, L"http=");
                wchar_t *pick = https ? (https + 6) : (http ? (http + 5) : NULL);
                if (pick) {
                    wchar_t *semi = wcschr(pick, L';');
                    if (semi) *semi = L'\0';
                    if (wcsstr(pick, L"://")) {
                        wcsncpy(proxy_url, pick, 599);
                    } else {
                        _snwprintf(proxy_url, 599, L"http://%ls", pick);
                    }
                }
            }
            if (proxy_url[0]) {
                SetEnvironmentVariableW(L"HTTP_PROXY", proxy_url);
                SetEnvironmentVariableW(L"HTTPS_PROXY", proxy_url);
                wchar_t existing_no[64];
                if (GetEnvironmentVariableW(L"NO_PROXY", existing_no, 64) == 0 &&
                    GetEnvironmentVariableW(L"no_proxy", existing_no, 64) == 0) {
                    SetEnvironmentVariableW(L"NO_PROXY", L"127.0.0.1,localhost,::1");
                }
            }
        }
    }
    RegCloseKey(key);
}

static DWORD run_hidden(LauncherState *st, wchar_t *cmdline) {
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    ZeroMemory(&pi, sizeof(pi));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;

    HANDLE nul_in = INVALID_HANDLE_VALUE;
    BOOL inherit = FALSE;
    if (st->log_file != INVALID_HANDLE_VALUE) {
        SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
        nul_in = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
        si.dwFlags |= STARTF_USESTDHANDLES;
        si.hStdInput = nul_in;
        si.hStdOutput = st->log_file;
        si.hStdError = st->log_file;
        inherit = TRUE;
    }

    DWORD rc = 1;
    if (CreateProcessW(NULL, cmdline, NULL, NULL, inherit, CREATE_NO_WINDOW,
                       NULL, st->runtime_dir, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &rc);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        rc = GetLastError();
    }
    if (nul_in != INVALID_HANDLE_VALUE) CloseHandle(nul_in);
    return rc;
}

static int ensure_uv(LauncherState *st, wchar_t *uv_out, size_t uv_cap) {
    if (SearchPathW(NULL, L"uv.exe", NULL, (DWORD)uv_cap, uv_out, NULL) > 0) {
        return 1;
    }
    wchar_t tools_dir[MAX_PATH_BUF];
    _snwprintf(tools_dir, MAX_PATH_BUF - 1, L"%ls\\tools", st->runtime_dir);
    tools_dir[MAX_PATH_BUF - 1] = L'\0';
    ensure_dir_recursive(tools_dir);
    _snwprintf(uv_out, uv_cap - 1, L"%ls\\uv.exe", tools_dir);
    uv_out[uv_cap - 1] = L'\0';
    if (file_exists(uv_out)) return 1;

    set_progress(st, 12, L"正在下载官方 uv 环境工具...");
    SYSTEM_INFO sysinfo;
    GetNativeSystemInfo(&sysinfo);
    const wchar_t *arch = (sysinfo.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_ARM64)
                          ? L"aarch64" : L"x86_64";
    wchar_t url[512];
    _snwprintf(url, 511,
               L"https://github.com/astral-sh/uv/releases/latest/download/uv-%ls-pc-windows-msvc.zip",
               arch);
    url[511] = L'\0';

    SetEnvironmentVariableW(L"CIRA_UV_URL", url);
    SetEnvironmentVariableW(L"CIRA_UV_DEST", uv_out);
    SetEnvironmentVariableW(L"CIRA_UV_DIR", tools_dir);

    const wchar_t *ps_script =
        L"$ErrorActionPreference='Stop';"
        L"[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;"
        L"Add-Type -AssemblyName System.IO.Compression.FileSystem;"
        L"$tmp=Join-Path $env:CIRA_UV_DIR ('dl-'+[Guid]::NewGuid().ToString('N'));"
        L"New-Item -ItemType Directory -Force -Path $tmp | Out-Null;"
        L"try {"
        L"  $zip=Join-Path $tmp 'uv.zip';"
        L"  Invoke-WebRequest -UseBasicParsing -Uri $env:CIRA_UV_URL -OutFile $zip;"
        L"  [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $tmp);"
        L"  $bin=Get-ChildItem -LiteralPath $tmp -Filter 'uv.exe' -Recurse | Select-Object -First 1;"
        L"  if(-not $bin){throw 'uv.exe not found in archive'};"
        L"  Copy-Item -LiteralPath $bin.FullName -Destination $env:CIRA_UV_DEST -Force;"
        L"} finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }";

    wchar_t cmd[MAX_CMD_BUF];
    size_t pos = 0;
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"powershell.exe");
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"-NoProfile");
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"-NonInteractive");
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"-ExecutionPolicy");
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"Bypass");
    append_quoted(cmd, MAX_CMD_BUF, &pos, L"-Command");
    append_quoted(cmd, MAX_CMD_BUF, &pos, ps_script);

    if (run_hidden(st, cmd) != 0 || !file_exists(uv_out)) {
        _snwprintf(st->error_msg, 2047,
                   L"无法下载官方 uv 环境工具，请检查网络连接后重试。\n日志：%ls", st->log_path);
        return 0;
    }
    return 1;
}

static int provision_runtime(LauncherState *st) {
    ensure_dir_recursive(st->runtime_dir);
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    st->log_file = CreateFileW(st->log_path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                               &sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);

    propagate_system_proxy();

    wchar_t uv_py_dir[MAX_PATH_BUF], uv_bin_dir[MAX_PATH_BUF], uv_cache_dir[MAX_PATH_BUF];
    _snwprintf(uv_py_dir, MAX_PATH_BUF - 1, L"%ls\\python", st->runtime_dir);
    _snwprintf(uv_bin_dir, MAX_PATH_BUF - 1, L"%ls\\bin", st->runtime_dir);
    _snwprintf(uv_cache_dir, MAX_PATH_BUF - 1, L"%ls\\uv-cache", st->runtime_dir);
    uv_py_dir[MAX_PATH_BUF - 1] = uv_bin_dir[MAX_PATH_BUF - 1] = uv_cache_dir[MAX_PATH_BUF - 1] = L'\0';
    SetEnvironmentVariableW(L"UV_PYTHON_INSTALL_DIR", uv_py_dir);
    SetEnvironmentVariableW(L"UV_PYTHON_BIN_DIR", uv_bin_dir);
    SetEnvironmentVariableW(L"UV_CACHE_DIR", uv_cache_dir);
    SetEnvironmentVariableW(L"UV_PYTHON_PREFERENCE", L"only-managed");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");

    wchar_t uv_exe[MAX_PATH_BUF];
    if (!ensure_uv(st, uv_exe, MAX_PATH_BUF)) return 0;

    int had_venv = file_exists(st->venv_py);
    if (!had_venv) {
        set_progress(st, 30, L"正在准备独立 Python 3.12 运行时...");
        wchar_t cmd[MAX_CMD_BUF];
        size_t pos = 0;
        append_quoted(cmd, MAX_CMD_BUF, &pos, uv_exe);
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"python");
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"install");
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"3.12");
        if (run_hidden(st, cmd) != 0) {
            _snwprintf(st->error_msg, 2047,
                       L"Python 3.12 运行时准备失败，请检查网络连接后重试。\n日志：%ls", st->log_path);
            return 0;
        }

        set_progress(st, 45, L"正在创建 CIRA 隔离虚拟环境...");
        pos = 0;
        append_quoted(cmd, MAX_CMD_BUF, &pos, uv_exe);
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"venv");
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"--python");
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"3.12");
        append_quoted(cmd, MAX_CMD_BUF, &pos, st->venv_dir);
        if (run_hidden(st, cmd) != 0 || !file_exists(st->venv_py)) {
            _snwprintf(st->error_msg, 2047,
                       L"无法创建 CIRA 独立虚拟环境。\n日志：%ls", st->log_path);
            return 0;
        }
    }

    set_progress(st, 60, L"正在解压 CIRA 核心与界面资源...");
    {
        SetEnvironmentVariableW(L"CIRA_STAGE_ZIP", st->payload_zip);
        SetEnvironmentVariableW(L"CIRA_STAGE_DST", st->src_dir);
        const wchar_t *extract_py =
            L"import os, shutil, zipfile; from pathlib import Path; "
            L"dst = Path(os.environ['CIRA_STAGE_DST']); "
            L"stg = dst.with_name(dst.name + '.staging'); "
            L"old = dst.with_name(dst.name + '.old'); "
            L"shutil.rmtree(stg, ignore_errors=True); "
            L"shutil.rmtree(old, ignore_errors=True); "
            L"stg.mkdir(parents=True, exist_ok=True); "
            L"z = zipfile.ZipFile(os.environ['CIRA_STAGE_ZIP']); z.extractall(stg); z.close(); "
            L"\ntry:\n"
            L" if dst.exists(): dst.rename(old)\n"
            L" stg.rename(dst)\n"
            L"except OSError:\n"
            L" shutil.copytree(stg, dst, dirs_exist_ok=True)\n"
            L" shutil.rmtree(stg, ignore_errors=True)\n"
            L"shutil.rmtree(old, ignore_errors=True)\n";
        wchar_t cmd[MAX_CMD_BUF];
        size_t pos = 0;
        append_quoted(cmd, MAX_CMD_BUF, &pos, st->venv_py);
        append_quoted(cmd, MAX_CMD_BUF, &pos, L"-c");
        append_quoted(cmd, MAX_CMD_BUF, &pos, extract_py);
        if (run_hidden(st, cmd) != 0) {
            _snwprintf(st->error_msg, 2047,
                       L"无法解压 CIRA 应用载荷。\n日志：%ls", st->log_path);
            return 0;
        }
    }

    set_progress(st, 78, L"正在安装科学计算与桌面组件（首次约需 15–40 秒）...");
    {
        wchar_t deps_file[MAX_PATH_BUF], installed_deps[128] = {0};
        _snwprintf(deps_file, MAX_PATH_BUF - 1, L"%ls\\deps.txt", st->runtime_dir);
        deps_file[MAX_PATH_BUF - 1] = L'\0';
        int deps_same = had_venv && st->deps_sha[0] &&
                        read_text_trimmed(deps_file, installed_deps, 128) &&
                        wcscmp(installed_deps, st->deps_sha) == 0;

        wchar_t pkg_spec[MAX_PATH_BUF];
        _snwprintf(pkg_spec, MAX_PATH_BUF - 1, L"%ls[desktop]", st->src_dir);
        pkg_spec[MAX_PATH_BUF - 1] = L'\0';

        DWORD rc = 1;
        if (deps_same) {
            wchar_t cmd[MAX_CMD_BUF];
            size_t pos = 0;
            append_quoted(cmd, MAX_CMD_BUF, &pos, uv_exe);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"pip");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"install");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"--offline");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"--python");
            append_quoted(cmd, MAX_CMD_BUF, &pos, st->venv_py);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"-e");
            append_quoted(cmd, MAX_CMD_BUF, &pos, pkg_spec);
            rc = run_hidden(st, cmd);
        }
        if (rc != 0) {
            wchar_t cmd[MAX_CMD_BUF];
            size_t pos = 0;
            append_quoted(cmd, MAX_CMD_BUF, &pos, uv_exe);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"pip");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"install");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"--python");
            append_quoted(cmd, MAX_CMD_BUF, &pos, st->venv_py);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"-e");
            append_quoted(cmd, MAX_CMD_BUF, &pos, pkg_spec);
            rc = run_hidden(st, cmd);
        }
        if (rc != 0) {
            set_progress(st, 84, L"默认源受限，正在切换国内镜像重试...");
            wchar_t cmd[MAX_CMD_BUF];
            size_t pos = 0;
            append_quoted(cmd, MAX_CMD_BUF, &pos, uv_exe);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"pip");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"install");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"--index-url");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"https://pypi.tuna.tsinghua.edu.cn/simple");
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"--python");
            append_quoted(cmd, MAX_CMD_BUF, &pos, st->venv_py);
            append_quoted(cmd, MAX_CMD_BUF, &pos, L"-e");
            append_quoted(cmd, MAX_CMD_BUF, &pos, pkg_spec);
            rc = run_hidden(st, cmd);
        }
        if (rc != 0) {
            _snwprintf(st->error_msg, 2047,
                       L"依赖安装失败，请检查网络连接后重新打开 CIRA。\n日志：%ls", st->log_path);
            return 0;
        }
        if (st->deps_sha[0]) write_text_atomic(deps_file, st->deps_sha);
    }

    wchar_t stamp_file[MAX_PATH_BUF];
    _snwprintf(stamp_file, MAX_PATH_BUF - 1, L"%ls\\stamp.txt", st->runtime_dir);
    stamp_file[MAX_PATH_BUF - 1] = L'\0';
    write_text_atomic(stamp_file, st->payload_sha);

    set_progress(st, 100, L"准备完成，正在打开 CIRA...");
    return 1;
}

static DWORD WINAPI setup_thread_proc(LPVOID param) {
    LauncherState *st = (LauncherState *)param;
    st->setup_ok = provision_runtime(st);
    if (st->log_file != INVALID_HANDLE_VALUE) {
        CloseHandle(st->log_file);
        st->log_file = INVALID_HANDLE_VALUE;
    }
    if (st->hwnd) PostMessageW(st->hwnd, WM_SETUP_DONE, 0, 0);
    return 0;
}

static HBRUSH g_bg_brush = NULL;
static HFONT g_title_font = NULL;
static HFONT g_body_font = NULL;

static LRESULT CALLBACK splash_wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    LauncherState *st = (LauncherState *)GetWindowLongPtrW(hwnd, GWLP_USERDATA);
    switch (msg) {
        case WM_CREATE: {
            CREATESTRUCTW *cs = (CREATESTRUCTW *)lp;
            st = (LauncherState *)cs->lpCreateParams;
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, (LONG_PTR)st);
            return 0;
        }
        case WM_CTLCOLORSTATIC: {
            HDC hdc = (HDC)wp;
            SetBkColor(hdc, RGB(255, 255, 255));
            SetTextColor(hdc, RGB(30, 39, 35));
            return (LRESULT)g_bg_brush;
        }
        case WM_SETUP_PROGRESS: {
            wchar_t *text = (wchar_t *)lp;
            if (st && st->label && text) SetWindowTextW(st->label, text);
            if (st && st->progress) SendMessageW(st->progress, PBM_SETPOS, wp, 0);
            free(text);
            return 0;
        }
        case WM_SETUP_DONE:
            DestroyWindow(hwnd);
            return 0;
        case WM_CLOSE:
            return 0; /* Let provisioning finish cleanly */
        case WM_DESTROY:
            PostQuitMessage(0);
            return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

static int run_splash_setup(LauncherState *st, HINSTANCE hinst) {
    INITCOMMONCONTROLSEX icc = { sizeof(icc), ICC_PROGRESS_CLASS };
    InitCommonControlsEx(&icc);

    g_bg_brush = CreateSolidBrush(RGB(255, 255, 255));
    WNDCLASSEXW wc = {0};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = splash_wnd_proc;
    wc.hInstance = hinst;
    wc.hIcon = LoadIconW(hinst, MAKEINTRESOURCEW(1));
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW);
    wc.hbrBackground = g_bg_brush;
    wc.lpszClassName = L"CiraSetupWindow";
    RegisterClassExW(&wc);

    HDC screen = GetDC(NULL);
    int dpi = GetDeviceCaps(screen, LOGPIXELSX);
    ReleaseDC(NULL, screen);
    if (dpi <= 0) dpi = 96;
    #define SC(v) MulDiv((v), dpi, 96)

    int w = SC(440), h = SC(176);
    int x = (GetSystemMetrics(SM_CXSCREEN) - w) / 2;
    int y = (GetSystemMetrics(SM_CYSCREEN) - h) / 2;

    HWND hwnd = CreateWindowExW(
        WS_EX_APPWINDOW, L"CiraSetupWindow", L"CIRA",
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU,
        x, y, w, h, NULL, NULL, hinst, st);
    st->hwnd = hwnd;

    g_title_font = CreateFontW(-SC(18), 0, 0, 0, FW_SEMIBOLD, 0, 0, 0,
                               DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    g_body_font = CreateFontW(-SC(12), 0, 0, 0, FW_NORMAL, 0, 0, 0,
                              DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

    HWND icon_ctl = CreateWindowExW(0, L"STATIC", NULL, WS_CHILD | WS_VISIBLE | SS_ICON,
                                    SC(24), SC(22), SC(36), SC(36), hwnd, NULL, hinst, NULL);
    HICON big_icon = (HICON)LoadImageW(hinst, MAKEINTRESOURCEW(1), IMAGE_ICON, SC(36), SC(36), 0);
    if (big_icon) SendMessageW(icon_ctl, STM_SETICON, (WPARAM)big_icon, 0);

    HWND title_ctl = CreateWindowExW(0, L"STATIC", L"CIRA", WS_CHILD | WS_VISIBLE,
                                     SC(72), SC(20), SC(340), SC(26), hwnd, NULL, hinst, NULL);
    SendMessageW(title_ctl, WM_SETFONT, (WPARAM)g_title_font, TRUE);

    st->label = CreateWindowExW(0, L"STATIC", L"正在准备独立科研运行环境（仅首次启动需要联网）...",
                                WS_CHILD | WS_VISIBLE,
                                SC(72), SC(48), SC(344), SC(36), hwnd, NULL, hinst, NULL);
    SendMessageW(st->label, WM_SETFONT, (WPARAM)g_body_font, TRUE);

    st->progress = CreateWindowExW(0, PROGRESS_CLASSW, NULL,
                                   WS_CHILD | WS_VISIBLE | PBS_SMOOTH,
                                   SC(24), SC(98), SC(392), SC(16), hwnd, NULL, hinst, NULL);
    SendMessageW(st->progress, PBM_SETRANGE, 0, MAKELPARAM(0, 100));
    SendMessageW(st->progress, PBM_SETPOS, 5, 0);

    ShowWindow(hwnd, SW_SHOW);
    UpdateWindow(hwnd);

    HANDLE th = CreateThread(NULL, 0, setup_thread_proc, st, 0, NULL);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (th) {
        WaitForSingleObject(th, INFINITE);
        CloseHandle(th);
    }
    if (g_title_font) DeleteObject(g_title_font);
    if (g_body_font) DeleteObject(g_body_font);
    if (g_bg_brush) DeleteObject(g_bg_brush);
    #undef SC
    return st->setup_ok;
}

int WINAPI wWinMain(HINSTANCE hinst, HINSTANCE prev, LPWSTR cmdline, int show) {
    (void)prev; (void)cmdline; (void)show;
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return 1;

    LauncherState *st = (LauncherState *)calloc(1, sizeof(LauncherState));
    if (!st) { LocalFree(argv); return 1; }
    st->log_file = INVALID_HANDLE_VALUE;

    int is_module = 0;
    for (int i = 1; i < argc; i++) {
        if (wcscmp(argv[i], L"--module") == 0) {
            is_module = 1;
            st->headless = 1;
        } else if (wcscmp(argv[i], L"--help") == 0 || wcscmp(argv[i], L"-h") == 0 ||
                   wcscmp(argv[i], L"--smoke-test") == 0 ||
                   wcscmp(argv[i], L"--connection-smoke-test") == 0) {
            st->headless = 1;
        }
    }

    if (is_module) {
        HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
        if (hOut == NULL || hOut == INVALID_HANDLE_VALUE) {
            AttachConsole(ATTACH_PARENT_PROCESS);
        }
    }

    GetModuleFileNameW(NULL, st->exe_dir, MAX_PATH_BUF - 1);
    wchar_t *slash = wcsrchr(st->exe_dir, L'\\');
    if (slash) *slash = L'\0';

    _snwprintf(st->seed_dir, MAX_PATH_BUF - 1, L"%ls\\_internal\\cira_seed", st->exe_dir);
    _snwprintf(st->payload_zip, MAX_PATH_BUF - 1, L"%ls\\server-payload.zip", st->seed_dir);
    wchar_t payload_sha_path[MAX_PATH_BUF], deps_sha_path[MAX_PATH_BUF];
    _snwprintf(payload_sha_path, MAX_PATH_BUF - 1, L"%ls\\payload.sha256", st->seed_dir);
    _snwprintf(deps_sha_path, MAX_PATH_BUF - 1, L"%ls\\deps.sha256", st->seed_dir);

    if (!file_exists(st->payload_zip) || !read_text_trimmed(payload_sha_path, st->payload_sha, 128)) {
        const wchar_t *msg = L"CIRA 安装包不完整：缺少 _internal\\cira_seed\\server-payload.zip。请重新解压或重新安装。";
        if (st->headless) write_stderr_w(msg);
        else MessageBoxW(NULL, msg, L"CIRA", MB_ICONERROR | MB_OK);
        free(st); LocalFree(argv);
        return 1;
    }
    read_text_trimmed(deps_sha_path, st->deps_sha, 128);

    if (GetEnvironmentVariableW(L"CIRA_RUNTIME_DIR", st->runtime_dir, MAX_PATH_BUF - 1) == 0) {
        wchar_t local_app[MAX_PATH_BUF] = {0};
        if (GetEnvironmentVariableW(L"LOCALAPPDATA", local_app, MAX_PATH_BUF - 1) == 0) {
            SHGetFolderPathW(NULL, CSIDL_LOCAL_APPDATA, NULL, 0, local_app);
        }
        _snwprintf(st->runtime_dir, MAX_PATH_BUF - 1, L"%ls\\CIRA\\runtime", local_app);
    }
    _snwprintf(st->venv_dir, MAX_PATH_BUF - 1, L"%ls\\venv", st->runtime_dir);
    _snwprintf(st->venv_py, MAX_PATH_BUF - 1, L"%ls\\Scripts\\python.exe", st->venv_dir);
    _snwprintf(st->src_dir, MAX_PATH_BUF - 1, L"%ls\\src", st->runtime_dir);
    _snwprintf(st->log_path, MAX_PATH_BUF - 1, L"%ls\\setup.log", st->runtime_dir);

    wchar_t stamp_path[MAX_PATH_BUF], stamp_val[128] = {0}, pyproject_path[MAX_PATH_BUF];
    _snwprintf(stamp_path, MAX_PATH_BUF - 1, L"%ls\\stamp.txt", st->runtime_dir);
    _snwprintf(pyproject_path, MAX_PATH_BUF - 1, L"%ls\\pyproject.toml", st->src_dir);

    int ready = file_exists(st->venv_py) && file_exists(pyproject_path) &&
                read_text_trimmed(stamp_path, stamp_val, 128) &&
                wcscmp(stamp_val, st->payload_sha) == 0;

    if (!ready) {
        int ok = st->headless ? provision_runtime(st) : run_splash_setup(st, hinst);
        if (st->log_file != INVALID_HANDLE_VALUE) {
            CloseHandle(st->log_file);
            st->log_file = INVALID_HANDLE_VALUE;
        }
        if (!ok) {
            const wchar_t *msg = st->error_msg[0] ? st->error_msg : L"CIRA 运行环境初始化失败。";
            if (st->headless) write_stderr_w(msg);
            else MessageBoxW(NULL, msg, L"CIRA", MB_ICONERROR | MB_OK);
            free(st); LocalFree(argv);
            return 1;
        }
    }

    propagate_system_proxy();
    SetEnvironmentVariableW(L"CIRA_BUNDLED_PAYLOAD", st->payload_zip);
    SetEnvironmentVariableW(L"CIRA_NATIVE_SHELL", L"1");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");

    wchar_t *launch_cmd = (wchar_t *)calloc(MAX_CMD_BUF, sizeof(wchar_t));
    if (!launch_cmd) { free(st); LocalFree(argv); return 1; }
    size_t pos = 0;
    append_quoted(launch_cmd, MAX_CMD_BUF, &pos, st->venv_py);
    if (is_module && argc >= 3) {
        append_quoted(launch_cmd, MAX_CMD_BUF, &pos, L"-m");
        for (int i = 2; i < argc; i++) {
            append_quoted(launch_cmd, MAX_CMD_BUF, &pos, argv[i]);
        }
    } else {
        append_quoted(launch_cmd, MAX_CMD_BUF, &pos, L"-m");
        append_quoted(launch_cmd, MAX_CMD_BUF, &pos, L"cira.native_app");
        for (int i = 1; i < argc; i++) {
            append_quoted(launch_cmd, MAX_CMD_BUF, &pos, argv[i]);
        }
    }

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    ZeroMemory(&pi, sizeof(pi));
    si.cb = sizeof(si);

    HANDLE nul_handle = INVALID_HANDLE_VALUE;
    DWORD flags = 0;
    BOOL inherit = FALSE;
    if (is_module) {
        HANDLE hIn = GetStdHandle(STD_INPUT_HANDLE);
        HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
        HANDLE hErr = GetStdHandle(STD_ERROR_HANDLE);
        if ((hOut && hOut != INVALID_HANDLE_VALUE) || (hErr && hErr != INVALID_HANDLE_VALUE)) {
            si.dwFlags |= STARTF_USESTDHANDLES;
            si.hStdInput = hIn;
            si.hStdOutput = hOut;
            si.hStdError = hErr;
            inherit = TRUE;
        }
        if (GetConsoleWindow() == NULL) {
            flags = CREATE_NO_WINDOW;
        }
    } else {
        SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
        nul_handle = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE,
                                 FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
        if (nul_handle != INVALID_HANDLE_VALUE) {
            si.dwFlags |= STARTF_USESTDHANDLES;
            si.hStdInput = nul_handle;
            si.hStdOutput = nul_handle;
            si.hStdError = nul_handle;
            inherit = TRUE;
        }
        flags = CREATE_NO_WINDOW;
    }

    DWORD exit_code = 1;
    if (CreateProcessW(NULL, launch_cmd, NULL, NULL, inherit, flags, NULL, NULL, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        GetExitCodeProcess(pi.hProcess, &exit_code);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        wchar_t err[512];
        _snwprintf(err, 511, L"无法启动 CIRA 运行时 (error %lu)。", (unsigned long)GetLastError());
        if (st->headless) write_stderr_w(err);
        else MessageBoxW(NULL, err, L"CIRA", MB_ICONERROR | MB_OK);
    }
    if (nul_handle != INVALID_HANDLE_VALUE) CloseHandle(nul_handle);
    free(launch_cmd);
    free(st);
    LocalFree(argv);
    return (int)exit_code;
}
