/*
 * CIRA native thin-shell desktop launcher for macOS (Objective-C / Cocoa).
 *
 * Fast path (<10 ms, 100% offline): verifies bundled payload SHA-256 stamp
 * against ~/Library/Caches/CIRA/runtime and runs Python in-process via
 * dlopen(libpython) + Py_BytesMain so macOS preserves CIRA.app's native Dock
 * icon, menu bar title, and bundle identifier (with clean execv fallback).
 * First-launch / upgrade path: shows a native Cocoa progress window (suppressed
 * in --module / --smoke-test / --help modes), provisions official Astral uv +
 * Python 3.12 + CIRA, then re-execs itself cleanly into the fast path.
 */
#import <Cocoa/Cocoa.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

typedef int (*PyBytesMainFn)(int, char **);

static BOOL file_exists_c(const char *path) {
    struct stat st;
    return path && stat(path, &st) == 0 && S_ISREG(st.st_mode);
}

static NSString *read_trimmed(NSString *path) {
    NSString *s = [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
    return s ? [s stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] : nil;
}

static BOOL write_atomic(NSString *path, NSString *content) {
    NSString *data = [content stringByAppendingString:@"\n"];
    return [data writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:nil];
}

static int run_task(NSString *launchPath, NSArray<NSString *> *args,
                    NSDictionary<NSString *, NSString *> *extraEnv,
                    NSFileHandle *logHandle) {
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:launchPath];
    task.arguments = args;
    NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
    if (extraEnv) [env addEntriesFromDictionary:extraEnv];
    task.environment = env;
    if (logHandle) {
        task.standardOutput = logHandle;
        task.standardError = logHandle;
    }
    NSError *err = nil;
    if (![task launchAndReturnError:&err]) return -1;
    [task waitUntilExit];
    return task.terminationStatus;
}

static NSString *find_existing_uv(NSString *runtimeDir) {
    NSString *localUv = [runtimeDir stringByAppendingPathComponent:@"tools/uv"];
    if (file_exists_c(localUv.fileSystemRepresentation)) return localUv;
    NSArray<NSString *> *candidates = @[
        @"/opt/homebrew/bin/uv",
        @"/usr/local/bin/uv",
        [NSHomeDirectory() stringByAppendingPathComponent:@".local/bin/uv"],
        [NSHomeDirectory() stringByAppendingPathComponent:@".cargo/bin/uv"],
    ];
    for (NSString *cand in candidates) {
        if (access(cand.fileSystemRepresentation, X_OK) == 0) return cand;
    }
    NSString *pathEnv = [[[NSProcessInfo processInfo] environment] objectForKey:@"PATH"];
    for (NSString *dir in [pathEnv componentsSeparatedByString:@":"]) {
        if (dir.length == 0) continue;
        NSString *cand = [dir stringByAppendingPathComponent:@"uv"];
        if (access(cand.fileSystemRepresentation, X_OK) == 0) return cand;
    }
    return nil;
}

static BOOL provision_runtime(NSString *runtimeDir, NSString *payloadZip,
                              NSString *payloadSha, NSString *depsSha,
                              BOOL headless, void (^onStatus)(double pct, NSString *msg),
                              NSString **outError) {
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:runtimeDir withIntermediateDirectories:YES attributes:nil error:nil];
    NSString *logPath = [runtimeDir stringByAppendingPathComponent:@"setup.log"];
    [fm createFileAtPath:logPath contents:[NSData data] attributes:nil];
    NSFileHandle *logHandle = [NSFileHandle fileHandleForWritingAtPath:logPath];

    void (^report)(double, NSString *) = ^(double pct, NSString *msg) {
        NSString *line = [NSString stringWithFormat:@"[CIRA] %@\n", msg];
        if (headless) fprintf(stderr, "%s", line.UTF8String);
        [logHandle writeData:[line dataUsingEncoding:NSUTF8StringEncoding]];
        if (onStatus) onStatus(pct, msg);
    };

    NSString *toolsDir = [runtimeDir stringByAppendingPathComponent:@"tools"];
    NSString *uvPyDir = [runtimeDir stringByAppendingPathComponent:@"python"];
    NSString *uvBinDir = [runtimeDir stringByAppendingPathComponent:@"bin"];
    NSString *uvCacheDir = [runtimeDir stringByAppendingPathComponent:@"uv-cache"];
    NSString *venvDir = [runtimeDir stringByAppendingPathComponent:@"venv"];
    NSString *venvPy = [venvDir stringByAppendingPathComponent:@"bin/python"];
    NSString *srcDir = [runtimeDir stringByAppendingPathComponent:@"src"];

    NSDictionary *uvEnv = @{
        @"UV_PYTHON_INSTALL_DIR": uvPyDir,
        @"UV_PYTHON_BIN_DIR": uvBinDir,
        @"UV_CACHE_DIR": uvCacheDir,
        @"UV_PYTHON_PREFERENCE": @"only-managed",
        @"PYTHONUTF8": @"1",
        @"PYTHONIOENCODING": @"utf-8",
    };

    NSString *uvPath = find_existing_uv(runtimeDir);
    if (!uvPath) {
        report(12.0, @"正在下载官方 uv 环境工具...");
        [fm createDirectoryAtPath:toolsDir withIntermediateDirectories:YES attributes:nil error:nil];
        #if defined(__arm64__) || defined(__aarch64__)
        NSString *target = @"aarch64-apple-darwin";
        #else
        NSString *target = @"x86_64-apple-darwin";
        #endif
        NSString *url = [NSString stringWithFormat:
            @"https://github.com/astral-sh/uv/releases/latest/download/uv-%@.tar.gz", target];
        NSString *dlDir = [toolsDir stringByAppendingPathComponent:[[NSUUID UUID] UUIDString]];
        [fm createDirectoryAtPath:dlDir withIntermediateDirectories:YES attributes:nil error:nil];
        NSString *tarball = [dlDir stringByAppendingPathComponent:@"uv.tar.gz"];
        int rc = run_task(@"/usr/bin/curl",
                          @[@"--fail", @"--location", @"--proto", @"=https", @"--tlsv1.2", url, @"-o", tarball],
                          uvEnv, logHandle);
        if (rc == 0) {
            rc = run_task(@"/usr/bin/tar", @[@"-xzf", tarball, @"-C", dlDir], uvEnv, logHandle);
        }
        NSString *extracted = [[dlDir stringByAppendingPathComponent:
            [NSString stringWithFormat:@"uv-%@", target]] stringByAppendingPathComponent:@"uv"];
        NSString *dest = [toolsDir stringByAppendingPathComponent:@"uv"];
        if (rc == 0 && file_exists_c(extracted.fileSystemRepresentation)) {
            [fm removeItemAtPath:dest error:nil];
            [fm moveItemAtPath:extracted toPath:dest error:nil];
            chmod(dest.fileSystemRepresentation, 0755);
            uvPath = dest;
        }
        [fm removeItemAtPath:dlDir error:nil];
        if (!uvPath) {
            if (outError) *outError = [NSString stringWithFormat:
                @"无法下载官方 uv 环境工具，请检查网络连接后重试。\n日志：%@", logPath];
            [logHandle closeFile];
            return NO;
        }
    }

    BOOL hadVenv = file_exists_c(venvPy.fileSystemRepresentation);
    if (!hadVenv) {
        report(30.0, @"正在准备独立 Python 3.12 运行时...");
        if (run_task(uvPath, @[@"python", @"install", @"3.12"], uvEnv, logHandle) != 0) {
            if (outError) *outError = [NSString stringWithFormat:
                @"Python 3.12 运行时准备失败，请检查网络连接后重试。\n日志：%@", logPath];
            [logHandle closeFile];
            return NO;
        }
        report(45.0, @"正在创建 CIRA 隔离虚拟环境...");
        if (run_task(uvPath, @[@"venv", @"--python", @"3.12", venvDir], uvEnv, logHandle) != 0 ||
            !file_exists_c(venvPy.fileSystemRepresentation)) {
            if (outError) *outError = [NSString stringWithFormat:
                @"无法创建 CIRA 独立虚拟环境。\n日志：%@", logPath];
            [logHandle closeFile];
            return NO;
        }
    }

    report(60.0, @"正在解压 CIRA 核心与界面资源...");
    {
        NSMutableDictionary *exEnv = [uvEnv mutableCopy];
        exEnv[@"CIRA_STAGE_ZIP"] = payloadZip;
        exEnv[@"CIRA_STAGE_DST"] = srcDir;
        NSString *script =
            @"import os, shutil, zipfile; from pathlib import Path\n"
            @"dst = Path(os.environ['CIRA_STAGE_DST'])\n"
            @"stg = dst.with_name(dst.name + '.staging')\n"
            @"old = dst.with_name(dst.name + '.old')\n"
            @"shutil.rmtree(stg, ignore_errors=True)\n"
            @"shutil.rmtree(old, ignore_errors=True)\n"
            @"stg.mkdir(parents=True, exist_ok=True)\n"
            @"with zipfile.ZipFile(os.environ['CIRA_STAGE_ZIP']) as z: z.extractall(stg)\n"
            @"try:\n"
            @" if dst.exists(): dst.rename(old)\n"
            @" stg.rename(dst)\n"
            @"except OSError:\n"
            @" shutil.copytree(stg, dst, dirs_exist_ok=True)\n"
            @" shutil.rmtree(stg, ignore_errors=True)\n"
            @"shutil.rmtree(old, ignore_errors=True)\n";
        if (run_task(venvPy, @[@"-c", script], exEnv, logHandle) != 0) {
            if (outError) *outError = [NSString stringWithFormat:
                @"无法解压 CIRA 应用载荷。\n日志：%@", logPath];
            [logHandle closeFile];
            return NO;
        }
    }

    report(78.0, @"正在安装科学计算与桌面组件（首次约需 15–40 秒）...");
    {
        NSString *depsPath = [runtimeDir stringByAppendingPathComponent:@"deps.txt"];
        NSString *oldDeps = read_trimmed(depsPath);
        BOOL depsSame = hadVenv && depsSha.length > 0 && oldDeps && [oldDeps isEqualToString:depsSha];
        NSString *spec = [srcDir stringByAppendingString:@"[desktop]"];
        int rc = 1;
        if (depsSame) {
            rc = run_task(uvPath, @[@"pip", @"install", @"--offline", @"--python", venvPy, @"-e", spec],
                          uvEnv, logHandle);
        }
        if (rc != 0) {
            rc = run_task(uvPath, @[@"pip", @"install", @"--python", venvPy, @"-e", spec],
                          uvEnv, logHandle);
        }
        if (rc != 0) {
            report(84.0, @"默认源受限，正在切换国内镜像重试...");
            rc = run_task(uvPath,
                          @[@"pip", @"install", @"--index-url", @"https://pypi.tuna.tsinghua.edu.cn/simple",
                            @"--python", venvPy, @"-e", spec],
                          uvEnv, logHandle);
        }
        if (rc != 0) {
            if (outError) *outError = [NSString stringWithFormat:
                @"依赖安装失败，请检查网络连接后重新打开 CIRA。\n日志：%@", logPath];
            [logHandle closeFile];
            return NO;
        }
        if (depsSha.length > 0) write_atomic(depsPath, depsSha);
    }

    /* Record libpython path for native in-process macOS launch */
    {
        NSString *libOut = [runtimeDir stringByAppendingPathComponent:@"libpython.txt"];
        NSMutableDictionary *lpEnv = [uvEnv mutableCopy];
        lpEnv[@"CIRA_LIBPY_OUT"] = libOut;
        NSString *probe =
            @"import os, sys, sysconfig; from pathlib import Path\n"
            @"ld = sysconfig.get_config_var('LDLIBRARY') or ''\n"
            @"lb = sysconfig.get_config_var('LIBDIR') or ''\n"
            @"cands = [Path(sys.base_prefix) / 'lib' / ld, Path(lb) / ld] if ld else []\n"
            @"found = next((p.resolve() for p in cands if p.is_file()), None)\n"
            @"if found: Path(os.environ['CIRA_LIBPY_OUT']).write_text(str(found) + '\\n')\n";
        run_task(venvPy, @[@"-c", probe], lpEnv, logHandle);
    }

    write_atomic([runtimeDir stringByAppendingPathComponent:@"stamp.txt"], payloadSha);
    report(100.0, @"准备完成，正在打开 CIRA...");
    [logHandle closeFile];
    return YES;
}

static int launch_python_runtime(NSString *runtimeDir, NSString *venvPy, NSString *payloadZip,
                                 BOOL isModule, int argc, char **argv) {
    setenv("CIRA_BUNDLED_PAYLOAD", payloadZip.fileSystemRepresentation, 1);
    setenv("CIRA_NATIVE_SHELL", "1", 1);
    setenv("PYTHONUTF8", "1", 1);
    setenv("PYTHONIOENCODING", "utf-8", 1);

    NSMutableArray<NSString *> *pyArgs = [NSMutableArray array];
    [pyArgs addObject:venvPy];
    [pyArgs addObject:@"-m"];
    if (isModule && argc >= 3) {
        for (int i = 2; i < argc; i++) {
            [pyArgs addObject:[NSString stringWithUTF8String:argv[i]]];
        }
    } else {
        [pyArgs addObject:@"cira.native_app"];
        for (int i = 1; i < argc; i++) {
            if (strncmp(argv[i], "-psn_", 5) == 0) continue;
            [pyArgs addObject:[NSString stringWithUTF8String:argv[i]]];
        }
    }

    int pyArgc = (int)pyArgs.count;
    char **pyArgv = (char **)calloc((size_t)pyArgc + 1, sizeof(char *));
    for (int i = 0; i < pyArgc; i++) {
        pyArgv[i] = strdup(pyArgs[i].UTF8String);
    }
    pyArgv[pyArgc] = NULL;

    /* For GUI launches, prefer in-process libpython so macOS keeps CIRA.app's Dock icon & menu name. */
    if (!isModule) {
        NSString *libPy = read_trimmed([runtimeDir stringByAppendingPathComponent:@"libpython.txt"]);
        if (libPy.length > 0 && file_exists_c(libPy.fileSystemRepresentation)) {
            void *handle = dlopen(libPy.fileSystemRepresentation, RTLD_NOW | RTLD_GLOBAL);
            if (handle) {
                PyBytesMainFn pyMain = (PyBytesMainFn)dlsym(handle, "Py_BytesMain");
                if (pyMain) {
                    return pyMain(pyArgc, pyArgv);
                }
            }
        }
    }

    execv(venvPy.fileSystemRepresentation, pyArgv);
    perror("execv python failed");
    return 1;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        char selfBuf[4096];
        uint32_t selfSize = sizeof(selfBuf);
        if (_NSGetExecutablePath(selfBuf, &selfSize) != 0) {
            fprintf(stderr, "CIRA: unable to resolve executable path\n");
            return 1;
        }
        char resolvedBuf[PATH_MAX];
        const char *selfPath = realpath(selfBuf, resolvedBuf) ? resolvedBuf : selfBuf;
        NSString *exePath = [NSString stringWithUTF8String:selfPath];
        NSString *exeDir = [exePath stringByDeletingLastPathComponent];
        NSString *seedDir = [[exeDir stringByDeletingLastPathComponent]
            stringByAppendingPathComponent:@"Resources/cira_seed"];
        NSString *payloadZip = [seedDir stringByAppendingPathComponent:@"server-payload.zip"];
        NSString *payloadSha = read_trimmed([seedDir stringByAppendingPathComponent:@"payload.sha256"]);
        NSString *depsSha = read_trimmed([seedDir stringByAppendingPathComponent:@"deps.sha256"]) ?: @"";

        BOOL isModule = NO, headless = NO;
        for (int i = 1; i < argc; i++) {
            if (strcmp(argv[i], "--module") == 0) {
                isModule = YES; headless = YES;
            } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0 ||
                       strcmp(argv[i], "--smoke-test") == 0 ||
                       strcmp(argv[i], "--connection-smoke-test") == 0) {
                headless = YES;
            }
        }

        if (!file_exists_c(payloadZip.fileSystemRepresentation) || payloadSha.length == 0) {
            fprintf(stderr, "CIRA bundle incomplete: missing Resources/cira_seed/server-payload.zip\n");
            return 1;
        }

        const char *envRuntime = getenv("CIRA_RUNTIME_DIR");
        NSString *runtimeDir = (envRuntime && envRuntime[0])
            ? [NSString stringWithUTF8String:envRuntime]
            : [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Caches/CIRA/runtime"];
        NSString *venvPy = [runtimeDir stringByAppendingPathComponent:@"venv/bin/python"];
        NSString *pyproject = [runtimeDir stringByAppendingPathComponent:@"src/pyproject.toml"];
        NSString *stamp = read_trimmed([runtimeDir stringByAppendingPathComponent:@"stamp.txt"]);

        BOOL ready = file_exists_c(venvPy.fileSystemRepresentation) &&
                     file_exists_c(pyproject.fileSystemRepresentation) &&
                     stamp && [stamp isEqualToString:payloadSha];

        if (ready) {
            return launch_python_runtime(runtimeDir, venvPy, payloadZip, isModule, argc, argv);
        }

        if (headless) {
            NSString *err = nil;
            if (!provision_runtime(runtimeDir, payloadZip, payloadSha, depsSha, YES, nil, &err)) {
                fprintf(stderr, "%s\n", (err ?: @"CIRA setup failed").UTF8String);
                return 1;
            }
            return launch_python_runtime(runtimeDir, venvPy, payloadZip, isModule, argc, argv);
        }

        /* GUI first-launch splash using native AppKit */
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        [app activateIgnoringOtherApps:YES];

        NSRect frame = NSMakeRect(0, 0, 440, 168);
        NSWindow *win = [[NSWindow alloc] initWithContentRect:frame
                                                    styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable)
                                                      backing:NSBackingStoreBuffered
                                                        defer:NO];
        win.title = @"CIRA";
        win.backgroundColor = [NSColor whiteColor];
        [win center];

        NSImageView *iconView = [[NSImageView alloc] initWithFrame:NSMakeRect(24, 96, 44, 44)];
        NSString *icnsPath = [[exeDir stringByDeletingLastPathComponent]
            stringByAppendingPathComponent:@"Resources/CIRA.icns"];
        NSImage *icon = [[NSImage alloc] initWithContentsOfFile:icnsPath];
        if (icon) iconView.image = icon;
        [win.contentView addSubview:iconView];

        NSTextField *title = [NSTextField labelWithString:@"CIRA"];
        title.frame = NSMakeRect(80, 118, 336, 26);
        title.font = [NSFont systemFontOfSize:18 weight:NSFontWeightSemibold];
        title.textColor = [NSColor colorWithRed:0.118 green:0.153 blue:0.137 alpha:1.0];
        [win.contentView addSubview:title];

        NSTextField *status = [NSTextField labelWithString:@"正在准备独立科研运行环境（仅首次启动需要联网）..."];
        status.frame = NSMakeRect(80, 78, 336, 36);
        status.font = [NSFont systemFontOfSize:12];
        status.textColor = [NSColor colorWithRed:0.32 green:0.38 blue:0.35 alpha:1.0];
        status.maximumNumberOfLines = 2;
        [win.contentView addSubview:status];

        NSProgressIndicator *bar = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(24, 34, 392, 16)];
        bar.indeterminate = NO;
        bar.minValue = 0.0;
        bar.maxValue = 100.0;
        bar.doubleValue = 6.0;
        [win.contentView addSubview:bar];

        [win makeKeyAndOrderFront:nil];

        __block BOOL ok = NO;
        __block NSString *errText = nil;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            ok = provision_runtime(runtimeDir, payloadZip, payloadSha, depsSha, NO,
                ^(double pct, NSString *msg) {
                    dispatch_async(dispatch_get_main_queue(), ^{
                        status.stringValue = msg;
                        bar.doubleValue = pct;
                    });
                }, &errText);
            dispatch_async(dispatch_get_main_queue(), ^{
                [win orderOut:nil];
                [app stop:nil];
                NSEvent *wake = [NSEvent otherEventWithType:NSEventTypeApplicationDefined
                                                   location:NSZeroPoint modifierFlags:0 timestamp:0
                                               windowNumber:0 context:nil subtype:0 data1:0 data2:0];
                [app postEvent:wake atStart:YES];
            });
        });

        [app run];

        if (!ok) {
            NSAlert *alert = [[NSAlert alloc] init];
            alert.alertStyle = NSAlertStyleCritical;
            alert.messageText = @"CIRA 启动准备失败";
            alert.informativeText = errText ?: @"请检查网络连接后重试。";
            [alert runModal];
            return 1;
        }

        /* Re-exec self cleanly so pywebview owns a fresh NSApplication run loop */
        execv(selfPath, argv);
        return launch_python_runtime(runtimeDir, venvPy, payloadZip, isModule, argc, argv);
    }
}
