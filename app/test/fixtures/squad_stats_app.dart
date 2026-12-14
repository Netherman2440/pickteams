// Credential-free synthetic input for the unchanged real squad statistics UI.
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

Player _player(String id, String name) => Player(
  playerId: id,
  squadId: 'synthetic',
  name: name,
  ranking: 65,
  baseRanking: 50,
  createdAt: DateTime(2026),
);

class _SquadStatsRoster extends RoleRoster {
  @override
  Future<List<Player>> getSquadPlayers({required String squadId}) async => [
    _player('player', 'Jan Testowy'),
    _player('other', 'Ola Testowa'),
    _player('third', 'Karol Próbny'),
    for (var i = 4; i <= 24; i++)
      _player('test-${i.toString().padLeft(2, '0')}', 'Zawodnik Testowy $i'),
  ];
}

class SquadStatsFixtureApp extends StatelessWidget {
  const SquadStatsFixtureApp({super.key});

  @override
  Widget build(BuildContext context) => ProviderScope(
    overrides: [
      goalComparisonRepositoryProvider.overrideWithValue(RoleHistory()),
      getSquadPlayersUseCaseProvider.overrideWithValue(
        GetSquadPlayersUseCase(_SquadStatsRoster()),
      ),
      squadStatsProvider.overrideWith(
        (ref, id) async => SquadStats(
          topPlayer: _player('player', 'Jan Testowy'),
          worstPlayer: null,
          topRisingStar: _player('other', 'Ola Testowa'),
          matchesCount: 3,
          totalGoals: 22,
          totalHomeGoals: 11,
          totalAwayGoals: 11,
          avgGoalsPerMatch: 22 / 3,
          avgHomeGoals: 11 / 3,
          avgAwayGoals: 11 / 3,
          playersCount: 24,
          avgPlayerScore: 65,
        ),
      ),
    ],
    child: MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: AppTheme.darkTheme,
      builder: (context, child) => Column(
        children: [
          const Material(
            color: Colors.amber,
            child: SafeArea(
              bottom: false,
              child: Padding(
                padding: EdgeInsets.all(8),
                child: Text(
                  'SYNTHETIC DATA · 24 test players',
                  style: TextStyle(color: Colors.black, fontSize: 12),
                ),
              ),
            ),
          ),
          Expanded(child: child!),
        ],
      ),
      home: const SquadStatsPage(squadId: 'synthetic'),
    ),
  );
}
