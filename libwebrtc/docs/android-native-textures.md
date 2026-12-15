# Android native texture access

This opt-in `libwebrtc` API allows an Android renderer to consume a decoded
texture without first materializing I420 on the CPU. It is a foundation for
higher-level bindings, not a replacement for the room FFI video protocol or a
Unity rendering backend. Those still use their existing behavior.

## Scope and defaults

- Android hardware decoding can share the caller's EGL context. Each factory
  receives its own context; there is no process-wide context setter.
- Existing `PeerConnectionFactory::default()` and `with_options()` still pass
  no EGL context. Existing CPU frame conversion remains available.
- The context is passed to the video decoder only. No encoder, FEC, playout,
  jitter-buffer, congestion-control, bitrate or queue defaults are changed.
- Software decoders may produce CPU buffers. Treat each frame according to its
  actual buffer type. Requesting textures does not guarantee hardware decoding.
- This API exports no GPU synchronization policy. A renderer must keep its
  frame reference until its own GPU fence signals. Submitting a draw is not
  sufficient. Do not free decoder buffers immediately after `glDraw*`.

## Ownership

```text
AndroidEglContext -> JNI global reference -> Java EglBase.Context
PeerConnectionFactory -> decoder factory -> Java decoder/context references
received VideoFrame -> native buffer -> Java texture buffer
AndroidTexture<'a> --borrows--> NativeBuffer
```

`AndroidEglContext` owns a Java reference, not an EGL display/context. The
embedding application owns the EGL share group and must keep it valid through
factory, track, frame and GPU-use teardown. Dropping a registration does not
invalidate a factory's independently retained Java decoder object.

The texture descriptor owns no GL resources. Do not delete its texture ID;
apply its 4x4 column-major transform and the frame rotation separately. Both
external OES and 2D texture targets are reported explicitly.

The Java frame created to inspect a texture is temporary. Its `retain()` is
balanced after successful wrapper creation, including bridge-visible JNI
errors. The original native buffer remains owned by the caller. Both codec
factories release their temporary local references before returning, including
on long-lived attached threads. No global frame registry, background task or
additional frame queue is created.

## Android packaging

Ship the `libwebrtc.jar` next to the native library in the Cargo profile
directory. It includes the consumer rules for texture, codec and JNI-zero
initialization lookups under `META-INF/proguard/`. The Android FFI AAR includes
the same rules.
If you supply the Java classes separately, add
[the JNI rules](../../webrtc-sys/android/consumer-rules.pro) to the existing
WebRTC keep rules. Preserve them when repackaging a JAR.

A pending Java exception belongs to the caller. The bridge returns an error
without clearing it. Check and handle the exception before retrying. Exceptions
raised inside the bridge are translated to errors and cleared.

## API use

1. Initialize Android WebRTC with the VM and application context as before.
2. On an attached JNI thread, create `AndroidEglContext::new(&mut env, &context)`
   from `livekit.org.webrtc.EglBase.Context` for your renderer's share group.
3. Create `PeerConnectionFactory::with_android_egl_context(&context, false,
   false)` (or pass the same playout/WARP options as your existing factory).
4. Receive from `NativeVideoStream` and inspect `frame.buffer.as_native()`.
   Preserve the normal CPU path for non-native frames.
5. For buffers known to originate from the Android Java decoder, call
   `unsafe { buffer.android_texture() }`. On success, sample the borrowed texture
   in a context sharing the decoder's EGL objects. Keep the whole frame in a
   bounded in-flight collection until the renderer's GPU fence signals.
6. Stop and drop the stream, complete outstanding GPU work, release frames and
   tracks, drop the factory, and only then destroy the EGL share group.

### Why texture access is unsafe

WebRTC's `NativeToJavaVideoFrame` statically casts a `kNative` buffer to its
private Android buffer class. `kNative` also describes other custom buffers
(for example, pre-encoded publishing buffers). The public conversion therefore
requires an explicit provenance precondition; checking `as_native()` alone is
not enough. Never call it on a local encoded-capture or arbitrary custom buffer.

A follow-up API in WebRTC that performs a checked Android-buffer conversion
would allow a fully safe Rust accessor. This proposal does not hide the current
upstream limitation behind a safe method. Proper matching WebRTC Java classes
and Android initialization are also required; the WebRTC class loader can abort
on packaging errors before the bridge can return a JNI error.

## Validation and follow-up

The host regression test compiles the production JNI source and context holder
against fault-injecting WebRTC adapters using actual JDK JNI declarations. It
checks reference counts and observable destruction across repeated cycles,
per-operation JNI exceptions, invalid transforms, CPU/RGB/OES handling and
partial initialization with ASan/UBSan. It also executes the production
codec setup failure policy (default backend skipped versus explicit EGL error)
and compares all 16 transform values for OES and 2D. Linux additionally requires
LSan and verifies it using a deliberately leaking control program. The host test does
not initialize a real JVM, codec, EGL context or WebRTC runtime:

```sh
JAVA_HOME=/path/to/jdk python3 webrtc-sys/tests/android_texture/run.py
```

Android cross-compilation checks the real current WebRTC headers. Neither host
tests nor compilation prove real MediaCodec/EGL behavior. Before marking a
public PR ready, test the complete receive/render path on Android: repeated
connect/drop, outstanding GPU work during close, software fallback, rotated
frames, resolution changes, context loss, multiple rooms and leak stability.

See [requirements and validation coverage](android-native-textures-validation.md)
for ownership invariants, reproducible commands and pending device checks.

The next binding PR should define an explicit FFI frame-handle contract and an
opt-in Unity GLES backend with render-thread fence retirement and CPU fallback.
The existing FFI frame defaults must remain unchanged. A Vulkan backend needs
its own interop design. Performance comparisons must keep codec, resolution,
network, low-delay policy, FEC and queue options equal, and must measure the
complete new binding path rather than attribute a separate Java-only result to
this implementation.
