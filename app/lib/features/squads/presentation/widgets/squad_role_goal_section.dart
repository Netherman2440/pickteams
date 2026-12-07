import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:app/features/players/application/player_goal_comparison_provider.dart';
import 'package:app/features/players/domain/services/player_goal_comparison.dart';
import 'package:app/features/players/presentation/widgets/player_role_goal_section.dart';

class SquadRoleGoalSection extends ConsumerStatefulWidget {
  const SquadRoleGoalSection({super.key, required this.squadId});
  final String squadId;

  @override
  ConsumerState<SquadRoleGoalSection> createState() =>
      _SquadRoleGoalSectionState();
}

class _SquadRoleGoalSectionState extends ConsumerState<SquadRoleGoalSection> {
  GoalMeasure measure = GoalMeasure.homeScored;
  bool reverse = false;

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(squadRoleGoalComparisonsProvider(widget.squadId));
    return Semantics(
      container: true,
      explicitChildNodes: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            header: true,
            child: Text(
              'Gole według strony',
              style: Theme.of(context).textTheme.titleLarge,
            ),
          ),
          const Text(roleGoalExplanation),
          const SizedBox(height: 12),
          Wrap(
            spacing: 16,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: Semantics(
                  container: true,
                  label: 'Miara porównania',
                  child: DropdownButton<GoalMeasure>(
                    value: measure,
                    isExpanded: true,
                    itemHeight: null,
                    selectedItemBuilder: (context) => [
                      for (final item in GoalMeasure.values)
                        Align(
                          alignment: AlignmentDirectional.centerStart,
                          child: Text(item.label),
                        ),
                    ],
                    items: [
                      for (final item in GoalMeasure.values)
                        DropdownMenuItem(
                          value: item,
                          child: Padding(
                            padding: const EdgeInsets.symmetric(vertical: 12),
                            child: Text(item.label),
                          ),
                        ),
                    ],
                    onChanged: (value) {
                      if (value != null) {
                        setState(() {
                          measure = value;
                          reverse = false;
                        });
                      }
                    },
                  ),
                ),
              ),
              TextButton.icon(
                onPressed: () => setState(() => reverse = !reverse),
                icon: Icon(reverse ? Icons.arrow_upward : Icons.arrow_downward),
                label: Text(
                  reverse
                      ? 'Odwrócona kolejność'
                      : 'Najkorzystniejsze najpierw',
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          state.when(
            loading: () => const CircularProgressIndicator(),
            error: (_, _) => Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('Nie udało się pobrać porównań.'),
                TextButton(
                  onPressed: () {
                    ref.invalidate(squadGoalHistoryProvider(widget.squadId));
                    ref.invalidate(
                      squadRoleGoalComparisonsProvider(widget.squadId),
                    );
                  },
                  child: const Text('Ponów'),
                ),
              ],
            ),
            data: (rows) {
              final sorted = [...rows]
                ..sort(
                  (a, b) => compareGoalMeasure(
                    measure,
                    a.player.playerId,
                    a.comparison,
                    b.player.playerId,
                    b.comparison,
                    reverse: reverse,
                  ),
                );
              if (sorted.isEmpty) return const Text('Brak graczy.');
              return LayoutBuilder(
                builder: (context, constraints) {
                  final columns = constraints.maxWidth >= 900 ? 2 : 1;
                  final width =
                      (constraints.maxWidth - 16 * (columns - 1)) / columns;
                  return Wrap(
                    spacing: 16,
                    runSpacing: 12,
                    children: [
                      for (final row in sorted)
                        SizedBox(
                          width: width,
                          child: Semantics(
                            container: true,
                            child: Card(
                              margin: EdgeInsets.zero,
                              child: Padding(
                                padding: const EdgeInsets.all(16),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      '${row.player.name} · ${goalDeltaText(measure.value(row.comparison))}',
                                      style: Theme.of(
                                        context,
                                      ).textTheme.titleMedium,
                                    ),
                                    const SizedBox(height: 8),
                                    RoleGoalValues(
                                      role: measure.role,
                                      result: row.comparison[measure.role]!,
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                    ],
                  );
                },
              );
            },
          ),
        ],
      ),
    );
  }
}
