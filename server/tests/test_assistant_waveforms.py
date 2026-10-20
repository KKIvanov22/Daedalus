import math
import unittest
from server.assistant.waveforms import waveform_window


class WaveformTests(unittest.TestCase):
    def test_downsampling_preserves_both_spikes_endpoints_and_budget(self):
        axis = list(range(10001))
        values = [0.0]*len(axis)
        values[5001], values[5002] = 100.0, -200.0
        for budget in (4, 5, 40, 501):
            data = waveform_window(axis, values, start=0, stop=10000, max_points=budget)
            self.assertLessEqual(len(data["points"]), budget)
            for sample in ([0, 0], [5001, 100], [5002, -200], [10000, 0]):
                self.assertIn(sample, data["points"])
            self.assertEqual(data["summary"]["min"], {"x": 5002, "value": -200})
            self.assertAlmostEqual(data["summary"]["sample_rms"], math.sqrt(50000/10001))

    def test_window_includes_boundary_samples_but_does_not_interpolate(self):
        data = waveform_window([0, 1, 2, 3], [0, 5, -3, 1], start=1, stop=2)
        self.assertEqual(data["points"], [[1, 5], [2, -3]])
        self.assertEqual(data["summary"]["sample_mean"], 1)
        self.assertFalse(data["downsampled"])
        self.assertEqual(waveform_window([0, 1], [0, 2], start=.1, stop=.9)["samples_in_window"], 0)

    def test_invalid_samples_and_axes_rejected(self):
        for axis, values in (([], []), ([0], []), ([0, 0], [1, 2]), ([2, 1], [1, 2]), ([0], [math.nan]), ([math.inf], [1])):
            with self.subTest(axis=axis), self.assertRaises(ValueError):
                waveform_window(axis, values, start=0, stop=1)

    def test_large_finite_values_do_not_overflow_rms(self):
        row = waveform_window([0, 1], [1e300, -1e300], start=0, stop=1)
        self.assertEqual(row["summary"]["sample_rms"], 1e300)
        self.assertEqual(row["summary"]["sample_mean"], 0)
