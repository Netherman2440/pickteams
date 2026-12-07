import 'package:app/features/players/presentation/widgets/player_role_goal_section.dart';
import 'package:app/features/squads/presentation/widgets/stat_tile.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_fonts/google_fonts.dart';

import '../../fixtures/squad_stats_app.dart';

void main() {
  setUpAll(() => GoogleFonts.config.allowRuntimeFetching = false);

  for (final size in [const Size(1920, 1080), const Size(390, 844)]) {
    testWidgets(
      'original basic stats precede all 24 comparison rows at $size',
      (tester) async {
        tester.view.physicalSize = size;
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        await tester.pumpWidget(const SquadStatsFixtureApp());
        await tester.pumpAndSettle();

        const labels = [
          'Najlepszy gracz',
          'Wschodząca gwiazda',
          'Mecze',
          'Wszystkie gole',
          'Gole gospodarzy',
          'Gole gości',
          'Średnia goli na mecz',
          'Średni wynik (gospodarze : goście)',
          'Gracze',
          'Średni ranking gracza',
        ];
        expect(
          tester
              .widgetList<StatTile>(find.byType(StatTile))
              .map((tile) => tile.label),
          labels,
        );
        expect(find.byType(Card), findsNothing);
        final leader = tester.getRect(find.text('Najlepszy gracz'));
        expect(leader.top, greaterThan(0));
        expect(leader.bottom, lessThan(size.height));
        for (var i = 1; i < labels.length; i++) {
          expect(
            tester.getTopLeft(find.text(labels[i])).dy,
            greaterThan(tester.getBottomLeft(find.text(labels[i - 1])).dy),
          );
        }
        final impact = find.text('Gole według strony');
        expect(
          tester.getTopLeft(impact).dy,
          greaterThan(tester.getBottomLeft(find.text(labels.last)).dy),
        );
        final divider = find.byType(Divider).last;
        expect(
          tester.getTopLeft(divider).dy,
          greaterThan(tester.getBottomLeft(find.text(labels.last)).dy),
        );
        expect(
          tester.getBottomLeft(divider).dy,
          lessThanOrEqualTo(tester.getTopLeft(impact).dy),
          reason: 'Adjacent sections may share an edge but must not overlap.',
        );
        expect(find.byType(RoleGoalValues), findsNWidgets(24));
        await tester.ensureVisible(
          find.textContaining('Zawodnik Testowy 24 ·'),
        );
        await tester.pumpAndSettle();
        final last = tester.getRect(
          find.textContaining('Zawodnik Testowy 24 ·'),
        );
        expect(last.top, greaterThan(88));
        expect(last.bottom, lessThan(size.height));
        expect(tester.takeException(), isNull);
      },
    );
  }
}
