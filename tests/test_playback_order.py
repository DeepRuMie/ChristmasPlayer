"""순서 결정 정책의 단위 검증 (외부 패키지 및 실제 음원 불필요)."""
import math
import unittest

from backend.playback_order import OrderPolicy, SongFeatures, recommend_order


def song(song_id, energy=0.25, bpm=120, locked=False):
    return SongFeatures(song_id, energy, bpm, locked)


def ids(songs):
    return [s.song_id for s in songs]


class PlaybackOrderTests(unittest.TestCase):
    def test_empty_and_single(self):
        self.assertEqual(recommend_order([]), [])
        only = song('one')
        self.assertEqual(recommend_order([only]), [only])
        self.assertEqual(recommend_order([only], ['one'], previous=only), [only])

    def test_unplayed_precedes_played_even_with_worse_features(self):
        waiting = [song('recent'), song('new', 0.9, 200)]
        self.assertEqual(ids(recommend_order(waiting, ['recent'], previous=song('current'))),
                         ['new', 'recent'])

    def test_old_group_precedes_recent_group(self):
        waiting = [song('recent'), song('old', 0.9, 200)]
        history = ['old', 'x', 'y', 'recent']
        self.assertEqual(ids(recommend_order(waiting, history, previous=song('current'))),
                         ['old', 'recent'])

    def test_strict_recency_is_configurable(self):
        waiting = [song('recent'), song('old', 0.9, 200)]
        self.assertEqual(ids(recommend_order(waiting, ['old', 'recent'],
                         previous=song('current'), policy=OrderPolicy(recent_group_size=1))),
                         ['old', 'recent'])

    def test_duplicate_history_uses_last_occurrence(self):
        waiting = [song('a'), song('b')]
        self.assertEqual(ids(recommend_order(waiting, ['a', 'b', 'a'],
                         policy=OrderPolicy(recent_group_size=1))), ['b', 'a'])

    def test_previous_song_counts_as_most_recent(self):
        waiting = [song('a'), song('b')]
        self.assertEqual(ids(recommend_order(waiting, ['a', 'b'], previous=song('a'),
                         policy=OrderPolicy(recent_group_size=1))), ['b', 'a'])

    def test_no_immediate_repeat_with_grouping(self):
        previous = song('current')
        waiting = [previous, song('other', 0.9, 200)]
        self.assertEqual(ids(recommend_order(waiting, ['other', 'current'],
                         previous=previous)), ['other', 'current'])
        self.assertEqual(ids(recommend_order(waiting, ['other', 'current'])),
                         ['other', 'current'])

    def test_explicit_lock_overrides_repeat_prevention(self):
        previous = song('current')
        waiting = [song('current', locked=True), song('other')]
        self.assertEqual(ids(recommend_order(waiting, ['other', 'current'],
                         previous=previous)), ['current', 'other'])

    def test_energy_precedes_bpm(self):
        waiting = [song('bpm', 0.35, 120), song('energy', 0.26, 160)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['energy', 'bpm'])

    def test_bpm_secondary_inside_energy_threshold(self):
        waiting = [song('closer_energy', 0.251, 160), song('closer_bpm', 0.279, 125)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['closer_bpm', 'closer_energy'])

    def test_energy_and_bpm_apply_inside_recency_group(self):
        waiting = [song('old', 0.4, 120), song('recent', 0.26, 124)]
        self.assertEqual(ids(recommend_order(waiting, ['old', 'recent'],
                         previous=song('current'))), ['recent', 'old'])

    def test_threshold_inclusive(self):
        waiting = [song('outside', 0.281, 120), song('boundary', 0.28, 135)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['boundary', 'outside'])

    def test_equal_conditions_keep_order(self):
        waiting = [song('z'), song('a'), song('m')]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))), ['z', 'a', 'm'])

    def test_each_slot_uses_immediately_previous_selected_song(self):
        waiting = [song('far', 0.45, 120), song('near_first', 0.28, 120),
                   song('near_second', 0.31, 120)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['near_first', 'near_second', 'far'])

    def test_locked_slots_and_input_unchanged(self):
        waiting = [song('recent'), song('locked1', locked=True), song('new'),
                   song('locked2', locked=True)]
        original = waiting[:]
        result = recommend_order(waiting, ['recent'], previous=song('current'))
        self.assertEqual(ids(result), ['new', 'locked1', 'recent', 'locked2'])
        self.assertEqual(waiting, original)
        self.assertIs(result[1], original[1])
        self.assertIs(result[3], original[3])

    def test_locked_song_is_reference_for_following_slot(self):
        waiting = [song('locked', 0.5, 160, True), song('similar_current', 0.25, 120),
                   song('similar_locked', 0.51, 160)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['locked', 'similar_locked', 'similar_current'])

    def test_all_locked(self):
        waiting = [song('a', locked=True), song('b', locked=True)]
        self.assertEqual(recommend_order(waiting, ['a']), waiting)

    def test_missing_candidate_features_do_not_become_zero(self):
        waiting = [song('missing', None, None), song('known', 0.4, 150)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current'))),
                         ['known', 'missing'])
        self.assertIsNone(song('bad', math.nan, 0).energy)
        self.assertIsNone(song('bad', math.inf, -1).bpm)

    def test_missing_previous_feature_ignores_that_criterion(self):
        waiting = [song('far_bpm', 0.01, 160), song('close_bpm', 0.9, 120)]
        self.assertEqual(ids(recommend_order(waiting, previous=song('current', None, 120))),
                         ['close_bpm', 'far_bpm'])

    def test_without_reference_uses_original_order_for_first_slot(self):
        waiting = [song('a', 0.5, 160), song('b', 0.25, 120), song('c', 0.51, 160)]
        self.assertEqual(ids(recommend_order(waiting)), ['a', 'c', 'b'])

    def test_no_candidate_rejected_for_large_differences(self):
        waiting = [song('a', 0.9, 210), song('b', 0.01, 50)]
        self.assertCountEqual(ids(recommend_order(waiting, previous=song('current'))), ['a', 'b'])

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            recommend_order([song('a'), song('a')])
        with self.assertRaises(ValueError):
            recommend_order([song('a')], [None])
        with self.assertRaises(ValueError):
            OrderPolicy(recent_group_size=0)
        with self.assertRaises(ValueError):
            OrderPolicy(energy_threshold=math.nan)
        with self.assertRaises(ValueError):
            OrderPolicy(bpm_threshold=-1)
        with self.assertRaises(ValueError):
            SongFeatures('')


if __name__ == '__main__':
    unittest.main()
