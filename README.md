# Android recordings · Pickteams #97 / PR #98

Tested [e844547](https://github.com/Netherman2440/pickteams/commit/e8445479a5ad0ba86b6e1cf316824a5772bfa704) with Flutter 3.47.9, Android 15 (API 35), x86_64 emulator at 320 dpi. All seven clips are Android screen recordings, not widget captures. They show the real match page and shell using the synthetic 7v7 fixture. No account, production data or backend. This verifies local UI behavior, not remote persistence.

| Viewport (dp) | Score and numeric keyboard | Transfer and save |
| --- | --- | --- |
| 320 × 568 | [Score](320x568-score.mp4) | [Teams and scroll](320x568-team.mp4) |
| 390 × 950 | [Score](390x950-score.mp4) | [Teams](390x950-team.mp4) |
| 568 × 320 | [Score](568x320-score.mp4) | — |
| 844 × 390 | [Score](844x390-score.mp4) | — |

[Cancel a name and color change with the keyboard visible](390x950-cancel.mp4). The green swatch and edited name revert to blue and Niebiescy.

## Reproduce

From `app/` on the tested commit, run `flutter pub get --enforce-lockfile` and `flutter build apk --debug --no-pub --target-platform android-x64 -t tool/match_edit_android_preview.dart`. This run used JDK 21, one Gradle worker, 2 GiB Gradle heap and `-Dorg.gradle.project.android.enableJetifier=false`. Debug APK SHA-256: `34ff40e32cd952761a0909a54b37b3043e5880eff53fa1bbf3b1cea0b524464c`.

Use a dedicated emulator with the software keyboard enabled. Set density to 320 and physical resolution to twice the logical size. Rotate for landscape. Restart the preview before each flow. Capture with `adb shell screenrecord`. Input was automated with ADB taps, key events and touch gestures, with Android's own IME visible. System boot and input timing can vary on an emulator.

1. Open the match menu, choose **Wprowadź wynik**, focus each field, replace 14:5 with 21:13. Observe both fields and save/cancel buttons above the keyboard. Hide the keyboard and save. Check the score in the header.
2. Choose **Edytuj składy**, hold Michał Kowalski and move him to the other column. Ratings change from 164.7 / 69.3 to 59.4 / 152.7. Scroll to the bottom on the short phone. Save and check the new roster.
3. Edit the home name, select green, and cancel. Check the original name and blue color.

All seven streams decoded with FFmpeg. Milestone screenshots and video frames were inspected. The clips show successful runs; initial attempts affected by emulator startup and an Android background app dialog were discarded. Only the files in this evidence branch are intended for review, not merging into the product.
