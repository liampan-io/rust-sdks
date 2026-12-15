# Android native textures: requirements and validation

This document defines acceptance criteria for the opt-in Rust/C++ foundation.
It does not claim a complete Room/FFI/Unity implementation or Android runtime
acceptance. Host results must not be reported as proof of GPU or JVM leak freedom.

## Requirements and evidence

| Requirement | Implementation / verification | Limit |
| --- | --- | --- |
| Contexts belong to individual factories | Explicit `AndroidEglContext`; separate JNI global references; repeated independent-context tests | Real concurrent Android factories still need testing |
| Registration can be dropped before the factory | The Java decoder factory retains the context independently; host tests cover both drop orders | Host WebRTC factories are adapters |
| Source frames outlive borrowed texture access | `AndroidTexture<'a>` borrows `NativeBuffer`; temporary Java retain is balanced; weak source-owner expiration is asserted | The caller must retain frames until GPU completion |
| Initialization failure cannot return a usable-looking empty factory | New entry checks `is_initialized()` and returns a bridge error; runtime failure, partial constructor failure and rejected factory are injected | Actual device failures need integration coverage |
| Normal and error paths release resources | 1,000 cycles per lifecycle case; local/global JNI reference counts, temporary frame retains and native owner counters return to zero | Counts model JNI operations, not Android's heap |
| Native allocations are checked for leaks | Linux ASan/UBSan/LSan; a separate deliberately leaking program must fail with the LSan diagnostic before the bridge regression runs | Only the production bridge plus host adapters are instrumented |
| Existing defaults remain compatible | No changes to playout, FEC, WARP, queue or bitrate defaults; context remains opt-in; Rust tests and Android build | Default codec factory failures are logged and the unavailable backend is skipped. Explicit EGL decoder setup propagates errors |
| Texture transforms are copied completely | Identity, asymmetric signed values and affine flip/scale/translation matrices are compared across all 16 elements for OES and 2D | Java matrix conversion and rendered pixels still require device tests |
| Native-buffer provenance is explicit | `unsafe` accessor and documented Android Java decoder precondition | Upstream `kNative` is not a checked Android-buffer tag |
| Scope remains suitable for upstream | JAR packaging reuses the build toolchain’s zip crate. No new runtime dependency or renderer queue | Room, FFI and renderer integration are separate work |
| SDK switches cannot reuse an old Java artifact | Build packaging removes the previous output before optional-input handling; six filesystem/ZIP regression cases | Consumers supplying Java separately must still ship matching classes |
| Rust borrowing and unsafe contracts stay explicit | Android compile-pass / compile-fail fixtures use the real libwebrtc artifact and run in the ARM64 build job | Compile checks do not execute GPU work |
| Minification preserves the discovered JNI surface | All JAR classes are scanned for WebRTC/JNI-zero annotations and native members, plus direct bridge lookups; classfile and JAR/AAR DEX consumers include targeted JNI-zero negative controls | The Java initialization probe runs on the host JDK; the consumer fixture omits generated UniFFI sources, native libraries and ART execution |

## Ownership review

```text
registration -> ScopedJavaGlobalRef -> Java EGL context wrapper
factory -> decoder factory -> Java factory -> Java EGL context wrapper
received frame -> native buffer -> retained Java texture buffer
texture descriptor --borrow--> native buffer
```

There is no new back-reference from the context or texture descriptor to a
factory and no stored callback, observer, channel or task in this bridge.
The embedding renderer owns the EGL share group and GPU completion policy.
The existing WebRTC runtime still owns its threads; this proposal does not
replace its shutdown logic.

`CreateLeaky(env, context)` in the native holder constructs a **non-owning**
Java-reference view of the caller's reference. `ScopedJavaGlobalRef` then creates
and owns a new global reference. The name does not mean this code intentionally
leaks a reference. The global-reference destructor performs the release.

JNI cleanup tests exercise bridge-visible failures. They do not replace tests
of WebRTC's generated JNI helpers, which can terminate the process on class
loading or Java-call failures. Cross-thread JVM attachment/destruction,
MediaCodec internals and GPU driver allocations are outside the host model.

## Reproducible host checks

```sh
cargo fmt --all -- --check
cargo test --locked -p libwebrtc --lib
cargo test --locked -p webrtc-sys --test android_jar
JAVA_HOME=/path/to/jdk python3 webrtc-sys/tests/android_texture/run.py
```

The JNI test compiles the production `android_texture.cpp`,
`android_codec_factory.cpp` and context-holder header against fault-injecting
WebRTC adapters using actual JDK JNI declarations. It uses no real Java VM,
media hardware, network connection or GPU. The peer factory and runtime in this
test are adapters; observable weak-reference expiration verifies the bridge's
ownership transfers, not the full SDK's thread/FD lifecycle.

The encoder creation loop runs without popping a per-call JNI frame. Both
factories are checked for local reference retention and failures during
construction and wrapping. The production codec entry points own the failure
policy: default encoder/decoder setup logs and returns no backend, while explicit
EGL decoder setup propagates the bridge error. Tests inject failures into those
actual entry points, check cleanup and logging, preserve pending caller
exceptions, and retry on the same attached thread. The outer peer factory and
WebRTC runtime remain adapters.

Texture tests cover zero, signed limits and high-bit GL names for both targets,
plus exceptions pending on entry. Identity, asymmetric signed-value and affine
flip/scale/translation matrices are checked across all 16 elements for OES and
2D. This tests the metadata copy, not Java's matrix conversion or GPU pixels.

On Linux, the runner explicitly sets `detect_leaks=1`, `halt_on_error=1` and a
nonzero LSan exit code. It first verifies detection of an intentional 113-byte
leak in a separate process. A missing/disabled leak checker fails the test.
On macOS, the runner explicitly reports that LSan was not run: Apple Clang's
runtime does not provide the same leak check. Reference assertions and
ASan/UBSan still run. The existing reusable `tests.yml` executes the host test;
`ci.yml` includes all changed native source and test paths.

With the Android target, NDK and matching WebRTC headers/prebuilt configured,
set the target compiler environment before invoking the checker. For Linux or
macOS, this is the same API 21 setup used by the ARM64 CI step:

```sh
ndk_bin="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$(uname -s | tr '[:upper:]' '[:lower:]')-x86_64/bin"
export CC_aarch64_linux_android="$ndk_bin/aarch64-linux-android21-clang"
export CXX_aarch64_linux_android="$ndk_bin/aarch64-linux-android21-clang++"
export AR_aarch64_linux_android="$ndk_bin/llvm-ar"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CC_aarch64_linux_android"
cargo build --locked --target aarch64-linux-android -p libwebrtc
python3 libwebrtc/tests/android_texture/check.py --target aarch64-linux-android
python3 webrtc-sys/tests/android_texture/check_r8.py \
  target/aarch64-linux-android/debug/libwebrtc.jar
python3 webrtc-sys/tests/android_texture/check_consumer.py \
  target/aarch64-linux-android/debug/libwebrtc.jar
```

The packaging checks require `ANDROID_HOME`, Java 17 on PATH, Android platform
34 and Build Tools 35.0.0. The CI installs these packages explicitly. The JAR
check scans every class, without an owner-package allowlist, for both WebRTC
and JNI-zero `CalledByNative` annotations, unchecked/testing variants,
`AccessedByNative` fields and native methods. Direct bridge lookups are added
explicitly. Unknown native annotation namespaces fail the scan. R8 output must
preserve owner/member names, descriptors and static/instance access.

Four JNI-zero methods must be discovered from annotations: `JniZero.init`,
`JniZero.crashIfMultiplexingMisaligned`, `CommonApis.mapToArray` and
`CommonApis.arrayToMap`. They are not injected into the expected set, so narrowing
the scan back to `org.webrtc` fails. A synthetic class outside both owner packages
also exercises constructors, overloads, unchecked/testing annotations, native
methods and an annotated field through scanning and R8.

A separate Java probe invokes `JniZero.init()` before and after shrinking, and
checks its empty list/map and class loader. The probe is never an R8 input or
keep root. This executes the Java helper used by native InitVM on the host JDK;
it does not load native WebRTC or execute Android initialization on ART.

The consumer check builds the production Android library Gradle configuration
in a temporary tree, without generated UniFFI sources or native libraries. It
then builds minified Release apps using the protected JAR and, independently,
an unprotected JAR plus the resulting AAR. The app supplies no WebRTC keep
rules. Both DEX outputs must retain every required JNI signature. D8 may widen
Java visibility, which JNI ignores; static/instance access must stay the same.
Test-only missing-class filters are never shipped in consumer rules.

Negative controls cover an entirely unprotected app and partial-rule artifacts
with only JNI-zero annotation rules removed. The latter run through standalone
R8 and both JAR/AAR consumer routes: all other required members must survive,
all four JNI-zero entries must be absent, and the same complete checker must
reject the output. The partial classfile JAR must also fail the initialization
probe with `ClassNotFoundException`. R8 reads embedded rules too, so the negative
JAR replaces those rules as well as the external configuration.

The Rust API checker compiles three valid consumers and requires three invalid
consumers to fail for the intended unsafe/borrow/lifetime diagnostic. Cargo's
artifact messages locate both target libraries and host procedural macros, so
custom target directories work. The ARM64 CI build runs these checks in Release
with explicit NDK compiler settings: a preceding `cargo ndk` process cannot
export its environment into this step, and the checker needs raw Cargo JSON.
The aggregate CI filter includes Gradle scripts and wrapper files, because the
consumer checks read both the production Android library and consumer projects.

Cross-compilation checks JNI/C++ ABI compatibility. It does not exercise the
Android-only Rust API at runtime or prove correct texture rendering.

## Android integration acceptance (pending)

Before presenting the feature as ready, record the exact SDK/WebRTC revisions,
Java artifact, device/API level, decoder, codec, dimensions and graphics backend.
Then exercise at least these cases against this exact implementation:

- Start a minified Android app using only the delivered consumer rules, and
  execute native WebRTC initialization on ART before creating an EGL factory.
- Repeated create, receive, render, stop and drop; both context/factory drop
  orders; multiple factories and cross-thread release.
- Close while frames and GPU work remain outstanding; stop receiving, await GPU
  completion, release held frames, then tear down tracks/factories/share group.
- Software fallback, OES and 2D buffers, transform/rotation, resolution changes
  and EGL context loss. No deadlocks, stale textures or use-after-free.
- Pending Java exceptions, invalid context, decoder creation failure and
  partial initialization; no unexplained retained owners after cleanup.
- Real JNI global-reference counts, outstanding decoded/GPU frames, codec
  instances, threads and FDs before and after repeated teardown. Use weak-owner
  or explicit retirement evidence where available, not only destructor logs.
- Native/Java/GPU memory over a sustained receive workload and repeated cycles.
  Separate bounded caches/high-water marks from retained objects. RSS alone is
  neither proof of a leak nor proof of leak freedom.

No current host result satisfies this device checklist. Full binding performance
claims require matched A/B settings and separate measurements of SDK delivery,
renderer processing, CPU and frame rate. Do not attribute changes in network RTT
or packet loss to this texture accessor without independent evidence.
