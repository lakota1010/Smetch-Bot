"""Pure legacy pairing engine. Random call order is deliberately preserved."""

import itertools
import random
import time

PREVIOUS_WEEK_PENALTY = 10


def normalize_name(name):

    return "".join(character for character in str(name).casefold() if character.isalnum())


def pair_key(player1, player2):

    return tuple(sorted((player1, player2)))


def get_historical_data(df, current_week, resolved_players):

    spreadsheet_to_input = {}

    for input_name, spreadsheet_name in resolved_players.items():
        if spreadsheet_name is not None:
            spreadsheet_to_input[spreadsheet_name] = input_name

    historical_pair_counts = {}
    previous_week_pairs = set()

    historical_df = df[df["Week"] < current_week].copy()

    for (week, pod_id), group in historical_df.groupby(["Week", "Pod ID"]):
        players = group["Player"].drop_duplicates().tolist()

        players = [spreadsheet_to_input.get(player, player) for player in players]

        for player1, player2 in itertools.combinations(players, 2):
            if player1 == player2:
                continue

            key = pair_key(player1, player2)

            historical_pair_counts[key] = historical_pair_counts.get(key, 0) + 1

            if week == current_week - 1:
                previous_week_pairs.add(key)

    return historical_pair_counts, previous_week_pairs


def get_pod_sizes(number_of_players):

    if number_of_players < 3:
        raise ValueError("At least three players are required.")

    quotient, remainder = divmod(number_of_players, 4)

    if remainder == 0:
        return [4] * quotient

    if remainder == 1:
        return [5] + [4] * (quotient - 1)

    if remainder == 2:
        return [3, 3] + [4] * (quotient - 1)

    return [3] + [4] * quotient


def score_pods(pods, historical_pair_counts, previous_week_pairs):

    individual_scores = {player: 0 for pod in pods for player in pod}

    total_overlap = 0

    for pod in pods:
        for player1, player2 in itertools.combinations(pod, 2):
            key = pair_key(player1, player2)

            previous_meetings = historical_pair_counts.get(key, 0)

            # Historical penalty.
            penalty = previous_meetings**2

            # Additional penalty for playing together last week.
            if key in previous_week_pairs:
                penalty += PREVIOUS_WEEK_PENALTY

            individual_scores[player1] += penalty
            individual_scores[player2] += penalty

            total_overlap += penalty

    maximum_individual_overlap = max(individual_scores.values())

    return maximum_individual_overlap, total_overlap


def assign_groups(players, pod_sizes):

    shuffled_players = players.copy()
    random.shuffle(shuffled_players)

    shuffled_sizes = pod_sizes.copy()
    random.shuffle(shuffled_sizes)

    pods = []
    start = 0

    for size in shuffled_sizes:
        pods.append(shuffled_players[start : start + size])
        start += size

    return pods


def test_assignment(pods, historical_pair_counts, previous_week_pairs):

    return score_pods(pods, historical_pair_counts, previous_week_pairs)


def generate_pods(players, pod_sizes, historical_pair_counts, previous_week_pairs, number_of_trials):

    if isinstance(number_of_trials, bool) or not isinstance(number_of_trials, int) or number_of_trials < 1:
        raise ValueError("Trials must be a positive integer.")
    if len(players) < 3 or len(set(players)) != len(players) or sum(pod_sizes) != len(players):
        raise ValueError("Invalid roster or pod sizes.")

    best_score = None
    best_pods = None

    successful_trials = 0

    total_maximum_overlap = 0
    total_overlap_sum = 0

    tied_best_count = 0

    start_time = time.perf_counter()

    for _ in range(number_of_trials):
        pods = assign_groups(players, pod_sizes)

        result = test_assignment(pods, historical_pair_counts, previous_week_pairs)

        successful_trials += 1

        maximum_overlap, total_overlap = result

        total_maximum_overlap += maximum_overlap
        total_overlap_sum += total_overlap

        current_score = (maximum_overlap, total_overlap)

        if best_score is None or current_score < best_score:
            best_score = current_score
            best_pods = pods
            tied_best_count = 1

        elif current_score == best_score:
            # Random selection among equally good assignments.
            tied_best_count += 1

            if random.randrange(tied_best_count) == 0:
                best_pods = pods

    elapsed_time = time.perf_counter() - start_time

    return {
        "pods": best_pods,
        "best_maximum_overlap": best_score[0],
        "best_total_overlap": best_score[1],
        "successful_trials": successful_trials,
        "average_maximum_overlap": (total_maximum_overlap / successful_trials),
        "average_total_overlap": (total_overlap_sum / successful_trials),
        "elapsed_time": elapsed_time,
    }
