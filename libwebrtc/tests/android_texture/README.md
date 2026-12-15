# Android texture API compile checks

Run `python3 libwebrtc/tests/android_texture/check.py --release` from the
workspace root with the Android target and normal WebRTC/NDK build setup.
The checker uses Cargo's actual artifacts, including host procedural macros.
The ARM64 build workflow runs this command and checks fixture formatting.
It explicitly configures NDK CC/CXX/AR and the target linker before the checker;
a previous `cargo ndk build` does not export that environment to later steps.
See [the validation commands](../../docs/android-native-textures-validation.md)
for the same Linux/macOS compiler setup. Raw Cargo JSON is required for artifact
discovery, so keep the checker's direct Cargo invocation.

| Fixture | Expected result | Contract |
| --- | --- | --- |
| valid | Compile | A texture descriptor borrows its decoder-origin buffer |
| factory | Compile | The factory does not borrow the Rust registration wrapper |
| copied_id | Compile | A copied integer cannot enforce frame/GPU lifetime |
| escape | Reject lifetime escape | A descriptor cannot become static |
| safe | Reject E0133 | Native-buffer provenance requires an unsafe call |
| use_after_drop | Reject E0505 | A borrowed descriptor cannot outlive its source |

These files are compiled, never executed. They do not validate Java decoding,
EGL ownership or GPU completion. Their unsafe consumers require Android Java
decoder provenance, as documented by the actual accessor. Renderer fences and
the underlying EGL share group remain the caller's responsibility.
