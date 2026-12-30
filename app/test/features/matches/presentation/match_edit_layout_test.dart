import 'package:app/features/matches/presentation/widgets/match_player_tile.dart';
import 'package:app/features/matches/presentation/widgets/match_view_roster.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_fonts/google_fonts.dart';

import '../../../fixtures/lineup_app.dart';
import 'team_transfer_gesture_test.dart' show viewport, edit;

Future<void> scoreEdit(WidgetTester tester) async {
  await tester.tap(find.byTooltip('Akcje meczu'));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Wprowadź wynik'));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(() async {
    GoogleFonts.config.allowRuntimeFetching = false;
    for (final family in ['OpenSans', 'Nunito']) {
      await (FontLoader(
        '${family}_regular',
      )..addFont(rootBundle.load('assets/fonts/$family-Regular.ttf'))).load();
    }
  });

  // Replaces the old ranking-only score-edit check. Compare one actual match
  // through both transitions, without resizing or changing text scaling.
  for (final width in [360.0, 1440.0, 1920.0]) {
    for (final teams in [false, true]) {
      testWidgets('$width ${teams ? 'team' : 'score'} edit retains roster', (
        tester,
      ) async {
        viewport(tester, width, height: 950);
        await tester.pumpWidget(lineupFixture(count: 7));
        await tester.pumpAndSettle();
        final viewRows = find.byType(MatchViewPlayerPanel);
        final before = tester.getRect(viewRows.first);
        final last = tester.getRect(viewRows.at(12));
        final names = tester
            .widgetList<MatchViewPlayerPanel>(viewRows)
            .map((row) => row.player.name)
            .toSet();
        if (teams) {
          await edit(tester);
        } else {
          await scoreEdit(tester);
        }
        expect(find.byTooltip('Zapisz').hitTestable(), findsOneWidget);
        expect(find.byTooltip('Anuluj').hitTestable(), findsOneWidget);
        expect(find.textContaining('Ranking:'), findsNWidgets(2));
        for (final name in names) {
          expect(find.text(name), findsOneWidget);
        }
        final distributed = width > 1000;
        final rows = find.byType(
          teams ||
                  !distributed ||
                  find.byType(MatchViewPlayerPanel).evaluate().isEmpty
              ? MatchPlayerTile
              : MatchViewPlayerPanel,
        );
        expect(rows, findsNWidgets(14));
        if (distributed) {
          final firstRect = tester.getRect(rows.first);
          final lastRect = tester.getRect(rows.at(teams ? 6 : 12));
          // A target border can inset an editable row by one pixel per side.
          expect(firstRect.left, closeTo(before.left, 1));
          expect(firstRect.width, closeTo(before.width, 2));
          // Only the input/header and the transfer hint may take extra space.
          // Compact rows (~32px) cannot pass this viewport-fill check (~90px).
          expect(firstRect.height, greaterThanOrEqualTo(before.height * .9));
          expect(lastRect.bottom, closeTo(last.bottom, 32));
          final step =
              tester.getRect(rows.at(teams ? 1 : 2)).top - firstRect.top;
          expect(step, closeTo(firstRect.height, .1));
          for (final row in rows.evaluate()) {
            final bounds = tester.getRect(find.byWidget(row.widget));
            expect(bounds.height, closeTo(firstRect.height, .1));
            expect(bounds.right, lessThanOrEqualTo(width));
          }
          expect(
            tester.getSize(
              find.byKey(ValueKey('${teams ? 'edit' : 'lineup'}-home-badge')),
            ),
            const Size(48, 48),
          );
        }
        await tester.tap(find.byTooltip('Anuluj'));
        await tester.pumpAndSettle();
        expect(tester.getRect(viewRows.first), before);
        expect(tester.getRect(viewRows.at(12)), last);
        expect(tester.takeException(), isNull);
      });
    }
  }

  testWidgets('wide score keyboard traversal saves and cancel restores', (
    tester,
  ) async {
    viewport(tester, 1920, height: 950);
    await tester.pumpWidget(lineupFixture(count: 7));
    await tester.pumpAndSettle();
    await scoreEdit(tester);
    final fields = find.byType(TextField);
    await tester.tap(fields.first);
    await tester.enterText(fields.first, '21');
    await tester.sendKeyEvent(LogicalKeyboardKey.tab);
    expect(
      tester
          .widget<EditableText>(find.byType(EditableText).last)
          .focusNode
          .hasFocus,
      isTrue,
    );
    await tester.enterText(fields.last, '13');
    await tester.tap(find.byTooltip('Zapisz'));
    await tester.pumpAndSettle();
    expect(find.text('21'), findsOneWidget);
    expect(find.text('13'), findsOneWidget);
    await scoreEdit(tester);
    await tester.enterText(fields.first, '99');
    await tester.tap(find.byTooltip('Anuluj'));
    await tester.pumpAndSettle();
    expect(find.text('21'), findsOneWidget);
    expect(find.text('99'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('wide team edit scrolls long rows above an open keyboard', (
    tester,
  ) async {
    viewport(tester, 1440, height: 640);
    await tester.pumpWidget(
      lineupFixture(count: 11, longNames: true, scale: 1.6),
    );
    await tester.pumpAndSettle();
    await edit(tester);
    tester.view.viewInsets = const FakeViewPadding(bottom: 280);
    await tester.tap(find.byType(TextField).first);
    await tester.enterText(find.byType(TextField).first, 'Edited');
    await tester.pumpAndSettle();
    final last = find.byType(MatchPlayerTile).last;
    await tester.ensureVisible(last);
    await tester.pumpAndSettle();
    expect(last.hitTestable(), findsOneWidget);
    expect(tester.getRect(last).bottom, lessThanOrEqualTo(360));
    expect(find.byTooltip('Anuluj').hitTestable(), findsOneWidget);
    await tester.tap(find.byTooltip('Anuluj'));
    await tester.pumpAndSettle();
    expect(find.text('Edited'), findsNothing);
    expect(tester.takeException(), isNull);
  });
}
