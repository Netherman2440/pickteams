// Credential-free render harness. All state lives in this process.
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'package:app/core/app_theme.dart';
import 'package:app/core/app_router.dart' show buildRootShell;
import 'package:app/features/auth/domain/entities/auth_entity.dart';
import 'package:app/features/auth/presentation/providers/auth_notifier.dart';
import 'package:app/features/draft/domain/repositories/draft_acceptance_repository.dart';
import 'package:app/features/draft/infrastructure/repositories/supabase_draft_acceptance_repository.dart';
import 'package:app/features/draft/domain/entities/draft.dart';
import 'package:app/features/draft/domain/entities/draft_rule.dart';
import 'package:app/features/draft/presentation/controllers/draft_session_notifier.dart';
import 'package:app/features/draft/presentation/pages/draft_results_page.dart';
import 'package:app/features/draft/presentation/pages/draft_selection_page.dart';
import 'package:app/features/draft/presentation/state/draft_session_state.dart';
import 'package:app/features/matches/application/dto/match_details_dto.dart';
import 'package:app/features/matches/application/dto/player_dto.dart';
import 'package:app/features/matches/application/dto/team_dto.dart';
import 'package:app/features/matches/presentation/controllers/match_details_notifier.dart';
import 'package:app/features/matches/presentation/pages/match_details_page.dart';
import 'package:app/features/players/application/usecases/get_squad_players_usecase.dart';
import 'package:app/features/players/domain/entities/player.dart';
import 'package:app/features/players/domain/repositories/player_repository.dart';
import 'package:app/features/squads/domain/entities/squad.dart';
import 'package:app/features/squads/domain/entities/user_squad_role.dart';
import 'package:app/features/squads/presentation/state/squad_detail_notifier.dart';

final fixturePlayers = [
  for (final (i, name) in [
    'Michał Kowalski',
    'Łukasz Wiśniewski',
    'Paweł Zieliński',
    'Krzysztof Wójcik',
    'Tomasz Kamiński',
    'Jakub Lewandowski',
    'Piotr Nowak',
    'Bartosz Mazur',
    'Adam Dąbrowski',
    'Marcin Kaczmarek',
    'Mateusz Szymański',
    'Rafał Woźniak',
    'Wojciech Kozłowski',
    'Grzegorz Jankowski',
    'Marek Wojciechowski',
    'Andrzej Wróbel',
    'Jan Krawczyk',
    'Robert Zając',
    'Dawid Król',
    'Filip Wieczorek',
    'Karol Jabłoński',
    'Szymon Nowakowski',
  ].indexed)
    Player(
      playerId: 'p$i',
      squadId: 'fixture',
      name: name,
      baseRanking: 50,
      ranking: 60.25 - i / 2,
      createdAt: DateTime(2026, 1, 1),
    ),
];

class FixtureWrites {
  List<String> homeIds = [];
  List<String> awayIds = [];
  int acceptances = 0;
  int deletions = 0;
  int rematches = 0;
  Object? draftExtra;
  MatchDetailsDto? storedMatch;
  int teamSaves = 0;
  int metaSaves = 0;
}

class PlayerListsFixture extends StatefulWidget {
  const PlayerListsFixture({
    super.key,
    this.page = 'match',
    this.role = SquadRole.owner,
    this.writes,
    this.match,
    this.textScale,
    this.systemPadding,
    this.players,
    this.guest = false,
    this.brightness = Brightness.dark,
    this.proposalMatchId,
  });
  final String page;
  final SquadRole role;
  final FixtureWrites? writes;
  final MatchDetailsDto? match;
  final double? textScale;
  final EdgeInsets? systemPadding;
  final List<Player>? players;
  final bool guest;
  final Brightness brightness;
  final String? proposalMatchId;
  @override
  State<PlayerListsFixture> createState() => _PlayerListsFixtureState();
}

class _PlayerListsFixtureState extends State<PlayerListsFixture> {
  late final GoRouter router = GoRouter(
    initialLocation: widget.page == 'match'
        ? '/squads/fixture/matches/match'
        : '/squads/fixture/${widget.page}',
    routes: [
      ShellRoute(
        builder: buildRootShell,
        routes: [
          GoRoute(
            path: '/squads/:squadId/selection',
            name: 'draftCreate',
            builder: (_, state) {
              widget.writes?.draftExtra = state.extra;
              final extra = state.extra as Map<String, dynamic>?;
              return DraftSelectionPage(
                squadId: 'fixture',
                initialSelectedIds:
                    extra?['selectedIds'] as List<String>? ??
                    fixturePlayers.take(16).map((p) => p.playerId).toList(),
              );
            },
          ),
          GoRoute(
            path: '/squads/:squadId/matches/draft',
            name: 'draftSelection',
            builder: (_, state) => DraftSelectionPage(
              squadId: 'fixture',
              initialSelectedIds:
                  (state.extra as Map<String, dynamic>?)?['selectedIds']
                      as List<String>?,
            ),
          ),
          GoRoute(
            path: '/squads/:squadId/matches/preview',
            name: 'draftPreview',
            builder: (_, _) => _results(),
          ),
          GoRoute(
            path: '/squads/:squadId/results',
            name: 'draftRelations',
            builder: (_, _) => _results(),
          ),
          GoRoute(
            path: '/squads/:squadId/matches/:matchId/draft',
            name: 'matchDraft',
            builder: (_, _) => _results(),
          ),
          GoRoute(
            path: '/squads/:squadId/match',
            name: 'matches',
            builder: (_, _) =>
                const MatchDetailsPage(squadId: 'fixture', matchId: 'match'),
          ),
          GoRoute(
            path: '/squads/:squadId/matches/:matchId',
            name: 'matchDetails',
            builder: (_, _) =>
                const MatchDetailsPage(squadId: 'fixture', matchId: 'match'),
          ),
          GoRoute(
            path: '/squads/:squadId/players/:playerId',
            name: 'playerDetails',
            builder: (_, state) => Scaffold(
              appBar: AppBar(title: const Text('Fake player destination')),
              body: Text(state.pathParameters['playerId']!),
            ),
          ),
        ],
      ),
    ],
  );

  Widget _results() => DraftResultsPage(
    squadId: 'fixture',
    matchId: widget.proposalMatchId,
    selectedPlayerIds: (widget.players ?? fixturePlayers.take(16))
        .map((p) => p.playerId)
        .toList(),
  );

  @override
  void dispose() {
    router.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ProviderScope(
    overrides: [
      authStateProvider.overrideWith(() => _FixtureAuth(widget.guest)),
      squadDetailProvider.overrideWith(
        (ref, id) async => Squad(
          squadId: id,
          ownerId: 'fixture',
          name: 'Przykładowy skład',
          visibility: SquadVisibility.private,
          sportType: SportType.football,
          createdAt: DateTime(2026, 1, 1),
          role: widget.role,
        ),
      ),
      getSquadPlayersUseCaseProvider.overrideWithValue(
        GetSquadPlayersUseCase(_FixturePlayers()),
      ),
      draftSessionNotifierProvider.overrideWith(
        () => _FixtureDraft(
          widget.players,
          widget.proposalMatchId == null ? null : widget.match,
        ),
      ),
      matchDetailsProvider.overrideWith(
        () => FixtureMatch(initial: widget.match, writes: widget.writes),
      ),
      draftAcceptanceRepositoryProvider.overrideWithValue(
        _FixtureAcceptance(widget.writes, widget.match, widget.players),
      ),
    ],
    child: MaterialApp.router(
      theme: widget.brightness == Brightness.dark
          ? AppTheme.darkTheme
          : AppTheme.lightTheme,
      routerConfig: router,
      debugShowCheckedModeBanner: false,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(
          textScaler: widget.textScale == null
              ? null
              : TextScaler.linear(widget.textScale!),
          padding: widget.systemPadding,
          viewPadding: widget.systemPadding,
        ),
        child: child!,
      ),
    ),
  );
}

class _FixtureAuth extends AuthNotifier {
  _FixtureAuth(this.guest);
  final bool guest;

  @override
  AsyncValue<AuthEntity?> build() => AsyncData(
    AuthEntity(
      accessToken: '',
      refreshToken: '',
      userId: 'fixture',
      isAnonymous: guest,
      email: 'fixture@example.invalid',
    ),
  );
}

class _FixturePlayers implements PlayerRepository {
  @override
  Future<List<Player>> getSquadPlayers({required String squadId}) async =>
      fixturePlayers;
  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnsupportedError('Fixture: ${invocation.memberName}');
}

class _FixtureDraft extends DraftSessionNotifier {
  _FixtureDraft(this.players, this.match);
  final List<Player>? players;
  final MatchDetailsDto? match;

  @override
  Future<void> load({
    required String squadId,
    required List<String> selectedPlayerIds,
    required DraftAlgorithm algorithm,
    List<DraftRule> rules = const [],
    String? matchId,
    bool playWithSubstitute = true,
  }) async {
    final roster = players ?? fixturePlayers.take(16).toList();
    final half = roster.length ~/ 2;
    final home = roster.take(half).toList();
    final away = roster.skip(half).toList();
    state = AsyncData(
      DraftSessionState(
        proposals: [
          Draft.twoTeams(
            homePlayers: home,
            awayPlayers: away,
            homeTotalRanking: 466,
            awayTotalRanking: 434,
          ),
          Draft.twoTeams(
            homePlayers: away,
            awayPlayers: home,
            homeTotalRanking: 434,
            awayTotalRanking: 466,
          ),
        ],
        selectedIndex: 0,
        seed: 1,
        home: home,
        away: away,
        winRateMatrix: const {},
        homeWinProbability: .52,
        homeColor: match?.homeTeam?.color ?? '#FFFFFF',
        awayColor: match?.awayTeam?.color ?? '#000000',
      ),
    );
  }
}

MatchDetailsDto fixtureMatch({
  int? homeScore,
  int? awayScore,
  double? homeWinProbability = .52,
  List<String>? homeIds,
  List<String>? awayIds,
  String? tournamentId,
  bool withoutTeams = false,
  List<Player>? players,
  String homeColor = '#1E88E5',
  String awayColor = '#E53935',
}) {
  final roster = players ?? fixturePlayers;
  TeamDto team(String id, String name, String color, List<String> ids) =>
      TeamDto(
        teamId: id,
        matchId: 'match',
        name: name,
        color: color,
        players: [
          for (final id in ids)
            PlayerDto(
              playerId: id,
              name: roster.firstWhere((p) => p.playerId == id).name,
              // Snapshot differs from today's ranking in the selection fixture.
              ranking:
                  roster.firstWhere((p) => p.playerId == id).ranking - 10.125,
            ),
        ],
      );
  return MatchDetailsDto(
    matchId: 'match',
    squadId: 'fixture',
    createdAt: DateTime(2026, 11, 10, 18),
    tournamentId: tournamentId,
    homeScore: homeScore,
    awayScore: awayScore,
    homeWinProbability: homeWinProbability,
    homeTeam: withoutTeams
        ? null
        : team(
            'home',
            'Niebiescy',
            homeColor,
            homeIds ?? fixturePlayers.take(8).map((p) => p.playerId).toList(),
          ),
    awayTeam: withoutTeams
        ? null
        : team(
            'away',
            'Czerwoni',
            awayColor,
            awayIds ??
                fixturePlayers.skip(8).take(8).map((p) => p.playerId).toList(),
          ),
  );
}

class FixtureMatch extends MatchDetailsNotifier {
  FixtureMatch({this.initial, this.writes});
  final MatchDetailsDto? initial;
  final FixtureWrites? writes;

  @override
  AsyncValue<MatchDetailsDto> build(String matchId) =>
      AsyncData(writes?.storedMatch ?? initial ?? fixtureMatch());
  @override
  Future<void> updateScore(String squadId, int homeScore, int awayScore) async {
    _replace(homeScore: homeScore, awayScore: awayScore);
  }

  @override
  Future<void> updateTeams(
    List<String> homePlayerIds,
    List<String> awayPlayerIds,
  ) async {
    if (writes != null) writes!.teamSaves++;
    final match = state.requireValue;
    final players = {
      for (final player in [
        ...?match.homeTeam?.players,
        ...?match.awayTeam?.players,
      ])
        player.playerId: player,
    };
    _replace(
      homeTeam: _team(
        match.homeTeam!,
        players: [for (final id in homePlayerIds) players[id]!],
      ),
      awayTeam: _team(
        match.awayTeam!,
        players: [for (final id in awayPlayerIds) players[id]!],
      ),
    );
  }

  @override
  Future<void> updateTeamsMeta({
    required String homeTeamId,
    required String awayTeamId,
    String? homeName,
    String? homeColor,
    String? awayName,
    String? awayColor,
  }) async {
    if (writes != null) writes!.metaSaves++;
    final match = state.requireValue;
    _replace(
      homeTeam: _team(match.homeTeam!, name: homeName, color: homeColor),
      awayTeam: _team(match.awayTeam!, name: awayName, color: awayColor),
    );
  }

  TeamDto _team(
    TeamDto team, {
    String? name,
    String? color,
    List<PlayerDto>? players,
  }) => TeamDto(
    teamId: team.teamId,
    matchId: team.matchId,
    name: name ?? team.name,
    color: color ?? team.color,
    players: players ?? team.players,
  );

  void _replace({
    int? homeScore,
    int? awayScore,
    TeamDto? homeTeam,
    TeamDto? awayTeam,
  }) {
    final match = state.requireValue;
    state = AsyncData(
      MatchDetailsDto(
        matchId: match.matchId,
        squadId: match.squadId,
        tournamentId: match.tournamentId,
        scoreType: match.scoreType,
        scoreMeta: match.scoreMeta,
        createdAt: match.createdAt,
        homeWinProbability: match.homeWinProbability,
        homeScore: homeScore ?? match.homeScore,
        awayScore: awayScore ?? match.awayScore,
        homeTeam: homeTeam ?? match.homeTeam,
        awayTeam: awayTeam ?? match.awayTeam,
      ),
    );
    writes?.storedMatch = state.requireValue;
  }

  @override
  Future<MatchDetailsDto> rematch() async {
    if (writes != null) writes!.rematches++;
    return fixtureMatch();
  }

  @override
  Future<void> deleteMatch() async {
    if (writes != null) writes!.deletions++;
  }
}

class _FixtureAcceptance implements DraftAcceptanceRepository {
  _FixtureAcceptance(this.writes, this.initial, this.players);
  final FixtureWrites? writes;
  final MatchDetailsDto? initial;
  final List<Player>? players;

  @override
  Future<String> accept({
    required String requestId,
    required String squadId,
    String? matchId,
    required Map<String, dynamic> payload,
  }) async {
    if (writes != null) writes!.acceptances++;
    writes?.homeIds = (payload['home'] as List).cast<String>();
    writes?.awayIds = (payload['away'] as List).cast<String>();
    // In-memory equivalent of the existing RPC's insert/default and redraw
    // metadata preservation contract. This fixture never contacts Supabase.
    writes?.storedMatch = fixtureMatch(
      homeIds: (payload['home'] as List).cast<String>(),
      awayIds: (payload['away'] as List).cast<String>(),
      players: players,
      homeColor: matchId == null
          ? '#FFFFFF'
          : initial?.homeTeam?.color ?? '#808080',
      awayColor: matchId == null
          ? '#000000'
          : initial?.awayTeam?.color ?? '#808080',
    );
    return matchId ?? 'match';
  }
}
