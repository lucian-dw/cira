/*
 * CIRA native thin-shell desktop launcher for Linux (POSIX C).
 *
 * Fast path (<5 ms, 100% offline): verifies bundled payload SHA-256 stamp
 * against ${XDG_CACHE_HOME:-~/.cache}/cira/runtime and execv's the isolated
 * Python 3.12 venv directly.
 * First-launch / upgrade path: optionally shows a native zenity progress bar
 * when running in a graphical desktop session (suppressed in --module /
 * --smoke-test / --help modes), provisions official Astral uv + Python 3.12 +
 * CIRA[desktop-linux], then execv's the app seamlessly.
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

static int file_exists(const char *path) {
    struct stat st;
    return path && stat(path, &st) == 0 && S_ISREG(st.st_mode);
}

static void mkdir_p(const char *dir) {
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof(tmp), "%s", dir);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    mkdir(tmp, 0755);
}

static int read_trimmed(const char *path, char *out, size_t cap) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    size_t n = fread(out, 1, cap - 1, f);
    fclose(f);
    out[n] = '\0';
    while (n > 0 && (out[n - 1] == '\n' || out[n - 1] == '\r' || out[n - 1] == ' ' || out[n - 1] == '\t')) {
        out[--n] = '\0';
    }
    return n > 0;
}

static int write_atomic(const char *path, const char *text) {
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof(tmp), "%s.tmp.%ld", path, (long)getpid());
    FILE *f = fopen(tmp, "wb");
    if (!f) return 0;
    fprintf(f, "%s\n", text);
    fclose(f);
    if (rename(tmp, path) != 0) {
        unlink(tmp);
        return 0;
    }
    return 1;
}

static int find_in_path(const char *name, char *out, size_t cap) {
    const char *path_env = getenv("PATH");
    if (!path_env) return 0;
    char *copy = strdup(path_env);
    if (!copy) return 0;
    int found = 0;
    for (char *tok = strtok(copy, ":"); tok; tok = strtok(NULL, ":")) {
        if (!*tok) continue;
        snprintf(out, cap, "%s/%s", tok, name);
        if (access(out, X_OK) == 0 && file_exists(out)) {
            found = 1;
            break;
        }
    }
    free(copy);
    return found;
}

static int run_cmd(char *const argv[], FILE *logf) {
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        if (logf) {
            int fd = fileno(logf);
            dup2(fd, STDOUT_FILENO);
            dup2(fd, STDERR_FILENO);
        }
        execvp(argv[0], argv);
        _exit(127);
    }
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) return -1;
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}

static void report(FILE *logf, FILE *zenity_pipe, int headless, int pct, const char *msg) {
    if (headless) fprintf(stderr, "[CIRA] %s\n", msg);
    if (logf) {
        fprintf(logf, "[CIRA] %s\n", msg);
        fflush(logf);
    }
    if (zenity_pipe) {
        fprintf(zenity_pipe, "%d\n# %s\n", pct, msg);
        fflush(zenity_pipe);
    }
}

static int ensure_uv(const char *runtime_dir, char *uv_out, size_t cap,
                     FILE *logf, FILE *zenity_pipe, int headless) {
    if (find_in_path("uv", uv_out, cap)) return 1;
    char tools_dir[PATH_MAX];
    snprintf(tools_dir, sizeof(tools_dir), "%s/tools", runtime_dir);
    mkdir_p(tools_dir);
    snprintf(uv_out, cap, "%s/uv", tools_dir);
    if (access(uv_out, X_OK) == 0 && file_exists(uv_out)) return 1;

    report(logf, zenity_pipe, headless, 12, "正在下载官方 uv 环境工具...");
    struct utsname un;
    uname(&un);
    const char *arch = (strcmp(un.machine, "aarch64") == 0 || strcmp(un.machine, "arm64") == 0)
                       ? "aarch64" : "x86_64";
    char url[512], target[64];
    snprintf(target, sizeof(target), "%s-unknown-linux-gnu", arch);
    snprintf(url, sizeof(url),
             "https://github.com/astral-sh/uv/releases/latest/download/uv-%s.tar.gz", target);

    char dl_dir[PATH_MAX], tarball[PATH_MAX], extracted[PATH_MAX];
    snprintf(dl_dir, sizeof(dl_dir), "%s/dl-%ld", tools_dir, (long)getpid());
    mkdir_p(dl_dir);
    snprintf(tarball, sizeof(tarball), "%s/uv.tar.gz", dl_dir);
    snprintf(extracted, sizeof(extracted), "%s/uv-%s/uv", dl_dir, target);

    char tool[PATH_MAX];
    int rc = 1;
    if (find_in_path("curl", tool, sizeof(tool))) {
        char *dl[] = { tool, "--fail", "--location", "--proto", "=https", "--tlsv1.2", url, "-o", tarball, NULL };
        rc = run_cmd(dl, logf);
    } else if (find_in_path("wget", tool, sizeof(tool))) {
        char *dl[] = { tool, "--https-only", url, "-O", tarball, NULL };
        rc = run_cmd(dl, logf);
    }
    if (rc == 0) {
        char *untar[] = { "tar", "-xzf", tarball, "-C", dl_dir, NULL };
        rc = run_cmd(untar, logf);
    }
    if (rc == 0 && file_exists(extracted)) {
        if (rename(extracted, uv_out) != 0) rc = 1;
        else chmod(uv_out, 0755);
    } else {
        rc = 1;
    }
    char *cleanup[] = { "rm", "-rf", dl_dir, NULL };
    run_cmd(cleanup, logf);
    return rc == 0 && access(uv_out, X_OK) == 0;
}

static int provision(const char *runtime_dir, const char *payload_zip,
                     const char *payload_sha, const char *deps_sha, int headless) {
    mkdir_p(runtime_dir);
    char log_path[PATH_MAX];
    snprintf(log_path, sizeof(log_path), "%s/setup.log", runtime_dir);
    FILE *logf = fopen(log_path, "wb");

    FILE *zenity_pipe = NULL;
    char zenity_bin[PATH_MAX];
    if (!headless && (getenv("DISPLAY") || getenv("WAYLAND_DISPLAY")) &&
        find_in_path("zenity", zenity_bin, sizeof(zenity_bin))) {
        zenity_pipe = popen(
            "zenity --progress --title='CIRA' --text='正在准备独立科研运行环境（仅首次启动需要联网）...' "
            "--percentage=5 --auto-close --no-cancel 2>/dev/null", "w");
    }

    char uv_py_dir[PATH_MAX], uv_bin_dir[PATH_MAX], uv_cache_dir[PATH_MAX];
    char venv_dir[PATH_MAX], venv_py[PATH_MAX], src_dir[PATH_MAX];
    snprintf(uv_py_dir, sizeof(uv_py_dir), "%s/python", runtime_dir);
    snprintf(uv_bin_dir, sizeof(uv_bin_dir), "%s/bin", runtime_dir);
    snprintf(uv_cache_dir, sizeof(uv_cache_dir), "%s/uv-cache", runtime_dir);
    snprintf(venv_dir, sizeof(venv_dir), "%s/venv", runtime_dir);
    snprintf(venv_py, sizeof(venv_py), "%s/bin/python", venv_dir);
    snprintf(src_dir, sizeof(src_dir), "%s/src", runtime_dir);

    setenv("UV_PYTHON_INSTALL_DIR", uv_py_dir, 1);
    setenv("UV_PYTHON_BIN_DIR", uv_bin_dir, 1);
    setenv("UV_CACHE_DIR", uv_cache_dir, 1);
    setenv("UV_PYTHON_PREFERENCE", "only-managed", 1);
    setenv("PYTHONUTF8", "1", 1);
    setenv("PYTHONIOENCODING", "utf-8", 1);

    char uv_bin[PATH_MAX];
    if (!ensure_uv(runtime_dir, uv_bin, sizeof(uv_bin), logf, zenity_pipe, headless)) {
        fprintf(stderr, "CIRA: failed to obtain official uv launcher (see %s)\n", log_path);
        if (zenity_pipe) pclose(zenity_pipe);
        if (logf) fclose(logf);
        return 0;
    }

    int had_venv = file_exists(venv_py);
    if (!had_venv) {
        report(logf, zenity_pipe, headless, 30, "正在准备独立 Python 3.12 运行时...");
        char *py_inst[] = { uv_bin, "python", "install", "3.12", NULL };
        if (run_cmd(py_inst, logf) != 0) {
            fprintf(stderr, "CIRA: Python 3.12 setup failed (see %s)\n", log_path);
            if (zenity_pipe) pclose(zenity_pipe);
            if (logf) fclose(logf);
            return 0;
        }
        report(logf, zenity_pipe, headless, 45, "正在创建 CIRA 隔离虚拟环境...");
        char *mk_venv[] = { uv_bin, "venv", "--python", "3.12", venv_dir, NULL };
        if (run_cmd(mk_venv, logf) != 0 || !file_exists(venv_py)) {
            fprintf(stderr, "CIRA: virtualenv creation failed (see %s)\n", log_path);
            if (zenity_pipe) pclose(zenity_pipe);
            if (logf) fclose(logf);
            return 0;
        }
    }

    report(logf, zenity_pipe, headless, 60, "正在解压 CIRA 核心与界面资源...");
    {
        setenv("CIRA_STAGE_ZIP", payload_zip, 1);
        setenv("CIRA_STAGE_DST", src_dir, 1);
        char *extract[] = {
            venv_py, "-c",
            "import os, shutil, zipfile; from pathlib import Path\n"
            "dst = Path(os.environ['CIRA_STAGE_DST'])\n"
            "stg = dst.with_name(dst.name + '.staging')\n"
            "old = dst.with_name(dst.name + '.old')\n"
            "shutil.rmtree(stg, ignore_errors=True)\n"
            "shutil.rmtree(old, ignore_errors=True)\n"
            "stg.mkdir(parents=True, exist_ok=True)\n"
            "with zipfile.ZipFile(os.environ['CIRA_STAGE_ZIP']) as z: z.extractall(stg)\n"
            "try:\n"
            " if dst.exists(): dst.rename(old)\n"
            " stg.rename(dst)\n"
            "except OSError:\n"
            " shutil.copytree(stg, dst, dirs_exist_ok=True)\n"
            " shutil.rmtree(stg, ignore_errors=True)\n"
            "shutil.rmtree(old, ignore_errors=True)\n",
            NULL
        };
        if (run_cmd(extract, logf) != 0) {
            fprintf(stderr, "CIRA: payload extraction failed (see %s)\n", log_path);
            if (zenity_pipe) pclose(zenity_pipe);
            if (logf) fclose(logf);
            return 0;
        }
    }

    report(logf, zenity_pipe, headless, 78, "正在安装科学计算与 Qt 桌面组件（首次约需 20–45 秒）...");
    {
        char deps_path[PATH_MAX], old_deps[128] = {0}, pkg_spec[PATH_MAX];
        snprintf(deps_path, sizeof(deps_path), "%s/deps.txt", runtime_dir);
        snprintf(pkg_spec, sizeof(pkg_spec), "%s[desktop-linux]", src_dir);
        int deps_same = had_venv && deps_sha[0] &&
                        read_trimmed(deps_path, old_deps, sizeof(old_deps)) &&
                        strcmp(old_deps, deps_sha) == 0;
        int rc = 1;
        if (deps_same) {
            char *inst_off[] = { uv_bin, "pip", "install", "--offline", "--python", venv_py, "-e", pkg_spec, NULL };
            rc = run_cmd(inst_off, logf);
        }
        if (rc != 0) {
            char *inst[] = { uv_bin, "pip", "install", "--python", venv_py, "-e", pkg_spec, NULL };
            rc = run_cmd(inst, logf);
        }
        if (rc != 0) {
            report(logf, zenity_pipe, headless, 86, "默认源受限，正在切换国内镜像重试...");
            char *inst_cn[] = {
                uv_bin, "pip", "install", "--index-url", "https://pypi.tuna.tsinghua.edu.cn/simple",
                "--python", venv_py, "-e", pkg_spec, NULL
            };
            rc = run_cmd(inst_cn, logf);
        }
        if (rc != 0) {
            fprintf(stderr, "CIRA: dependency installation failed (see %s)\n", log_path);
            if (zenity_pipe) pclose(zenity_pipe);
            if (logf) fclose(logf);
            return 0;
        }
        if (deps_sha[0]) write_atomic(deps_path, deps_sha);
    }

    char stamp_path[PATH_MAX];
    snprintf(stamp_path, sizeof(stamp_path), "%s/stamp.txt", runtime_dir);
    write_atomic(stamp_path, payload_sha);
    report(logf, zenity_pipe, headless, 100, "准备完成，正在打开 CIRA...");
    if (zenity_pipe) pclose(zenity_pipe);
    if (logf) fclose(logf);
    return 1;
}

int main(int argc, char **argv) {
    char exe_path[PATH_MAX];
    ssize_t len = readlink("/proc/self/exe", exe_path, sizeof(exe_path) - 1);
    if (len <= 0) {
        fprintf(stderr, "CIRA: unable to locate executable path\n");
        return 1;
    }
    exe_path[len] = '\0';
    char *slash = strrchr(exe_path, '/');
    if (slash) *slash = '\0';

    int is_module = 0, headless = 0;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--module") == 0) {
            is_module = 1; headless = 1;
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0 ||
                   strcmp(argv[i], "--smoke-test") == 0 ||
                   strcmp(argv[i], "--connection-smoke-test") == 0) {
            headless = 1;
        }
    }

    char payload_zip[PATH_MAX], payload_sha_path[PATH_MAX], deps_sha_path[PATH_MAX];
    char payload_sha[128] = {0}, deps_sha[128] = {0};
    snprintf(payload_zip, sizeof(payload_zip), "%s/_internal/cira_seed/server-payload.zip", exe_path);
    snprintf(payload_sha_path, sizeof(payload_sha_path), "%s/_internal/cira_seed/payload.sha256", exe_path);
    snprintf(deps_sha_path, sizeof(deps_sha_path), "%s/_internal/cira_seed/deps.sha256", exe_path);

    if (!file_exists(payload_zip) || !read_trimmed(payload_sha_path, payload_sha, sizeof(payload_sha))) {
        fprintf(stderr, "CIRA bundle incomplete: missing _internal/cira_seed/server-payload.zip\n");
        return 1;
    }
    read_trimmed(deps_sha_path, deps_sha, sizeof(deps_sha));

    char runtime_dir[PATH_MAX];
    const char *env_rt = getenv("CIRA_RUNTIME_DIR");
    if (env_rt && env_rt[0]) {
        snprintf(runtime_dir, sizeof(runtime_dir), "%s", env_rt);
    } else {
        const char *xdg = getenv("XDG_CACHE_HOME");
        if (xdg && xdg[0]) {
            snprintf(runtime_dir, sizeof(runtime_dir), "%s/cira/runtime", xdg);
        } else {
            const char *home = getenv("HOME");
            snprintf(runtime_dir, sizeof(runtime_dir), "%s/.cache/cira/runtime", home ? home : "/tmp");
        }
    }

    char venv_py[PATH_MAX], pyproject[PATH_MAX], stamp_path[PATH_MAX], stamp_val[128] = {0};
    snprintf(venv_py, sizeof(venv_py), "%s/venv/bin/python", runtime_dir);
    snprintf(pyproject, sizeof(pyproject), "%s/src/pyproject.toml", runtime_dir);
    snprintf(stamp_path, sizeof(stamp_path), "%s/stamp.txt", runtime_dir);

    int ready = file_exists(venv_py) && file_exists(pyproject) &&
                read_trimmed(stamp_path, stamp_val, sizeof(stamp_val)) &&
                strcmp(stamp_val, payload_sha) == 0;

    if (!ready) {
        if (!provision(runtime_dir, payload_zip, payload_sha, deps_sha, headless)) {
            return 1;
        }
    }

    setenv("CIRA_BUNDLED_PAYLOAD", payload_zip, 1);
    setenv("CIRA_NATIVE_SHELL", "1", 1);
    setenv("PYTHONUTF8", "1", 1);
    setenv("PYTHONIOENCODING", "utf-8", 1);
    setenv("QT_API", "pyside6", 1);
    setenv("PYWEBVIEW_GUI", "qt", 1);

    char **py_argv = (char **)calloc((size_t)argc + 4, sizeof(char *));
    if (!py_argv) return 1;
    int k = 0;
    py_argv[k++] = venv_py;
    py_argv[k++] = "-m";
    if (is_module && argc >= 3) {
        for (int i = 2; i < argc; i++) py_argv[k++] = argv[i];
    } else {
        py_argv[k++] = "cira.native_app";
        for (int i = 1; i < argc; i++) py_argv[k++] = argv[i];
    }
    py_argv[k] = NULL;

    execv(venv_py, py_argv);
    perror("CIRA: failed to launch Python runtime");
    free(py_argv);
    return 1;
}
