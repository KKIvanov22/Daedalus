import unittest
from server.assistant.spice import GeneratedCircuit, SpiceRunInput
from server.assistant.spice_raw import parse_raw


def raw_fixture(kind="tran", samples=None):
    samples = samples or [(0, 0), (.1, 5)]
    complex_plot = kind == "ac"
    axis = "frequency\tfrequency" if complex_plot else "time\ttime"
    plot = "AC Analysis" if complex_plot else "Transient Analysis"
    rows = ["Title: owned fixture", "Command: ngspice-44.2", "Plotname: "+plot, "Flags: "+("complex" if complex_plot else "real"), "No. Variables: 2", f"No. Points: {len(samples)}", "Variables:", "0\t"+axis, "1\tv(n1)\tvoltage", "Values:"]
    for index, (x, value) in enumerate(samples):
        rows.extend([f"{index}\t{x}"+(",nan" if complex_plot else ""), str(value)])
    return ("\n".join(rows)+"\n").encode()


class SpiceRawTests(unittest.TestCase):
    def setUp(self):
        self.circuit = GeneratedCircuit("unused", {"v(n1)": {"id": "net-uid", "label": "OUT", "entity_type": "net", "unit": "V"}}, {}, {}, (), {"id": "ground-uid", "label": "GND"})
        self.tran = SpiceRunInput(analysis={"kind": "tran", "step_s": .1, "stop_s": 1})

    def test_real_samples_keep_units_ids_and_actual_solver(self):
        artifact = parse_raw(raw_fixture(), self.circuit, self.tran)
        self.assertEqual(artifact.axis, [0, .1])
        self.assertEqual(artifact.axis_unit, "s")
        self.assertEqual(artifact.signals["v(n1)"]["real"], [0, 5])
        self.assertEqual(artifact.payload()["schema"], "spice-artifact/1")
        self.assertEqual(artifact.signals["v(n1)"]["label"], "OUT")
        self.assertEqual(artifact.payload()["circuit_reference"], {"id": "ground-uid", "label": "GND"})

    def test_ac_discards_nonphysical_frequency_imaginary_slot(self):
        request = SpiceRunInput(analysis={"kind": "ac", "start_hz": 1, "stop_hz": 100, "points_per_decade": 2})
        artifact = parse_raw(raw_fixture("ac", [(1, "1,0"), (10, "0.5,-0.5")]), self.circuit, request)
        self.assertEqual(artifact.axis, [1, 10])
        self.assertEqual(artifact.axis_unit, "Hz")
        self.assertEqual(artifact.signals["v(n1)"]["imaginary"], [0, -.5])

    def test_op_first_voltage_is_a_measurement_not_a_time_axis(self):
        raw = b"Title: owned\nCommand: ngspice-44.2\nPlotname: Operating Point\nFlags: real\nNo. Variables: 1\nNo. Points: 1\nVariables:\n0\tv(n1)\tvoltage\nValues:\n0\t5\n"
        artifact = parse_raw(raw, self.circuit, SpiceRunInput(analysis={"kind": "op"}))
        self.assertEqual(artifact.axis_unit, "index")
        self.assertEqual(artifact.axis, [0])
        self.assertEqual(artifact.signals["v(n1)"]["real"], [5])

    def test_truncation_nan_extra_plots_bad_axes_and_wrong_identity_rejected(self):
        valid = raw_fixture()
        for raw in (valid[:-5], valid+b"Plotname: unexpected\n", valid.replace(b"\n5\n", b"\nnan\n"), valid.replace(b"0.1", b"-0.1"), valid.replace(b"v(n1)", b"v(foreign)"), valid.replace(b"No. Points: 2", b"No. Points: 9999999999")):
            with self.subTest(raw=raw[-50:]), self.assertRaises(ValueError):
                parse_raw(raw, self.circuit, self.tran)
        with self.assertRaises(ValueError):
            parse_raw(valid, self.circuit, self.tran, max_bytes=5)
