import 'dart:ui' show PointerDeviceKind;

import 'package:app/features/matches/presentation/widgets/match_player_tile.dart';
import 'package:app/features/matches/presentation/widgets/match_view_roster.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:google_fonts/google_fonts.dart';

import '../../../fixtures/lineup_app.dart';
import 'team_transfer_gesture_test.dart' show edit, move, names, viewport;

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
        final rows = teams ? find.byType(MatchPlayerTile) : viewRows;
        expect(rows, findsNWidgets(14));
        if (width > 1000) {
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

  // Include compact content beside the rail and landscape phones on both
  // sides of the wide-content breakpoint.
  for (final (size, inset) in [
    (const Size(320, 568), 280.0),
    (const Size(390, 950), 280.0),
    (const Size(720, 640), 280.0),
    (const Size(568, 320), 180.0),
    (const Size(844, 390), 220.0),
  ]) {
    testWidgets('score entry at $size keeps the roster under the keyboard', (
      tester,
    ) async {
      viewport(tester, size.width, height: size.height);
      tester.view.viewPadding = const FakeViewPadding(top: 24, bottom: 24);
      tester.view.padding = tester.view.viewPadding;
      await tester.pumpWidget(lineupFixture(count: 7, wideRankings: true));
      await tester.pumpAndSettle();
      final rows = find.byType(MatchViewPlayerPanel);
      List<Rect> bounds() => [
        for (var i = 0; i < 14; i++) tester.getRect(rows.at(i)),
      ];
      final before = bounds();
      final viewBounds = tester.getRect(find.byType(CustomScrollView));
      final rowSize = tester.getSize(rows.first);
      await scoreEdit(tester);
      final editing = bounds();
      for (var i = 0; i < before.length; i++) {
        expect(tester.getSize(rows.at(i)), rowSize);
        expect(editing[i].left, before[i].left);
        expect(
          editing[i].top - editing.first.top,
          closeTo(before[i].top - before.first.top, .01),
        );
      }
      final fields = find.byType(TextField);
      final viewportBounds = tester.getRect(find.byType(CustomScrollView));
      expect(viewportBounds.height, greaterThan(0));
      if (size.width > size.height && size.height < 600) {
        expect(viewportBounds, viewBounds);
        expect(editing, before);
      }
      final keyboardTop = size.height - inset;
      for (final (field, score) in [
        (fields.first, '21'),
        (fields.last, '13'),
      ]) {
        expect(
          tester.widget<TextField>(field).keyboardType,
          TextInputType.number,
        );
        await tester.tap(field);
        tester.view.viewInsets = FakeViewPadding(bottom: inset);
        tester.view.padding = const FakeViewPadding(top: 24);
        await tester.enterText(field, score);
        await tester.pumpAndSettle();
        expect(tester.getRect(find.byType(CustomScrollView)), viewportBounds);
        expect(bounds(), editing);
        expect(editing.last.bottom, greaterThan(keyboardTop));
        for (final control in [
          fields.first,
          fields.last,
          find.byTooltip('Zapisz'),
          find.byTooltip('Anuluj'),
        ]) {
          expect(control.hitTestable(), findsOneWidget);
          expect(
            tester.getRect(control).bottom,
            lessThanOrEqualTo(keyboardTop),
          );
        }
      }
      tester.view.viewInsets = const FakeViewPadding();
      tester.view.padding = tester.view.viewPadding;
      await tester.pumpAndSettle();
      expect(bounds(), editing);
      await tester.tap(find.byTooltip('Zapisz'));
      await tester.pumpAndSettle();
      expect(find.text('21'), findsOneWidget);
      expect(find.text('13'), findsOneWidget);
      expect(bounds(), before);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('large landscape labels fit inside the toolbar above the IME', (
    tester,
  ) async {
    viewport(tester, 568, height: 320);
    tester.view.viewPadding = const FakeViewPadding(top: 24, bottom: 24);
    tester.view.padding = tester.view.viewPadding;
    await tester.pumpWidget(lineupFixture(scale: 1.6));
    await tester.pumpAndSettle();
    await scoreEdit(tester);
    await tester.tap(find.byType(TextField).first);
    tester.view.viewInsets = const FakeViewPadding(bottom: 180);
    tester.view.padding = const FakeViewPadding(top: 24);
    await tester.pumpAndSettle();
    final toolbar = tester.getRect(
      find.ancestor(
        of: find.byTooltip('Zapisz'),
        matching: find.byType(AppBar),
      ),
    );
    expect(toolbar.bottom, lessThanOrEqualTo(140));
    for (final label in ['Gospodarze', 'Goście']) {
      final box = tester.renderObject<RenderBox>(find.text(label));
      final painted = MatrixUtils.transformRect(
        box.getTransformTo(null),
        Offset.zero & box.size,
      );
      expect(painted.top, greaterThanOrEqualTo(toolbar.top));
      expect(painted.bottom, lessThanOrEqualTo(toolbar.bottom));
    }
    await tester.tap(find.byTooltip('Anuluj'));
    await tester.pumpAndSettle();
    expect(find.byType(TextField), findsNothing);
    expect(tester.takeException(), isNull);
  });

  for (final (size, count, probability) in [
    (const Size(320, 568), 7, .52),
    (const Size(390, 950), 7, .52),
    (const Size(720, 640), 7, .52),
    (const Size(390, 640), 4, null),
  ]) {
    testWidgets('team edit at $size fills both columns and reaches last row', (
      tester,
    ) async {
      viewport(tester, size.width, height: size.height);
      tester.view.viewPadding = const FakeViewPadding(top: 24, bottom: 24);
      tester.view.padding = tester.view.viewPadding;
      await tester.pumpWidget(
        lineupFixture(
          count: count,
          wideRankings: true,
          homeWinProbability: probability,
        ),
      );
      await tester.pumpAndSettle();
      final view = find.byType(MatchViewPlayerPanel);
      final columns = [tester.getRect(view.first), tester.getRect(view.at(1))];
      final lastBottom = tester.getRect(view.last).bottom;
      await edit(tester);
      final rows = find.byType(MatchPlayerTile);
      final height = tester.getSize(rows.first).height;
      expect(height, greaterThanOrEqualTo(columns.first.height * .9));
      for (var i = 0; i < count * 2; i++) {
        final rect = tester.getRect(rows.at(i));
        final column = columns[i ~/ count];
        expect(rect.left, column.left);
        expect(rect.width, column.width);
        expect(rect.height, closeTo(height, .01));
        expect(
          rect.top,
          closeTo(tester.getRect(rows.first).top + (i % count) * height, .01),
        );
      }
      expect(
        tester.getRect(rows.last).bottom,
        greaterThanOrEqualTo(lastBottom - 32),
      );
      await tester.ensureVisible(rows.last);
      await tester.pumpAndSettle();
      expect(rows.last.hitTestable(), findsOneWidget);
      expect(tester.getRect(rows.last).bottom, lessThanOrEqualTo(size.height));
      final last = tester.widget<MatchPlayerTile>(rows.last).player;
      await move(tester, last.playerId, 0, PointerDeviceKind.touch);
      expect(names(tester, 0), contains(last.name));
      expect(names(tester, 1), isNot(contains(last.name)));
      await tester.tap(find.byTooltip('Anuluj'));
      await tester.pumpAndSettle();
      expect(
        tester.getCenter(find.text(last.name)).dx,
        greaterThan(size.width / 2),
      );
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('last-row transfer does not hit removal before scrolling', (
    tester,
  ) async {
    viewport(tester, 390, height: 640);
    tester.view.viewPadding = const FakeViewPadding(top: 24, bottom: 24);
    tester.view.padding = tester.view.viewPadding;
    await tester.pumpWidget(lineupFixture(count: 4, homeWinProbability: null));
    await tester.pumpAndSettle();
    await edit(tester);

    final last = find.byType(MatchPlayerTile).last;
    final player = tester.widget<MatchPlayerTile>(last).player;
    // Do not call ensureVisible: it would scroll the row away from the edge.
    Future<TestGesture> liftLast() async {
      final start = tester.getCenter(last);
      final drag = await tester.startGesture(start);
      await tester.pump(const Duration(milliseconds: 600));
      expect(tester.getCenter(last), start);
      return drag;
    }

    final drag = await liftLast();
    await drag.moveTo(tester.getCenter(find.byType(MatchPlayerTile).at(3)));
    await drag.up();
    await tester.pumpAndSettle();
    expect(names(tester, 0), contains(player.name));
    expect(names(tester, 1), isNot(contains(player.name)));

    final remove = await liftLast();
    await remove.moveTo(
      tester.getCenter(find.text('Przeciągnij tutaj, aby usunąć')),
    );
    await remove.up();
    await tester.pumpAndSettle();
    expect(names(tester, 0), hasLength(5));
    expect(names(tester, 1), hasLength(2));

    final hint = find.textContaining('Przytrzymaj gracza', skipOffstage: false);
    await tester.ensureVisible(hint);
    await tester.pumpAndSettle();
    expect(hint.hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('pushed match overlays only the score keyboard, not team names', (
    tester,
  ) async {
    viewport(tester, 360, height: 640);
    await tester.pumpWidget(lineupFixture(page: 'results', count: 7));
    await tester.pumpAndSettle();
    tester
        .element(find.byType(CustomScrollView).first)
        .pushNamed(
          'matchDetails',
          pathParameters: {'squadId': 'fixture', 'matchId': 'match'},
        );
    await tester.pumpAndSettle();
    final scroll = find.byType(CustomScrollView);
    final viewBounds = tester.getRect(scroll);
    await scoreEdit(tester);
    final scoreBounds = tester.getRect(scroll);
    await tester.tap(find.byType(TextField).first);
    tester.view.viewInsets = const FakeViewPadding(bottom: 280);
    await tester.pumpAndSettle();
    expect(tester.getRect(scroll), scoreBounds);
    await tester.tap(find.byTooltip('Anuluj'));
    await tester.pumpAndSettle();
    expect(tester.getRect(scroll), viewBounds);
    tester.view.viewInsets = const FakeViewPadding();
    await tester.pumpAndSettle();
    await edit(tester);
    await tester.enterText(find.byType(TextField).first, 'Edited');
    tester.view.viewInsets = const FakeViewPadding(bottom: 280);
    await tester.pumpAndSettle();
    expect(tester.getRect(scroll).bottom, 360);
    final last = find.byType(MatchPlayerTile).last;
    await tester.ensureVisible(last);
    await tester.pumpAndSettle();
    expect(tester.getRect(last).bottom, lessThanOrEqualTo(360));
    await tester.tap(find.byTooltip('Zapisz'));
    tester.view.viewInsets = const FakeViewPadding();
    await tester.pumpAndSettle();
    expect(find.text('Edited'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('incomplete score dismisses the overlay for validation', (
    tester,
  ) async {
    viewport(tester, 360, height: 640);
    await tester.pumpWidget(lineupFixture(savedScore: false));
    await tester.pumpAndSettle();
    await scoreEdit(tester);
    await tester.enterText(find.byType(TextField).first, '3');
    tester.view.viewInsets = const FakeViewPadding(bottom: 280);
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isTrue);
    await tester.tap(find.byTooltip('Zapisz'));
    await tester.pumpAndSettle();
    expect(tester.testTextInput.isVisible, isFalse);
    expect(find.text('Podaj oba wyniki'), findsOneWidget);
    expect(find.text('3'), findsOneWidget);
    expect(find.byType(TextField), findsNWidgets(2));
  });

  testWidgets('short desktop window retains the wide score editor', (
    tester,
  ) async {
    viewport(tester, 844, height: 390);
    await tester.pumpWidget(lineupFixture(count: 7));
    await tester.pumpAndSettle();
    await scoreEdit(tester);
    expect(find.textContaining('10.11.2026'), findsOneWidget);
    final fields = find.byType(TextField);
    expect(tester.getSize(fields.first).width, 80);
    expect(tester.getSize(fields.last).width, 80);
    await tester.tap(find.byTooltip('Anuluj'));
    await tester.pumpAndSettle();
    expect(fields, findsNothing);
    expect(tester.takeException(), isNull);
  }, variant: TargetPlatformVariant.only(TargetPlatform.linux));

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
