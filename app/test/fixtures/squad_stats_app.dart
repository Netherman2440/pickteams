// Credential-free synthetic input for the real squad page and comparisons.
import 'package:app/core/app_theme.dart';
import 'package:app/features/players/application/player_goal_comparison_provider.dart';
import 'package:app/features/players/application/usecases/get_squad_players_usecase.dart';
import 'package:app/features/players/domain/entities/player.dart';
import 'package:app/features/squads/domain/entities/squad_stats.dart';
import 'package:app/features/squads/presentation/pages/squad_stats_page.dart';
import 'package:app/features/squads/presentation/state/squad_stats_provider.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'role_goal_app.dart';

Player syntheticPlayer(String id, String name) => Player(
  playerId: id,
  squadId: 'synthetic',
  name: name,
  ranking: 65,
  baseRanking: 50,
  createdAt: DateTime(2026),
);

final syntheticSquadStats = SquadStats(
  topPlayer: syntheticPlayer('player', 'Aleksandra Przykładowa'),
  worstPlayer: null,
  topRisingStar: syntheticPlayer('other', 'Michał Testowy'),
  matchesCount: 3,
  totalGoals: 22,
  totalHomeGoals: 11,
  totalAwayGoals: 11,
  avgGoalsPerMatch: 22 / 3,
  avgHomeGoals: 11 / 3,
  avgAwayGoals: 11 / 3,
  playersCount: 12,
  avgPlayerScore: 65,
);

class SquadStatsRoster extends RoleRoster {
  @override
  Future<List<Player>> getSquadPlayers({required String squadId}) async => [
    syntheticPlayer('player', 'Aleksandra Przykładowa'),
    syntheticPlayer('other', 'Michał Testowy'),
    syntheticPlayer('third', 'Karol Próbny'),
    for (var i = 4; i <= 12; i++)
      syntheticPlayer(
        i == 12 ? 'zz-last' : 'new-$i',
        i == 12
            ? 'Bardzo Długie Syntetyczne Imię i Nazwisko Zawodnika Dwunastego'
            : 'Zawodnik Testowy $i',
      ),
  ];
}

class SquadStatsFixtureApp extends StatelessWidget {
  const SquadStatsFixtureApp({
    super.key,
    this.stats,
    this.history,
    this.roster,
    this.textScale = 1,
  });
  final Future<SquadStats> Function()? stats;
  final RoleHistory? history;
  final RoleRoster? roster;
  final double textScale;

  @override
  Widget build(BuildContext context) => ProviderScope(
    overrides: [
      goalComparisonRepositoryProvider.overrideWithValue(
        history ?? RoleHistory(),
      ),
      getSquadPlayersUseCaseProvider.overrideWithValue(
        GetSquadPlayersUseCase(roster ?? SquadStatsRoster()),
      ),
      squadStatsProvider.overrideWith(
        (ref, id) => stats?.call() ?? Future.value(syntheticSquadStats),
      ),
    ],
    child: MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: AppTheme.darkTheme,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: TextScaler.linear(textScale)),
        child: Column(
          children: [
            const Material(
              color: Colors.amber,
              child: SafeArea(
                bottom: false,
                child: Padding(
                  padding: EdgeInsets.all(8),
                  child: Text(
                    'SYNTHETIC DATA · Squad statistics · 12 test players',
                    style: TextStyle(color: Colors.black, fontSize: 12),
                  ),
                ),
              ),
            ),
            Expanded(child: child!),
          ],
        ),
      ),
      home: const SquadStatsPage(squadId: 'synthetic'),
    ),
  );
}
