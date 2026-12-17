# Copyright 2026 LiveKit, Inc.
# Licensed under the Apache License, Version 2.0.

"""Temporary fork-only comparison harness; never part of the feature PR."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import winreg

source, output = (Path(arg).resolve() for arg in sys.argv[1:])
output.mkdir(parents=True, exist_ok=True)
case = "agent_audio_track_is_the_agents_microphone_once_subscribed"
target = "x86_64-pc-windows-msvc"
report = {"case": os.environ["DIAGNOSTIC_CASE"], "expected_revision": os.environ["DIAGNOSTIC_REVISION"],
          "runs": [], "server": "v1.14.1"}


def save():
    (output / "result.json").write_text(json.dumps(report, indent=2))


def git(*args):
    return subprocess.check_output(["git", *args], cwd=source, text=True).strip()


report["revision"] = git("rev-parse", "HEAD")
assert report["revision"] == report["expected_revision"]
report["submodules"] = git("submodule", "status", "--recursive")
report["rustc"] = subprocess.check_output(["rustc", "-Vv"], text=True)
# Record all source/manifest inputs to the session dependency graph. The PR's
# FFI-only files must not alter this digest on either matched comparison pair.
report["inputs"] = {}
for name in ("Cargo.toml", "Cargo.lock", ".cargo/config.toml", "rust-toolchain.toml"):
    report["inputs"][name] = hashlib.sha256((source / name).read_bytes()).hexdigest()
for name in ("livekit-session", "livekit", "libwebrtc", "webrtc-sys", "livekit-protocol",
             "livekit-token-source", "livekit-token", "livekit-api", "livekit-signaling",
             "livekit-net", "livekit-common", "device-info"):
    digest = hashlib.sha256()
    for entry in git("ls-tree", "-r", "HEAD", "--", name).splitlines():
        digest.update((entry + "\n").encode())
    report["inputs"][name] = digest.hexdigest()
save()

# Keep Cargo's workspace feature unification exactly as in the failed Test
# step. Restricting this build to -p livekit-session can change that graph.
build = ["cargo", "test", "--locked", "--no-run", "--target", target,
         "--features", "__lk-e2e-test", "--message-format=json-render-diagnostics"]
report["build_command"] = build
with (output / "build.jsonl").open("w") as stdout, (output / "build.log").open("w") as stderr:
    result = subprocess.run(build, cwd=source, stdout=stdout, stderr=stderr, timeout=3600)
report["build_exit"] = result.returncode
save()
if result.returncode:
    print((output / "build.log").read_text(errors="replace")[-5000:])
    raise SystemExit(result.returncode)
executables = []
for line in (output / "build.jsonl").read_text(errors="replace").splitlines():
    try:
        item = json.loads(line)
    except ValueError:
        continue
    if (item.get("reason") == "compiler-artifact" and item.get("target", {}).get("name") == "session_test"
            and item.get("executable")):
        executables.append(Path(item["executable"]))
assert len(set(executables)) == 1, executables
binary = executables[0]
report["binary"] = str(binary)
report["binary_sha256"] = hashlib.sha256(binary.read_bytes()).hexdigest()
dump_dir = output / "dumps"
dump_dir.mkdir()
key_path = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps" + "\\" + binary.name
# This is an ephemeral hosted VM. WER captures normal, uninstrumented crashes.
with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
    winreg.SetValueEx(key, "DumpFolder", 0, winreg.REG_EXPAND_SZ, str(dump_dir))
    winreg.SetValueEx(key, "DumpType", 0, winreg.REG_DWORD, 2)
    winreg.SetValueEx(key, "DumpCount", 0, winreg.REG_DWORD, 2)


# Dumped processes must not inherit Actions tokens or cache credentials. The
# test server uses only its fixed public dev credentials.
system_env = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "WINDIR", "TEMP", "TMP",
              "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
              "HOMEDRIVE", "HOMEPATH", "USERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS"}
test_env = {k: v for k, v in os.environ.items() if k.upper() in system_env}
test_env.update(RUST_LOG="info", RUST_BACKTRACE="full", LIVEKIT_URL="ws://localhost:7880",
                LIVEKIT_API_KEY="devkey", LIVEKIT_API_SECRET="secret")


def execute(name, args, timeout):
    started = time.time()
    log = output / (name + ".log")
    with log.open("w") as stream:
        proc = subprocess.Popen(args, cwd=source, env=test_env, stdout=stream, stderr=subprocess.STDOUT)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait(timeout=30)
            code = "timeout"
    row = {"name": name, "exit": code, "seconds": round(time.time()-started, 2)}
    if isinstance(code, int):
        row["hex_exit"] = hex(code & 0xffffffff)
    report["runs"].append(row)
    save()
    print(json.dumps(row), flush=True)
    return row, log.read_text(errors="replace")


failed = False
try:
    for mode, count in (("single", 30), ("suite", 3)):
        for iteration in range(count):
            args = [str(binary)]
            if mode == "single":
                args += [case, "--exact"]
            args += ["--nocapture", "--test-threads=1"]
            row, log = execute(f"{mode}-{iteration:02d}", args, 180 if mode == "single" else 600)
            if row["exit"] != 0 or not re.search(r"running [1-9][0-9]* tests?", log):
                failed = True
                print(log[-5000:], flush=True)
                break
        if failed:
            break

    cdb = os.environ["CDB_EXE"]
    if failed:
        # A postmortem dump does not perturb the failing run's timing. Decode
        # it using the exact local executable/PDB before uploading evidence.
        dumps = list(dump_dir.glob("*.dmp"))
        for i, dump in enumerate(dumps):
            execute(f"postmortem-{i}", [cdb, "-z", str(dump), "-y", str(binary.parent),
                    "-c", ".ecxr;kv;~*kb;lm;!analyze -v;q"], 240)
    # Calibrate the native debugger even on a passing source. If no WER dump
    # exists, repeat under CDB to catch the next access violation in process.
    debug_count = 15 if failed and not list(dump_dir.glob("*.dmp")) else 1
    for iteration in range(debug_count):
        crash = str(dump_dir / "cdb-access-violation.dmp")
        commands = ('sxe -c ".echo NATIVE_ACCESS_VIOLATION;.ecxr;kv;~*kb;lm;'
                    f'!analyze -v;.dump /ma {crash};q" av;g')
        row, log = execute(f"debugger-{iteration:02d}",
                           [cdb, "-o", "-g", "-G", "-y", str(binary.parent), "-c", commands,
                            str(binary), case, "--exact", "--nocapture", "--test-threads=1"], 240)
        if re.search(r"^NATIVE_ACCESS_VIOLATION\s*$", log, re.MULTILINE):
            report["debugger_access_violation"] = True
            failed = True
            break
        if row["exit"] != 0 or "test result: ok. 1 passed" not in log:
            report["debugger_error"] = True
            failed = True
            print(log[-5000:], flush=True)
            break
finally:
    winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, key_path)
    if failed:
        symbols = output / "symbols"
        symbols.mkdir()
        shutil.copy2(binary, symbols / binary.name)
        for pdb in binary.parent.glob(binary.stem + "*.pdb"):
            shutil.copy2(pdb, symbols / pdb.name)
    report["failed"] = failed
    save()

raise SystemExit(int(failed))
