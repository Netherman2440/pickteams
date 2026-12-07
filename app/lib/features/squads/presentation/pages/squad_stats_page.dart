import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:app/core/error/failure.dart';
import 'package:app/features/players/application/player_goal_comparison_provider.dart';
import '../widgets/squad_role_goal_section.dart';
import 'package:app/features/squads/domain/entities/squad_stats.dart';
import 'package:app/features/squads/presentation/state/squad_stats_provider.dart';

class SquadStatsPage extends ConsumerWidget {
  const SquadStatsPage({super.key, required this.squadId});

  final String squadId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final statsState = ref.watch(squadStatsProvider(squadId));

    return Scaffold(
      appBar: AppBar(title: const Text('Statystyki')),
      body: statsState.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, _) => _StatsErrorView(
          message: _errorMessage(error),
          onRetry: () => ref.invalidate(squadStatsProvider(squadId)),
        ),
        data: (stats) => RefreshIndicator(
          onRefresh: () async {
            ref.invalidate(squadGoalHistoryProvider(squadId));
            ref.invalidate(squadRoleGoalComparisonsProvider(squadId));
            await Future.wait([
              ref.refresh(squadStatsProvider(squadId).future),
              ref.read(squadRoleGoalComparisonsProvider(squadId).future),
            ]);
          },
          child: ListView(
            padding: const EdgeInsets.all(16),
            physics: const AlwaysScrollableScrollPhysics(),
            children: [
              Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 1120),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _Highlight(
                        label: 'Najlepszy gracz',
                        value: stats.topPlayer?.name,
                        prominent: true,
                      ),
                      const SizedBox(height: 16),
                      _Highlight(
                        label: 'Wschodząca gwiazda',
                        value: stats.topRisingStar?.name,
                      ),
                      const SizedBox(height: 24),
                      _Summary(stats: stats),
                      const SizedBox(height: 32),
                      SquadRoleGoalSection(squadId: squadId),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _errorMessage(Object error) {
    if (error is Failure) {
      return error.message;
    }
    return 'Nie udało się wczytać statystyk składu.';
  }
}

class _Highlight extends StatelessWidget {
  const _Highlight({
    required this.label,
    required this.value,
    this.prominent = false,
  });

  final String label;
  final String? value;
  final bool prominent;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Semantics(
      container: true,
      child: Card(
        margin: EdgeInsets.zero,
        color: prominent ? theme.colorScheme.primaryContainer : null,
        child: Padding(
          padding: EdgeInsets.all(prominent ? 24 : 20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Semantics(
                header: true,
                child: Text(
                  label,
                  style: theme.textTheme.titleMedium?.copyWith(
                    color: prominent
                        ? theme.colorScheme.onPrimaryContainer
                        : null,
                  ),
                ),
              ),
              const SizedBox(height: 8),
              Text(
                value ?? 'Brak danych',
                style: prominent
                    ? theme.textTheme.headlineMedium?.copyWith(
                        color: theme.colorScheme.onPrimaryContainer,
                        fontWeight: FontWeight.bold,
                      )
                    : theme.textTheme.titleLarge,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

String _formatNumber(double value) {
  if ((value - value.roundToDouble()).abs() < 0.0001) {
    return value.toInt().toString();
  }
  return value.toStringAsFixed(2);
}

class _Summary extends StatelessWidget {
  const _Summary({required this.stats});
  final SquadStats stats;

  @override
  Widget build(BuildContext context) {
    final groups = [
      _StatGroup(
        title: 'Mecze i gole',
        values: {
          'Mecze': '${stats.matchesCount}',
          'Wszystkie gole': '${stats.totalGoals}',
          'Gole gospodarzy': '${stats.totalHomeGoals}',
          'Gole gości': '${stats.totalAwayGoals}',
        },
      ),
      _StatGroup(
        title: 'Średnie i gracze',
        values: {
          'Średnia goli na mecz': _formatNumber(stats.avgGoalsPerMatch),
          'Średni wynik (gospodarze : goście)':
              '${stats.avgHomeGoals.toStringAsFixed(2)} : '
              '${stats.avgAwayGoals.toStringAsFixed(2)}',
          'Gracze': '${stats.playersCount}',
          'Średni ranking gracza': _formatNumber(stats.avgPlayerScore),
        },
      ),
    ];
    return LayoutBuilder(
      builder: (context, constraints) {
        if (constraints.maxWidth < 720) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [groups[0], const SizedBox(height: 16), groups[1]],
          );
        }
        return Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(child: groups[0]),
            const SizedBox(width: 16),
            Expanded(child: groups[1]),
          ],
        );
      },
    );
  }
}

class _StatGroup extends StatelessWidget {
  const _StatGroup({required this.title, required this.values});
  final String title;
  final Map<String, String> values;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Semantics(
      container: true,
      child: Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Semantics(
                header: true,
                child: Text(title, style: theme.textTheme.titleLarge),
              ),
              const SizedBox(height: 12),
              for (final entry in values.entries)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(child: Text(entry.key)),
                      const SizedBox(width: 16),
                      Flexible(
                        child: Text(
                          entry.value,
                          textAlign: TextAlign.end,
                          style: theme.textTheme.titleMedium,
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _StatsErrorView extends StatelessWidget {
  const _StatsErrorView({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(message, textAlign: TextAlign.center),
            const SizedBox(height: 16),
            FilledButton(onPressed: onRetry, child: const Text('Ponów')),
          ],
        ),
      ),
    );
  }
}
