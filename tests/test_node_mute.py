"""Muted nodes (M key in the Node tab): pass-through, outputs skipped."""

import unittest

import nodegraph
from tests.test_nodegraph import (
    make_ctx,
    make_graph,
    make_link,
    make_node,
    math_graph,
    value_dimmer_graph,
)


def _mute(graph, node_id):
    for node in graph["nodes"]:
        if node["id"] == node_id:
            node["muted"] = True
    return graph


def _dim(graph):
    return nodegraph.compile_graph(graph).frame(make_ctx())[0][1]


class NodeMuteTests(unittest.TestCase):
    def test_unmuted_graph_has_no_muted_key(self) -> None:
        compiled = nodegraph.compile_graph(value_dimmer_graph(0.5))
        for node in compiled.graph["nodes"]:
            self.assertNotIn("muted", node)

    def test_muted_flag_round_trips(self) -> None:
        compiled = nodegraph.compile_graph(_mute(value_dimmer_graph(0.5), 1))
        by_id = {node["id"]: node for node in compiled.graph["nodes"]}
        self.assertIs(by_id[1]["muted"], True)
        self.assertNotIn("muted", by_id[2])

    def test_muted_must_be_bool(self) -> None:
        graph = value_dimmer_graph(0.5)
        graph["nodes"][0]["muted"] = "yes"
        with self.assertRaises(nodegraph.GraphError):
            nodegraph.compile_graph(graph)

    def test_muted_math_passes_first_input_through(self) -> None:
        self.assertEqual(_dim(math_graph(0.25, 0.5, "add")), 191)
        self.assertEqual(_dim(_mute(math_graph(0.25, 0.5, "add"), 3)), 64)

    def test_muted_source_outputs_zero(self) -> None:
        self.assertEqual(_dim(_mute(value_dimmer_graph(1.0), 1)), 0)

    def test_muted_light_output_drives_nothing(self) -> None:
        self.assertEqual(_dim(value_dimmer_graph(1.0)), 255)
        self.assertEqual(_dim(_mute(value_dimmer_graph(1.0), 2)), 0)

    def test_muted_color_node_outputs_black_without_color_input(self) -> None:
        graph = make_graph(
            [
                make_node(1, "input.color", {"color": [1.0, 0.0, 0.0]}),
                make_node(2, "input.value", {"value": 1.0}),
                make_node(3, "output.light", {"target": "all"}),
            ],
            [make_link(1, 0, 3, 1), make_link(2, 0, 3, 0)],
        )
        channels = dict(nodegraph.compile_graph(_mute(graph, 1)).frame(make_ctx()))
        self.assertEqual((channels[1], channels[2], channels[3], channels[4]), (255, 0, 0, 0))

    def _dmx_graph(self):
        return make_graph(
            [
                make_node(1, "input.value", {"value": 1.0}),
                make_node(2, "dmx.select", {"universe": "1", "channel": "100"}),
                make_node(3, "output.dmx"),
            ],
            [make_link(1, 0, 3, 0), make_link(2, 0, 3, 1)],
        )

    def test_muted_dmx_output_and_selector_write_nothing(self) -> None:
        _, raw = nodegraph.compile_graph(self._dmx_graph()).frame_split(make_ctx())
        self.assertEqual(raw, {100: 255})
        for node_id in (2, 3):
            with self.subTest(muted=node_id):
                compiled = nodegraph.compile_graph(_mute(self._dmx_graph(), node_id))
                _, raw = compiled.frame_split(make_ctx())
                self.assertEqual(raw, {})
                self.assertEqual(compiled.selected_raw_channels(), set())

    def test_set_param_on_muted_selector_keeps_it_silent(self) -> None:
        compiled = nodegraph.compile_graph(_mute(self._dmx_graph(), 2))
        compiled.set_param(2, "channel", "5")
        self.assertEqual(compiled.frame_split(make_ctx())[1], {})


if __name__ == "__main__":
    unittest.main()
