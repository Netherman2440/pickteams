import 'dart:async';

import 'package:app/features/players/domain/entities/player.dart';
import 'package:app/features/players/domain/services/player_goal_comparison.dart';
import 'package:app/features/squads/domain/entities/squad_stats.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_fonts/google_fonts.dart';

import '../../fixtures/role_goal_app.dart';
import '../../fixtures/squad_stats_app.dart';

class _EmptyRoster extends RoleRoster {
  @override
  Future<List<Player>> getSquadPlayers({required String squadId}) async => [];
}

class _PendingHistory extends RoleHistory {
  final pending = Completer<List<GoalComparisonMatch>>();
  @override
  Future<List<GoalComparisonMatch>> getSquadHistory(String squadId) =>
      pending.future;
}

void main() {
  setUpAll(() {
    GoogleFonts.config.allowRuntimeFetching = false;
    WidgetController.hitTestWarningShouldBeFatal = true;
  });

  Future<void> open(
    WidgetTester tester, {
    double width = 1920,
    double scale = 1,
    Future<SquadStats> Function()? stats,
    RoleHistory? history,
  }) async {
    tester.view.physicalSize = Size(width, 1080);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(
      SquadStatsFixtureApp(stats: stats, history: history, textScale: scale),
    );
    await tester.pumpAndSettle();
  }

  Future<void> bottom(WidgetTester tester) async {
    await tester.drag(find.byType(ListView), const Offset(0, -10000));
    await tester.pumpAndSettle();
  }

  void bounded(WidgetTester tester, Finder finder, double width) {
    final rect = tester.getRect(finder);
    expect(rect.left, greaterThanOrEqualTo(16));
    expect(rect.right, lessThanOrEqualTo(width - 16));
    expect(rect.width, lessThanOrEqualTo(1120));
  }

  testWidgets('comparison control does not absorb highlight semantics', (
    tester,
  ) async {
    final semantics = tester.ensureSemantics();
    await open(tester);
    final label = tester
        .getSemantics(find.byType(DropdownButton<GoalMeasure>))
        .label;
    expect(label, contains('Miara porównania'));
    expect(label, isNot(contains('Najlepszy gracz')));
    expect(label, isNot(contains('Mecze i gole')));
    final leaderLabel = tester.getSemantics(find.text('Najlepszy gracz')).label;
    expect(leaderLabel, contains('Najlepszy gracz'));
    expect(leaderLabel, isNot(contains('Gole według strony')));
    semantics.dispose();
  });

  for (final width in [1920.0, 390.0, 320.0]) {
    testWidgets('leader first, summary grouped, comparison last at $width', (
      tester,
    ) async {
      await open(tester, width: width);
      final leader = find.text('Najlepszy gracz');
      final name = find.text('Aleksandra Przykładowa');
      final rising = find.text('Wschodząca gwiazda');
      final matches = find.text('Mecze i gole');
      final averages = find.text('Średnie i gracze');
      final comparison = find.text('Gole według strony');
      expect(tester.getRect(name).bottom, lessThan(1080));
      expect(
        tester.getTopLeft(leader).dy,
        lessThan(tester.getTopLeft(name).dy),
      );
      expect(
        tester.getTopLeft(name).dy,
        lessThan(tester.getTopLeft(rising).dy),
      );
      expect(
        tester.getTopLeft(rising).dy,
        lessThan(tester.getTopLeft(matches).dy),
      );
      expect(
        tester.getBottomLeft(averages).dy,
        lessThan(tester.getTopLeft(comparison).dy),
      );
      for (final finder in [
        leader,
        name,
        rising,
        matches,
        averages,
        comparison,
      ]) {
        bounded(tester, finder, width);
      }
      if (width >= 720) {
        expect(tester.getTopLeft(matches).dy, tester.getTopLeft(averages).dy);
        expect(
          tester.getTopLeft(averages).dx,
          greaterThan(tester.getTopLeft(matches).dx),
        );
      } else {
        expect(
          tester.getTopLeft(averages).dy,
          greaterThan(tester.getBottomLeft(matches).dy),
        );
      }
      await tester.ensureVisible(find.byType(DropdownButton<GoalMeasure>));
      await tester.pumpAndSettle();
      bounded(tester, find.byType(DropdownButton<GoalMeasure>), width);
      expect(
        tester.getSize(find.byType(DropdownButton<GoalMeasure>)).width,
        lessThanOrEqualTo(420),
      );
      // Actual card bounds, not only the label's width.
      final cards = find.byType(Card).evaluate().toList();
      for (final card in cards) {
        bounded(tester, find.byWidget(card.widget), width);
      }
      await bottom(tester);
      expect(find.textContaining('Dwunastego'), findsOneWidget);
      final lastBounds = tester.getRect(find.textContaining('Dwunastego'));
      expect(lastBounds.top, greaterThan(88));
      expect(lastBounds.bottom, lessThan(1080));
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
    'long leader, large text, dropdown and reverse retain all roles',
    (tester) async {
      final longStats = SquadStats.fromMap({
        ...syntheticSquadStats.toMap(),
        'top_player': syntheticPlayer(
          'long',
          'Bardzo Długie Imię i Nazwisko Lidera Syntetycznego Składu',
        ).toMap(),
      });
      await open(tester, width: 320, scale: 1.6, stats: () async => longStats);
      expect(find.textContaining('Lidera Syntetycznego'), findsOneWidget);
      for (final measure in GoalMeasure.values) {
        final dropdown = find.byType(DropdownButton<GoalMeasure>);
        await tester.ensureVisible(dropdown);
        await tester.pumpAndSettle();
        await tester.tap(dropdown);
        await tester.pumpAndSettle();
        await tester.ensureVisible(find.text(measure.label).last);
        await tester.pumpAndSettle();
        await tester.tap(find.text(measure.label).last);
        await tester.pumpAndSettle();
        final reverse = find.text('Najkorzystniejsze najpierw');
        await tester.ensureVisible(reverse);
        await tester.pumpAndSettle();
        await tester.tap(reverse);
        await tester.pumpAndSettle();
        expect(find.text('Odwrócona kolejność'), findsOneWidget);
        expect(tester.takeException(), isNull);
      }
      await bottom(tester);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'missing highlights do not invent a leader; zero values stay zero',
    (tester) async {
      await open(tester, stats: () async => SquadStats.fromMap({}));
      expect(find.text('Brak danych'), findsNWidgets(2));
      expect(find.text('Aleksandra Przykładowa'), findsNothing);
      expect(find.text('0'), findsNWidgets(7));
      expect(find.text('0.00 : 0.00'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'comparison failure is independent; retry and refresh reload data',
    (tester) async {
      final history = RoleHistory()..fail = true;
      var reads = 0;
      await open(
        tester,
        history: history,
        stats: () async {
          reads++;
          return syntheticSquadStats;
        },
      );
      expect(find.text('Aleksandra Przykładowa'), findsOneWidget);
      expect(find.text('Nie udało się pobrać porównań.'), findsOneWidget);
      history.fail = false;
      await tester.ensureVisible(find.text('Ponów'));
      await tester.tap(find.text('Ponów'));
      await tester.pumpAndSettle();
      expect(history.reads, 2);
      expect(reads, 1);
      expect(find.textContaining('Strzelone: +3,00'), findsWidgets);
      tester
          .state<ScrollableState>(find.byType(Scrollable).first)
          .position
          .jumpTo(0);
      await tester.pumpAndSettle();
      await tester.drag(find.byType(ListView), const Offset(0, 500));
      await tester.pumpAndSettle();
      expect(history.reads, 3);
      expect(reads, 2);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('empty comparison and independent loading keep the summary', (
    tester,
  ) async {
    await tester.pumpWidget(SquadStatsFixtureApp(roster: _EmptyRoster()));
    await tester.pumpAndSettle();
    expect(find.text('Brak graczy.'), findsOneWidget);
    expect(find.text('Aleksandra Przykładowa'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    final history = _PendingHistory();
    await tester.pumpWidget(SquadStatsFixtureApp(history: history));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('Aleksandra Przykładowa'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(find.textContaining('Strzelone:'), findsNothing);
    history.pending.complete([]);
    await tester.pumpAndSettle();
    expect(find.textContaining('Strzelone: Brak danych'), findsNWidgets(12));
    expect(tester.takeException(), isNull);
  });

  testWidgets('initial stats loading does not invent a leader', (tester) async {
    final pending = Completer<SquadStats>();
    await tester.pumpWidget(SquadStatsFixtureApp(stats: () => pending.future));
    await tester.pump();
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(find.text('Najlepszy gracz'), findsNothing);
    pending.complete(syntheticSquadStats);
    await tester.pumpAndSettle();
    expect(find.text('Aleksandra Przykładowa'), findsOneWidget);
  });

  testWidgets('stats failure retries and loading does not show a fake leader', (
    tester,
  ) async {
    final pending = Completer<SquadStats>();
    var failed = false;
    await open(
      tester,
      stats: () {
        if (!failed) {
          failed = true;
          return Future.error(StateError('synthetic failure'));
        }
        return pending.future;
      },
    );
    expect(
      find.text('Nie udało się wczytać statystyk składu.'),
      findsOneWidget,
    );
    await tester.tap(find.text('Ponów'));
    await tester.pump();
    expect(find.text('Najlepszy gracz'), findsNothing);
    pending.complete(syntheticSquadStats);
    await tester.pumpAndSettle();
    expect(find.text('Aleksandra Przykładowa'), findsOneWidget);
  });
}
