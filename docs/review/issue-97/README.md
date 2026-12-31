# Mobile match editing — synthetic Flutter captures

These are animated Flutter **widget-test frames, not Android recordings**. The portrait captures below start with the same in-memory 7 vs 7 match (14 : 5, mixed-width historical rankings), using the app shell and match page. No account or backend is needed. The blue area marks the simulated bottom inset, not a rendered keyboard. Frame holds are for readability, not a performance measurement.

| Logical pixels | Score: focus, change both scores, hide inset, save | Teams: long press, transfer, reach last player, save |
| --- | --- | --- |
| 320 × 568 | [Score](320-score.gif) | [Teams](320-team.gif) |
| 390 × 950 | [Score](390-score.gif) | [Teams](390-team.gif) |

The frames use 24 dp top and bottom safe areas at text scale 1. The score sequence raises `viewInsets.bottom` to 280 dp and removes bottom padding, then restores both. On the short screen all player rows can be covered. The geometry tests compare the rows underneath, not just the visible area.

## Review regressions (also simulated)

- [568 × 320](568-score.gif) and [844 × 390](844-score.gif): the same 7 vs 7 fixture with 180 and 220 dp keyboard insets respectively. While editing, the score fields take the date's place in the match toolbar. Both inputs end at y=136, above the simulated keyboard at y=140 or y=170. The roster viewport stays 160 or 230 dp tall, respectively, including the covered area.
- [390 × 640, 4 vs 4 without a probability or level panel](390-team-no-probability.gif): the rows measure 86 dp before editing and 87.75 dp while editing. A long press at the bottom puts the removal target at the top, leaving a clear path to transfer the last away player across the screen. The hint scrolls into view after the transfer.

## Repeat the checks

From `app/`:

```sh
flutter pub get --enforce-lockfile
flutter test --no-pub --concurrency=1 test/features/matches/presentation/match_edit_layout_test.dart test/features/matches/presentation/match_score_breakpoint_test.dart test/features/matches/presentation/team_transfer_gesture_test.dart
```

## Still needed: Android with the system keyboard

Use a dedicated Android test device or AVD with the software keyboard enabled and notifications disabled. Run `flutter run -d <android-device-id> -t tool/match_edit_android_preview.dart` from `app/`. Record only the synthetic app and keyboard. Repeat on a narrow, short display and a taller phone, including score entry in landscape. Restart the fixture between flows to reset the match.

1. Open **Akcje meczu → Wprowadź wynik**. Tap each score, enter 21 and 13, then dismiss the keyboard. Check that the numeric keyboard covers the lower list without moving the rows or controls. Save and check the result.
2. Open **Akcje meczu → Edytuj składy**. Hold the first home player and drag to the away column. Check the totals, scroll to the last player and save. Reopen, change a team name and color, then cancel and check that neither change persisted.
